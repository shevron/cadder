"""Measurements on PythonSCAD solids, for a project's tests.

Everything works on the solid's mesh, so no STL export is needed.
"""

import itertools
import math
from collections.abc import Iterable, Iterator, Sequence
from functools import partial
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

if TYPE_CHECKING:
    from pythonscad import Solid

    from cadder.part import Part

Box = tuple[list[float], list[float]]

#: How far apart two faces may be and still count as touching (mm).
TOUCH = 0.05

#: Ray direction for inside tests: skewed so that rays don't run along faces or edges.
_RAY = np.array([0.5772, 0.5774, 0.5776]) / np.linalg.norm([0.5772, 0.5774, 0.5776])
#: Handle checks: how far beyond the face must be empty, and how far behind it material may
#: start (a handle may float a little above its part, like the fitted plane of a servo horn).
HANDLE_CLEARANCE = 0.02
HANDLE_DEPTHS = (0.02, 0.5, 1.0, 2.0, 3.0)
#: Handle checks: rings of probe points around the handle's origin, in its face plane (mm).
HANDLE_RADII = (0, 0.5, 1, 1.5, 2, 3, 4, 6, 8, 11, 15, 20)
HANDLE_ANGLES = 8


def flatten(items: object) -> Iterator[Solid]:
    """The solids of an assembly: assemblies return (possibly nested) lists."""
    if isinstance(items, (list, tuple)):
        for item in items:
            yield from flatten(item)
    else:
        yield items  # type: ignore[misc]


def volume(solid: Solid) -> float:
    """Enclosed volume of a 3D solid (mm³)."""
    points, faces = solid.mesh()
    total = 0.0
    for face in faces:
        ax, ay, az = points[face[0]]
        for i, j in itertools.pairwise(face[1:]):
            (bx, by, bz), (cx, cy, cz) = points[i], points[j]
            total += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return total / 6


def bounding_box(solid: Solid) -> Box:
    """``(lowest corner, highest corner)`` of a 3D solid."""
    points, _ = solid.mesh()
    return (
        [min(p[i] for p in points) for i in range(3)],
        [max(p[i] for p in points) for i in range(3)],
    )


def _group_root(parent: list[int], i: int) -> int:
    """Root of ``i``'s group, with path compression."""
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def shell_count(solid: Solid) -> int:
    """Number of separate closed surfaces of a solid.

    1 for an ordinary one-piece part; more if it has loose pieces or enclosed voids.
    """
    points, faces = solid.mesh()
    parent = list(range(len(points)))

    find = partial(_group_root, parent)

    for face in faces:
        for vertex in face[1:]:
            parent[find(vertex)] = find(face[0])
    return len({find(vertex) for face in faces for vertex in face})


def touching(a: Solid, b: Solid, box_a: Box | None = None, box_b: Box | None = None) -> bool:
    """True if two solids overlap or have faces within :data:`TOUCH` of each other."""
    (a_lo, a_hi), (b_lo, b_hi) = box_a or bounding_box(a), box_b or bounding_box(b)
    if any(a_lo[i] > b_hi[i] + TOUCH or b_lo[i] > a_hi[i] + TOUCH for i in range(3)):
        return False
    nudges: list[list[float]] = [[0.0, 0.0, 0.0]] + [
        [sign * TOUCH if axis == i else 0.0 for i in range(3)] for axis in range(3) for sign in (1, -1)
    ]
    return any(volume(a & b.translate(nudge)) > 1e-6 for nudge in nudges)


def connected_groups(items: Iterable[object]) -> list[list[int]]:
    """Group the solids of an assembly that touch each other, directly or through others.

    Returns lists of item indices, largest group first. A fully connected assembly
    gives a single group; anything else floats in mid-air.
    """
    solids = list(flatten(items))
    boxes = [bounding_box(s) for s in solids]
    group = list(range(len(solids)))
    for i, j in itertools.combinations(range(len(solids)), 2):
        if group[i] != group[j] and touching(solids[i], solids[j], boxes[i], boxes[j]):
            group = [group[i] if label == group[j] else label for label in group]
    groups: dict[int, list[int]] = {}
    for index, label in enumerate(group):
        groups.setdefault(label, []).append(index)
    return sorted(groups.values(), key=len, reverse=True)


def _triangles(solid: Solid) -> NDArray[np.float64]:
    """The solid's mesh as an (n, 3, 3) array of triangles."""
    points, faces = solid.mesh()
    vertices = np.asarray(points, dtype=float)
    indices = [(face[0], face[k], face[k + 1]) for face in faces for k in range(1, len(face) - 1)]
    triangles: NDArray[np.float64] = vertices[np.asarray(indices)]
    return triangles


def contains(solid: Solid, points: Sequence[Sequence[float]]) -> list[bool]:
    """Whether each point lies inside the solid's material (ray parity on its mesh)."""
    tris = _triangles(solid)
    origins = np.asarray(points, dtype=float)
    a, edge1, edge2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    p = np.cross(_RAY, edge2)
    det = np.einsum("ij,ij->i", edge1, p)
    usable = np.abs(det) > 1e-12
    a, edge1, edge2, p, det = a[usable], edge1[usable], edge2[usable], p[usable], det[usable]
    t_vec = origins[:, None, :] - a[None, :, :]  # points × triangles × 3
    u = np.einsum("ptk,tk->pt", t_vec, p) / det
    q = np.cross(t_vec, edge1[None, :, :])
    v = np.einsum("k,ptk->pt", _RAY, q) / det
    t = np.einsum("ptk,tk->pt", q, edge2) / det
    hits = (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)
    return [bool(n % 2) for n in hits.sum(axis=1)]


def handle_problems(part: Part) -> list[str]:
    """Handles of ``part`` that break the convention of :mod:`cadder.handles`, or that drifted
    away from its geometry: a handle is on a face of the material with its z axis pointing out
    of it.

    A handle passes if some point of its face plane near its origin has no material just beyond
    it (along z) and material just behind it (up to a few mm: the material may stop short of
    the handle). A flipped z axis or a handle away from the part fails. A reference handle (no
    kind: a frame off the material, such as the axis a part slides along) is not checked.
    """
    solid = part.solid()
    problems = []
    for name, found in part.all_handles().items():
        if not found.kind:
            continue
        origin = np.asarray(found.origin)
        axes = np.asarray(found.matrix, dtype=float)[:3, :3].T
        x_axis, y_axis, z_axis = (axis / np.linalg.norm(axis) for axis in axes)
        plane = [
            origin + radius * (math.cos(angle) * x_axis + math.sin(angle) * y_axis)
            for radius in HANDLE_RADII
            for angle in np.linspace(0, 2 * math.pi, HANDLE_ANGLES, endpoint=False)
        ]
        probes = [point + HANDLE_CLEARANCE * z_axis for point in plane]
        probes += [point - depth * z_axis for depth in HANDLE_DEPTHS for point in plane]
        inside = np.asarray(contains(solid, probes)).reshape(1 + len(HANDLE_DEPTHS), len(plane))
        if not np.any(~inside[0] & inside[1:].any(axis=0)):
            problems.append(f"{name}: no face of the material with its outward normal along the handle's z axis")
    return problems
