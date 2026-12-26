"""STL cleaning for the mesher: mesh booleans leave slivers that gmsh and CalculiX choke on."""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import manifold3d
import numpy as np
from numpy.typing import NDArray

from cadder.types import Vec3

#: Vertices closer than this (mm) are welded together.
WELD_TOL = 1e-3
#: Coarser tolerances tried, in order, when the surface is still open after a clean (features of
#: a few micrometres: the 0.01 mm overlaps the geometry code leaves where solids are joined)
RETRY_WELD_TOLS = (3e-3, 6e-3, 1.2e-2)
#: Triangles with twice the area below this (mm²) are dropped.
MIN_DOUBLE_AREA = 1e-4
#: How far (mm) :func:`collapse_needles` may move the surface. Larger tolerances let gmsh fail
#: again on some parts (0.02 mm did on a tangent fillet of 32 facets).
COLLAPSE_TOL = 1e-3
#: Facets that meet at less than this angle (degrees) are one flat face.
FLUSH_DEG = 1.0

_VERTEX = re.compile(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)")


@dataclass(frozen=True)
class CleanStl:
    """A cleaned STL and what was done to it."""

    path: Path
    triangles: int
    dropped: int
    volume_mm3: float
    bbox: tuple[Vec3, Vec3]


def _cross(a: Vec3, b: Vec3, c: Vec3) -> Vec3:
    """Cross product of the edges ab and ac."""
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    return uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx


def _on_segment(m: Vec3, p: Vec3, q: Vec3, tol: float = 2 * WELD_TOL) -> bool:
    """Whether ``m`` lies strictly inside the segment ``p``-``q`` (within ``tol``)."""
    direction = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
    length2 = direction[0] ** 2 + direction[1] ** 2 + direction[2] ** 2
    fraction = ((m[0] - p[0]) * direction[0] + (m[1] - p[1]) * direction[1] + (m[2] - p[2]) * direction[2]) / length2
    if not 1e-6 < fraction < 1 - 1e-6:
        return False
    foot = (p[0] + fraction * direction[0], p[1] + fraction * direction[1], p[2] + fraction * direction[2])
    return (m[0] - foot[0]) ** 2 + (m[1] - foot[1]) ** 2 + (m[2] - foot[2]) ** 2 <= tol**2


def _split_t_junctions(triangles: list[tuple[Vec3, Vec3, Vec3]]) -> list[tuple[Vec3, Vec3, Vec3]]:
    """Make the surface conforming: a triangle edge with no matching edge next to it but a
    vertex of other unmatched edges on it (a T-junction, left where a zero-area triangle was
    dropped) is split at that vertex. Repeats until nothing changes."""
    for _ in range(20):
        edges = {(t[i], t[(i + 1) % 3]) for t in triangles for i in range(3)}
        open_edges = {e for e in edges if (e[1], e[0]) not in edges}
        if not open_edges:
            break
        candidates = {v for e in open_edges for v in e}
        result: list[tuple[Vec3, Vec3, Vec3]] = []
        changed = False
        for tri in triangles:
            split = None
            for i in range(3):
                p, q, x = tri[i], tri[(i + 1) % 3], tri[(i + 2) % 3]
                if (p, q) in open_edges:
                    m = next((v for v in candidates if _on_segment(v, p, q)), None)
                    if m is not None:
                        split = (p, q, x, m)
                        break
            if split is None:
                result.append(tri)
            else:
                p, q, x, m = split
                result += [(p, m, x), (m, q, x)]
                changed = True
        triangles = result
        if not changed:
            break
    return triangles


def _weld(p: Vec3, welded: dict[tuple[int, int, int], Vec3], tol: float) -> Vec3:
    """The shared vertex for ``p``: points in the same ``tol`` cell become one."""
    key = (round(p[0] / tol), round(p[1] / tol), round(p[2] / tol))
    return welded.setdefault(key, (key[0] * tol, key[1] * tol, key[2] * tol))


def _weld_and_filter(raw: list[Vec3], tol: float) -> tuple[list[tuple[Vec3, Vec3, Vec3]], int]:
    """Welded triangles without degenerate or zero-area ones, made conforming."""
    welded: dict[tuple[int, int, int], Vec3] = {}

    weld = partial(_weld, welded=welded, tol=tol)

    triangles: list[tuple[Vec3, Vec3, Vec3]] = []
    dropped = 0
    for i in range(0, len(raw) - 2, 3):
        a, b, c = weld(raw[i]), weld(raw[i + 1]), weld(raw[i + 2])
        cx, cy, cz = _cross(a, b, c)
        if cx * cx + cy * cy + cz * cz >= MIN_DOUBLE_AREA**2:
            triangles.append((a, b, c))
        else:
            dropped += 1
    return _split_t_junctions(triangles), dropped


def _is_closed(triangles: list[tuple[Vec3, Vec3, Vec3]]) -> bool:
    """Whether every edge has an opposite edge (the printed three decimals are what counts)."""

    def rounded(p: Vec3) -> tuple[float, float, float]:
        return round(p[0], 4), round(p[1], 4), round(p[2], 4)

    edges = {(rounded(t[i]), rounded(t[(i + 1) % 3])) for t in triangles for i in range(3)}
    return all((b, a) in edges for a, b in edges)


def clean_stl(source: Path, dest: Path) -> CleanStl:
    """Weld vertices, drop degenerate and zero-area triangles (splitting the neighbors of the
    latter so the surface stays conforming), make the normals point outward. If the surface is
    still open, weld more coarsely (up to ~0.01 mm) until it closes."""
    text = source.read_text()
    raw = [(float(x), float(y), float(z)) for x, y, z in _VERTEX.findall(text)]
    triangles, dropped = _weld_and_filter(raw, WELD_TOL)
    for tol in RETRY_WELD_TOLS:
        if _is_closed(triangles):
            break
        triangles, dropped = _weld_and_filter(raw, tol)
    volume = (
        sum(
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
            for a, b, c in triangles
        )
        / 6
    )
    if volume < 0:
        triangles = [(a, c, b) for a, b, c in triangles]
        volume = -volume
    lines = ["solid part"]
    for tri in triangles:
        lines.append("facet normal 0 0 0\nouter loop")
        lines += [f"vertex {p[0]:.4f} {p[1]:.4f} {p[2]:.4f}" for p in tri]
        lines.append("endloop\nendfacet")
    lines.append("endsolid part")
    dest.write_text("\n".join(lines) + "\n")
    points = [p for tri in triangles for p in tri]
    bbox = (
        (min(p[0] for p in points), min(p[1] for p in points), min(p[2] for p in points)),
        (max(p[0] for p in points), max(p[1] for p in points), max(p[2] for p in points)),
    )
    return CleanStl(dest, len(triangles), dropped, volume, bbox)


def read_triangles(source: Path) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """The distinct vertices of an ASCII STL, and its triangles as indices into them (vertices
    written alike are one: :func:`clean_stl`'s output is welded)."""
    corners = np.array(_VERTEX.findall(source.read_text()), dtype=np.float64)
    points, index = np.unique(corners, axis=0, return_inverse=True)
    return points, index.reshape(-1, 3).astype(np.int64)


def enclosed_volume(points: NDArray[np.float64], triangles: NDArray[np.int64]) -> float:
    """The volume inside a closed surface (:func:`read_triangles`)."""
    a, b, c = (points[triangles[:, i]] for i in range(3))
    return abs(float(np.einsum("ij,ij->", a, np.cross(b, c)))) / 6


def _facet_normals(points: NDArray[np.float64], triangles: NDArray[np.int64]) -> NDArray[np.float64]:
    """The unit normal of each triangle."""
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    return np.asarray(normals / np.linalg.norm(normals, axis=1, keepdims=True), dtype=np.float64)


def _shared_edges(triangles: NDArray[np.int64]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """The edges between two triangles: their two vertices, and their two triangles (indices)."""
    edges = np.sort(np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]]), axis=1)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    edges, facets = edges[order], np.tile(np.arange(len(triangles)), 3)[order]
    shared = np.flatnonzero((edges[:-1] == edges[1:]).all(axis=1))
    return edges[shared], np.stack([facets[shared], facets[shared + 1]], axis=1)


def longest_wall_facet(points: NDArray[np.float64], triangles: NDArray[np.int64], angle_deg: float) -> float:
    """The longest edge between two facets of a smooth curved wall: facets that meet at an angle
    below ``angle_deg`` but are not flush. It is a tube's length, as its facets run from end to end;
    0 on a part with flat faces only."""
    normals = _facet_normals(points, triangles)
    edges, facets = _shared_edges(triangles)
    cosines = np.einsum("ij,ij->i", normals[facets[:, 0]], normals[facets[:, 1]])
    angles = np.degrees(np.arccos(np.clip(cosines, -1, 1)))
    curved = edges[(angles > FLUSH_DEG) & (angles < angle_deg)]
    return float(np.linalg.norm(points[curved[:, 0]] - points[curved[:, 1]], axis=1).max(initial=0))


def wall_patches(
    points: NDArray[np.float64], triangles: NDArray[np.int64], angle_deg: float, patch_angle_deg: float
) -> list[int]:
    """The patch (from 0) of each triangle: connected triangles that meet at less than ``angle_deg``
    and face within ``patch_angle_deg`` of the patch's first one. A flat face is one patch; a round
    wall is several strips."""
    normals = _facet_normals(points, triangles)
    smooth = math.cos(math.radians(angle_deg))
    alike = math.cos(math.radians(patch_angle_deg))
    neighbors: list[list[int]] = [[] for _ in triangles]
    for one, other in _shared_edges(triangles)[1].tolist():
        if normals[one] @ normals[other] > smooth:
            neighbors[one].append(other)
            neighbors[other].append(one)
    patches = [-1] * len(triangles)
    count = 0
    for first in range(len(triangles)):
        if patches[first] >= 0:
            continue
        patches[first] = count
        stack = [first]
        while stack:
            for facet in neighbors[stack.pop()]:
                if patches[facet] < 0 and normals[facet] @ normals[first] > alike:
                    patches[facet] = count
                    stack.append(facet)
        count += 1
    return patches


def collapse_needles(source: Path, dest: Path, tolerance: float = COLLAPSE_TOL) -> CleanStl:
    """A cleaned STL without needle triangles: edges collapsed wherever that moves the surface
    by less than ``tolerance`` (manifold3d's ``simplify``), cleaned again.

    Tangent geometry (a fillet meeting a face) leaves almost collinear vertices on flat faces,
    and so triangles a few millimeters long and a few nanometers high. Their area is above
    :data:`MIN_DOUBLE_AREA`, but gmsh fails to rebuild a surface containing them.
    """
    points, triangles = read_triangles(source)
    solid = manifold3d.Manifold(
        manifold3d.Mesh(vert_properties=points.astype(np.float32), tri_verts=triangles.astype(np.uint32))
    )
    if solid.status() != manifold3d.Error.NoError:
        raise RuntimeError(f"{source.name} is not a closed surface: {solid.status()}")
    simplified = solid.simplify(tolerance).to_mesh()
    vertices = simplified.vert_properties[:, :3]
    lines = ["solid part"]
    for triangle in simplified.tri_verts:
        lines.append("facet normal 0 0 0\nouter loop")
        lines += [f"vertex {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices[triangle]]
        lines.append("endloop\nendfacet")
    lines.append("endsolid part")
    raw = dest.with_name(dest.stem + "_raw.stl")
    raw.write_text("\n".join(lines) + "\n")
    try:
        return clean_stl(raw, dest)
    finally:
        raw.unlink()


def place_stl(source: Path, dest: Path, matrix: Sequence[Sequence[float]]) -> None:
    """Write ``source`` moved by a 4×4 ``matrix`` (a mirroring one turns the triangles inside
    out: :func:`clean_stl` turns them back)."""
    rows = [[float(v) for v in row] for row in matrix]

    def moved(match: re.Match[str]) -> str:
        point = [float(match.group(i)) for i in (1, 2, 3)]
        x, y, z = (sum(rows[r][c] * point[c] for c in range(3)) + rows[r][3] for r in range(3))
        return f"vertex {x:.6f} {y:.6f} {z:.6f}"

    dest.write_text(_VERTEX.sub(moved, source.read_text()))
