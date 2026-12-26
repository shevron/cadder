"""Whether a part's supports hold it: the rigid-body motions they leave free (a mechanism).

Each held point and direction is a constraint on the part's rigid-body motion (a translation
``t`` and a small rotation ``w`` about a reference point ``c``): the point ``p`` moves along the
direction ``d`` by ``d · t + ((p - c) × d) · w``. The supports hold the part when these rows have
full rank (6); the null space is the motion they leave free. The check runs on the part's surface
(its cleaned STL) before meshing, so a spec that would make CalculiX's system singular is named as
such instead of looking like a solver failure.

What counts as holding: a support along each axis it constrains, whether rigid, elastic (its
springs hold the part to the ground), push-only (once in contact) or with play; a radial support
along the radius through each point; a held rigid body at its reference along its held axes. A
screw's preloaded seat holds along its preload's axis only after the preload: the preload step,
with the seat free along it, is checked on its own. A bonded check is one body (its bonds hold).

Members that only press on each other (a :class:`~cadder.assembly.bonded.Contact`) are bodies of
their own, each with its own ``t`` and ``w``: a contact holds how one moves against the other along
the faces' normal, and a fastening that resists slip along the faces too.
"""

import dataclasses
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from cadder.assembly.bonded import Bond, Contact
from cadder.fem.ccx import local_axes
from cadder.fem.contact import project
from cadder.fem.stl import read_triangles
from cadder.part import FemSpec, RigidBody, Support, force_axis
from cadder.regions import Cylinder, Region

#: Singular values of the (row-normalized, length-scaled) constraint matrix below this share of
#: the largest one are free motions: far below a narrow support's, far above round-off.
RANK_TOL = 1e-5
#: A body takes part in a free motion of several when its share of it is more than this.
MOTION_TOL = 1e-4
#: Points of a support's surface sampled at most (evenly spread over it): enough to span it.
MAX_POINTS = 600
#: Subdivisions of an STL triangle's longest edge at most, when sampling it.
MAX_DIVISIONS = 200


@dataclass(frozen=True)
class Hold:
    """Points of the part held along directions (one row each), named by what holds them: held still,
    or, where a contact holds them, against the body ``against``."""

    name: str
    points: NDArray[np.float64]  #: n × 3
    directions: NDArray[np.float64]  #: n × 3, unit vectors
    body: int = 0  #: which of the bodies that move on their own the points are on
    against: int | None = None  #: the body they are held against (``None``: the ground)


@dataclass(frozen=True)
class Members:
    """The members of a check whose bodies can move on their own, as its contacts let them."""

    names: tuple[str, ...]
    groups: tuple[int, ...]  #: each member's body: members that a bond or a rigid body joins share one
    contacts: tuple[Contact, ...]

    @property
    def bodies(self) -> tuple[str, ...]:
        """The bodies' names, by number."""
        return tuple(
            "+".join(n for n, g in zip(self.names, self.groups, strict=True) if g == body)
            for body in range(max(self.groups) + 1)
        )


Surface = tuple[NDArray[np.float64], NDArray[np.int64]]  #: a surface's points, and triangles indexing them


def moving_members(
    names: Sequence[str],
    bonds: Sequence[Bond],
    contacts: Sequence[Contact],
    spec: FemSpec,
    surfaces: Sequence[Surface],
    spacing: float,
) -> Members | None:
    """The members (``names``, with their ``surfaces``) as the bodies they form once their bonds and
    the rigid bodies seated on several of them join them; ``None`` without contacts: one body."""
    if not contacts:
        return None
    group = list(range(len(names)))
    joined = [[names.index(b.first), names.index(b.second)] for b in bonds]
    for body in spec.rigid_bodies:
        joined.append(
            [i for i, s in enumerate(surfaces) if any(len(surface_points(seat, *s, spacing)) for seat in body.seats)]
        )
    for together in joined:
        merged = {group[i] for i in together}
        group = [min(merged) if g in merged else g for g in group]
    numbers = {g: i for i, g in enumerate(dict.fromkeys(group))}
    return Members(tuple(names), tuple(numbers[g] for g in group), tuple(contacts))


def _triangle_normals(corners: NDArray[np.float64]) -> NDArray[np.float64]:
    """The unit normals of triangles (triangles × 3 corners × 3)."""
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    return np.asarray(normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-300), dtype=np.float64)


def contact_holds(members: Members, surfaces: Sequence[Surface], spacing: float) -> list[Hold] | None:
    """How the contacts hold the members' bodies against each other: along the normal where their
    surfaces touch, and along the faces at a fastening that resists slip. ``None`` if the surfaces
    don't touch in a contact's region: the mesh will tell which."""
    holds = []
    for contact in members.contacts:
        one, other = members.names.index(contact.first), members.names.index(contact.second)
        points, normals = _touching(contact.region, surfaces[one], surfaces[other], spacing)
        if not len(points):
            return None
        name = f"contact {contact.first}-{contact.second}"
        bodies = members.groups[one], members.groups[other]
        kept = _spread(np.hstack([points, normals]))
        holds.append(Hold(name, kept[:, :3], kept[:, 3:], *bodies))
        for fastening in contact.fastenings:
            if fastening.slip_n_mm:
                patch, axes = _fastened_patch(fastening.region, points, normals)
                along = np.tile(axes, (len(patch), 1))
                holds.append(Hold(f"fastening {fastening.name}", np.repeat(patch, 2, axis=0), along, *bodies))
    return holds


def _touching(
    region: Region, surface: Surface, other: Surface, spacing: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Points of ``surface`` in ``region`` about ``spacing`` apart that lie on the ``other``
    surface, facing it, with their normals."""
    points, triangles = surface
    facets, own_normals = other[0][other[1]], _triangle_normals(points[triangles])
    facet_normals = _triangle_normals(facets)
    lower, upper = (np.array(bound) for bound in region.bounds())
    near = np.all((facets.max(axis=1) >= lower) & (facets.min(axis=1) <= upper), axis=1)
    found: list[NDArray[np.float64]] = []
    for normal in np.unique(own_normals.round(6), axis=0):  # the faces of each orientation together
        same = np.all(own_normals.round(6) == normal, axis=1)
        sampled = _spread(surface_points(region, points, triangles[same], spacing), 4 * MAX_POINTS)
        repeated = np.tile(normal, (len(sampled), 1))
        on, _ = project(sampled, repeated, facets[near], facet_normals[near])
        found.append(np.hstack([sampled, repeated])[on >= 0])
    every = np.concatenate(found)
    return every[:, :3], every[:, 3:]


def _fastened_patch(
    region: Region, points: NDArray[np.float64], normals: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The corners of a fastening's patch on the contact's plane (at the contact's point nearest to
    the middle of ``region``), and the two directions along it."""
    low, high = (np.array(bound) for bound in region.bounds())
    middle = (low + high) / 2
    nearest = int(((points - middle) ** 2).sum(axis=1).argmin())
    x, y, z = (float(c) for c in normals[nearest])
    axes = np.array(local_axes((x, y, z))[:2])
    center = middle - normals[nearest] * ((middle - points[nearest]) @ normals[nearest])
    reach = axes * (np.abs(axes) @ (high - low) / 2)[:, None]
    return np.array([center + i * reach[0] + j * reach[1] for i in (-1, 1) for j in (-1, 1)]), axes


def surface_points(
    region: Region, points: NDArray[np.float64], triangles: NDArray[np.int64], spacing: float
) -> NDArray[np.float64]:
    """Points of a surface (triangles indexing ``points``) about ``spacing`` apart that lie in
    ``region`` on faces passing its ``facing`` filter, as the mesh's faces on it would."""
    lower, upper = (np.array(bound) for bound in region.bounds())
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    near = np.all((corners.max(axis=1) >= lower - 1e-6) & (corners.min(axis=1) <= upper + 1e-6), axis=1)
    found = []
    for a, b, c in corners[np.flatnonzero(near & region.faces_toward(normals))]:
        longest = max(np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c))
        divisions = min(MAX_DIVISIONS, max(1, math.ceil(longest / spacing)))
        i, j = np.array([(i, j) for i in range(divisions + 1) for j in range(divisions + 1 - i)]).T / divisions
        grid = a + np.outer(i, b - a) + np.outer(j, c - a)
        found.append(grid[region.contains_points(grid)])
    return np.concatenate(found) if found else np.empty((0, 3))


def _spread(points: NDArray[np.float64], count: int = MAX_POINTS) -> NDArray[np.float64]:
    """At most ``count`` of ``points``, evenly spaced through them."""
    if len(points) <= count:
        return points
    spread: NDArray[np.float64] = points[np.linspace(0, len(points) - 1, count).round().astype(int)]
    return spread


def support_holds(support: Support, points: NDArray[np.float64], released: int | None = None) -> Hold:
    """The rows of a support on its surface ``points``: along its constrained axes (but
    ``released``), or along the radius through each point for a radial one."""
    if support.radial is not None:
        assert isinstance(support.region, Cylinder)
        axis = np.array(support.region.axis, dtype=float)
        relative = points - np.array(support.region.center)
        radial = relative - np.outer(relative @ axis, axis)
        lengths = np.linalg.norm(radial, axis=1)
        keep = lengths > 1e-9
        return Hold(support.name, points[keep], radial[keep] / lengths[keep, None])
    axes = [i for i in range(3) if support.constrain[i] and i != released]
    directions = np.eye(3)[axes]
    return Hold(support.name, np.repeat(points, len(axes), axis=0), np.tile(directions, (len(points), 1)))


def spec_holds(
    spec: FemSpec, surfaces: Sequence[Surface], spacing: float, members: Members | None = None
) -> dict[str, list[Hold]] | None:
    """The holds of a spec on its surfaces (points, triangles), by the step they hold in: its
    load cases (``""``) and, with a screw's preload, the preload alone (``"preload"``). ``None``
    if a support (or a contact of ``members``) covers no point of the surfaces: the mesh will tell which."""
    groups = np.zeros(len(surfaces), dtype=int) if members is None else np.array(members.groups)
    touching = [] if members is None else contact_holds(members, surfaces, spacing)
    if touching is None:
        return None
    sampled = []
    for support in spec.supports:
        found = [surface_points(support.region, points, triangles, spacing) for points, triangles in surfaces]
        if not any(len(points) for points in found):
            return None
        for body in np.unique(groups):
            covered = np.concatenate([f for f, group in zip(found, groups, strict=True) if group == body])
            if len(covered):
                sampled.append((support, _spread(covered), int(body)))
    bodies = [
        Hold(
            body.name,
            np.repeat([body.reference], sum(body.held), axis=0),
            np.eye(3)[list(body.held)],
            0 if members is None else _seated_on(body, surfaces, groups, spacing),
        )
        for body in spec.rigid_bodies
        if any(body.held)
    ]
    steps = {"": [dataclasses.replace(support_holds(s, p), body=b) for s, p, b in sampled] + bodies + touching}
    if any(s.preload is not None for s in spec.supports):
        loose = [
            dataclasses.replace(support_holds(s, p, None if s.preload is None else force_axis(s.preload)), body=b)
            for s, p, b in sampled
        ]
        steps["preload"] = loose + bodies + touching
    return steps


def _seated_on(body: RigidBody, surfaces: Sequence[Surface], groups: NDArray[np.int64], spacing: float) -> int:
    """The body (of ``groups``) that a rigid body's seats are on."""
    for surface, group in zip(surfaces, groups, strict=True):
        if any(len(surface_points(seat, *surface, spacing)) for seat in body.seats):
            return int(group)
    return 0


def _vector(values: NDArray[np.float64]) -> str:
    """A vector rounded for a message, e.g. ``(1, 0, 0)``."""
    return "(" + ", ".join(f"{round(float(v), 3) + 0.0:g}" for v in values) + ")"


def _direction(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """``values`` as a unit vector with its largest component positive."""
    unit = values / np.linalg.norm(values)
    return unit if unit[np.argmax(np.abs(unit))] > 0 else -unit


def _null_space(matrix: NDArray[np.float64], relative: bool = True) -> NDArray[np.float64]:
    """An orthonormal basis (columns) of the vectors ``matrix`` takes (nearly) to zero: below
    :data:`RANK_TOL` times its largest singular value, or times 1 if not ``relative``."""
    # A tall matrix (3 rows per held node, 6 columns) has a 6 x 6 right factor either way: the
    # full SVD would build a rows x rows left one (tens of GB for a big support).
    _, values, vt = np.linalg.svd(matrix, full_matrices=matrix.shape[0] < matrix.shape[1])
    largest = values[0] if relative and len(values) and values[0] > 0 else 1.0
    rank = int(np.sum(values > RANK_TOL * largest))
    basis: NDArray[np.float64] = vt[rank:].T
    return basis


def null_motions(holds: Sequence[Hold], bodies: int = 1) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
    """The rigid-body motions ``holds`` leave free, as an orthonormal basis (columns ``(t, w)``;
    none if they hold the part) about ``center`` with a length ``scale``: a point ``p`` then moves
    by ``t + w × (p - center) / scale``. With several ``bodies`` the columns hold each one's
    ``(t, w)`` in turn."""
    holds = [h for h in holds if len(h.points)]
    if not holds:
        return np.eye(6 * bodies), np.zeros(3), 1.0
    every = np.concatenate([h.points for h in holds])
    center = every.mean(axis=0)
    scale = max(float(np.sqrt(((every - center) ** 2).sum(axis=1).mean())), 1e-9)
    rows = []
    for hold in holds:
        arms = np.cross(hold.points - center, hold.directions) / scale
        row = np.zeros((len(hold.points), 6 * bodies))
        row[:, 6 * hold.body : 6 * hold.body + 6] = np.hstack([hold.directions, arms])
        if hold.against is not None:
            row[:, 6 * hold.against : 6 * hold.against + 6] -= np.hstack([hold.directions, arms])
        rows.append(row / math.sqrt(len(hold.points)))
    return _null_space(np.concatenate(rows)), center, scale


def free_motions(holds: Sequence[Hold]) -> list[str]:
    """The rigid-body motions ``holds`` leave free, described; empty if they hold the part."""
    holds = [h for h in holds if len(h.points)]
    if not holds:
        return ["move in any direction and turn about any axis"]
    free, center, scale = null_motions(holds)
    return _described(free, center, scale, holds)


def member_motions(holds: Sequence[Hold], bodies: Sequence[str]) -> list[str]:
    """The rigid-body motions ``holds`` leave each of the ``bodies`` free (alone, or with others),
    described: ``"board can slide along (1, 0, 0)"``; empty if they hold them all."""
    free, center, scale = null_motions(holds, len(bodies))
    described = []
    for index, name in enumerate(bodies):
        left, values, _ = np.linalg.svd(free[6 * index : 6 * index + 6], full_matrices=False)
        own = left[:, values > MOTION_TOL]
        if own.shape[1] == 6:
            described.append(f"{name} can move in any direction and turn about any axis")
        elif own.shape[1]:
            on = [h for h in holds if h.body == index and h.against is None and len(h.points)]
            described.append(f"{name} can {'; '.join(_described(own, center, scale, on))}")
    return described


def _described(
    free: NDArray[np.float64], center: NDArray[np.float64], scale: float, holds: Sequence[Hold]
) -> list[str]:
    """The motions ``free`` of one body (an orthonormal basis, see :func:`null_motions`), described."""
    if not free.shape[1]:
        return []
    sliding = _null_space(free[3:], relative=False)  # the free motions are unit vectors
    slides = free @ sliding
    turns = free @ _null_space(sliding.T, relative=False) if sliding.shape[1] else free
    described = _slides(slides[:3])
    if turns.shape[1] == 3 and not slides.shape[1]:
        return [_any_turn(turns[:3], turns[3:] / scale, center, scale, holds)]
    if turns.shape[1]:
        _, _, vt = np.linalg.svd(turns[3:], full_matrices=False)
        turns = turns @ vt.T
    for column in turns.T:
        described.append(_turn(column[:3], column[3:] / scale, center, slides[:3], scale, holds))
    return described


def _any_turn(
    translations: NDArray[np.float64],
    rotations: NDArray[np.float64],
    center: NDArray[np.float64],
    scale: float,
    holds: Sequence[Hold],
) -> str:
    """Three free rotations (columns) and no free translation: turning about a point (a ball
    joint), the point that none of them moves."""
    skew = np.concatenate([np.cross(np.eye(3), rotation) for rotation in rotations.T])
    arm = np.linalg.lstsq(skew, -translations.T.reshape(-1), rcond=None)[0]
    point = center + arm
    at = _names(holds, lambda points: np.linalg.norm(points - point, axis=1) <= 1e-3 * scale)
    return f"turn about any axis through {at or _vector(point)}"


def _slides(translations: NDArray[np.float64]) -> list[str]:
    """The free translations (columns), described."""
    count = translations.shape[1]
    if count == 1:
        return [f"slide along {_vector(_direction(translations[:, 0]))}"]
    if count == 2:
        return [f"slide in any direction across {_vector(_direction(np.cross(*translations.T)))}"]
    return ["move in any direction"] if count else []


def _turn(
    translation: NDArray[np.float64],
    rotation: NDArray[np.float64],
    center: NDArray[np.float64],
    slides: NDArray[np.float64],
    scale: float,
    holds: Sequence[Hold],
) -> str:
    """A free motion with a rotation, as the axis it turns about (and how far it slides along it)."""
    axis = _direction(rotation)
    translation = translation - slides @ (slides.T @ translation)
    squared = float(rotation @ rotation)
    through = center + np.cross(rotation, translation) / squared
    pitch = float(rotation @ translation) / squared
    across = slides - np.outer(axis, axis @ slides)
    text = f"turn about {_vector(axis)}"
    if np.linalg.matrix_rank(across, tol=RANK_TOL) < 2:
        on_axis = _names(holds, partial(_on_axis, through=through, axis=axis, scale=scale))
        text = f"turn about the axis along {_vector(axis)} through {on_axis or _vector(through)}"
    if abs(pitch) > RANK_TOL * scale:
        text += f" while sliding along it ({pitch:.3g} mm per radian)"
    return text


def _names(holds: Sequence[Hold], near: Callable[[NDArray[np.float64]], NDArray[np.bool_]]) -> str:
    """The names of the holds whose points are all ``near``, e.g. ``pin and roller``."""
    return " and ".join(dict.fromkeys(h.name for h in holds if bool(np.all(near(h.points)))))


def _on_axis(
    points: NDArray[np.float64], through: NDArray[np.float64], axis: NDArray[np.float64], scale: float
) -> NDArray[np.bool_]:
    """Which of ``points`` lie on the axis."""
    relative = points - through
    off = relative - np.outer(relative @ axis, axis)
    on: NDArray[np.bool_] = np.linalg.norm(off, axis=1) <= 1e-3 * scale
    return on


def mechanism(spec: FemSpec, stls: Sequence[Path], spacing: float, members: Members | None = None) -> str | None:
    """What the spec's supports leave the part (or bonded check) on the surfaces of ``stls`` (STL
    paths) free to do, as the end of an error message; ``None`` if they hold it (or a support
    covers nothing, which the mesh reports). ``members`` that only press on each other must each be
    held, by supports or through the contacts."""
    steps = spec_holds(spec, [read_triangles(path) for path in stls], spacing, members)
    if steps is None:
        return None
    for step, holds in steps.items():
        motions = free_motions(holds) if members is None else member_motions(holds, members.bodies)
        if motions:
            when = " under the screws' preload alone (their seats free along the screw)" if step else ""
            if members is not None:
                return f"its supports, contacts and fastenings leave members free to move{when}: {'; '.join(motions)}"
            return f"its supports leave it free to move{when}: it can {'; '.join(motions)}"
    return None
