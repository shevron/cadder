"""Defining an assembly (:class:`Assembly`, :class:`AssemblyBuilder`) and solving its placements.

Solving follows a tree of joints (no constraint solver): grounded instances are placed where
the definition says; every other instance has one placing connection, and its placement is
its target's placement times the mate of the two handles (:func:`cadder.handles.mate_placement`)
at the joint's current value. ``check`` connections place nothing: they report handles that
don't line up (a hole pattern that doesn't match).
"""

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from cadder.assembly.model import (
    IDENTITY,
    AssemblyModel,
    AssemblyNode,
    Connection,
    Fixed,
    HandleRef,
    Instance,
    Joint,
    Parameter,
)
from cadder.component import Component
from cadder.handles import FLIP, Handle, compose, handle, invert, mate_placement, mirror_matrix, right_handed
from cadder.hardware import HexNut
from cadder.part import Part
from cadder.types import Matrix

if TYPE_CHECKING:
    from cadder.cad import Solid

#: The reflection a mirror-image model is mated through (any one gives the same placement).
MIRROR: Matrix = mirror_matrix((1, 0, 0))
#: Redundant connections line up when their origins are this close (mm)...
POSITION_TOL = 0.02
#: ...and their axes this close (degrees).
ANGLE_TOL = 0.1


@dataclass(frozen=True, kw_only=True)
class Assembly(Component):
    """Parts and sub-assemblies placed together; the name is the registry key and render name.

    ``define(asm, **parameters)`` adds the instances and connects their handles
    (:class:`AssemblyBuilder`); its exposed handles are the assembly's own, where a parent
    connects it.
    """

    define: Callable[..., None]
    parameters: tuple[Parameter, ...] = ()

    def __post_init__(self) -> None:
        names = [p.name for p in self.parameters]
        if len(set(names)) != len(names):
            raise ValueError(f"assembly {self.name}: parameter names must be unique")

    def model(self, **values: float) -> AssemblyModel:
        """The assembly built with ``values`` for its parameters (defaults for the others)."""
        unknown = set(values) - {p.name for p in self.parameters}
        if unknown:
            raise TypeError(f"assembly {self.name} has no parameter {', '.join(sorted(unknown))}")
        settings = {p.name: p.default for p in self.parameters} | values
        builder = AssemblyBuilder(self)
        self.define(builder, **settings)
        return builder.solve(settings)

    def tree(self, **values: float) -> AssemblyNode:
        """This assembly and its sub-assemblies, and theirs, as a tree (built with ``values``)."""
        return self.model(**values).assembly_tree()

    def solids(self, **values: float) -> list[Solid]:
        """The placed, colored solids (a render, a fit check, the design diff)."""
        return self.model(**values).solids()


class InstanceRef:
    """An instance being defined: its handles, and connecting it to another instance's."""

    def __init__(self, builder: AssemblyBuilder, name: str) -> None:
        self._builder = builder
        self.name = name

    def handle(self, name: str, index: int | None = None) -> HandleRef:
        """The handle ``name`` (or element ``index`` of the group ``name``)."""
        full = name if index is None else f"{name}[{index}]"
        self._builder.instance(self.name).handle(full)  # raises if there is none
        return HandleRef(self.name, full)

    def handles(self, name: str) -> tuple[HandleRef, ...]:
        """The handles of the group ``name``, in order (a single handle: a group of one)."""
        own = self._builder.instance(self.name)
        found = own.model.exposed if own.model is not None else own.component.all_handles()
        if name in found:
            return (HandleRef(self.name, name),)
        group = sorted(
            (int(m.group(1)), key) for key in found if (m := re.fullmatch(rf"{re.escape(name)}\[(\d+)\]", key))
        )
        if not group:
            own.handle(name)  # raises with the list of handles
        return tuple(HandleRef(self.name, key) for _, key in group)

    def connect(
        self, own: str | HandleRef, target: HandleRef, joint: Joint | None = None, *, check: bool = False
    ) -> None:
        """Place this instance by mating its handle ``own`` with ``target`` (``check``: only
        verify that they already line up)."""
        own_ref = own if isinstance(own, HandleRef) else self.handle(own)
        if own_ref.instance != self.name:
            raise ValueError(f"{own_ref} is not a handle of {self.name}")
        self._builder.connect(own_ref, target, joint, check=check)


class AssemblyBuilder:
    """What an assembly's ``define`` function gets: add instances, connect their handles,
    expose the assembly's own handles."""

    def __init__(self, assembly: Assembly) -> None:
        self.assembly = assembly
        self._instances: dict[str, Instance] = {}
        self._grounded: set[str] = set()
        self._connections: list[Connection] = []
        self._exposed: dict[str, HandleRef] = {}
        self._group_checks: list[tuple[tuple[HandleRef, ...], tuple[HandleRef, ...]]] = []
        self._fastenings: list[tuple[str, tuple[HandleRef, ...], float | None]] = []

    def instance(self, name: str) -> Instance:
        """The instance ``name`` added so far (placed at the origin until solved)."""
        try:
            return self._instances[name]
        except KeyError:
            raise KeyError(f"{self.assembly.name} has no instance {name!r}") from None

    def add(
        self, component: Component, *, name: str | None = None, color: str | None = None, **values: float
    ) -> InstanceRef:
        """Add an instance of a part or a sub-assembly (built with ``values`` for its
        parameters); connect it to place it."""
        if values and not isinstance(component, Assembly):
            raise TypeError(f"{component.name} is a part: it takes no parameters")
        model = component.model(**values) if isinstance(component, Assembly) else None
        if not isinstance(component, (Part, Assembly)):
            raise TypeError(f"can't add {component!r}: not a part or an assembly")
        name = self._unique(name or _slug(component.name))
        self._instances[name] = Instance(name, component, IDENTITY, color, model)
        return InstanceRef(self, name)

    def ground(
        self,
        component: Component,
        handle_name: str | None = None,
        *,
        at: Matrix = IDENTITY,
        name: str | None = None,
        color: str | None = None,
        **values: float,
    ) -> InstanceRef:
        """Add an instance at fixed coordinates: its handle ``handle_name`` at ``at`` in the
        assembly's frame (a mirror-image model mirrored), or without a handle its own origin by
        ``at`` itself (a mirror-image model needs a mirroring ``at``)."""
        ref = self.add(component, name=name, color=color, **values)
        own = self._instances[ref.name]
        if handle_name is None:
            placement = at
        elif _mirrored(own.component):
            local = right_handed(compose(MIRROR, own.handle(handle_name).matrix))
            placement = compose(at, invert(local), MIRROR)
        else:
            placement = compose(at, invert(right_handed(own.handle(handle_name).matrix)))
        self._instances[ref.name] = Instance(own.name, own.component, placement, own.color, own.model)
        self._grounded.add(ref.name)
        return ref

    def place(
        self, component: Component, at: Matrix, *, name: str | None = None, color: str | None = None
    ) -> InstanceRef:
        """Add an instance at fixed coordinates (its origin at ``at``): for geometry without
        natural handles, and while an assembly moves over from lists of placed solids."""
        return self.ground(component, at=at, name=name, color=color)

    def connect(self, own: HandleRef, target: HandleRef, joint: Joint | None = None, *, check: bool = False) -> None:
        """Connect two handles (see :meth:`InstanceRef.connect`); their kinds must fit."""
        own_handle, target_handle = self._handle(own), self._handle(target)
        ok, reason = own_handle.compatible(target_handle)
        if not ok:
            raise ValueError(f"{self.assembly.name}: can't connect {own} to {target}: {reason}")
        if own.instance == target.instance:
            raise ValueError(f"{self.assembly.name}: {own} and {target} are on the same instance")
        self._connections.append(Connection(own, target, joint or Fixed(), check))

    def check_group(self, own: tuple[HandleRef, ...], targets: tuple[HandleRef, ...]) -> None:
        """Check that each handle of ``own`` lines up with one of ``targets`` (faces together),
        whatever their order: a hole pattern on a mirrored part is numbered the other way."""
        for ref in (*own, *targets):
            self._handle(ref)
        self._group_checks.append((own, targets))

    def fasten(
        self,
        screw: Part,
        seat: HandleRef,
        *,
        thread: HandleRef | Sequence[HandleRef],
        joint: Joint | None = None,
        engage: float | None = None,
        name: str | None = None,
        color: str | None = None,
    ) -> InstanceRef:
        """Add ``screw`` with its head on ``seat`` and check that it is long enough: its tip must
        reach ``engage`` mm past ``thread``, where its thread starts biting (a nut's face toward
        the head, a threaded hole's entrance). Of several ``thread`` handles (a hole pattern,
        numbered in any order) the one on the screw's axis counts.

        ``engage`` defaults to the handle's ``extra["engage"]``, else the height of the nut the
        handle is on (its ``top`` to its ``bottom``), else the screw's diameter. A handle with
        ``extra["depth"]`` (a blind hole, or how far a screw may enter) also limits the reach.
        The screw needs a ``tip`` handle and a ``seat`` (or, countersunk, ``head``) handle; the
        head mates with ``joint`` (default: faces together; a countersunk head flush).
        """
        head = next((h for h in ("seat", "head") if h in screw.handles), None)
        if head is None or "tip" not in screw.handles:
            raise TypeError(f"{screw.name}: a screw needs `seat` (or `head`) and `tip` handles")
        threads = (thread,) if isinstance(thread, HandleRef) else tuple(thread)
        if not threads:
            raise ValueError(f"{self.assembly.name}: fasten {screw.name} needs a thread handle")
        for thread_ref in threads:
            self._handle(thread_ref)
        added = self.add(screw, name=name, color=color)
        if joint is None:
            joint = Fixed(aligned=screw.handle(head).kind == "countersunk_seat")
        added.connect(head, seat, joint)
        self._fastenings.append((added.name, threads, engage))
        return added

    def press_nuts(self, traps: Sequence[HandleRef], name: str, size: float = 3) -> list[HandleRef]:
        """ISO 4032 hex nuts of ``size`` mm (5: M5) pressed into ``traps`` (``nut_trap`` handles: on the wall each nut
        bears on, the one toward the screw's head), named ``name`` (``name_0``, ``name_1``... for
        several). Returns the nuts' faces toward the heads: the ``thread`` to :meth:`fasten` into."""
        faces = []
        for i, trap in enumerate(traps):
            nut = self.add(HexNut.iso4032(size), name=f"{name}_{i}" if len(traps) > 1 else name)
            nut.connect("bottom", trap)
            faces.append(nut.handle("bottom"))
        return faces

    def expose(self, name: str, ref: HandleRef) -> None:
        """Make an instance's handle the assembly's own handle ``name``."""
        self._handle(ref)
        if name in self._exposed:
            raise ValueError(f"{self.assembly.name}: handle {name!r} exposed twice")
        self._exposed[name] = ref

    def _handle(self, ref: HandleRef) -> Handle:
        return self.instance(ref.instance).handle(ref.name)

    def _unique(self, name: str) -> str:
        if name not in self._instances:
            return name
        count = 1
        while f"{name}_{count}" in self._instances:
            count += 1
        return f"{name}_{count}"

    def solve(self, values: Mapping[str, float]) -> AssemblyModel:
        """Place every instance along its placing connection and run the checks."""
        if not self._grounded:
            raise ValueError(f"{self.assembly.name}: nothing is grounded (use `ground` or `place`)")
        placing: dict[str, Connection] = {}
        for connection in self._connections:
            if connection.check:
                continue
            name = connection.own.instance
            if name in self._grounded or name in placing:
                raise ValueError(
                    f"{self.assembly.name}: {name} is placed twice ({connection.own} → {connection.target});"
                    " make the extra connections `check=True`"
                )
            placing[name] = connection
        placements = {name: self._instances[name].placement for name in self._grounded}
        for name in self._instances:
            self._place(name, placing, placements, ())
        instances = tuple(
            Instance(i.name, i.component, placements[i.name], i.color, i.model) for i in self._instances.values()
        )
        exposed = {
            name: self._handle(ref).transformed(placements[ref.instance]) for name, ref in self._exposed.items()
        }
        problems = [p.problem(values[p.name]) for p in self.assembly.parameters]
        for connection in self._connections:
            limit = connection.joint.limit_problem()
            problems.append(f"{connection.own} → {connection.target}: {limit}" if limit else None)
            if connection.check:
                problems.append(self._misalignment(connection, placements))
        for own_refs, target_refs in self._group_checks:
            for ref in own_refs:
                misses = [self._misalignment(Connection(ref, t, Fixed(), True), placements) for t in target_refs]
                if all(misses):
                    problems.append(f"{ref} lines up with none of {', '.join(map(str, target_refs))}")
        for screw, threads, engage in self._fastenings:
            problems.append(self._fastening_problem(screw, threads, engage, placements))
        return AssemblyModel(
            self.assembly,
            dict(values),
            instances,
            tuple(self._connections),
            exposed,
            tuple(p for p in problems if p),
            dict(self._exposed),
        )

    def _place(
        self,
        name: str,
        placing: Mapping[str, Connection],
        placements: dict[str, Matrix],
        chain: tuple[str, ...],
    ) -> None:
        if name in placements:
            return
        if name in chain:
            raise ValueError(f"{self.assembly.name}: connections go round in a loop: {' → '.join((*chain, name))}")
        connection = placing.get(name)
        if connection is None:
            raise ValueError(f"{self.assembly.name}: {name} is neither grounded nor connected")
        target = connection.target.instance
        self._place(target, placing, placements, (*chain, name))
        joint = connection.joint
        extra_offset, extra_angle = joint.motion()
        # a mirror-image model mates as its mirror image: the one reflection that matches
        mirror = MIRROR if _mirrored(self._instances[name].component) else IDENTITY
        placements[name] = compose(
            mate_placement(
                compose(placements[target], self._handle(connection.target).matrix),
                compose(mirror, self._handle(connection.own).matrix),
                aligned=joint.aligned,
                offset=joint.offset + extra_offset,
                angle=joint.angle + extra_angle,
            ),
            mirror,
        )

    def _fastening_problem(
        self, name: str, threads: tuple[HandleRef, ...], engage: float | None, placements: Mapping[str, Matrix]
    ) -> str | None:
        """Whether a fastened screw reaches far enough into its thread (and not too far)."""
        screw = self._instances[name].component
        tip_handle = screw.handle("tip")
        tip = np.asarray(compose(placements[name], tip_handle.matrix))
        axis = _unit(tip[:3, 2])  # the tip handle faces along the shank, away from the head
        found = []
        for ref in threads:
            matrix = np.asarray(compose(placements[ref.instance], self._handle(ref).matrix))
            offset = tip[:3, 3] - matrix[:3, 3]
            reach = float(offset @ axis)
            found.append((float(np.linalg.norm(offset - reach * axis)), reach, ref))
        lateral, reach, ref = min(found, key=lambda item: item[0])
        label = f"{name} ({screw.name})"
        if lateral > POSITION_TOL:
            return f"{label}: its thread {ref} is {lateral:.2f} mm off the screw's axis"
        thread = self._handle(ref)
        need = engage if engage is not None else thread.extra.get("engage")
        if need is None:
            need = self._nut_height(ref)
        if need is None:
            need = tip_handle.size or 0.0
        if reach < need - POSITION_TOL:
            return f"{label} is {need - reach:.2f} mm too short: it reaches {reach:.2f} mm past {ref}, needs {need:g}"
        depth = thread.extra.get("depth")
        if depth is not None and reach > depth + POSITION_TOL:
            return f"{label} is {reach - depth:.2f} mm too long: it reaches {reach:.2f} mm into {ref}, {depth:g} deep"
        return None

    def _nut_height(self, ref: HandleRef) -> float | None:
        """The height of the nut ``ref`` is on (between its ``top`` and ``bottom``), if it is one
        (also behind a sub-assembly's exposed handle)."""
        instance = self._instances[ref.instance]
        component = instance.component
        if instance.model is not None and ref.name in instance.model.exposed_refs:
            component, _ = instance.model.source(ref.name)
        if not isinstance(component, Part) or not {"top", "bottom"} <= set(component.handles):
            return None
        top, bottom = component.handle("top"), component.handle("bottom")
        if top.kind not in ("nut", "nut_trap"):
            return None
        return float(np.linalg.norm(np.asarray(top.origin) - np.asarray(bottom.origin)))

    def _misalignment(self, connection: Connection, placements: Mapping[str, Matrix]) -> str | None:
        """How far a check connection's handles are from lining up, or ``None``."""
        joint = connection.joint
        own, target = self._handle(connection.own), self._handle(connection.target)
        extra_offset, extra_angle = joint.motion()
        expected = np.asarray(
            compose(
                placements[connection.target.instance],
                target.matrix,
                handle([0, 0, joint.offset + extra_offset], [0, 0, joint.angle + extra_angle]),
                IDENTITY if joint.aligned else FLIP,
            )
        )
        actual = np.asarray(compose(placements[connection.own.instance], own.matrix))
        issues = []
        z_expected, z_actual = _unit(expected[:3, 2]), _unit(actual[:3, 2])
        tilt = _angle(z_expected, z_actual)
        if tilt > ANGLE_TOL:
            issues.append(f"axes {tilt:.1f}° apart")
        offset = actual[:3, 3] - expected[:3, 3]
        if joint.slides:
            offset -= (offset @ z_expected) * z_expected
        if float(np.linalg.norm(offset)) > POSITION_TOL:
            issues.append(f"{float(np.linalg.norm(offset)):.2f} mm off")
        if not (joint.turns or own.symmetric or target.symmetric):
            turn = _angle(_unit(expected[:3, 0]), _unit(actual[:3, 0]))
            if turn > ANGLE_TOL:
                issues.append(f"turned {turn:.1f}°")
        if not issues:
            return None
        return f"{connection.own} doesn't line up with {connection.target}: {', '.join(issues)}"


def _mirrored(component: Component) -> bool:
    return isinstance(component, Part) and component.model_mirrored


def _unit(vector: np.ndarray) -> np.ndarray:
    result: np.ndarray = vector / np.linalg.norm(vector)
    return result


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b)))))


def _slug(name: str) -> str:
    """An instance name from a component's name: ``SHCS M5×42 (ISO 4762)`` → ``shcs_m5_42_iso_4762``."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "instance"


def handedness_problems(model: AssemblyModel) -> list[str]:
    """Parts placed as their mirror image (a part that doesn't exist), and mirror-image models
    (right-hand parts modeled in the left-hand frame) placed unmirrored."""
    problems = []
    for placed in model.walk():
        mirrored = bool(np.linalg.det(np.asarray(placed.placement)[:3, :3]) < 0)
        if mirrored != placed.part.model_mirrored:
            what = "unmirrored, but its model is the mirror image" if not mirrored else "as its mirror image"
            problems.append(f"{placed.path}: {placed.part.name} is placed {what}")
    return problems


def registration_problems(model: AssemblyModel, parts: Mapping[str, Part]) -> list[str]:
    """Printed instances that are not the project's registered part of that name: their STL would
    not be exported, or would be another part's."""
    problems = []
    for placed in model.walk():
        if placed.part.kind.printed and parts.get(placed.part.name) != placed.part:
            problems.append(f"{placed.path}: printed part {placed.part.name} is not a registered part")
    return problems
