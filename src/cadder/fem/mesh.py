"""Tetrahedral meshing of a cleaned STL (gmsh, fTetWild where gmsh fails), and selecting mesh
entities by region."""

import json
import math
import subprocess
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from cadder.fem.stl import collapse_needles, enclosed_volume, longest_wall_facet, read_triangles, wall_patches
from cadder.regions import Region
from cadder.tools import gmsh_command
from cadder.types import Vec3

#: Nodes closer than this (mm) are the same node.
MERGE_TOL = 5e-4
#: Seconds gmsh may take on one attempt.
GMSH_TIMEOUT_S = 120
#: Seconds fTetWild may take (it took 5-25 s on parts that gmsh meshes in 1-3 s).
TETWILD_TIMEOUT_S = 600
#: fTetWild's edge length over gmsh's for about as many tetrahedra (measured on nine parts).
TETWILD_SIZE_FACTOR = 1.25
#: Surfaces that meet at less than this angle (degrees) are one smooth wall to gmsh.
WALL_ANGLE_DEG = 40
#: The facets of one patch of a split wall face within this angle (degrees) of its first one.
PATCH_ANGLE_DEG = 25
#: An edge is far too long above this many times the largest element size asked for.
OVERSIZE = 5.0
#: Largest share of a mesh's volume in elements with such an edge (6 % at most on the parts it was
#: measured on, 99 % on a rod whose wall gmsh left as it was).
MAX_OVERSIZE_SHARE = 0.25
#: Largest difference between a mesh's volume and its STL's. Wide, as a coarse mesh cuts the corners
#: of a round part (a hexagon has 83 % of its circle's area).
MAX_VOLUME_CHANGE = 0.25


@dataclass(frozen=True)
class TriFace:
    """A boundary triangle (6-node), with its outward unit normal."""

    nodes: tuple[int, ...]  #: 3 corners, then 3 mid-edge nodes
    centroid: Vec3
    normal: Vec3
    area: float


class Mesh:
    """A quadratic tetrahedral mesh (CalculiX C3D10 node order) with its boundary faces.

    A plain class, not a dataclass: a mesh is a large mutable collection (``strategy`` is set
    after meshing, the face arrays are cached on first use), so value equality over every node
    and element would be expensive and means nothing; two meshes are the same only if they are
    one object.
    """

    def __init__(
        self,
        nodes: dict[int, Vec3],
        tets: list[tuple[int, ...]],
        faces: list[TriFace],
        size: float,
        strategy: int = 0,
    ) -> None:
        self.nodes = nodes
        self.tets = tets
        self.faces = faces
        self.size = size
        self.strategy = strategy  #: index into ATTEMPTS that produced it

    def __repr__(self) -> str:
        return f"Mesh({len(self.nodes)} nodes, {len(self.tets)} tets, {len(self.faces)} faces, size {self.size:g})"

    @property
    def mesher(self) -> str:
        """What made the mesh (see :data:`ATTEMPTS`)."""
        return ATTEMPTS[self.strategy].mesher

    @cached_property
    def face_corners(self) -> NDArray[np.float64]:
        """Corner positions of every boundary face (faces × 3 corners × 3)."""
        return np.array([[self.nodes[n] for n in face.nodes[:3]] for face in self.faces]).reshape(-1, 3, 3)

    @cached_property
    def face_normals(self) -> NDArray[np.float64]:
        """Outward unit normal of every boundary face (faces × 3)."""
        return np.array([face.normal for face in self.faces]).reshape(-1, 3)

    def min_tet_volume(self) -> float:
        """Smallest signed volume of a tetrahedron (≤ 0 means an inverted or flat element)."""
        return min(self._signed_volume(tet) for tet in self.tets)

    def _signed_volume(self, tet: tuple[int, ...]) -> float:
        """Signed volume of one tetrahedron (corner nodes)."""
        p0, p1, p2, p3 = (self.nodes[n] for n in tet[:4])
        ux, uy, uz = (p1[i] - p0[i] for i in range(3))
        vx, vy, vz = (p2[i] - p0[i] for i in range(3))
        wx, wy, wz = (p3[i] - p0[i] for i in range(3))
        return (ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx)) / 6

    def volume(self) -> float:
        """Sum of the tetrahedra volumes (corner nodes only)."""
        total = 0.0
        for tet in self.tets:
            p0, p1, p2, p3 = (self.nodes[n] for n in tet[:4])
            ux, uy, uz = (p1[i] - p0[i] for i in range(3))
            vx, vy, vz = (p2[i] - p0[i] for i in range(3))
            wx, wy, wz = (p3[i] - p0[i] for i in range(3))
            total += abs(ux * (vy * wz - vz * wy) - uy * (vx * wz - vz * wx) + uz * (vx * wy - vy * wx))
        return total / 6

    def oversize_share(self, length: float) -> float:
        """The share of the volume in tetrahedra with an edge longer than ``length``."""
        corners = np.array([[self.nodes[n] for n in tet[:4]] for tet in self.tets])
        longest = np.max([np.linalg.norm(corners[:, i] - corners[:, j], axis=1) for i, j in TET_EDGES], axis=0)
        volumes = np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1]))
        return float(volumes[longest > length].sum() / volumes.sum())


@dataclass(frozen=True)
class Attempt:
    """One way of meshing an STL."""

    mesher: str  #: :data:`GMSH`, :data:`GMSH_COLLAPSED` or :data:`TETWILD`
    algorithm: int = 1  #: gmsh's 3D algorithm
    factor: float = 1.0  #: multiplies the element sizes
    split_walls: bool = False  #: curved walls split into patches (:func:`write_patches`); only for long ones


#: gmsh on the cleaned STL.
GMSH = "gmsh"
#: gmsh on the STL with its needle triangles collapsed (:func:`cadder.fem.stl.collapse_needles`).
GMSH_COLLAPSED = "gmsh, needles collapsed"
#: fTetWild (:mod:`cadder.fem.tetwild`): meshes any closed surface, but not twice alike.
TETWILD = "fTetWild"
#: (3D algorithm, size factor) tried in turn with gmsh: it occasionally crashes or hangs on one.
GMSH_SETTINGS = ((1, 1.0), (4, 1.0), (10, 1.0), (1, 1.1), (4, 1.1))
#: The ways of meshing tried in turn: gmsh as long as it can (its meshes are repeatable, so a
#: part meshed by it keeps its results), fTetWild last. Splitting the walls comes second because
#: the other settings fail on a long tube too, slowly, and not first so that a part gmsh meshes
#: without it keeps its mesh.
ATTEMPTS = (
    Attempt(GMSH),
    Attempt(GMSH, split_walls=True),
    *(Attempt(GMSH, algorithm, factor) for algorithm, factor in GMSH_SETTINGS[1:]),
    *(Attempt(GMSH_COLLAPSED, algorithm, factor) for algorithm, factor in GMSH_SETTINGS),
    Attempt(TETWILD),
)


@dataclass(frozen=True)
class FineBox:
    """A box with an element size of its own (beside the bond ``label``)."""

    label: str
    low: Vec3
    high: Vec3
    size: float
    #: the size it would have without the bond's own ``mesh_size_mm``: strips are measured in it
    usual_size: float


@dataclass(frozen=True)
class SizeField:
    """Element size: ``near`` inside the boxes (and a transition around them), ``far`` elsewhere, and
    in each of the ``finer`` boxes its own size."""

    near: float
    far: float
    boxes: tuple[tuple[Vec3, Vec3], ...] = ()
    transition: float = 0.0
    finer: tuple[FineBox, ...] = ()

    def scaled(self, factor: float) -> SizeField:
        """The same field with every size multiplied by ``factor``."""
        finer = tuple(replace(box, size=box.size * factor, usual_size=box.usual_size * factor) for box in self.finer)
        return SizeField(self.near * factor, self.far * factor, self.boxes, self.transition, finer)

    @property
    def sized_boxes(self) -> list[tuple[Vec3, Vec3, float, float]]:
        """All the boxes: their corners, element size and the width of the transition around them."""
        return [(low, high, self.near, self.transition) for low, high in self.boxes] + [
            (box.low, box.high, box.size, 3 * box.size) for box in self.finer
        ]


def write_patches(stl: Path, dest: Path) -> None:
    """Write an STL's triangles as a gmsh file (``.msh``) with its curved walls split into patches.

    gmsh remeshes a surface on a flat map of it, and has no usable map of a closed wall much longer
    than it is round (a tube, a rod): it keeps the STL's facets, as long as the part, or fails. The
    strips such a wall is split into are easy to map. (gmsh's own way, ``ClassifySurfaces`` with
    ``forReparametrization``, splits these walls in gmsh 4.15 but not in 5.0.)"""
    points, triangles = read_triangles(stl)
    patches = wall_patches(points, triangles, WALL_ANGLE_DEG, PATCH_ANGLE_DEG)
    lines = ["$MeshFormat", "2.2 0 8", "$EndMeshFormat", "$Nodes", str(len(points))]
    lines += [f"{i} {x} {y} {z}" for i, (x, y, z) in enumerate(points.tolist(), start=1)]
    lines += ["$EndNodes", "$Elements", str(len(triangles))]
    corners = (triangles + 1).tolist()
    # physical group 0 (none): gmsh writes only the elements in groups, once there is one
    lines += [
        f"{i} 2 2 0 {patch + 1} {a} {b} {c}"
        for i, ((a, b, c), patch) in enumerate(zip(corners, patches, strict=True), start=1)
    ]
    lines.append("$EndElements")
    dest.write_text("\n".join(lines) + "\n")


def write_geo(source: Path, field: SizeField, geo: Path, algorithm: int = 1, patched: bool = False) -> None:
    """The gmsh script: the surfaces of the STL remeshed to the size field, straight-sided tet10.
    With ``patched``, ``source`` is a file of :func:`write_patches` and its patches are the surfaces."""
    classify = "CreateTopology;" if patched else f"ClassifySurfaces{{{WALL_ANGLE_DEG}*Pi/180, 1, 0, Pi}};"
    lines = [
        f'Merge "{source}";',
        classify,
        "CreateGeometry;",
        "s[] = Surface{:};",
        "Surface Loop(1) = s[];",
        "Volume(1) = {1};",
        "Mesh.MeshSizeExtendFromBoundary = 0;",
        "Mesh.MeshSizeFromPoints = 0;",
        "Mesh.MeshSizeFromCurvature = 0;",
        f"Mesh.MeshSizeMax = {field.far};",
        f"Mesh.MeshSizeMin = {min([field.near, *(box.size for box in field.finer)]) / 2};",
    ]
    boxes = field.sized_boxes
    if boxes:
        for i, (low, high, size, transition) in enumerate(boxes, start=1):
            lines += [
                f"Field[{i}] = Box;",
                f"Field[{i}].VIn = {size};",
                f"Field[{i}].VOut = {field.far};",
                f"Field[{i}].XMin = {low[0]}; Field[{i}].XMax = {high[0]};",
                f"Field[{i}].YMin = {low[1]}; Field[{i}].YMax = {high[1]};",
                f"Field[{i}].ZMin = {low[2]}; Field[{i}].ZMax = {high[2]};",
                f"Field[{i}].Thickness = {transition};",
            ]
        last = len(boxes) + 1
        ids = ", ".join(str(i) for i in range(1, last))
        lines += [f"Field[{last}] = Min;", f"Field[{last}].FieldsList = {{{ids}}};"]
        lines.append(f"Background Field = {last};")
    lines += [
        f"Mesh.Algorithm3D = {algorithm};",
        "Mesh.ElementOrder = 2;",
        "Mesh.SecondOrderLinear = 1;",
        "Mesh.MshFileVersion = 2.2;",
    ]
    geo.write_text("\n".join(lines) + "\n")


def mesh_stl(stl: Path, field: SizeField, workdir: Path, name: str, first_strategy: int = 0) -> Mesh:
    """Mesh ``stl`` to the size field, trying each of :data:`ATTEMPTS` from ``first_strategy`` until
    one makes a sound mesh (see :func:`check_mesh`); it is also written to ``<name>.msh``."""
    points, triangles = read_triangles(stl)
    volume = enclosed_volume(points, triangles)
    long_walls = longest_wall_facet(points, triangles, WALL_ANGLE_DEG) > OVERSIZE * field.far
    collapsed: Path | None = None
    failures: dict[str, str] = {}
    for index, attempt in enumerate(ATTEMPTS):
        if index < first_strategy or (attempt.split_walls and not long_walls):
            continue
        try:
            if attempt.mesher == TETWILD:
                mesh = _mesh_tetwild(stl, field, workdir, name)
            else:
                source = stl
                if attempt.mesher == GMSH_COLLAPSED:
                    collapsed = collapsed or collapse_needles(stl, workdir / f"{name}_collapsed.stl").path
                    source = collapsed
                sizes = field.scaled(attempt.factor)
                mesh = _mesh_gmsh(source, sizes, workdir, name, attempt.algorithm, attempt.split_walls)
            check_mesh(mesh, volume, field)
        except RuntimeError as exc:
            failures[attempt.mesher] = str(exc)
            continue
        mesh.strategy = index
        return mesh
    last = "; ".join(f"{mesher}: {reason}" for mesher, reason in failures.items())
    raise RuntimeError(f"no mesh of {stl.name} with any setting; last: {last}")


def check_mesh(mesh: Mesh, volume: float, field: SizeField) -> None:
    """Raise ``RuntimeError`` for a mesh that is not the part (its ``volume``, mm³) or that ignores
    the size field: a mesher can lose a thin wall, or leave elements as long as the part, and
    still report success."""
    change = mesh.volume() / volume - 1
    if abs(change) > MAX_VOLUME_CHANGE:
        raise RuntimeError(f"the mesh's volume is {change:+.0%} off the part's")
    share = mesh.oversize_share(OVERSIZE * field.far)
    if share > MAX_OVERSIZE_SHARE:
        raise RuntimeError(f"{share:.0%} of the mesh is in elements over {OVERSIZE:g} times the size asked for")


def _mesh_gmsh(
    stl: Path, field: SizeField, workdir: Path, name: str, algorithm: int, split_walls: bool = False
) -> Mesh:
    """One gmsh run on ``stl`` (``RuntimeError`` if it fails or leaves a bad mesh)."""
    geo, msh = workdir / f"{name}.geo", workdir / f"{name}.msh"
    source = stl
    if split_walls:
        source = workdir / f"{name}_patches.msh"
        write_patches(stl, source)
    write_geo(source.resolve(), field, geo, algorithm, patched=split_walls)
    msh.unlink(missing_ok=True)
    try:
        result = subprocess.run(
            [*gmsh_command(), "-3", "-nopopup", str(geo), "-o", str(msh), "-v", "1"],
            capture_output=True,
            text=True,
            timeout=GMSH_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"timed out after {GMSH_TIMEOUT_S} s (is the STL too fine? coarsen CADDER_MESH_TOL)"
        ) from None
    errors = [line for line in (result.stdout + result.stderr).splitlines() if line.startswith("Error")]
    if result.returncode != 0 or not msh.is_file():
        tail = (result.stdout + result.stderr).strip().splitlines()[-3:]
        raise RuntimeError(f"exit {result.returncode} {' '.join(tail)}")
    try:
        mesh = read_msh(msh, field.near)
    except RuntimeError as exc:  # gmsh may report an error, exit 0 and write no volume mesh
        raise RuntimeError(f"{exc} ({' '.join(errors[:1])})") from None
    if mesh.min_tet_volume() <= 0:
        raise RuntimeError("mesh has inverted elements")
    return mesh


def _mesh_tetwild(stl: Path, field: SizeField, workdir: Path, name: str) -> Mesh:
    """One fTetWild run on ``stl``, in a subprocess (``RuntimeError`` if it fails)."""
    request, out = workdir / f"{name}_tetwild.json", workdir / f"{name}_tetwild.npz"
    request.write_text(
        json.dumps(
            {
                "stl": str(stl.resolve()),
                "out": str(out.resolve()),
                "near": field.near * TETWILD_SIZE_FACTOR,
                "far": field.far * TETWILD_SIZE_FACTOR,
                "boxes": [
                    [list(low), list(high), size * TETWILD_SIZE_FACTOR, transition * TETWILD_SIZE_FACTOR]
                    for low, high, size, transition in field.sized_boxes
                ],
            }
        )
    )
    out.unlink(missing_ok=True)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "cadder.fem.tetwild", str(request.resolve())],
            cwd=workdir,  # where fTetWild leaves its __tracked_surface.stl
            capture_output=True,
            text=True,
            timeout=TETWILD_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"timed out after {TETWILD_TIMEOUT_S} s") from None
    finally:
        request.unlink(missing_ok=True)
        (workdir / "__tracked_surface.stl").unlink(missing_ok=True)
    if result.returncode != 0 or not out.is_file():
        tail = (result.stdout + result.stderr).strip().splitlines()[-2:]
        raise RuntimeError(f"exit {result.returncode} {' '.join(tail)}")
    with np.load(out) as data:
        points, tets = data["points"], data["tets"]
    out.unlink()
    mesh = quadratic_mesh(points, tets, field.near)
    if not mesh.tets or mesh.min_tet_volume() <= 0:
        raise RuntimeError("mesh has flat elements")
    write_msh(mesh, workdir / f"{name}.msh")
    return mesh


#: Corners (C3D10 order) of the mid-edge nodes 5-10 of a tetrahedron.
TET_EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))


def quadratic_mesh(points: NDArray[np.float64], tets: NDArray[np.int32], size: float) -> Mesh:
    """Straight-sided quadratic tetrahedra (as gmsh's ``SecondOrderLinear``) from linear ones
    (``tets`` index ``points``), with the boundary triangles."""
    corners = points[tets]
    volume = np.einsum(
        "ij,ij->i",
        np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]),
        corners[:, 3] - corners[:, 0],
    )
    tets = tets[volume != 0].copy()
    inverted = volume[volume != 0] < 0
    tets[inverted, 1], tets[inverted, 2] = tets[inverted, 2], tets[inverted, 1].copy()
    edges = np.sort(np.concatenate([tets[:, [i, j]] for i, j in TET_EDGES]), axis=1)
    unique, mid_index = np.unique(edges, axis=0, return_inverse=True)
    mids = mid_index.reshape(len(TET_EDGES), len(tets)).T + len(points)
    connectivity = np.concatenate([tets, mids], axis=1) + 1
    used = np.unique(tets)
    nodes = {int(i) + 1: (float(x), float(y), float(z)) for i, (x, y, z) in zip(used, points[used], strict=True)}
    middle = (points[unique[:, 0]] + points[unique[:, 1]]) / 2
    nodes |= {len(points) + i + 1: (float(x), float(y), float(z)) for i, (x, y, z) in enumerate(middle)}
    elements = [tuple(int(n) for n in row) for row in connectivity]
    mid_of = {(int(a) + 1, int(b) + 1): len(points) + i + 1 for i, (a, b) in enumerate(unique)}
    seen: dict[frozenset[int], tuple[int, int, int] | None] = {}
    for tet in elements:
        for face in ((0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)):
            key = frozenset(tet[i] for i in face)
            seen[key] = None if key in seen else (tet[face[0]], tet[face[1]], tet[face[2]])
    triangles: list[tuple[int, ...]] = [
        (a, b, c, mid_of[min(a, b), max(a, b)], mid_of[min(b, c), max(b, c)], mid_of[min(c, a), max(c, a)])
        for a, b, c in (face for face in seen.values() if face is not None)
    ]
    return Mesh(nodes, elements, _oriented_faces(nodes, elements, triangles), size)


def write_msh(mesh: Mesh, path: Path) -> None:
    """Write ``mesh`` as gmsh 2.2 ASCII (what :func:`read_msh` reads), boundary triangles first."""
    lines = ["$MeshFormat", "2.2 0 8", "$EndMeshFormat", "$Nodes", str(len(mesh.nodes))]
    lines += [f"{n} {x!r} {y!r} {z!r}" for n, (x, y, z) in mesh.nodes.items()]
    lines += ["$EndNodes", "$Elements", str(len(mesh.faces) + len(mesh.tets))]
    number = 0
    for face in mesh.faces:
        number += 1
        lines.append(f"{number} 9 2 0 1 " + " ".join(map(str, face.nodes)))
    for tet in mesh.tets:
        number += 1
        gmsh_order = (*tet[:8], tet[9], tet[8])
        lines.append(f"{number} 11 2 0 1 " + " ".join(map(str, gmsh_order)))
    lines.append("$EndElements")
    path.write_text("\n".join(lines) + "\n")


def read_msh(path: Path, size: float) -> Mesh:
    """Read a gmsh 2.2 ASCII file with 10-node tets and 6-node triangles."""
    lines = path.read_text().split("\n")
    i = lines.index("$Nodes") + 1
    count = int(lines[i])
    nodes: dict[int, Vec3] = {}
    for line in lines[i + 1 : i + 1 + count]:
        a = line.split()
        nodes[int(a[0])] = (float(a[1]), float(a[2]), float(a[3]))
    i = lines.index("$Elements") + 1
    tets: list[tuple[int, ...]] = []
    tris: list[tuple[int, ...]] = []
    for line in lines[i + 1 : i + 1 + int(lines[i])]:
        a = line.split()
        kind, ntags = int(a[1]), int(a[2])
        conn = [int(x) for x in a[3 + ntags :]]
        if kind == 11:
            conn[8], conn[9] = conn[9], conn[8]  # gmsh → CalculiX node order
            tets.append(tuple(conn))
        elif kind == 9:
            tris.append(tuple(conn))
    if not tets:
        raise RuntimeError(f"{path.name}: gmsh produced no tetrahedra")
    nodes, tets, tris = _merge_coincident_nodes(nodes, tets, tris)
    return Mesh(nodes, tets, _oriented_faces(nodes, tets, tris), size)


def _remap_elements(elements: list[tuple[int, ...]], remap: Mapping[int, int]) -> list[tuple[int, ...]]:
    """The elements with their nodes remapped, without those that collapse."""
    remapped = (tuple(remap[node] for node in element) for element in elements)
    return [element for element in remapped if len(set(element)) == len(element)]


def _merge_coincident_nodes(
    nodes: dict[int, Vec3], tets: list[tuple[int, ...]], tris: list[tuple[int, ...]]
) -> tuple[dict[int, Vec3], list[tuple[int, ...]], list[tuple[int, ...]]]:
    """Merge nodes at the same place and drop the elements that collapse (gmsh leaves such
    zero-length edges in a few meshes; CalculiX rejects them as non-positive Jacobians).

    Nodes left in no tetrahedron (those of a dropped element, or gmsh's own strays) are removed:
    the solver reports no result for them."""
    cell = 2 * MERGE_TOL
    grid: dict[tuple[int, int, int], list[int]] = {}
    remap: dict[int, int] = {}
    for node, position in nodes.items():
        key = (int(position[0] // cell), int(position[1] // cell), int(position[2] // cell))
        target = node
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other in grid.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        other_position = nodes[other]
                        if (position[0] - other_position[0]) ** 2 + (position[1] - other_position[1]) ** 2 + (
                            position[2] - other_position[2]
                        ) ** 2 <= MERGE_TOL**2:
                            target = other
        remap[node] = target
        if target == node:
            grid.setdefault(key, []).append(node)

    merged_tets = _remap_elements(tets, remap)
    used = {node for tet in merged_tets for node in tet}
    kept = {node: position for node, position in nodes.items() if remap[node] == node and node in used}
    return kept, merged_tets, [t for t in _remap_elements(tris, remap) if all(node in kept for node in t)]


def _oriented_faces(nodes: dict[int, Vec3], tets: list[tuple[int, ...]], tris: list[tuple[int, ...]]) -> list[TriFace]:
    """Boundary triangles with outward normals (flipped away from the tetrahedron behind)."""
    opposite: dict[frozenset[int], int] = {}
    for tet in tets:
        a, b, c, d = tet[:4]
        for face, apex in (((a, b, c), d), ((a, b, d), c), ((a, c, d), b), ((b, c, d), a)):
            opposite[frozenset(face)] = apex
    faces = []
    for tri in tris:
        corners = tri[:3]
        behind = opposite.get(frozenset(corners))
        if behind is None:
            continue
        apex = behind
        p0, p1, p2 = (nodes[n] for n in corners)
        nx, ny, nz = _cross(p0, p1, p2)
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        if length == 0:
            continue
        inward = nx * (nodes[apex][0] - p0[0]) + ny * (nodes[apex][1] - p0[1])
        inward += nz * (nodes[apex][2] - p0[2])
        sign = -1.0 if inward > 0 else 1.0
        centroid = (
            (p0[0] + p1[0] + p2[0]) / 3,
            (p0[1] + p1[1] + p2[1]) / 3,
            (p0[2] + p1[2] + p2[2]) / 3,
        )
        faces.append(
            TriFace(
                tri,
                centroid,
                (sign * nx / length, sign * ny / length, sign * nz / length),
                length / 2,
            )
        )
    return faces


def _cross(a: Vec3, b: Vec3, c: Vec3) -> Vec3:
    """Cross product of the edges ab and ac."""
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    return uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx


#: Sub-divisions per triangle edge when sampling how much of a face a region covers.
SAMPLES = 6


@dataclass(frozen=True)
class Cover:
    """A boundary face partly or wholly inside a region, with the covered sample points."""

    face: TriFace
    samples: tuple[tuple[Vec3, float], ...]  #: (barycentric coordinates, area) of each point


def _sub_triangles(divisions: int) -> list[Vec3]:
    """Barycentric centroids of the n² sub-triangles of a triangle."""
    points = []
    for i in range(divisions):
        for j in range(divisions - i):
            u, v = (i + 1 / 3) / divisions, (j + 1 / 3) / divisions
            points.append((1 - u - v, u, v))
            if i + j < divisions - 1:
                u, v = (i + 2 / 3) / divisions, (j + 2 / 3) / divisions
                points.append((1 - u - v, u, v))
    return points


def cover_region(mesh: Mesh, region: Region, sample_count: int = SAMPLES) -> list[Cover]:
    """The boundary faces a region touches, with the sample points of each face it covers.

    Sampling each face (instead of testing its centroid) makes the covered area, and so the
    loads and supports built from it, nearly independent of the element size.
    """
    lower, upper = (np.array(bound) for bound in region.bounds())
    corners = mesh.face_corners
    near = np.all((corners.max(axis=1) >= lower - 1e-6) & (corners.min(axis=1) <= upper + 1e-6), axis=1)
    candidates = np.flatnonzero(near & region.faces_toward(mesh.face_normals))
    bary = _sub_triangles(sample_count)
    points = np.einsum("sk,fkj->fsj", np.array(bary), corners[candidates])
    inside = region.contains_points(points.reshape(-1, 3)).reshape(len(candidates), len(bary))
    covers = []
    for row, index in enumerate(candidates.tolist()):
        if inside[row].any():
            face = mesh.faces[index]
            area = face.area / (sample_count * sample_count)
            covers.append(Cover(face, tuple((bary[k], area) for k in np.flatnonzero(inside[row]).tolist())))
    return covers


def shape_functions(bary: Vec3) -> tuple[float, ...]:
    """Quadratic triangle shape functions (3 corners, then the edges ab, bc, ca) at ``bary``."""
    la, lb, lc = bary
    return (
        la * (2 * la - 1),
        lb * (2 * lb - 1),
        lc * (2 * lc - 1),
        4 * la * lb,
        4 * lb * lc,
        4 * lc * la,
    )


def covered_weights(
    covers: Sequence[Cover], face_weight: Callable[[TriFace], float] | None = None
) -> dict[int, float]:
    """Consistent nodal share of the covered area (sums to the covered area).

    ``face_weight`` scales each face's share (a bearing load is heaviest where the surface
    faces the load head-on).
    """
    weights: dict[int, float] = {}
    for cover in covers:
        scale = face_weight(cover.face) if face_weight else 1.0
        for bary, area in cover.samples:
            for node, shape in zip(cover.face.nodes, shape_functions(bary), strict=True):
                weights[node] = weights.get(node, 0.0) + shape * area * scale
    return weights


def covered_nodes(covers: Sequence[Cover], threshold: float = 0.2) -> set[int]:
    """Nodes close to the covered area (shape function above ``threshold`` at a sample)."""
    nodes: set[int] = set()
    for cover in covers:
        for bary, _ in cover.samples:
            for node, shape in zip(cover.face.nodes, shape_functions(bary), strict=True):
                if shape >= threshold:
                    nodes.add(node)
    return nodes


def nodes_in_region(mesh: Mesh, region: Region) -> list[int]:
    """The mesh nodes inside ``region`` (displacement limits look at these)."""
    return [n for n, p in mesh.nodes.items() if region.contains(p)]


def patch_edge_nodes(faces: Sequence[TriFace]) -> set[int]:
    """Nodes on the outline of a patch of faces (where loads and supports start and stop)."""
    count: dict[frozenset[int], int] = {}
    mids: dict[frozenset[int], int] = {}
    for f in faces:
        a, b, c, ab, bc, ca = f.nodes
        for pair, mid in (((a, b), ab), ((b, c), bc), ((c, a), ca)):
            key = frozenset(pair)
            count[key] = count.get(key, 0) + 1
            mids[key] = mid
    edge: set[int] = set()
    for key, n in count.items():
        if n == 1:
            edge |= key | {mids[key]}
    return edge


def without_elements(mesh: Mesh, dropped: Collection[int]) -> Mesh:
    """``mesh`` without the elements at these places in ``mesh.tets``: the faces they shared with others are on its
    boundary instead of theirs, and nodes of no other element are gone."""
    tets = [tet for index, tet in enumerate(mesh.tets) if index not in dropped]
    sides: dict[frozenset[int], tuple[int, ...]] = {}
    for index in dropped:
        t = mesh.tets[index]
        for corners in ((0, 1, 2, 4, 5, 6), (0, 1, 3, 4, 8, 7), (1, 2, 3, 5, 9, 8), (0, 2, 3, 6, 9, 7)):
            side = tuple(t[i] for i in corners)
            key = frozenset(side[:3])
            if sides.pop(key, None) is None:  # one that two dropped elements share is on neither's outside
                sides[key] = side
    kept = [face for face in mesh.faces if sides.pop(frozenset(face.nodes[:3]), None) is None]
    used = {n for tet in tets for n in tet}
    nodes = {n: position for n, position in mesh.nodes.items() if n in used}
    return Mesh(nodes, tets, kept + _oriented_faces(nodes, tets, list(sides.values())), mesh.size, mesh.strategy)


def merge_meshes(meshes: Sequence[Mesh]) -> tuple[Mesh, list[Mesh], list[range]]:
    """One mesh of several separate ones (the parts of a bonded check): each one's nodes are
    numbered after the last one's. Also each mesh as renumbered, and the range of its
    tetrahedra in the merged mesh."""
    nodes: dict[int, Vec3] = {}
    tets: list[tuple[int, ...]] = []
    faces: list[TriFace] = []
    views: list[Mesh] = []
    ranges: list[range] = []
    for mesh in meshes:
        offset = max(nodes, default=0)
        own_nodes = {n + offset: p for n, p in mesh.nodes.items()}
        own_tets = [tuple(n + offset for n in tet) for tet in mesh.tets]
        own_faces = [TriFace(tuple(n + offset for n in f.nodes), f.centroid, f.normal, f.area) for f in mesh.faces]
        views.append(Mesh(own_nodes, own_tets, own_faces, mesh.size, mesh.strategy))
        ranges.append(range(len(tets), len(tets) + len(own_tets)))
        nodes |= own_nodes
        tets += own_tets
        faces += own_faces
    merged = Mesh(nodes, tets, faces, min(m.size for m in meshes), max(m.strategy for m in meshes))
    return merged, views, ranges


#: Corner nodes (C3D10 order) of a tetrahedron's faces 1-4 as CalculiX numbers them
TET_FACES = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))


def element_faces(mesh: Mesh, elements: range, faces: Sequence[TriFace]) -> list[tuple[int, int]]:
    """The (element number from 1, face number 1-4) of each boundary face, among ``elements``
    (indices into the mesh's tetrahedra)."""
    wanted = {frozenset(f.nodes[:3]) for f in faces}
    found: dict[frozenset[int], tuple[int, int]] = {}
    for index in elements:
        tet = mesh.tets[index]
        for number, corners in enumerate(TET_FACES, start=1):
            key = frozenset(tet[c] for c in corners)
            if key in wanted:
                found[key] = (index + 1, number)
    return [found[frozenset(f.nodes[:3])] for f in faces if frozenset(f.nodes[:3]) in found]
