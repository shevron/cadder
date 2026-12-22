"""Measurements on solids (:class:`cadder.cad.Solid`), for a project's tests.

Everything works on the solid's mesh, so no STL export is needed. A solid's mesh is extracted once
and kept (solids are never modified in place), and solids are intersected as manifold3d meshes,
which is much faster than a boolean of the solids.
"""

import itertools
import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property, lru_cache
from typing import TYPE_CHECKING

import manifold3d
import numpy as np
from numpy.typing import NDArray

from cadder.cad._mesh import MESH_TOLERANCE, component_labels, without_skins

if TYPE_CHECKING:
    from cadder.cad import Solid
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
#: The least volume (mm³) that counts as shared by two solids, above the rounding noise of faces
#: that only touch.
OVERLAP = 1e-6
#: How :func:`touching` moves one solid to find faces within :data:`TOUCH`: not at all, then along each axis.
_NUDGES = np.vstack([np.zeros(3), TOUCH * np.eye(3), -TOUCH * np.eye(3)])
#: Points per batch of :func:`contains`, to bound its memory (points × triangles).
_POINT_BATCH = 64


def flatten(items: object) -> Iterator[Solid]:
    """The solids of an assembly: assemblies return (possibly nested) lists."""
    if isinstance(items, (list, tuple)):
        for item in items:
            yield from flatten(item)
    else:
        yield items  # type: ignore[misc]


@dataclass(frozen=True)
class _Mesh:
    """A 3D solid's triangles, and what is derived from them."""

    points: NDArray[np.float64]  #: (n, 3)
    triangles: NDArray[np.intp]  #: (m, 3) indices into ``points``, outward-facing

    @cached_property
    def corners(self) -> NDArray[np.float64]:
        """The triangles' corners, (m, 3, 3)."""
        return self.points[self.triangles]

    @cached_property
    def low(self) -> NDArray[np.float64]:
        """Lowest corner of the bounding box (infinite for an empty solid, which meets nothing)."""
        return self.points.min(axis=0, initial=np.inf)

    @cached_property
    def high(self) -> NDArray[np.float64]:
        return self.points.max(axis=0, initial=-np.inf)

    @cached_property
    def manifold(self) -> manifold3d.Manifold:
        solid = manifold3d.Manifold(
            manifold3d.Mesh64(vert_properties=self.points, tri_verts=self.triangles.astype(np.uint64))
        )
        if solid.status() != manifold3d.Error.NoError:
            raise ValueError(f"the solid's mesh is not a closed manifold surface ({solid.status()})")
        return solid


@lru_cache(maxsize=1024)
def _mesh(solid: Solid) -> _Mesh:
    """The mesh of a 3D solid, extracted once (by identity: every operation on a solid makes a new one)."""
    points, faces = solid.mesh(triangulate=True)
    return _Mesh(np.asarray(points, dtype=float).reshape(-1, 3), np.asarray(faces, dtype=np.intp).reshape(-1, 3))


def volume(solid: Solid) -> float:
    """Enclosed volume of a 3D solid (mm³)."""
    a, b, c = np.moveaxis(_mesh(solid).corners, 1, 0)
    return float(np.einsum("ij,ij->", a, np.cross(b, c))) / 6


def bounding_box(solid: Solid) -> Box:
    """``(lowest corner, highest corner)`` of a 3D solid."""
    mesh = _mesh(solid)
    if not len(mesh.points):
        raise ValueError("an empty solid has no bounding box")
    return mesh.low.tolist(), mesh.high.tolist()


def shell_count(solid: Solid) -> int:
    """Number of separate closed surfaces of a solid.

    1 for an ordinary one-piece part; more if it has loose pieces or enclosed voids.
    """
    mesh = _mesh(solid)
    return len(np.unique(component_labels(mesh.triangles, len(mesh.points))[mesh.triangles]))


def _shared(a: _Mesh, b: _Mesh) -> float:
    """The volume two solids share; solids whose boxes don't meet are not intersected."""
    if np.any(a.low >= b.high) or np.any(b.low >= a.high):
        return 0.0

    # without the slivers between the facets of surfaces that coincide, as `a & b` drops them
    return float(without_skins(a.manifold ^ b.manifold, MESH_TOLERANCE).volume())


def shared_volumes(solid: Solid, others: Iterable[object]) -> list[float]:
    """The volume (mm³) ``solid`` shares with each of ``others``: 0 where it is clear of one, or
    only touches it.

    ``others`` are solids or (nested) lists of them, such as an assembly; there is one value per
    solid, in the order of :func:`flatten`.
    """
    mesh = _mesh(solid)
    return [_shared(mesh, _mesh(other)) for other in flatten(list(others))]


def collisions(items: Iterable[object], min_volume: float = OVERLAP) -> list[tuple[int, int, float]]:
    """The pairs of an assembly's solids that run into each other: ``(i, j, volume)`` for every
    pair sharing more than ``min_volume`` mm³, the largest first.

    ``i < j`` are indices into :func:`flatten` of ``items``.
    """
    meshes = [_mesh(s) for s in flatten(list(items))]
    pairs = [(i, j, _shared(a, b)) for (i, a), (j, b) in itertools.combinations(enumerate(meshes), 2)]
    return sorted((pair for pair in pairs if pair[2] > min_volume), key=lambda pair: pair[2], reverse=True)


def touching(a: Solid, b: Solid, box_a: Box | None = None, box_b: Box | None = None) -> bool:
    """True if two solids overlap or have faces within :data:`TOUCH` of each other."""
    first, second = _mesh(a), _mesh(b)
    a_lo, a_hi = box_a or (first.low, first.high)
    b_lo, b_hi = box_b or (second.low, second.high)
    if np.any(np.subtract(a_lo, b_hi) > TOUCH) or np.any(np.subtract(b_lo, a_hi) > TOUCH):
        return False
    return any(_shared(first, _moved(second, nudge)) > OVERLAP for nudge in _NUDGES)


def _moved(mesh: _Mesh, by: NDArray[np.float64]) -> _Mesh:
    """The mesh translated, keeping its manifold (which is not rebuilt for a move)."""
    moved = _Mesh(mesh.points + by, mesh.triangles)
    moved.__dict__["manifold"] = mesh.manifold.translate(by)
    return moved


def connected_groups(items: Iterable[object]) -> list[list[int]]:
    """Group the solids of an assembly that touch each other, directly or through others.

    Returns lists of item indices, largest group first. A fully connected assembly
    gives a single group; anything else floats in mid-air.
    """
    solids = list(flatten(list(items)))
    group = list(range(len(solids)))
    for i, j in itertools.combinations(range(len(solids)), 2):
        if group[i] != group[j] and touching(solids[i], solids[j]):
            group = [group[i] if label == group[j] else label for label in group]
    groups: dict[int, list[int]] = {}
    for index, label in enumerate(group):
        groups.setdefault(label, []).append(index)
    return sorted(groups.values(), key=len, reverse=True)


def contains(solid: Solid, points: Sequence[Sequence[float]]) -> list[bool]:
    """Whether each point lies inside the solid's material (ray parity on its mesh)."""
    mesh = _mesh(solid)
    origins = np.asarray(points, dtype=float).reshape(-1, 3)
    tris = mesh.corners
    a, edge1, edge2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    p = np.cross(_RAY, edge2)
    det = np.einsum("ij,ij->i", edge1, p)
    usable = np.abs(det) > 1e-12
    a, edge1, edge2, p, det = a[usable], edge1[usable], edge2[usable], p[usable], det[usable]
    inside = np.zeros(len(origins), dtype=bool)
    in_box = np.flatnonzero(np.all((origins >= mesh.low) & (origins <= mesh.high), axis=1))
    for batch in np.split(in_box, range(_POINT_BATCH, len(in_box), _POINT_BATCH)):
        t_vec = origins[batch, None, :] - a[None, :, :]  # points × triangles × 3
        u = np.einsum("ptk,tk->pt", t_vec, p) / det
        q = np.cross(t_vec, edge1[None, :, :])
        v = np.einsum("k,ptk->pt", _RAY, q) / det
        t = np.einsum("ptk,tk->pt", q, edge2) / det
        hits = (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)
        inside[batch] = hits.sum(axis=1) % 2 == 1
    return inside.tolist()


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
