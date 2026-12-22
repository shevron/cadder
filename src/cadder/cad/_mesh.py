"""3D solids as triangle meshes (manifold3d), for the OpenCASCADE backend.

Booleans and hulls of 3D solids are done on meshes: they take milliseconds and do not go wrong
where surfaces are tangent or coincide. Face colors ride on the meshes' *original ids*: each
color of a mesh made from a B-rep solid is a run of triangles with an id of its own, and manifold3d
reports for every triangle of a result which run it came from.
"""

import os
from collections.abc import Sequence
from typing import Any

import manifold3d
import numpy as np
from numpy.typing import NDArray

from cadder.cad._errors import BooleanError

RGBA = tuple[float, float, float, float]

#: Linear tolerance (mm) of the triangulation of B-rep shapes, and of what counts as facet noise
MESH_TOLERANCE = float(os.environ.get("CADDER_MESH_TOL", "0.01"))
#: Decimals (of a mm) moved vertices are rounded to
SNAP_DECIMALS = 9

UNION = manifold3d.OpType.Add
DIFFERENCE = manifold3d.OpType.Subtract
INTERSECTION = manifold3d.OpType.Intersect


class Body:
    """A closed triangle mesh and the colors of the runs it was made of (by original id)."""

    __slots__ = ("_geometry", "_triangle_colors", "colors", "solid")

    def __init__(self, solid: Any, colors: dict[int, RGBA]) -> None:
        self.solid = solid  #: a ``manifold3d.Manifold``
        self.colors = colors
        self._geometry: tuple[NDArray[np.float64], NDArray[np.int64]] | None = None
        self._triangle_colors: list[RGBA | None] | None = None

    def geometry(self) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
        """Vertices and triangles."""
        if self._geometry is None:
            mesh = self.solid.to_mesh64()
            triangles = np.asarray(mesh.tri_verts).astype(np.int64).reshape(-1, 3)
            points = np.asarray(mesh.vert_properties, dtype=np.float64)
            self._geometry = (points[:, :3] if len(triangles) else np.zeros((0, 3)), triangles)
        return self._geometry

    def arrays(self) -> tuple[NDArray[np.float64], NDArray[np.int64], list[RGBA | None]]:
        """Vertices, triangles and each triangle's color (``None``: uncolored)."""
        points, triangles = self.geometry()
        if self._triangle_colors is None:  # a list of tens of thousands of entries: not made unless asked for
            mesh = self.solid.to_mesh64()
            colors: list[RGBA | None] = [None] * len(triangles)
            ends = np.asarray(mesh.run_index).astype(np.int64) // 3
            for number, original in enumerate(np.asarray(mesh.run_original_id).tolist()):
                rgba = self.colors.get(original)
                if rgba is not None:
                    start, stop = ends[number], ends[number + 1]
                    colors[start:stop] = [rgba] * int(stop - start)
            self._triangle_colors = colors
        return points, triangles, self._triangle_colors

    @property
    def volume(self) -> float:
        return float(self.solid.volume())


def from_triangles(points: NDArray[np.float64], triangles: NDArray[np.int64], colors: Sequence[RGBA | None]) -> Body:
    """The body of a closed mesh with a color (or ``None``) per triangle."""
    if not len(triangles):
        return Body(manifold3d.Manifold(), {})
    groups: dict[RGBA | None, list[int]] = {}
    for number, rgba in enumerate(colors):
        groups.setdefault(rgba, []).append(number)
    order = [number for numbers in groups.values() for number in numbers]
    ends = np.cumsum([0, *(3 * len(numbers) for numbers in groups.values())])
    first = manifold3d.Manifold.reserve_ids(len(groups))
    mesh = manifold3d.Mesh64(
        vert_properties=np.ascontiguousarray(points, dtype=np.float64),
        tri_verts=np.ascontiguousarray(triangles[order], dtype=np.uint64),
        run_index=np.ascontiguousarray(ends, dtype=np.uint64),
        run_original_id=np.arange(first, first + len(groups), dtype=np.uint32),
    )
    solid = manifold3d.Manifold(mesh)
    if solid.status() != manifold3d.Error.NoError:
        raise BooleanError(f"the mesh of a solid is not a closed surface ({solid.status().name})")
    body = Body(solid, {first + k: rgba for k, rgba in enumerate(groups) if rgba is not None})
    body._geometry = (points, triangles)  # as given: manifold3d reorders, and meshers care
    body._triangle_colors = list(colors)
    return body


def boolean(kind: Any, bodies: Sequence[Body], tolerance: float) -> Body:
    """The union or intersection of the bodies, or the first one minus the others, without the
    skins thinner than ``tolerance`` that facets leave where curved surfaces meet."""
    colors: dict[int, RGBA] = {}
    for body in bodies:
        colors.update(body.colors)
    if kind == UNION and len(bodies) > 2:
        # Skins only form where operands meet, and finding the pieces of a big result is the slow part
        # (seconds for an assembly): the operands that touch no other are not part of the cleaning.
        groups = _touching_groups(bodies, tolerance)
        if len(groups) > 1:
            return Body(
                manifold3d.Manifold.compose([_united([bodies[i] for i in group], tolerance) for group in groups]),
                colors,
            )
    return Body(_united(bodies, tolerance, kind), colors)


def _united(bodies: Sequence[Body], tolerance: float, kind: Any = UNION) -> Any:
    """The boolean of the bodies without skins, as a manifold."""
    if len(bodies) == 1:
        return bodies[0].solid
    result = manifold3d.Manifold.batch_boolean([body.solid for body in bodies], kind)
    if result.status() != manifold3d.Error.NoError:
        raise BooleanError(f"the boolean of {len(bodies)} solids failed ({result.status().name})")
    return without_skins(result, tolerance)


def _touching_groups(bodies: Sequence[Body], margin: float) -> list[list[int]]:
    """The bodies' indices in groups: bodies whose bounding boxes (grown by ``margin``) meet, directly
    or through others, are one group."""
    boxes = np.array([body.solid.bounding_box() for body in bodies], dtype=np.float64)
    low, high = boxes[:, :3] - margin, boxes[:, 3:] + margin
    parent = list(range(len(bodies)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    order = np.argsort(low[:, 0])  # sweep along x: only the boxes that start before this one ends can meet it
    starts = low[order, 0]
    for rank, i in enumerate(order):
        stop = int(np.searchsorted(starts, high[i, 0], side="right"))
        later = order[rank + 1 : stop]
        for j in later[np.all((low[later] <= high[i]) & (low[i] <= high[later]), axis=1)].tolist():
            parent[root(int(i))] = root(j)
    groups: dict[int, list[int]] = {}
    for i in range(len(bodies)):
        groups.setdefault(root(i), []).append(i)
    return list(groups.values())


def without_skins(solid: Any, tolerance: float) -> Any:
    """``solid`` without its separate pieces (and cavities) that are thinner on average (twice
    their volume by their area) than ``tolerance``.

    Two faceted surfaces that are one surface in the exact solids (a pin in a bore of its own
    diameter) leave slivers between their facets, which are not material.
    """
    if solid.is_empty():
        return solid
    mesh = solid.to_mesh64()
    triangles = np.asarray(mesh.tri_verts).astype(np.int64).reshape(-1, 3)
    points = np.asarray(mesh.vert_properties, dtype=np.float64)[:, :3]
    skin = _skin_triangles(triangles, points, tolerance)
    if not skin.any():
        return solid
    if skin.all():
        return manifold3d.Manifold()
    return _without_triangles(mesh, triangles, points, skin)


def component_labels(triangles: NDArray[Any], vertex_count: int) -> NDArray[np.intp]:
    """For every vertex, the lowest index of a vertex of its connected piece of the surface."""
    lowest = np.arange(vertex_count)
    while True:  # every vertex points at a lower one of its piece, until all point at its lowest
        joined = lowest.copy()
        roots = lowest[triangles]
        np.minimum.at(joined, roots, roots.min(axis=1, keepdims=True))
        joined = joined[joined]
        if np.array_equal(joined, lowest):
            return lowest
        lowest = joined


def _skin_triangles(triangles: NDArray[np.int64], points: NDArray[np.float64], tolerance: float) -> NDArray[np.bool_]:
    """Which triangles belong to a piece of the surface that is a skin (see :func:`without_skins`).

    Pieces, volumes and areas come from the triangles in a few array operations: splitting a big
    result (an assembly's hundreds of solids) into manifolds takes seconds.
    """
    labels = component_labels(triangles, len(points))[triangles[:, 0]]
    a, b, c = np.moveaxis(points[triangles] - points[labels][:, None, :], 1, 0)  # from the piece's lowest vertex
    volumes = np.bincount(labels, np.einsum("ij,ij->i", a, np.cross(b, c)) / 6, minlength=len(points))
    areas = np.bincount(labels, np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2, minlength=len(points))
    return np.asarray(2 * np.abs(volumes[labels]) <= tolerance * areas[labels])


def _without_triangles(
    mesh: Any, triangles: NDArray[np.int64], points: NDArray[np.float64], drop: NDArray[np.bool_]
) -> Any:
    """The manifold of ``mesh`` without the triangles marked in ``drop`` (whole pieces), with the
    original ids (the colors) of what is left."""
    keep = ~drop
    used, kept = np.unique(triangles[keep], return_inverse=True)
    before = np.concatenate([[0], np.cumsum(keep)])  # kept triangles before each triangle
    runs = np.asarray(mesh.run_index).astype(np.int64) // 3
    rebuilt = manifold3d.Mesh64(
        vert_properties=np.ascontiguousarray(points[used]),
        tri_verts=np.ascontiguousarray(kept.reshape(-1, 3), dtype=np.uint64),
        run_index=np.ascontiguousarray(3 * before[runs], dtype=np.uint64),
        run_original_id=np.asarray(mesh.run_original_id, dtype=np.uint32),
    )
    solid = manifold3d.Manifold(rebuilt)
    if solid.status() != manifold3d.Error.NoError:
        raise BooleanError(f"the solid without its skins is not a closed surface ({solid.status().name})")
    return solid


def transformed(body: Body, matrix: NDArray[np.float64]) -> Body:
    """The body moved, mirrored or scaled by a 4×4 matrix.

    The vertices are snapped to a fine grid: rounding in the arithmetic would otherwise leave faces
    that should meet a few 1e-15 mm apart, and their solids would not unite.
    """
    moved = body.solid.transform(np.array(matrix[:3, :4], dtype=np.float64))
    return Body(moved.warp_batch(lambda points: np.round(points, SNAP_DECIMALS)), body.colors)


def painted(body: Body, rgba: RGBA) -> Body:
    """The body with all its faces in one color."""
    solid = body.solid.as_original()
    return Body(solid, {solid.original_id(): rgba})


def hull(bodies: Sequence[Body]) -> Body:
    """The convex hull of the bodies' vertices (uncolored)."""
    points = np.vstack([body.geometry()[0] for body in bodies])
    return Body(manifold3d.Manifold.hull_points(points).as_original(), {})
