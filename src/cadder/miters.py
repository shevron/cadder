"""The miters at the ends of a bar: how far each end face leans from a square cut.

A bar piece's ends are planes. :func:`end_miters` finds each end's plane in the part's mesh (the
faces that look along the bar's axis, in the zone near the end) and gives its angle from the square
cut and the side it leans to, so a cut plan can say "set the saw to 45°" and draw the angled end.
Pure numpy: the geometry comes in as a mesh (points, triangles).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
import numpy.typing as npt

#: an end that leans less than this from square counts as square (degrees)
TOLERANCE_DEG = 0.5
#: faces whose normal points along the axis by less than this are not an end face
_MIN_FACING = 0.2


@dataclass(frozen=True)
class Miter:
    """An end face's lean: ``angle_deg`` from the square cut (0: square), and ``side``: the sign of
    the transverse direction (``plane``) its outward normal leans to (+1 or -1; 0 if square), in
    the part's own frame, so the long point of the end is on the other side."""

    angle_deg: float = 0.0
    side: int = 0
    #: the axis (0, 1 or 2) it leans along, in the part's frame (-1: square)
    plane: int = -1
    #: how far the long point juts out beyond the short point along the bar: the section's extent
    #: across the lean times the tangent of the angle (mm)
    setback_mm: float = 0.0

    @property
    def mitered(self) -> bool:
        """The end is cut at an angle."""
        return self.angle_deg > 0


NO_MITER = Miter()


def end_miters(points: npt.ArrayLike, triangles: npt.ArrayLike, axis: int) -> tuple[Miter, Miter]:
    """The miters of a bar along ``axis`` (0, 1 or 2): its low end and its high end, from its mesh."""
    vertices = np.asarray(points, dtype=float)
    faces = np.asarray(triangles, dtype=np.int64)
    if len(faces) == 0:
        return NO_MITER, NO_MITER
    corners = vertices[faces]
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    twice_area = np.linalg.norm(cross, axis=1)
    keep = twice_area > 1e-12
    normals = cross[keep] / twice_area[keep][:, None]
    areas = twice_area[keep] / 2
    centers = corners[keep].mean(axis=1)
    low, high = float(vertices[:, axis].min()), float(vertices[:, axis].max())
    others = [other for other in range(3) if other != axis]
    section = float((vertices.max(axis=0) - vertices.min(axis=0))[others].max())
    reach = min(0.5 * (high - low), 3 * section)  # an end face lies within this of its end
    extents = vertices.max(axis=0) - vertices.min(axis=0)
    return (
        _end(normals, areas, centers, axis, low, reach, -1, extents),
        _end(normals, areas, centers, axis, high, reach, +1, extents),
    )


def _end(
    normals: npt.NDArray[np.float64],
    areas: npt.NDArray[np.float64],
    centers: npt.NDArray[np.float64],
    axis: int,
    edge: float,
    reach: float,
    direction: int,
    extents: npt.NDArray[np.float64],
) -> Miter:
    """The miter of the end at ``edge`` (``direction`` -1: the low end, +1: the high one)."""
    facing = normals[:, axis] * direction
    near = (facing > _MIN_FACING) & (np.abs(centers[:, axis] - edge) <= reach)
    if not near.any():
        return NO_MITER
    chosen = normals[near]
    weights = areas[near]
    planes: dict[tuple[int, ...], npt.NDArray[np.float64]] = {}  # per plane: the area-weighted sum of normals
    areas_by_plane: dict[tuple[int, ...], float] = {}
    for normal, weight in zip(chosen, weights, strict=True):  # the plane with the most area is the end
        key = tuple(round(100 * component) for component in normal)
        planes[key] = planes.get(key, np.zeros(3)) + normal * weight
        areas_by_plane[key] = areas_by_plane.get(key, 0.0) + float(weight)
    best = max(areas_by_plane, key=lambda key: areas_by_plane[key])
    normal = planes[best] / np.linalg.norm(planes[best])
    angle = math.degrees(math.acos(min(1.0, float(normal[axis] * direction))))
    if angle < TOLERANCE_DEG:
        return NO_MITER
    others = [other for other in range(3) if other != axis]
    transverse = normal[others]
    lean = int(np.argmax(np.abs(transverse)))
    plane = others[lean]
    setback = float(extents[plane]) * math.tan(math.radians(angle))
    return Miter(round(angle, 2), 1 if transverse[lean] > 0 else -1, plane, round(setback, 3))


def describe(start: Miter, end: Miter) -> str:
    """``"45°/45°"``; ``""`` if both ends are square."""
    if not (start.mitered or end.mitered):
        return ""
    return f"{start.angle_deg:g}°/{end.angle_deg:g}°"


def kerf_at(kerf_mm: float, angles: Sequence[float]) -> float:
    """The kerf along the bar of a cut at the steepest of ``angles`` (degrees): the blade's width
    over the cosine of the angle (a blade at 45° takes 1.41 times as much of the bar's length)."""
    steepest = min(max(angles, default=0.0), 80.0)
    return kerf_mm / math.cos(math.radians(steepest))


def joint_saving(end: Miter, start: Miter) -> float:
    """The length of bar saved (mm) when a piece ending in ``end`` is followed by one starting in
    ``start`` and the two share a single cut: their faces must be parallel, which is the same angle
    in the same plane leaning opposite ways. 0 if they cannot. The wedge of one is the other's
    point, so the second piece starts that much earlier."""
    if not (end.mitered and start.mitered) or end.plane != start.plane or end.side != -start.side:
        return 0.0
    if abs(end.angle_deg - start.angle_deg) > TOLERANCE_DEG:
        return 0.0
    return min(end.setback_mm, start.setback_mm)


def orientations(start: Miter, end: Miter) -> list[tuple[str, Miter, Miter]]:
    """The ways a plain piece can lie in the bar, with its ends as they then are: as modeled; turned
    half a turn about the bar's axis (``flipped``: each end leans the other way); turned end for end
    about the axis it leans along (``reversed``); and both. Valid for a section that looks the same
    after a half turn about the bar's axis (a rectangular or round tube, a flat bar)."""

    def lean(miter: Miter, side: int) -> Miter:
        return replace(miter, side=side * miter.side)

    found = [
        ("", start, end),
        ("flipped", lean(start, -1), lean(end, -1)),
        ("reversed", end, start),
        ("reversed and flipped", lean(end, -1), lean(start, -1)),
    ]
    unique: dict[tuple[Miter, Miter], str] = {}
    for name, first, second in found:
        unique.setdefault((first, second), name)  # the first of identical ones is the least turned
    return [(name, first, second) for (first, second), name in unique.items()]
