"""A FreeCAD assembly derived from an assembly model (RFC ``docs/rfc/studio.md`` §4.11).

:func:`from_assembly` turns an :class:`~cadder.assembly.Assembly` built with parameter values
into a :class:`~cadder.freecad.model.FreeCadAssembly`:

- every part of the tree is a component, named and labeled by its path, placed by its
  placement; equal parts share one mesh (a mirror-image placement shares the mirrored mesh);
- the connections that move become FreeCAD joints of the same kind, about the target handle's
  axis, with their limits relative to the modeled value: every :class:`Revolute`, and every
  :class:`Slider` with limits (a slider without limits sets a position, like a shaft pushed
  into its supports, and stays put);
- the parts held together by the other connections (and the grounded parts of each
  sub-assembly, with its frame) are the rigid bodies; the one holding the top assembly's
  frame is grounded.

The model's placing connections form a tree, so the joints never close a loop.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache

import numpy as np

from cadder.assembly import Assembly, AssemblyModel, Connection, HandleRef
from cadder.assembly.model import PlacedPart
from cadder.freecad.model import RGB, Body, Component, FreeCadAssembly, Joint
from cadder.handles import compose, mirror_matrix
from cadder.part import MaterialPart, Part, PrintedPart, PurchasedPart
from cadder.types import Matrix

#: Colors by kind for parts that have none of their own (as in cadder studio)
DEFAULT_COLORS: dict[str, RGB] = {
    "printed": (232, 144, 42),
    "purchased": (168, 172, 178),
    "made": (200, 168, 120),
    "other": (184, 184, 192),
}
#: The colors PythonSCAD gives faces nobody colored (cadder.studio.scene.UNCOLORED)
_UNCOLORED = ((0.976, 0.843, 0.173), (0.616, 0.796, 0.318))
_MIRROR: Matrix = mirror_matrix((1, 0, 0))


@dataclass(frozen=True)
class _Move:
    """A connection that moves, between two parts (by path)."""

    connection: Connection
    own: str
    target: str
    own_frame: Matrix  #: the own handle in the top assembly's frame
    target_frame: Matrix  #: the target handle in the top assembly's frame


def from_assembly(
    assembly: Assembly,
    *,
    name: str,
    label: str = "",
    description: str = "",
    values: Mapping[str, float] | None = None,
    transparency: Mapping[str, int] | None = None,
    metadata: Callable[[], Mapping[str, object]] = dict,
) -> FreeCadAssembly:
    """The FreeCAD assembly of ``assembly`` built with ``values`` (its defaults otherwise).

    ``transparency``: percent, by part name (a board to see through). The model is built when
    the assembly is exported, not here.
    """

    @cache
    def derived() -> tuple[list[Component], list[Body], list[Joint]]:
        model = assembly.model(**(values or {}))
        if problems := model.problems():
            raise ValueError(f"{assembly.name}: the model has problems: " + "; ".join(problems))
        return _derive(model, transparency or {})

    return FreeCadAssembly(
        name=name,
        label=label or assembly.name,
        description=description or assembly.description,
        components=lambda: derived()[0],
        bodies=lambda: derived()[1],
        joints=lambda: derived()[2],
        metadata=metadata,
    )


def _derive(model: AssemblyModel, transparency: Mapping[str, int]) -> tuple[list[Component], list[Body], list[Joint]]:
    placed = list(model.walk())
    groups = _UnionFind()
    moves: list[_Move] = []
    _connect(model, model, "", groups, moves)
    names = _names([p.path for p in placed])

    # rigid bodies: named after their first part; the one with the top frame is grounded
    body_of: dict[str, str] = {}
    bodies: list[Body] = []
    ground = groups.find(_frame(""))
    for p in placed:
        group = groups.find(p.path)
        if group not in body_of:
            body_of[group] = names[p.path]
            bodies.append(Body(names[p.path], names[p.path], grounded=group == ground))
    if not any(b.grounded for b in bodies):
        raise ValueError(f"{model.assembly.name}: no part is fixed to the assembly's frame")

    shapes = _Shapes()
    colors: dict[tuple[Part, str | None], RGB] = {}
    components = []
    for p in placed:
        mirrored = np.linalg.det(np.array(p.placement)[:3, :3]) < 0
        key = (p.part, p.color)
        if key not in colors:
            colors[key] = _color(p)
        components.append(
            Component(
                name=names[p.path],
                solid=p.part.solid().align(_MIRROR) if mirrored else p.part.solid(),
                body=body_of[groups.find(p.path)],
                color=colors[key],
                shape=shapes.name(p.part, mirrored),
                transparency=transparency.get(p.part.name, 0),
                placement=compose(p.placement, _MIRROR) if mirrored else p.placement,
                label=p.path,
            )
        )
    joints = [_joint(move, names) for move in moves]
    return components, bodies, joints


def _connect(top: AssemblyModel, model: AssemblyModel, prefix: str, groups: _UnionFind, moves: list[_Move]) -> None:
    """Join what ``model`` (at ``prefix`` in ``top``) holds together; collect what moves."""
    placed_by = {c.own.instance: c for c in model.connections if not c.check}
    for instance in model.instances:
        node = _frame(f"{prefix}{instance.name}/") if instance.model is not None else prefix + instance.name
        if instance.model is not None:
            _connect(top, instance.model, f"{prefix}{instance.name}/", groups, moves)
        if instance.name not in placed_by:  # grounded: fixed to this assembly's frame
            groups.union(node, _frame(prefix))
    for connection in placed_by.values():
        own, own_handle = _part_handle(model, prefix, connection.own)
        target, target_handle = _part_handle(model, prefix, connection.target)
        joint = connection.joint
        if joint.turns or (joint.slides and getattr(joint, "limits", None) is not None):
            own_frame = compose(top.placement(own), top.instance(own).handle(own_handle).matrix)
            target_frame = compose(top.placement(target), top.instance(target).handle(target_handle).matrix)
            moves.append(_Move(connection, own, target, own_frame, target_frame))
        else:
            groups.union(own, target)


def _part_handle(model: AssemblyModel, prefix: str, ref: HandleRef) -> tuple[str, str]:
    """The part (by path from the top) and its handle that ``ref`` is, through sub-assemblies'
    exposed handles."""
    instance = model.instance(ref.instance)
    if instance.model is None:
        return prefix + ref.instance, ref.name
    return _part_handle(instance.model, f"{prefix}{ref.instance}/", instance.model.exposed_refs[ref.name])


def _joint(move: _Move, names: Mapping[str, str]) -> Joint:
    joint = move.connection.joint
    target_z = np.array(move.target_frame)[:3, 2]
    # a Slider's value goes into the target (along its -z), a Revolute's turns about its z
    direction = -target_z if joint.slides else target_z
    value = getattr(joint, "value", 0.0)
    limits = getattr(joint, "limits", None)
    origin = np.array(move.own_frame)[:3, 3]
    return Joint(
        joint.KIND,  # type: ignore[arg-type]
        names[move.target],
        names[move.own],
        (float(origin[0]), float(origin[1]), float(origin[2])),
        (float(direction[0]), float(direction[1]), float(direction[2])),
        f"{move.own} {'slides' if joint.slides else 'turns'} on {move.target}",
        None if limits is None else (limits[0] - value, limits[1] - value),
    )


def _names(paths: list[str]) -> dict[str, str]:
    """FreeCAD object names for paths: ``gantry/end_left/idler`` → ``gantry__end_left__idler``."""
    found: dict[str, str] = {}
    used: set[str] = set()
    for path in paths:
        name = re.sub(r"\W", "_", path.replace("/", "__"), flags=re.ASCII)
        if name[0].isdigit():
            name = "_" + name
        unique, count = name, 1
        while unique in used:
            count += 1
            unique = f"{name}_{count}"
        used.add(unique)
        found[path] = unique
    return found


class _Shapes:
    """A mesh name per distinct part (and mirrored or not): its name as a slug."""

    def __init__(self) -> None:
        self._names: dict[tuple[Part, bool], str] = {}

    def name(self, part: Part, mirrored: bool) -> str:
        key = (part, mirrored)
        if key not in self._names:
            slug = re.sub(r"\W+", "_", part.name, flags=re.ASCII).strip("_") or "part"
            slug = ("part_" + slug if slug[0].isdigit() else slug) + ("_mirrored" if mirrored else "")
            unique, count = slug, 1
            while unique in self._names.values():
                count += 1
                unique = f"{slug}_{count}"
            self._names[key] = unique
        return self._names[key]


def _color(placed: PlacedPart) -> RGB:
    """The instance's color, else the color most of the part's faces have, else its kind's."""
    solid = placed.part.solid()
    if placed.color:
        solid = solid.color(placed.color)
    _, faces, palette, face_colors = solid.mesh(color=True, triangulate=True)
    counts = np.bincount(np.asarray(face_colors or [0] * len(faces), dtype=int), minlength=len(palette))
    for index in np.argsort(-counts):
        if counts[index] == 0 or index >= len(palette):
            break
        rgb = palette[index][:3]
        if not any(np.allclose(rgb, default, atol=0.003) for default in _UNCOLORED):
            return (round(rgb[0] * 255), round(rgb[1] * 255), round(rgb[2] * 255))
    return DEFAULT_COLORS[_kind(placed.part)]


def _kind(part: Part) -> str:
    if isinstance(part, PrintedPart):
        return "printed"
    if isinstance(part, PurchasedPart):
        return "purchased"
    return "made" if isinstance(part, MaterialPart) else "other"


def _frame(prefix: str) -> str:
    """The node of an assembly's own frame (``""``: the top one)."""
    return f"@{prefix}"


class _UnionFind:
    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def find(self, node: str) -> str:
        parent = self._parent.setdefault(node, node)
        if parent != node:
            parent = self._parent[node] = self.find(parent)
        return parent

    def union(self, a: str, b: str) -> None:
        root_a, root_b = self.find(a), self.find(b)
        if root_a != root_b:
            self._parent[root_b] = root_a
