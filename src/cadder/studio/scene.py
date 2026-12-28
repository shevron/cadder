"""What cadder studio shows, as JSON-ready data and binary meshes: the project's parts and
assemblies, an assembly's tree with its placements and connections, a part's information.

Plain functions over the object model (no web server here): the build worker calls them in its
own process (:mod:`cadder.studio.worker`).
"""

import dataclasses
import hashlib
import inspect
import json
import math
import re
import struct
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from cadder.assembly import Assembly, AssemblyModel, Instance
from cadder.bom import bom
from cadder.formats import ASSEMBLY_FORMATS, PART_FORMATS, NamedAssembly, menu
from cadder.handles import Handle, compose
from cadder.part import MaterialPart, Part, PrintedPart, part_fields, plain

if TYPE_CHECKING:
    from cadder.ledger import IpnLedger
    from cadder.project import Project
    from cadder.types import Matrix

#: The colors OpenSCAD gives faces nobody colored (its default and back faces): the viewer
#: paints those with the instance's color or a default
UNCOLORED = ((0.976, 0.843, 0.173), (0.616, 0.796, 0.318))
MESH_MAGIC = b"CDM1"


class PartIds:
    """Short ids for the parts the studio has seen (parts are equal by their fields, so one id
    per distinct part), and the parts by id."""

    def __init__(self) -> None:
        self._ids: dict[Part, str] = {}
        self.parts: dict[str, Part] = {}

    def id(self, part: Part) -> str:
        """The part's id: its name as a slug, numbered if another part has the same name."""
        found = self._ids.get(part)
        if found is not None:
            return found
        slug = re.sub(r"[^a-z0-9]+", "-", part.name.lower()).strip("-") or "part"
        new, count = slug, 1
        while new in self.parts:
            count += 1
            new = f"{slug}-{count}"
        self._ids[part] = new
        self.parts[new] = part
        return new


def project_summary(project: Project, ids: PartIds) -> dict[str, object]:
    """The project's name, parts (registered ones, by name), assemblies with their
    parameters, and the trees of the assemblies no other one holds (the root's first)."""
    parts = project.parts()
    assemblies = project.assemblies()
    return {
        "name": project.name,
        "parts": [{"id": ids.id(part), **_part_label(part)} for part in parts.values()],
        "assemblies": [
            {
                "name": name,
                "description": assembly.description,
                "parameters": [plain(p) for p in assembly.parameters],
            }
            for name, assembly in assemblies.items()
        ],
        "root_assembly": project.root_assembly,
        "assembly_trees": [tree.to_dict() for tree in project.assembly_trees()],
        "settings": {"bed_mm": list(project.print_bed_mm), "height_mm": project.print_height_mm},
    }


def _part_label(part: Part) -> dict[str, object]:
    return {
        "name": part.name,
        "class": type(part).__name__,
        "kind": _kind(part),
        "description": part.description,
        "fields": part_fields(part),
        "downloads": menu(PART_FORMATS, part),
    }


def _kind(part: Part) -> str:
    """What the viewer colors a part by: its kind (printed, cut, sheet, purchased, reference)."""
    return part.kind.value


def assembly_scene(
    assembly: Assembly, values: Mapping[str, float], ids: PartIds, ledger: IpnLedger | None = None
) -> dict[str, object]:
    """The assembly built with ``values``: its tree (every node placed in the assembly's frame),
    connections with where their handles are, bill of materials and problems."""
    model = assembly.model(**values)
    connections: list[dict[str, object]] = []
    root = {
        "name": assembly.name,
        "path": "",
        "kind": "assembly",
        "component": assembly.name,
        "class": "Assembly",
        "placement": _identity(),
        "downloads": menu(ASSEMBLY_FORMATS, NamedAssembly(model, assembly.name, ledger)),
        "children": _children(model, _identity(), "", ids, connections, ledger),
    }
    return {
        "name": assembly.name,
        "description": assembly.description,
        "parameters": [plain(p) | {"value": model.values[p.name]} for p in assembly.parameters],  # type: ignore[operator]
        "root": root,
        "connections": connections,
        "boms": {node.path: bom(model, node.path, ledger).to_dict(ids.id) for node in model.assembly_tree().walk()},
        "problems": model.problems(),
        "parts": {ids.id(p.part): _part_label(p.part) for p in model.walk()},
    }


def _identity() -> Matrix:
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def _children(
    model: AssemblyModel,
    frame: Matrix,
    prefix: str,
    ids: PartIds,
    connections: list[dict[str, object]],
    ledger: IpnLedger | None,
) -> list[dict[str, object]]:
    """The nodes of ``model``'s instances, placed by ``frame``; adds its connections."""
    nodes = []
    by_name = {instance.name: instance for instance in model.instances}
    for instance in model.instances:
        placement = compose(frame, instance.placement)
        node: dict[str, object] = {
            "name": instance.name,
            "path": prefix + instance.name,
            "component": instance.component.name,
            "class": type(instance.component).__name__,
            "placement": _matrix(placement),
            "color": instance.color,
        }
        if instance.model is not None:
            node["kind"] = "assembly"
            node["description"] = instance.component.description
            node["downloads"] = menu(ASSEMBLY_FORMATS, NamedAssembly(instance.model, instance.name, ledger))
            node["children"] = _children(
                instance.model, placement, f"{prefix}{instance.name}/", ids, connections, ledger
            )
        else:
            assert isinstance(instance.component, Part)
            node["kind"] = "part"
            node["part"] = ids.id(instance.component)
        nodes.append(node)
    for connection in model.connections:
        own, target = by_name[connection.own.instance], by_name[connection.target.instance]
        connections.append(
            {
                "assembly": prefix.rstrip("/"),
                "own": {"path": prefix + own.name, "handle": connection.own.name},
                "target": {"path": prefix + target.name, "handle": connection.target.name},
                "joint": connection.joint.to_dict(),
                "check": connection.check,
                "own_frame": _matrix(_handle_frame(frame, own, connection.own.name)),
                "target_frame": _matrix(_handle_frame(frame, target, connection.target.name)),
            }
        )
    return nodes


def _handle_frame(frame: Matrix, instance: Instance, name: str) -> Matrix:
    return compose(frame, instance.placement, instance.handle(name).matrix)


def _matrix(matrix: Matrix) -> list[list[float]]:
    return [[round(float(value), 6) for value in row] for row in matrix]


# --- parts --------------------------------------------------------------------------------------


def part_info(part: Part, ids: PartIds, project: Project) -> dict[str, object]:
    """Everything the information panel shows about a part: its serialized form, fields,
    size, mass estimate, handles and where it is defined."""
    vertices, faces = part.solid().mesh()
    points = np.asarray(vertices, dtype=float).reshape(-1, 3)
    volume = _volume(points, np.asarray(faces, dtype=int).reshape(-1, 3))
    info: dict[str, object] = {
        "id": ids.id(part),
        **_part_label(part),
        "data": part.to_dict(),
        "fields": part_fields(part),
        "volume_mm3": round(volume, 1),
        "bbox": _box(points) if len(points) else [[0.0] * 3, [0.0] * 3],
        "source": _source(part, project.root),
        "handles": [_handle_dict(name, found) for name, found in part.all_handles().items()],
        "registered": part.name in project.parts() and project.parts()[part.name] == part,
    }
    if isinstance(part, MaterialPart):
        info["material"] = part.material.name
        info["mass_g"] = round(_grams(volume, part), 1)
    if isinstance(part, PrintedPart):
        info["profile"] = part.profile.name
        info["build_direction"] = list(part.build_direction)
    return info


def assembly_info(model: AssemblyModel, mesh: Callable[[Part], bytes]) -> dict[str, object]:
    """What the information panel shows about an assembly besides its scene: its size in its own
    frame, mass estimate and materials. ``mesh`` gives a part's :func:`mesh_bytes`.

    Reference geometry (:attr:`~cadder.part.PartKind.REFERENCE`) doesn't count. The mass is that of
    the parts whose material data (density) is known; ``unweighed`` is how many have none.
    """
    measured: dict[Part, tuple[np.ndarray, float]] = {}
    corners: list[np.ndarray] = []
    materials: set[str] = set()
    mass, unweighed = 0.0, 0
    for placed in model.walk():
        part = placed.part
        if not part.kind.listed:
            continue
        if part not in measured:
            points, faces, _, _ = decode_mesh(mesh(part))
            measured[part] = points, _volume(points, faces)
        points, volume = measured[part]
        if len(points):
            matrix = np.asarray(placed.placement, dtype=float)
            moved = points @ matrix[:3, :3].T + matrix[:3, 3]
            corners += [moved.min(axis=0), moved.max(axis=0)]
        if isinstance(part, MaterialPart):
            materials.add(part.material.name)
            mass += _grams(volume, part)
        else:
            unweighed += 1
    return {
        "bbox": _box(np.asarray(corners)) if corners else None,
        "mass_g": round(mass, 1) if materials else None,
        "unweighed": unweighed,
        "materials": sorted(materials),
    }


def _box(points: np.ndarray) -> list[list[float]]:
    """The lowest and the highest corner of the points' bounding box."""
    return [[round(float(v), 3) for v in corner] for corner in (points.min(axis=0), points.max(axis=0))]


def _volume(points: np.ndarray, faces: np.ndarray) -> float:
    """The volume (mm³) inside a closed triangle mesh."""
    a, b, c = (points[faces[:, i]] for i in range(3))
    return float(np.einsum("ij,ij->", a, np.cross(b, c))) / 6


def _grams(volume_mm3: float, part: MaterialPart) -> float:
    """The mass of ``volume_mm3`` of the part's material."""
    return volume_mm3 / 1000 * part.material.density_g_cm3


def _source(part: Part, root: Path) -> dict[str, object] | None:
    """The module (and file, line) that defines the part: its builder's, or its class's."""
    target: object = part.builder if part.builder is not None else type(part)
    module = getattr(target, "__module__", None)
    try:
        file = inspect.getsourcefile(target)  # type: ignore[arg-type]
        line = inspect.getsourcelines(target)[1]  # type: ignore[arg-type]
    except TypeError, OSError:
        file, line = None, None
    if file is not None:
        path = Path(file)
        file = str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
    return {"module": module, "file": file, "line": line}


def _handle_dict(name: str, found: Handle) -> dict[str, object]:
    return {
        "name": name,
        "kind": found.kind,
        "size": found.size,
        "symmetric": found.symmetric,
        "matrix": _matrix(found.matrix),
        "extra": dict(found.extra),
    }


# --- meshes -------------------------------------------------------------------------------------


def mesh_bytes(part: Part) -> bytes:
    """The part's mesh in its model frame, for the viewer: ``CDM1``, then the vertex, triangle
    and color counts (uint32), the vertices (float32 xyz), the triangles (uint32 indices), the
    colors (float32 rgba; r = -1: uncolored) and each triangle's color (uint16), padded to 4
    bytes."""
    points, faces, palette, face_colors = part.solid().mesh(color=True, triangulate=True)
    colors = [(-1.0, -1.0, -1.0, 1.0) if _uncolored(rgba) else tuple(rgba) for rgba in palette] or [
        (-1.0, -1.0, -1.0, 1.0)
    ]
    if not face_colors:
        face_colors = [0] * len(faces)
    out = [
        MESH_MAGIC,
        struct.pack("<3I", len(points), len(faces), len(colors)),
        np.asarray(points, dtype="<f4").tobytes(),
        np.asarray(faces, dtype="<u4").reshape(-1).tobytes(),
        np.asarray(colors, dtype="<f4").reshape(-1).tobytes(),
        np.asarray(face_colors, dtype="<u2").tobytes(),
    ]
    data = b"".join(out)
    return data + b"\0" * (-len(data) % 4)


def decode_mesh(data: bytes) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """What :func:`mesh_bytes` holds: the vertices, triangles, colors and each triangle's color."""
    vertices, triangles, colors = struct.unpack_from("<3I", data, len(MESH_MAGIC))
    start = len(MESH_MAGIC) + struct.calcsize("<3I")
    points = np.frombuffer(data, "<f4", vertices * 3, start).reshape(-1, 3).astype(float)
    start += vertices * 12
    faces = np.frombuffer(data, "<u4", triangles * 3, start).reshape(-1, 3)
    start += triangles * 12
    palette = np.frombuffer(data, "<f4", colors * 4, start).reshape(-1, 4).astype(float)
    return points, faces, palette, np.frombuffer(data, "<u2", triangles, start + colors * 16)


def _uncolored(rgba: Iterable[float]) -> bool:
    rgb = list(rgba)[:3]
    return any(
        all(math.isclose(a, b, abs_tol=0.003) for a, b in zip(rgb, default, strict=True)) for default in UNCOLORED
    )


def fingerprint(part: Part) -> str:
    """A hash of the part's class and fields (functions by their qualified names), stable
    across processes: with a hash of the sources, the key of its cached mesh."""
    return hashlib.sha256(json.dumps(_plain_fields(part), sort_keys=True, default=str).encode()).hexdigest()[:24]


def _plain_fields(value: object) -> object:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            "__class__": f"{type(value).__module__}.{type(value).__qualname__}",
            **{f.name: _plain_fields(getattr(value, f.name)) for f in dataclasses.fields(value)},
        }
    if callable(value):
        return f"{getattr(value, '__module__', '')}.{getattr(value, '__qualname__', repr(value))}"
    if isinstance(value, Mapping):
        return {str(k): _plain_fields(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain_fields(v) for v in value]
    return value
