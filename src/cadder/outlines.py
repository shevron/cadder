"""The outline of a flat part cut from sheet: its silhouette seen from its thin side.

A sheet part may be round, notched or drilled, but the cut plan packs its bounding rectangle.
:func:`sheet_outline` reads the silhouette from the part's mesh so a plan can draw the true shape
and count the cutouts as waste. The silhouette is the boundary of the faces that look along the
thin axis, projected onto the plate (a pocket or a step does not show; a hole does).
Pure numpy and Python: the geometry comes in as a mesh (points, triangles).
"""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

Ring = tuple[tuple[float, float], ...]  #: a closed outline, without repeating its first point

#: points closer to a straight line than this are dropped (mm)
_SIMPLIFY_MM = 0.02
#: coordinates are matched to this grid when joining edges (mm)
_GRID_MM = 1e-3
#: a part whose outline fills this much of its bounding rectangle is a rectangle
_RECTANGLE = 1 - 1e-6


@dataclass(frozen=True)
class Outline:
    """A part's silhouette: ``rings`` (an outer one and the holes, in no particular order; fill them
    even-odd) with the lower left corner of their bounding box at (0, 0), in the part's own frame:
    ``size_x`` wide and ``size_y`` tall; ``area_mm2`` is the area of the shape."""

    rings: tuple[Ring, ...]
    size_x: float
    size_y: float
    area_mm2: float

    def placed(self, rotated: bool) -> tuple[Ring, ...]:
        """The rings as the part lies on a sheet: as modeled, or turned a quarter turn
        counterclockwise (the box then ``size_y`` wide and ``size_x`` tall)."""
        if not rotated:
            return self.rings
        return tuple(tuple((self.size_y - y, x) for x, y in ring) for ring in self.rings)

    def quarter_turn_needed(self, placed_x: float, placed_y: float) -> bool:
        """Whether a part placed in a box ``placed_x`` × ``placed_y`` is turned from its frame."""
        return abs(placed_x - self.size_x) + abs(placed_y - self.size_y) > abs(placed_x - self.size_y) + abs(
            placed_y - self.size_x
        )


def sheet_outline(points: npt.ArrayLike, triangles: npt.ArrayLike, thin: int) -> Outline | None:
    """The outline of a plate whose thin axis is ``thin`` (0, 1 or 2), from its mesh; ``None`` for a
    rectangle (nothing to draw) or when no outline can be found. Its x and y are the two other axes in
    order."""
    vertices = np.asarray(points, dtype=float)
    faces = np.asarray(triangles, dtype=np.int64)
    if len(faces) == 0:
        return None
    axes = [axis for axis in range(3) if axis != thin]
    corners = vertices[faces]
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(cross, axis=1)
    looking = (lengths > 1e-12) & (cross[:, thin] > 0.5 * lengths)  # faces that look along +thin
    flat = corners[looking][:, :, axes]
    counts: Counter[tuple[tuple[int, int], tuple[int, int]]] = Counter()
    for triangle in flat:
        keys = [(round(x / _GRID_MM), round(y / _GRID_MM)) for x, y in triangle]
        for first, second in ((0, 1), (1, 2), (2, 0)):
            edge = (keys[first], keys[second]) if keys[first] <= keys[second] else (keys[second], keys[first])
            counts[edge] += 1
    boundary = [edge for edge, count in counts.items() if count % 2 == 1]  # an interior edge is there twice
    rings = [_simplified(ring) for ring in _chain(boundary)]
    rings = [ring for ring in rings if len(ring) >= 3]
    if not rings:
        return None
    low_x = min(x for ring in rings for x, _ in ring)
    low_y = min(y for ring in rings for _, y in ring)
    shifted = tuple(tuple((round(x - low_x, 3), round(y - low_y, 3)) for x, y in ring) for ring in rings)
    size_x = max(x for ring in shifted for x, _ in ring)
    size_y = max(y for ring in shifted for _, y in ring)
    area = _area(shifted)
    if len(shifted) == 1 and len(shifted[0]) == 4 and area >= _RECTANGLE * size_x * size_y:
        return None
    return Outline(shifted, size_x, size_y, round(area, 3))


def _chain(edges: Sequence[tuple[tuple[int, int], tuple[int, int]]]) -> list[list[tuple[float, float]]]:
    """Edges joined into closed rings (millimeters)."""
    neighbors: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for first, second in edges:
        neighbors.setdefault(first, []).append(second)
        neighbors.setdefault(second, []).append(first)
    used: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    rings = []
    for start in sorted(neighbors):
        for first_step in sorted(neighbors[start]):
            if (min(start, first_step), max(start, first_step)) in used:
                continue
            ring = [start]
            previous, current = start, first_step
            used.add((min(previous, current), max(previous, current)))
            while current != start:
                ring.append(current)
                options = [
                    other
                    for other in sorted(neighbors[current])
                    if (min(current, other), max(current, other)) not in used
                ]
                if not options:
                    break
                previous, current = current, options[0]
                used.add((min(previous, current), max(previous, current)))
            if current == start:
                rings.append([(x * _GRID_MM, y * _GRID_MM) for x, y in ring])
    return rings


def _simplified(ring: Sequence[tuple[float, float]]) -> Ring:
    """The ring without points that lie on the line between their neighbors, within a tolerance (in
    passes that never remove two neighbors at once, so a smooth curve is not eaten away)."""
    points = list(ring)
    while len(points) > 3:
        count = len(points)
        remove: set[int] = set()
        for index in range(count):
            if (index - 1) % count in remove or (index == count - 1 and 0 in remove):
                continue
            if _distance_to_line(points[index], points[index - 1], points[(index + 1) % count]) <= _SIMPLIFY_MM:
                remove.add(index)
        if not remove or count - len(remove) < 3:
            break
        points = [point for index, point in enumerate(points) if index not in remove]
    return tuple(points)


def _distance_to_line(point: tuple[float, float], start: tuple[float, float], end: tuple[float, float]) -> float:
    length = math.dist(start, end)
    if length == 0:
        return math.dist(point, start)
    return abs((end[0] - start[0]) * (start[1] - point[1]) - (start[0] - point[0]) * (end[1] - start[1])) / length


def _ring_area(ring: Ring) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, (*ring[1:], ring[0]), strict=True))) / 2


def _inside(point: tuple[float, float], ring: Ring) -> bool:
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, (*ring[1:], ring[0]), strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _area(rings: Sequence[Ring]) -> float:
    """The area filled even-odd: a ring inside an odd number of others is a hole."""
    total = 0.0
    for index, ring in enumerate(rings):
        depth = sum(1 for other, outer in enumerate(rings) if other != index and _inside(ring[0], outer))
        total += _ring_area(ring) * (-1 if depth % 2 else 1)
    return total
