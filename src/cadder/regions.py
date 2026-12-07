"""Regions of a part, used to place loads, supports and displacement limits.

A region is a geometric selector in the part's analysis frame (``Part.frame``). Loads and
supports act on the **surface faces** whose centroid lies in the region (and, if ``facing`` is
set, whose outward normal points within ``facing_tol_deg`` of that direction). Displacement
limits look at the **mesh nodes** inside the region.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from pythonscad import cube, cylinder

from cadder.geometry import FN_HOLE
from cadder.types import Vec3

if TYPE_CHECKING:
    from pythonscad import Solid

_AXES: dict[Vec3, tuple[float, float, float]] = {
    (1.0, 0.0, 0.0): (0, 90, 0),
    (0.0, 1.0, 0.0): (-90, 0, 0),
    (0.0, 0.0, 1.0): (0, 0, 0),
}


def _unit(v: Sequence[float]) -> Vec3:
    """``v`` scaled to length 1."""
    n = math.sqrt(sum(c * c for c in v))
    if n == 0:
        raise ValueError("zero-length direction")
    return v[0] / n, v[1] / n, v[2] / n


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    """Dot product."""
    return sum(x * y for x, y in zip(a, b, strict=True))


def _faces_toward(facing: Vec3 | None, tol_deg: float, normal: Sequence[float] | None) -> bool:
    """Whether a face normal passes a region's ``facing`` filter."""
    if facing is None or normal is None:
        return True
    return _dot(_unit(normal), _unit(facing)) >= math.cos(math.radians(tol_deg))


def _faces_toward_all(facing: Vec3 | None, tol_deg: float, normals: NDArray[np.float64]) -> NDArray[np.bool_]:
    """Which rows of ``normals`` pass a region's ``facing`` filter."""
    if facing is None:
        return np.ones(len(normals), dtype=bool)
    lengths = np.linalg.norm(normals, axis=1)
    cosines = normals @ np.array(_unit(facing)) / np.where(lengths > 0, lengths, 1.0)
    passing: NDArray[np.bool_] = (cosines >= math.cos(math.radians(tol_deg))) & (lengths > 0)
    return passing


@dataclass(frozen=True)
class Box:
    """An axis-aligned box from ``lo`` to ``hi`` (mm)."""

    lo: Vec3
    hi: Vec3
    facing: Vec3 | None = None  #: only faces whose outward normal points this way
    facing_tol_deg: float = 45.0

    def contains(self, p: Sequence[float]) -> bool:
        """Whether point ``p`` lies in the box."""
        return all(self.lo[i] <= p[i] <= self.hi[i] for i in range(3))

    def contains_points(self, points: NDArray[np.float64]) -> NDArray[np.bool_]:
        """Which rows of ``points`` (n × 3) lie in the box."""
        inside: NDArray[np.bool_] = np.all((points >= np.array(self.lo)) & (points <= np.array(self.hi)), axis=1)
        return inside

    def faces_toward(self, normals: NDArray[np.float64]) -> NDArray[np.bool_]:
        """Which rows of ``normals`` (n × 3) pass the ``facing`` filter."""
        return _faces_toward_all(self.facing, self.facing_tol_deg, normals)

    def matches(self, centroid: Sequence[float], normal: Sequence[float] | None = None) -> bool:
        """Whether a face with this centroid and outward normal belongs to the region."""
        return self.contains(centroid) and _faces_toward(self.facing, self.facing_tol_deg, normal)

    def bounds(self) -> tuple[Vec3, Vec3]:
        """Axis-aligned bounding box of the region."""
        return self.lo, self.hi

    @property
    def center(self) -> Vec3:
        """The middle of the box."""
        return (
            (self.lo[0] + self.hi[0]) / 2,
            (self.lo[1] + self.hi[1]) / 2,
            (self.lo[2] + self.hi[2]) / 2,
        )

    def solid(self) -> Solid:
        """The region as a solid, for checking that it touches the part."""
        size = [self.hi[i] - self.lo[i] for i in range(3)]
        return cube(size).translate(list(self.lo))

    def placed(self, placement: Placement) -> Box:
        """The box moved from a part-local frame into the part's frame."""
        facing = None if self.facing is None else placement.vector(self.facing)
        a, b = placement.point(self.lo), placement.point(self.hi)
        low = (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]))
        high = (max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]))
        return Box(low, high, facing, self.facing_tol_deg)


@dataclass(frozen=True)
class Cylinder:
    """A cylinder or ring (``inner_radius`` > 0) about ``axis`` through ``center`` (mm)."""

    center: Vec3
    axis: Vec3  #: x, y or z unit vector
    radius: float
    half_length: float
    inner_radius: float = 0.0
    facing: Vec3 | None = None
    facing_tol_deg: float = 45.0

    def __post_init__(self) -> None:
        """Check the axis and radii."""
        if self.axis not in _AXES:
            raise ValueError(f"axis must be (1, 0, 0), (0, 1, 0) or (0, 0, 1), got {self.axis}")
        if not 0 <= self.inner_radius < self.radius or self.half_length <= 0:
            raise ValueError("need 0 <= inner_radius < radius and half_length > 0")

    def contains(self, p: Sequence[float]) -> bool:
        """Whether point ``p`` lies in the cylinder (or ring)."""
        rel = [p[i] - self.center[i] for i in range(3)]
        along = _dot(rel, self.axis)
        radial = math.sqrt(max(0.0, _dot(rel, rel) - along * along))
        return abs(along) <= self.half_length and self.inner_radius <= radial <= self.radius

    def contains_points(self, points: NDArray[np.float64]) -> NDArray[np.bool_]:
        """Which rows of ``points`` (n × 3) lie in the cylinder (or ring)."""
        relative = points - np.array(self.center)
        along = relative @ np.array(self.axis)
        radial = np.sqrt(np.maximum(0.0, np.einsum("ij,ij->i", relative, relative) - along * along))
        inside: NDArray[np.bool_] = (
            (np.abs(along) <= self.half_length) & (self.inner_radius <= radial) & (radial <= self.radius)
        )
        return inside

    def distance_points(self, points: NDArray[np.float64]) -> NDArray[np.float64]:
        """Distance of each row of ``points`` (n × 3) from the cylinder (or ring): to its nearest
        surface, curved or flat end, and 0 inside it."""
        relative = points - np.array(self.center)
        along = relative @ np.array(self.axis)
        radial = np.sqrt(np.maximum(0.0, np.einsum("ij,ij->i", relative, relative) - along * along))
        across = np.maximum(np.maximum(radial - self.radius, self.inner_radius - radial), 0.0)
        beyond = np.maximum(np.abs(along) - self.half_length, 0.0)
        distance: NDArray[np.float64] = np.hypot(across, beyond)
        return distance

    def faces_toward(self, normals: NDArray[np.float64]) -> NDArray[np.bool_]:
        """Which rows of ``normals`` (n × 3) pass the ``facing`` filter."""
        return _faces_toward_all(self.facing, self.facing_tol_deg, normals)

    def matches(self, centroid: Sequence[float], normal: Sequence[float] | None = None) -> bool:
        """Whether a face with this centroid and outward normal belongs to the region."""
        return self.contains(centroid) and _faces_toward(self.facing, self.facing_tol_deg, normal)

    def bounds(self) -> tuple[Vec3, Vec3]:
        """Axis-aligned bounding box of the region."""
        reach = [self.half_length if self.axis[i] else self.radius for i in range(3)]
        low = (self.center[0] - reach[0], self.center[1] - reach[1], self.center[2] - reach[2])
        high = (self.center[0] + reach[0], self.center[1] + reach[1], self.center[2] + reach[2])
        return low, high

    def solid(self) -> Solid:
        """The region as a solid, for checking that it touches the part."""
        length = 2 * self.half_length
        body = cylinder(d=2 * self.radius, h=length, fn=FN_HOLE)
        if self.inner_radius > 0:
            body = body - cylinder(d=2 * self.inner_radius, h=length + 2, fn=FN_HOLE).translate([0, 0, -1])
        return body.translate([0, 0, -self.half_length]).rotate(list(_AXES[self.axis])).translate(list(self.center))

    def placed(self, placement: Placement) -> Cylinder:
        """The cylinder moved from a part-local frame into the part's frame."""
        facing = None if self.facing is None else placement.vector(self.facing)
        axis = placement.vector(self.axis)
        return Cylinder(
            placement.point(self.center),
            (abs(round(axis[0])) * 1.0, abs(round(axis[1])) * 1.0, abs(round(axis[2])) * 1.0),
            self.radius,
            self.half_length,
            self.inner_radius,
            facing,
            self.facing_tol_deg,
        )


Region = Box | Cylinder


def select_faces(region: Region, points: Sequence[Sequence[float]], faces: Sequence[Sequence[int]]) -> list[int]:
    """Indices of the mesh faces that belong to ``region`` (centroid and normal tests)."""
    selected = []
    for index, face in enumerate(faces):
        corners = [points[v] for v in face]
        centroid = [sum(c[i] for c in corners) / len(corners) for i in range(3)]
        normal = _newell(corners)
        if region.matches(centroid, normal):
            selected.append(index)
    return selected


def _newell(corners: Sequence[Sequence[float]]) -> list[float] | None:
    """Normal of a planar polygon (Newell's method); ``None`` if it has no area."""
    n = [0.0, 0.0, 0.0]
    for (x1, y1, z1), (x2, y2, z2) in zip(corners, [*corners[1:], corners[0]], strict=True):
        n[0] += (y1 - y2) * (z1 + z2)
        n[1] += (z1 - z2) * (x1 + x2)
        n[2] += (x1 - x2) * (y1 + y2)
    return n if any(n) else None


@dataclass(frozen=True)
class Placement:
    """Where a part-local frame sits in the part's frame: quarter turns about z, then a shift.

    Lets one description (the tensioner's) serve parts that mount it in different directions.
    """

    quarter_turns: int = 0
    offset: Vec3 = (0.0, 0.0, 0.0)

    def vector(self, v: Sequence[float]) -> Vec3:
        """A direction or free vector (no shift)."""
        x, y, z = v
        for _ in range(self.quarter_turns % 4):
            x, y = -y, x
        return x, y, z

    def point(self, p: Sequence[float]) -> Vec3:
        """A position."""
        x, y, z = self.vector(p)
        return x + self.offset[0], y + self.offset[1], z + self.offset[2]

    def region(self, region: Region) -> Region:
        """The region in the part's frame."""
        return region.placed(self)


#: DESIGN: radius of the friction zone around a clamping screw (about twice the head diameter):
#: the foot's underside there is taken as bonded to what it is clamped on.
BOND_RADIUS = 8.0


def bond_zone(centre: Vec3, radius: float = BOND_RADIUS) -> Cylinder:
    """The underside of a foot (facing down) within ``radius`` of a clamping screw at ``centre``
    (x, y and the z of the underside)."""
    return Cylinder(centre, (0, 0, 1), radius, 0.3, facing=(0, 0, -1))


#: ASSUMED: half-angle of the pressure cone under a screw head (VDI 2230 gives about 25-35° for a
#: joint of one material): the clamped area widens by this from the head through the clamped plate.
CLAMP_CONE_DEG = 30.0


def clamp_zone(centre: Vec3, normal: Vec3, head_dia: float, grip: float, hole_dia: float) -> Cylinder:
    """The area of a face that a screw clamps to what it holds: a ring at ``centre`` on the face
    (outward ``normal``, an axis direction), from the hole out to where the pressure cone under
    the head (``head_dia``, through ``grip`` mm of the part) meets the face."""
    radius = head_dia / 2 + grip * math.tan(math.radians(CLAMP_CONE_DEG))
    axis = (abs(normal[0]), abs(normal[1]), abs(normal[2]))
    return Cylinder(centre, axis, radius, 0.3, inner_radius=hole_dia / 2, facing=normal)
