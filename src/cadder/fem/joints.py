"""Turning the joints of a FEM specification into supports, on the surface of the part, before it is meshed."""

import dataclasses
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from cadder.handles import Handle
from cadder.hardware import ISO_4762
from cadder.joints import AnyJoint, Glued, Handles, Pinned, Resting, Screwed, axis_normal
from cadder.part import FemSpec, Support
from cadder.regions import Box, Cylinder, clamp_zone
from cadder.types import Axes, Vec3

#: A surface's points, and its triangles as indices into them.
Surface = tuple[NDArray[np.float64], NDArray[np.int64]]

#: How far (mm) a face may be from its handle's plane, and how far (as a cosine) it may lean from it.
PLANE_TOL, FLAT = 0.05, math.cos(math.radians(1))
#: Half the height (mm) of the regions on a flat face, and how far (degrees) the faces in them may lean: a mesher may
#: move the surface a little, and a chamfer beside the face is not part of it.
HALF_HEIGHT, FACING_TOL_DEG = 0.3, 15.0
#: The least share of the ring under a screw's head (or a washer) that must lie on the part. The rest is for the
#: corners that the facets of a round hole cut off.
MIN_SEAT_SHARE = 0.95
#: Angles and radii at which a ring on a face is sampled.
RING_ANGLES, RING_RADII = 72, 60
#: A hole's wall: how far (mm) its corners may be from round, how far its region reaches either side of it, and how far
#: it stops short of the hole's ends.
ROUND_TOL, WALL_REACH, WALL_SHORT = 0.02, 0.5, 0.1
#: The diameter of a hole as a share of the size of its pin: outside this it is another wall on the same axis.
PIN_SIZES = (0.8, 1.35)


@dataclass(frozen=True)
class Clamp:
    """What holds a screwed joint against slipping."""

    normal: Vec3  #: the face's, out of the part
    base: str  #: the support that is its base
    across: tuple[str, ...]  #: the supports that hold it along the face
    screws: tuple[Vec3, ...]  #: where each screw's axis meets the face
    #: for each screw, the mean radius at which the friction round it acts against turning on it
    radii: tuple[float, ...]


@dataclass(frozen=True)
class PlacedJoint:
    """A joint and the supports it stands for on a part."""

    joint: AnyJoint
    supports: tuple[Support, ...]
    made_of: str  #: what was measured on the part to make them
    clamp: Clamp | None = None


@dataclass(frozen=True)
class Ring:
    """What of a disk on a face is material."""

    hole_radius: float  #: where the material begins (0: at the middle, there is no hole)
    share: float  #: of the area beyond the hole


def place_joints(spec: FemSpec, handles: Handles, surface_of: Callable[[str], Surface]) -> tuple[PlacedJoint, ...]:
    """The joints of ``spec`` on the surfaces that ``surface_of`` gives for a handle's name, both in the
    spec's frame. Raises :class:`~cadder.joints.JointError` if one doesn't fit."""
    placed = tuple(_Placing(joint, handles, surface_of).placed() for joint in spec.joints)
    names = [s.name for s in (*spec.supports, *(s for joint in placed for s in joint.supports))]
    for joint in placed:
        for support in joint.supports:
            if names.count(support.name) > 1:
                raise joint.joint.error(f"another support is called {support.name} too: rename it")
    return placed


def with_supports(spec: FemSpec, placed: tuple[PlacedJoint, ...]) -> FemSpec:
    """``spec`` with the supports of its ``placed`` joints after its own."""
    return dataclasses.replace(spec, supports=(*spec.supports, *(s for joint in placed for s in joint.supports)))


class _Placing:
    """Makes the supports of one joint."""

    def __init__(self, joint: AnyJoint, handles: Handles, surface_of: Callable[[str], Surface]) -> None:
        joint.check(handles)
        self.joint = joint
        self.handles = handles
        self.surface_of = surface_of

    def placed(self) -> PlacedJoint:
        """The joint with its supports."""
        match self.joint:
            case Screwed() as joint:
                return self._screwed(joint)
            case Resting(face=face, within=within):
                base, area = self._base(face, within)
                return PlacedJoint(self.joint, (base,), f"its base is {area}")
            case Glued(face=face, within=within):
                region, area = self._face(face, within)
                support = Support(self._name("face"), region, self._words("glued down"))
                return PlacedJoint(self.joint, (support,), f"held in every direction on {area}")
            case Pinned() as joint:
                return self._pinned(joint)

    def _name(self, role: str) -> str:
        return f"{self.joint.label}/{role}"

    def _words(self, text: str) -> str:
        return f"{text} ({self.joint.description})" if self.joint.description else text

    def _single(self, name: str) -> tuple[Handle, Vec3]:
        """The one handle called ``name``, and its normal."""
        handle = self.handles[name][0]
        return handle, self._normal(handle)

    def _normal(self, handle: Handle) -> Vec3:
        normal = axis_normal(handle)
        assert normal is not None  # checked with the handles
        return normal

    def _numbered(self, name: str) -> list[tuple[str, Handle]]:
        """The handles called ``name``, a group's as ``name[0]``, ``name[1]``, ..."""
        group = self.handles[name]
        return [(name if len(group) == 1 else f"{name}[{i}]", handle) for i, handle in enumerate(group)]

    def _flat_face(self, name: str, handle: Handle) -> NDArray[np.float64]:
        """The corners of the surface's triangles in the plane of ``handle`` that face its way (n × 3 × 3)."""
        corners, normals = _triangles(self.surface_of(name))
        normal = np.array(self._normal(handle))
        offsets = np.abs((corners - np.array(handle.origin)) @ normal).max(axis=1)
        found: NDArray[np.float64] = corners[(normals @ normal >= FLAT) & (offsets <= PLANE_TOL)]
        if not len(found):
            raise self.joint.error(
                f"the part has no face in the plane of handle {name}, which is at {_point(handle.origin)} and points "
                f"along {_point(self._normal(handle))}"
            )
        return found

    def _face(self, name: str, within: Box | None) -> tuple[Box, str]:
        """The region of the face at the handle ``name`` (inside ``within``), and its size in words."""
        handle, normal = self._single(name)
        corners = self._flat_face(name, handle).reshape(-1, 3)
        low, high = corners.min(axis=0), corners.max(axis=0)
        across = [i for i in range(3) if not normal[i]]
        along = _axis(normal)
        if within is not None:
            limits = np.array(within.lo), np.array(within.hi)
            low[across], high[across] = np.maximum(low, limits[0])[across], np.minimum(high, limits[1])[across]
            if (low >= high)[across].any() or not limits[0][along] <= handle.origin[along] <= limits[1][along]:
                raise self.joint.error(f"its box `within` holds nothing of face {name}")
        size = " × ".join(f"{high[i] - low[i]:.4g}" for i in across)
        margin = 0.0 if within is not None else HALF_HEIGHT
        low[across] -= margin
        high[across] += margin
        low[along], high[along] = handle.origin[along] - HALF_HEIGHT, handle.origin[along] + HALF_HEIGHT
        return Box(_vec(low), _vec(high), normal, FACING_TOL_DEG), f"all of face {name} inside {size} mm"

    def _base(self, name: str, within: Box | None) -> tuple[Support, str]:
        """The base under the face ``name``, which only pushes, and its size in words."""
        region, area = self._face(name, within)
        _, normal = self._single(name)
        up = _flipped(normal)
        words = self._words("rests on its base, which only pushes")
        return Support(self._name("base"), region, words, _axes(normal), pushes=up), area

    def _screwed(self, joint: Screwed) -> PlacedJoint:
        """The base, and for each screw its head's seat and the friction round it."""
        base, area = self._base(joint.face, joint.within)
        face, down = self._single(joint.face)
        surface = self._flat_face(joint.face, face)
        supports, points, radii, seats = [base], [], [], []
        for group in joint.screws:
            for name, seat in self._numbered(group):
                head_dia = self._head_dia(joint, name, seat)
                ring = self._seat(group, name, seat, head_dia)
                grip = math.sumprod(np.subtract(face.origin, seat.origin), down)
                if grip <= 0:
                    raise joint.error(f"screw {name}: its head is not on the far side of face {joint.face}")
                x, y, z = (
                    f if d else s for f, s, d in zip(face.origin, seat.origin, down, strict=True)
                )  # where the screw meets the face
                assert seat.size is not None
                zone = clamp_zone((x, y, z), down, head_dia, grip, seat.size)
                self._through(joint, name, surface, (x, y, z), zone, base.region)
                head = Cylinder(
                    seat.origin,
                    zone.axis,
                    head_dia / 2,
                    HALF_HEIGHT,
                    seat.size / 2,
                    self._normal(seat),
                    FACING_TOL_DEG,
                )
                px, py, pz = (joint.preload_n * c + 0.0 for c in down)
                supports += [
                    Support(
                        self._name(f"{name} head"),
                        head,
                        f"the head of screw {name}: {joint.preload_n:g} N, then held where it settled",
                        preload=(px, py, pz),
                    ),
                    Support(
                        self._name(f"{name} friction"),
                        dataclasses.replace(zone, facing_tol_deg=FACING_TOL_DEG),
                        f"friction round screw {name}, along the face only",
                        constrain=_across(down),
                    ),
                ]
                points.append((x, y, z))
                radii.append(friction_radius(zone.radius, ring.hole_radius))
                seats.append(f"{name} (M{seat.size:g}, Ø{head_dia:g} mm head, {grip:.3g} mm through the part)")
        across = tuple(s.name for s in supports[1:])
        clamp = Clamp(down, base.name, across, tuple(points), tuple(radii))
        return PlacedJoint(joint, tuple(supports), f"its base is {area}; screws {', '.join(seats)}", clamp)

    def _head_dia(self, joint: Screwed, name: str, seat: Handle) -> float:
        """The diameter under the head of the screw ``name``."""
        if joint.head_dia is not None:
            return joint.head_dia
        assert seat.size is not None
        if seat.size not in ISO_4762:
            raise joint.error(f"screw {name}: cadder knows no ISO 4762 head for size {seat.size:g}: give head_dia")
        return ISO_4762[seat.size].head_dia

    def _seat(self, group: str, name: str, seat: Handle, head_dia: float) -> Ring:
        """The ring under the head of the screw ``name`` (of the handles ``group``), which must be on the part."""
        ring = ring_on(self._flat_face(group, seat), seat.origin, self._normal(seat), head_dia / 2)
        where = f"screw {name} at {_point(seat.origin)}"
        if ring is None:
            raise self.joint.error(f"{where}: nothing of its Ø{head_dia:g} mm head lies on the part")
        if not ring.hole_radius:
            raise self.joint.error(f"{where}: the part has no hole there")
        assert seat.size is not None
        if 2 * ring.hole_radius < 0.97 * seat.size:
            raise self.joint.error(
                f"{where}: its hole is {2 * ring.hole_radius:.3g} mm wide, too narrow for a screw of {seat.size:g} mm"
            )
        if ring.share < MIN_SEAT_SHARE:
            raise self.joint.error(
                f"{where}: no room for its head: only {ring.share:.0%} of the ring under Ø{head_dia:g} mm lies on the "
                "part. It runs over an edge, a wall or a slot"
            )
        return ring

    def _through(
        self,
        joint: Screwed,
        name: str,
        surface: NDArray[np.float64],
        point: Vec3,
        zone: Cylinder,
        base: Box | Cylinder,
    ) -> None:
        """The hole of the screw ``name`` must come out in the face, at ``point``."""
        ring = ring_on(surface, point, self._normal(self.handles[joint.face][0]), zone.radius)
        if ring is None or not base.contains(point):
            raise joint.error(
                f"screw {name}: its hole is not in face {joint.face}: it meets its plane at {_point(point)}"
            )
        if not ring.hole_radius:
            raise joint.error(f"screw {name}: its hole doesn't come through face {joint.face} at {_point(point)}")

    def _pinned(self, joint: Pinned) -> PlacedJoint:
        """The pin in each hole, and the shoulder that holds the part along it."""
        supports, made = [], []
        for name, handle in self._numbered(joint.at):
            inward = handle.kind in ("shaft", "shaft_end")
            wall, start, end = self._wall(name, joint.at, handle, inward)
            normal = self._normal(handle)
            axis = _flipped(normal) if min(normal) < 0 else normal
            middle = np.array(handle.origin) - np.array(normal) * (start + end) / 2
            region = Cylinder(
                _vec(middle),
                axis,
                wall + WALL_REACH,
                (end - start) / 2 - WALL_SHORT,
                max(wall - WALL_REACH, 0.0),
            )
            words = "the hole it turns in" if inward else "the pin it turns on"
            supports.append(
                Support(
                    self._name(f"{name} {'bore' if inward else 'pin'}"),
                    region,
                    self._words(f"{words}, without friction"),
                    radial="inward" if inward else "outward",
                )
            )
            made.append(f"{name} (Ø{2 * wall:.3g} × {end - start:.3g} mm)")
            if joint.shoulder_dia is not None:
                supports.append(self._shoulder(joint.at, name, handle, joint.shoulder_dia))
        return PlacedJoint(joint, tuple(supports), f"the walls of {', '.join(made)}")

    def _shoulder(self, group: str, name: str, handle: Handle, dia: float) -> Support:
        """The ring that holds the part along the pin, at the handle."""
        normal = self._normal(handle)
        ring = ring_on(self._flat_face(group, handle), handle.origin, normal, dia / 2)
        if ring is None or ring.share < MIN_SEAT_SHARE:
            share = 0.0 if ring is None else ring.share
            raise self.joint.error(
                f"no room for a shoulder of Ø{dia:g} mm at {name}: only {share:.0%} of its ring lies on the part"
            )
        axis = _flipped(normal) if min(normal) < 0 else normal
        region = Cylinder(handle.origin, axis, dia / 2, HALF_HEIGHT, 0.97 * ring.hole_radius, normal, FACING_TOL_DEG)
        return Support(self._name(f"{name} shoulder"), region, "held along the pin only", _axes(normal))

    def _wall(self, name: str, group: str, handle: Handle, outside: bool) -> tuple[float, float, float]:
        """The round wall about the axis of ``handle`` nearest to it, facing the axis (away from it with ``outside``):
        its radius, and how far into the part it starts and ends."""
        corners, normals = _triangles(self.surface_of(group))
        normal = np.array(self._normal(handle))
        relative = corners - np.array(handle.origin)
        depth = -(relative @ normal)
        radial = relative + depth[..., None] * normal
        radius = np.linalg.norm(radial, axis=2)
        middle = radial.mean(axis=1)
        outward = np.einsum("ij,ij->i", normals, middle) > 0
        round_wall = (np.ptp(radius, axis=1) <= ROUND_TOL) & (np.abs(normals @ normal) < 0.02) & (outward == outside)
        if handle.size is not None:
            low, high = (share * handle.size / 2 for share in PIN_SIZES)
            round_wall &= (radius.mean(axis=1) >= low) & (radius.mean(axis=1) <= high)
        found = []
        for value in np.unique(radius[round_wall].mean(axis=1).round(1)):
            own = round_wall & (np.abs(radius.mean(axis=1) - value) <= 0.05 + ROUND_TOL)
            found += [
                (max(start, -end, 0.0), float(radius[own].mean()), start, end)
                for start, end in _stretches(depth[own].min(axis=1), depth[own].max(axis=1))
            ]
        found = [wall for wall in found if wall[3] - wall[2] > 4 * WALL_SHORT]
        if not found:
            size = "" if handle.size is None else f" of about Ø{handle.size:g} mm"
            raise self.joint.error(f"no round {'pin' if outside else 'hole'}{size} about the axis of handle {name}")
        _, wall, start, end = min(found)
        return wall, start, end


def friction_radius(outer: float, inner: float) -> float:
    """The radius at which the friction of an evenly pressed ring acts against turning it."""
    return 2 / 3 * (outer**3 - inner**3) / (outer**2 - inner**2)


def ring_on(corners: NDArray[np.float64], center: Vec3, normal: Vec3, radius: float) -> Ring | None:
    """What of the disk of ``radius`` round ``center`` is covered by a flat face, given as the ``corners`` of its
    triangles; ``None`` if nothing is."""
    across = [i for i in range(3) if not normal[i]]
    flat = corners[:, :, across] - np.array(center)[across]
    near = np.all((flat.max(axis=1) >= -radius) & (flat.min(axis=1) <= radius), axis=1)
    angles = np.linspace(0, 2 * math.pi, RING_ANGLES, endpoint=False) + 0.01
    radii = np.linspace(0, radius, RING_RADII, endpoint=False) + radius / RING_RADII / 2
    points = np.stack([np.outer(radii, np.cos(angles)), np.outer(radii, np.sin(angles))], axis=-1)
    covered = _inside(points.reshape(-1, 2), flat[near]).reshape(RING_RADII, RING_ANGLES)
    if not covered.any():
        return None
    first = int(np.argmax(covered.any(axis=1)))
    weights = np.repeat(radii[first:, None], RING_ANGLES, axis=1)
    share = float((weights * covered[first:]).sum() / weights.sum())
    return Ring(0.0 if first == 0 else float(radii[first]), share)


def _inside(points: NDArray[np.float64], triangles: NDArray[np.float64]) -> NDArray[np.bool_]:
    """Which of the plane's ``points`` (n × 2) lie in one of the ``triangles`` (m × 3 × 2)."""
    found = np.zeros(len(points), dtype=bool)
    for a, b, c in triangles:
        sides = [
            (q[0] - p[0]) * (points[:, 1] - p[1]) - (q[1] - p[1]) * (points[:, 0] - p[0])
            for p, q in ((a, b), (b, c), (c, a))
        ]
        found |= np.all([s >= 0 for s in sides], axis=0) | np.all([s <= 0 for s in sides], axis=0)
    return found


def _stretches(starts: NDArray[np.float64], ends: NDArray[np.float64]) -> list[tuple[float, float]]:
    """The intervals from ``starts`` to ``ends`` joined where they touch."""
    joined: list[tuple[float, float]] = []
    for start, end in sorted(zip(starts.tolist(), ends.tolist(), strict=True)):
        if joined and start <= joined[-1][1] + 0.01:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def _triangles(surface: Surface) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The corners (n × 3 × 3) and unit normals of a surface's triangles."""
    points, triangles = surface
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    return corners, normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-300)


def member_surfaces(surfaces: Mapping[str, Surface]) -> Callable[[str], Surface]:
    """The surface a handle of a bonded check is on, by the member in its name (``"<member>/<handle>"``); with one
    surface, that one."""
    only = next(iter(surfaces.values())) if len(surfaces) == 1 else None
    return lambda name: surfaces[name.partition("/")[0]] if only is None else only


def _axis(normal: Vec3) -> int:
    """The axis (0, 1, 2) of an axis direction."""
    return next(i for i in range(3) if normal[i])


def _axes(normal: Vec3) -> Axes:
    """Held along ``normal`` only."""
    return bool(normal[0]), bool(normal[1]), bool(normal[2])


def _across(normal: Vec3) -> Axes:
    """Held across ``normal`` only."""
    return not normal[0], not normal[1], not normal[2]


def _flipped(normal: Vec3) -> Vec3:
    return -normal[0] + 0.0, -normal[1] + 0.0, -normal[2] + 0.0


def _vec(values: NDArray[np.float64]) -> Vec3:
    return float(values[0]), float(values[1]), float(values[2])


def _point(values: Vec3) -> str:
    return f"({', '.join(f'{c:.4g}' for c in values)})"
