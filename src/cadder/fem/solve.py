"""Solving the load cases of a part (or of joined parts) on one mesh: scaling proportional cases, in parallel, and
finding where push-only supports and members that press on each other stay in contact."""

import dataclasses
import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from cadder.fem import applied, pool
from cadder.fem.ccx import (
    DEFAULT_SOLVER,
    Body,
    BondTie,
    ContactJoint,
    Failure,
    Gap,
    Results,
    RigidTie,
    SolveError,
    SolverCrashError,
    SolverTimeoutError,
    Supports,
    run_ccx,
    spring_axes,
    springs,
    with_gap_forces,
    with_spring_reactions,
    write_input,
)
from cadder.fem.contact import fastening_forces, map_gaps, usable_joints
from cadder.fem.memory import solve_memory_gb
from cadder.fem.mesh import Mesh, TriFace
from cadder.fem.mobility import Hold, free_motions, member_motions, null_motions
from cadder.part import FemSpec, LoadCase, force_axis, push_axis
from cadder.types import Vec3

#: Cores CalculiX may use in total (the performance cores of a laptop).
MAX_THREADS = 8
#: Solves a load case may take to find where its push-only supports stay in contact.
MAX_CONTACT_SOLVES = 40
#: A push-only face is released when it pulls more than this share of the largest face force, and
#: taken back when it moves into its base by more than this share of the largest movement.
PULL_TOL, PRESS_TOL = 1e-3, 1e-3
#: A load drives a free motion when its work along it is more than this share of the whole load's size.
DRIVE_TOL = 1e-6
#: Longest wait (s) on the load cases solving in parallel before an interrupt (Ctrl-C) is seen.
WAIT_SLICE_S = 0.5
Forces = dict[int, Vec3]


class ContactSearchError(SolveError):
    """The search for what stays in contact in a load case found no stable state."""

    kind = Failure.NOT_CONVERGED

    def __init__(self, case: str, what: str) -> None:
        """The contact of ``what`` in the load case ``case``."""
        super().__init__(f"{case}: no stable contact of {what} in {MAX_CONTACT_SOLVES} solves")
        self.case = case


@dataclass(frozen=True)
class Touching:
    """What is in contact: the supports, push-only ones with the nodes that touch, and the contacts
    between members, with the gaps that are closed."""

    supports: tuple[Supports, ...]
    joints: tuple[ContactJoint, ...] = ()

    @property
    def searched(self) -> bool:
        """Some contact is found by solving again."""
        return bool(self.joints) or any(s.push_only for s in self.supports)

    @property
    def nodes(self) -> int:
        """How many nodes are in contact."""
        return sum(len(s.nodes) for s in self.supports if s.push_only) + sum(len(j.closed) for j in self.joints)

    def changed(self, other: Touching) -> int:
        """How many nodes are in contact in only one of the two."""
        return sum(len(a.nodes ^ b.nodes) for a, b in zip(self.supports, other.supports, strict=True)) + sum(
            len(a.closed ^ b.closed) for a, b in zip(self.joints, other.joints, strict=True)
        )


@dataclass(frozen=True)
class Groups:
    """The bodies that can move on their own, by name, and which one each node is on (0 if not in
    ``of``): one, unless contacts join members."""

    names: tuple[str, ...] = ("part",)
    of: Mapping[int, int] = dataclasses.field(default_factory=dict)


def body_groups(mesh: Mesh, bodies: Sequence[Body], ties: Sequence[RigidTie]) -> Groups:
    """The groups of ``bodies``, with the nodes of each and the reference and rotation nodes of the
    rigid ``ties`` on it."""
    if not any(b.group for b in bodies):
        return Groups()
    of = {n: b.group for b in bodies for i in b.elements for n in mesh.tets[i]}
    for tie in ties:
        of[tie.reference_node] = of[tie.rotation_node] = of[next(iter(tie.nodes))]
    names = ["+".join(b.name for b in bodies if b.group == g) for g in range(max(b.group for b in bodies) + 1)]
    return Groups(tuple(names), of)


def _stop_all[T](futures: Sequence[Future[T]], stop: threading.Event) -> None:
    """Stop the running solves (``stop``) and drop the ones still waiting for a turn."""
    stop.set()
    for future in futures:
        future.cancel()


@dataclass(frozen=True)
class FixedEdge:
    """The edge of a bond beside which strength is judged from a fixed distance, on one mesh."""

    members: tuple[str, str]
    distance: float  #: mm (:attr:`cadder.assembly.bonded.Bond.judged_from_mm`)
    outline: frozenset[int]
    size: float  #: the element size asked for beside it
    measured: float  #: the mean edge of the elements' faces beside it, of the member where it is larger


@dataclass
class Solved:
    """Results of every load case on one mesh."""

    mesh: Mesh
    results: dict[str, Results]
    forces: dict[str, Forces]
    #: the nodal forces of each case's body load (its acceleration; empty without one)
    body_forces: dict[str, Forces]
    solves: int  #: how many CalculiX runs it took (proportional cases are scaled, not run)
    ties: list[RigidTie]  #: the part's rigid bodies on this mesh
    #: the supports as each case ended: push-only ones keep only the nodes in contact
    supports: dict[str, list[Supports]]
    notes: list[str]  #: how much of each push-only support stayed in contact, per case
    #: each body's mesh, numbered as in ``mesh`` (one, the whole mesh, for a single part)
    views: list[Mesh] = dataclasses.field(default_factory=list)
    #: the glued faces of each bond, its first member's and its second's, by label
    #: (``"bond <first>-<second>"``, numbered where several have that name)
    bonded: dict[str, tuple[list[TriFace], list[TriFace]]] = dataclasses.field(default_factory=dict)
    #: how many nodes tie each bond, by the same label
    tied_nodes: dict[str, int] = dataclasses.field(default_factory=dict)
    #: how many flat elements were taken off the glued faces (see :func:`cadder.fem.contact.flat_elements`)
    flat_elements: int = 0
    #: the bonds beside which strength is judged from a fixed distance, by the same label
    fixed_edges: dict[str, FixedEdge] = dataclasses.field(default_factory=dict)
    #: the supports as applied, before any contact was found: each one's whole region
    regions: list[Supports] = dataclasses.field(default_factory=list)
    #: the contact as the screws' preloads alone left it (``None``: no preload)
    settled: Touching | None = None
    slowest_cpu_s: float = 0.0  #: CPU seconds of the slowest CalculiX run on this mesh
    #: the contacts between members as each case ended
    joints: dict[str, tuple[ContactJoint, ...]] = dataclasses.field(default_factory=dict)
    #: the faces of each contact, its first member's and its second's, by label
    #: (``"contact <first>-<second>"``, numbered where several have that name)
    touching: dict[str, tuple[list[TriFace], list[TriFace]]] = dataclasses.field(default_factory=dict)

    def touched(self, case: str) -> Touching:
        """What was in contact as ``case`` ended."""
        return Touching(tuple(self.supports[case]), self.joints.get(case, ()))


def proportional(base: Forces, other: Forces, tol: float = 1e-6) -> float | None:
    """The factor ``k`` with ``other = k * base`` for every nodal force, or ``None``."""
    if base.keys() != other.keys() or not base:
        return None
    node = max(base, key=lambda n: sum(c * c for c in base[n]))
    axis = max(range(3), key=lambda i: abs(base[node][i]))
    k = other[node][axis] / base[node][axis]
    scale = max(abs(c) for f in base.values() for c in f) * max(abs(k), 1.0)
    for n, f in base.items():
        if any(abs(other[n][i] - k * f[i]) > tol * scale for i in range(3)):
            return None
    return k


def held_along(support: Supports, supports: Sequence[Supports]) -> set[int]:
    """The nodes the other, fixed ``supports`` hold along the push-only ``support``'s axis (none
    for a radial support: its nodes are none of another support's)."""
    if support.radial is not None:
        return set()
    axis = push_axis(support.pushes) if support.pushes is not None else None
    assert axis is not None
    return {n for other in supports if not other.push_only and other.constrain[axis] for n in other.nodes}


def push_directions(mesh: Mesh, support: Supports) -> dict[int, Vec3]:
    """The direction a push-only ``support`` pushes the part at each of its nodes: its axis, or
    the radius through the node."""
    if support.radial is not None:
        return {n: support.radial.push(mesh.nodes[n]) for n in support.nodes}
    assert support.pushes is not None
    return dict.fromkeys(support.nodes, support.pushes)


def _along(vector: Sequence[float], direction: Sequence[float]) -> float:
    """The component of ``vector`` along the unit ``direction``."""
    return vector[0] * direction[0] + vector[1] * direction[1] + vector[2] * direction[2]


def _largest_move(support: Supports, results: Results) -> float:
    """The largest movement of any node along a push-only support's axis (a radial one's: in any
    direction)."""
    moves = results.displacement.values()
    if support.radial is not None:
        return max((float(np.linalg.norm(u)) for u in moves), default=0.0)
    axis = push_axis(support.pushes) if support.pushes is not None else None
    assert axis is not None
    return max((abs(u[axis]) for u in moves), default=0.0)


def update_contact(
    mesh: Mesh, supports: Sequence[Supports], active: Sequence[Supports], results: Results
) -> list[Supports]:
    """The supports for the next solve: each push-only support (of ``supports``, as solved in
    ``active``) drops the boundary faces it pulls and takes back those pressed into its base (past
    its clearance, if it has play), each along the direction it pushes there (see :func:`push_directions`).
    Contact is judged per face (the net force on its nodes, each node's force shared among its
    faces in contact), not per node: under an even pressure a quadratic face's corner and
    mid-edge nodes carry forces of opposite sign. A face with some nodes that another support holds
    is judged by the others (see :meth:`~cadder.fem.ccx.Supports.own_nodes`). The reactions in
    ``results`` must be whole: with the loads that act on the nodes in contact themselves (see
    :func:`~cadder.fem.applied.with_held_loads`). Equal to ``active`` once contact is found."""
    updated = []
    for support, current in zip(supports, active, strict=True):
        if not support.push_only:
            updated.append(current)
            continue
        toward = push_directions(mesh, support)
        held = held_along(support, supports)
        faces = [own for f in mesh.faces if (own := support.own_nodes(f))]
        touching = [f for f in faces if current.nodes.issuperset(f)]
        shares = Counter(n for face in touching for n in face)
        push = {
            face: sum(
                _along(results.reaction.get(n, (0.0, 0.0, 0.0)), toward[n]) / shares[n] for n in face if n not in held
            )
            for face in touching
        }
        largest_push = max((abs(v) for v in push.values()), default=0.0)
        largest_move = _largest_move(support, results)
        kept = [face for face in touching if push[face] > PULL_TOL * largest_push]
        # pressed into its base: moved toward it past the support's play
        pressed = [
            face
            for face in faces
            if face not in push
            and sum(_along(results.displacement[n], toward[n]) for n in face) / len(face)
            < -support.clearance - PRESS_TOL * largest_move
        ]
        nodes = {n for face in kept + pressed for n in face} | (current.nodes & held)
        if support.clearance or support.stiffness:  # the nodes a fixed support holds stay its alone
            nodes -= held
        updated.append(dataclasses.replace(current, nodes=frozenset(nodes)))
    return updated


def update_joints(joints: Sequence[ContactJoint], results: Results) -> list[ContactJoint]:
    """The contacts between members for the next solve: each gap that would pull is opened, and each
    that overlaps is closed. A gap's force is on a mid-edge node, so an even pressure gives every
    one a force of the same sign and each is judged alone. A rigid fastening's gaps stay as they are."""
    if not joints:
        return []
    push: dict[int, float] = {}
    for joint in joints:
        searched = joint.closed - joint.bound
        for gap in joint.gaps:
            if gap.node in searched:  # an elastic contact's own force, without a fastening's pull
                own = -joint.stiffness * gap.area * results.tie_motion[gap.gap_node][0]
                push[gap.node] = own if joint.stiffness else results.reaction[gap.gap_node][0]
    largest_push = max((abs(f) for f in push.values()), default=0.0)
    largest_move = max((float(np.linalg.norm(u)) for u in results.displacement.values()), default=0.0)
    updated = []
    for joint in joints:
        bound = joint.bound
        nodes = {n for n in joint.closed if n in bound or push[n] > PULL_TOL * largest_push}
        nodes |= {
            g.node
            for g in joint.gaps
            if g.node not in joint.closed and results.tie_motion[g.gap_node][0] < -PRESS_TOL * largest_move
        }
        updated.append(dataclasses.replace(joint, closed=frozenset(nodes)))
    return updated


def holds(
    mesh: Mesh,
    supports: Sequence[Supports],
    ties: Sequence[RigidTie] = (),
    joints: Sequence[ContactJoint] = (),
    groups: Groups = Groups(),
) -> list[Hold]:
    """What holds the part in the deck of ``supports`` and ``ties``: each node along the axes it
    is held rigidly, each spring's node along its axis, a radial support's along its radius; and
    each gap of ``joints`` that is closed or sprung, one body against the other."""
    rigid = applied.held_axes([s for s in supports if s.radial is None], ties, springs=False)
    points = {**mesh.nodes, **{t.reference_node: t.point for t in ties}}
    axes: list[Vec3] = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    rows = [(n, points[n], axes[i]) for n, held in rigid.items() for i in range(3) if held[i]]
    for support in supports:
        if support.radial is not None:
            rows += [(n, mesh.nodes[n], support.radial.push(mesh.nodes[n])) for n in support.nodes]
    if any(spring_axes(s) for s in supports):
        rows += [(s.node, mesh.nodes[s.node], axes[s.axis]) for s in springs(mesh, supports)]
    found = []
    for body in range(len(groups.names)):
        own = [(p, d) for n, p, d in rows if groups.of.get(n, 0) == body]
        if own:
            found.append(Hold("supports", np.array([p for p, _ in own]), np.array([d for _, d in own]), body))
    for joint in joints:
        by_node = {g.gap_node: g for g in joint.gaps}
        shut = joint.shut
        fixed = [(g, 0) for g in joint.gaps if g.node in shut]
        held = fixed + [(by_node[s.node], s.axis) for s in joint.springs()]
        for sides in dict.fromkeys(_sides(g, groups) for g, _ in held):
            own = [(mesh.nodes[g.node], g.axes[axis]) for g, axis in held if _sides(g, groups) == sides]
            found.append(Hold(joint.name, np.array([p for p, _ in own]), np.array([d for _, d in own]), *sides))
    return found


def _sides(gap: Gap, groups: Groups) -> tuple[int, int]:
    """The bodies on the two sides of a gap: its node's, and the other member's."""
    return groups.of.get(gap.node, 0), groups.of.get(gap.opposite[0][0], 0)


def held_without_contact(
    mesh: Mesh,
    supports: Sequence[Supports],
    ties: Sequence[RigidTie] = (),
    joints: Sequence[ContactJoint] = (),
    groups: Groups = Groups(),
) -> bool:
    """Whether the supports that are not push-only, and the fastenings of contacts, hold every body
    still on their own (no rigid motion is left free), so the contacts may start open."""
    fixed = [s for s in supports if not s.push_only]
    held = holds(mesh, fixed, ties, [opened(j) for j in joints], groups)
    return not null_motions(held, len(groups.names))[0].shape[1]


def opened(joint: ContactJoint) -> ContactJoint:
    """``joint`` with every gap open but those a rigid fastening holds."""
    return dataclasses.replace(joint, closed=joint.bound)


def hold_part(
    name: str,
    mesh: Mesh,
    whole: Touching,
    active: Touching,
    ties: Sequence[RigidTie],
    load: Forces,
    groups: Groups = Groups(),
) -> Touching:
    """``active`` with enough of the push-only supports and of the contacts between members (of
    ``whole``, all they can touch) in contact to hold every body. A state that leaves one free to
    move must not be solved: CalculiX need not notice the singular system, and returns movements set
    by round-off. So contact is taken on the faces the ``load`` (of case ``name``: nodal forces, the
    ties' couples included) drives a body into; where it drives it neither way, on the faces of one
    side. Raises :class:`~cadder.fem.applied.SpecError` if nothing that pushes resists."""
    positions = {**mesh.nodes, **{t.reference_node: t.point for t in ties}}
    couples = {t.rotation_node for t in ties}
    bodies = len(groups.names)
    while True:
        held = holds(mesh, active.supports, ties, active.joints, groups)
        free, center, scale = null_motions(held, bodies)
        if not free.shape[1]:
            return active
        work = np.zeros((bodies, 6))  # the load's work along a unit shift and turn of each body
        size = 0.0
        for n, f in load.items():
            body = groups.of.get(n, 0)
            if n in couples:
                work[body, 3:] += np.array(f) / scale
                size += float(np.linalg.norm(f)) / scale
            else:
                work[body, :3] += f
                work[body, 3:] += np.cross(np.array(positions[n]) - center, f) / scale
                size += float(np.linalg.norm(f))
        drive = free @ (free.T @ work.reshape(-1))
        if np.linalg.norm(drive) > DRIVE_TOL * size:
            motions = [drive]
        else:  # nothing moves it along the free motions: rest it against one side
            first = free[:, 0] * np.sign(free[np.argmax(np.abs(free[:, 0])), 0])
            motions = [first, -first]
        for motion in motions:
            moves = RigidMoves(mesh, motion.reshape(bodies, 6), center, scale, groups)
            resisting = Touching(
                tuple(
                    _take_contact(mesh, s, a, whole.supports, moves)
                    for s, a in zip(whole.supports, active.supports, strict=True)
                ),
                tuple(_close_gaps(joint, moves) for joint in active.joints),
            )
            if resisting != active:
                active = resisting
                break
        else:
            if bodies > 1:
                left = "; ".join(member_motions(held, groups.names))
                raise applied.SpecError(
                    f"{name}: nothing holds a member against the loads: {left}, and no push-only support or "
                    "contact resists"
                )
            left = "; ".join(free_motions(held))
            raise applied.SpecError(
                f"{name}: nothing holds the part against its loads: it can {left}, and no push-only support resists"
            )


@dataclass(frozen=True)
class RigidMoves:
    """How the nodes move when each body moves rigidly by its row of ``motion`` (see
    :func:`~cadder.fem.mobility.null_motions`)."""

    mesh: Mesh
    motion: NDArray[np.float64]  #: bodies × 6
    center: NDArray[np.float64]
    scale: float
    groups: Groups

    def of(self, nodes: Sequence[int]) -> NDArray[np.float64]:
        """The movements of ``nodes`` (nodes × 3)."""
        own = self.motion[[self.groups.of.get(n, 0) for n in nodes]]
        arms = np.array([self.mesh.nodes[n] for n in nodes]) - self.center
        return np.asarray(own[:, :3] + np.cross(own[:, 3:], arms) / self.scale, dtype=np.float64)


def _close_gaps(joint: ContactJoint, moves: RigidMoves) -> ContactJoint:
    """``joint`` with the gaps that the rigid ``moves`` would close taken into contact."""
    nodes = [g.node for g in joint.gaps]
    own = moves.of(nodes)
    other = np.zeros_like(own)
    for k in range(max(len(g.opposite) for g in joint.gaps)):
        behind = [g.opposite[k] if k < len(g.opposite) else (g.opposite[0][0], 0.0) for g in joint.gaps]
        other += moves.of([n for n, _ in behind]) * np.array([[w] for _, w in behind])
    opening = ((own - other) * np.array([g.axes[0] for g in joint.gaps])).sum(axis=1)
    least = DRIVE_TOL * float(np.linalg.norm(moves.motion))
    closing = {n for n, move in zip(nodes, opening, strict=True) if move < -least}
    return dataclasses.replace(joint, closed=joint.closed | closing)


def _take_contact(
    mesh: Mesh,
    support: Supports,
    current: Supports,
    supports: Sequence[Supports],
    rigid: RigidMoves,
) -> Supports:
    """``current`` with the faces of the push-only ``support`` that the ``rigid`` moves take into
    their base taken into contact."""
    if not support.push_only or not support.nodes:
        return current
    toward = push_directions(mesh, support)
    nodes = sorted(support.nodes)
    moves = rigid.of(nodes)
    into = {n: -_along(move, toward[n]) for n, move in zip(nodes, moves, strict=True)}
    least = DRIVE_TOL * float(np.linalg.norm(moves, axis=1).max())
    taken = {
        n
        for f in mesh.faces
        if (own := support.own_nodes(f)) and sum(into[n] for n in own) / len(own) > least
        for n in own
    }
    if support.clearance or support.stiffness:  # as in update_contact
        taken -= held_along(support, supports)
    return dataclasses.replace(current, nodes=current.nodes | taken)


def map_contact(
    coarse: Mesh, regions: Sequence[Supports], contact: Sequence[Supports], fine: Mesh, supports: Sequence[Supports]
) -> list[Supports]:
    """The contact found on the ``coarse`` mesh (its supports' whole ``regions``, and ``contact``
    as a case ended), carried over to the same ``supports`` on the ``fine`` mesh: each face of a
    push-only support's region is in contact if the nearest face of the coarse region was. A
    start for the fine mesh's contact search, which still settles it."""
    mapped = []
    for region, touching, support in zip(regions, contact, supports, strict=True):
        if not support.push_only:
            mapped.append(support)
            continue
        coarse_faces = [f for f in coarse.faces if region.own_nodes(f)]
        fine_faces = [f for f in fine.faces if support.own_nodes(f)]
        nodes: set[int] = set()
        if coarse_faces and fine_faces:
            active = np.array([bool(touching.own_nodes(f)) for f in coarse_faces])
            centroids = np.array([f.centroid for f in coarse_faces])
            nearest = _nearest(np.array([f.centroid for f in fine_faces]), centroids)
            nodes = {
                n for face, on in zip(fine_faces, active[nearest], strict=True) if on for n in support.own_nodes(face)
            }
        held = held_along(support, supports)
        nodes |= support.nodes & held
        if support.clearance or support.stiffness:  # as in update_contact
            nodes -= held
        mapped.append(dataclasses.replace(support, nodes=frozenset(nodes)))
    return mapped


def _nearest(points: NDArray[np.float64], to: NDArray[np.float64], chunk: int = 1024) -> NDArray[np.intp]:
    """For each of ``points``, the index of the nearest of ``to``."""
    return np.concatenate(
        [
            np.argmin(((points[i : i + chunk, None, :] - to[None, :, :]) ** 2).sum(axis=2), axis=1)
            for i in range(0, len(points), chunk)
        ]
    )


def _solve_case(
    name: str,
    mesh: Mesh,
    bodies: Sequence[Body],
    whole: Touching,
    ties: Sequence[RigidTie],
    forces: Mapping[str, Forces],
    accelerations: Mapping[str, Vec3 | None],
    solver: str,
    inp_stem: Path,
    threads: int,
    log: Callable[[str], None],
    start: Touching | None = None,
    bonds: Sequence[BondTie] = (),
    limit_s: float | None = None,
    stop: threading.Event | None = None,
) -> tuple[Results, Touching, int, float]:
    """Write and solve one load case (its input file is ``<inp_stem>_<name>.inp``), again until
    its push-only supports hold only nodes in contact, and its members' contacts neither pull nor
    overlap (of ``whole``, all that can touch; from what touches in ``start``, if given: a contact
    found before), each run within ``limit_s`` CPU seconds and stopped when ``stop`` is set; the
    results, what is in contact, the number of solves and the CPU seconds of the slowest."""
    inp = inp_stem.with_name(f"{inp_stem.name}_{name}.inp")
    supports = whole.supports
    groups = body_groups(mesh, bodies, ties)
    active, joints = list(supports), whole.joints
    if start is not None:
        active = [
            s if not s.push_only else dataclasses.replace(s, nodes=b.nodes)
            for s, b in zip(supports, start.supports, strict=True)
        ]
        joints = start.joints
    elif held_without_contact(mesh, supports, ties, whole.joints, groups):
        joints = tuple(opened(j) for j in whole.joints)
        # start out of contact: a face is taken back where the part presses into its base. Starting
        # in contact everywhere would peel a lifted part off its base a row of faces per solve.
        active = [
            s
            if not s.push_only
            else dataclasses.replace(s, nodes=frozenset() if s.stiffness else s.nodes & held_along(s, supports))
            for s in supports
        ]
    if start is None:
        # a support with play starts off the part, whatever the others do: in contact, its nodes
        # would be put its whole play away from where they are
        active = [dataclasses.replace(s, nodes=frozenset()) if s.clearance else s for s in active]
    load = dict(forces[name])
    acceleration = accelerations[name]
    if acceleration is not None:
        for n, f in applied.body_forces(mesh, bodies, acceleration).items():
            old = load.get(n, (0.0, 0.0, 0.0))
            load[n] = (old[0] + f[0], old[1] + f[1], old[2] + f[2])
    held = partial(hold_part, name, mesh, whole, ties=ties, load=load, groups=groups)
    now = held(Touching(tuple(active), joints))
    seen: list[Touching] = []
    changes: list[int] = []  # for each state in ``seen``, the nodes its own solve would change
    settle_on: Touching | None = None  # a cycle's state, solved once more and kept
    slowest = 0.0
    for solves in range(1, MAX_CONTACT_SOLVES + 1):
        write_input(
            inp, mesh, bodies, now.supports, forces[name], accelerations[name], solver, ties, bonds, now.joints
        )
        log(
            f"    solving {name} on {len(mesh.tets)} tets ({threads} threads)"
            + (f", contact pass {solves}" if solves > 1 else "")
        )
        began = time.monotonic()
        try:
            results = with_spring_reactions(run_ccx(inp, threads, limit_s, stop), mesh, now.supports)
        except SolverTimeoutError as exc:
            stopped = exc.on_pass(solves)
            stopped.case = name
            raise stopped from exc
        except SolveError as exc:
            exc.case = name
            raise
        results = with_gap_forces(results, now.supports, now.joints, load)
        results = applied.with_held_loads(results, now.supports, ties, load)
        slowest = max(slowest, results.cpu_s)
        took = f"{time.monotonic() - began:.0f} s, {results.cpu_s:.0f} CPU s"
        if settle_on is not None:
            return results, now, solves, slowest
        updated = held(
            Touching(
                tuple(update_contact(mesh, supports, now.supports, results)),
                tuple(update_joints(now.joints, results)),
            )
        )
        changed = now.changed(updated)
        if whole.searched:
            log(f"    {name} pass {solves}: {changed} push-only nodes changed, {updated.nodes} in contact ({took})")
        else:
            log(f"    {name}: solved ({took})")
        if updated == now:
            return results, now, solves, slowest
        seen.append(now)
        changes.append(changed)
        if updated in seen:
            # the contact cycles (on a coarse mesh a face pulls when held and sinks into its base when
            # let go): keep the cycle's state its own solve contradicts least. Neither the largest nor
            # the smallest contact is safe: holding too much clamps the part, too little frees it.
            first = seen.index(updated)
            best = min(range(first, len(seen)), key=lambda i: changes[i])
            log(
                f"    {name}: the contact cycles between {len(seen) - first} states; keeping the one"
                f" closest to settled ({changes[best]} nodes off)"
            )
            if best == len(seen) - 1:
                return results, now, solves, slowest
            settle_on = updated = seen[best]
        now = updated
    what = "the push-only supports" + (" and the members" if whole.joints else "")
    raise ContactSearchError(name, what)


def solve_cases(
    spec: FemSpec,
    mesh: Mesh,
    bodies: Sequence[Body],
    work: Path,
    tag: str,
    log: Callable[[str], None],
    solver: str = DEFAULT_SOLVER,
    bonds: Sequence[BondTie] = (),
    seed: Solved | None = None,
    limit_s: float | None = None,
    cases: Sequence[LoadCase] | None = None,
    joints: Sequence[ContactJoint] = (),
) -> Solved:
    """Solve the load cases of ``spec`` (only ``cases``, if given) on ``mesh``, made of ``bodies``
    tied by ``bonds`` and pressing on each other at ``joints``, each CalculiX run within ``limit_s``
    CPU seconds (``None``: no limit); the contact search (of the push-only supports and the joints)
    starts from where it ended on ``seed`` (a coarser mesh of the same subject), if given. When a
    load case fails, those solved beside it are stopped."""
    cases = spec.load_cases if cases is None else cases
    supports = applied.support_nodes(mesh, spec.supports)
    # a glued face is inside the joint: a support region reaching it doesn't hold it (CalculiX
    # would leave the bond's forces on such a node out of the reactions)
    glued = frozenset().union(*(b.glued for b in bonds))
    supports = [dataclasses.replace(s, nodes=s.nodes - glued) for s in supports]
    ties = applied.rigid_ties(mesh, spec.rigid_bodies)
    # a node on a rigid body's seats moves with the body: a support region reaching it doesn't
    # hold it (CalculiX can't do both)
    tied = frozenset().union(*(t.nodes for t in ties))
    supports = [dataclasses.replace(s, nodes=s.nodes - tied) for s in supports]
    # a radial support's nodes take cylindrical axes: a node another support holds stays that one's
    supports = [
        s if s.radial is None else dataclasses.replace(s, nodes=s.nodes - others, shared=s.nodes & others)
        for s in supports
        for others in [frozenset().union(*(o.nodes for o in supports if o is not s))]
    ]
    # a node held by a support or a rigid body is not tied as well (CalculiX can't do both)
    held = set().union(*(s.nodes for s in supports), *(t.nodes for t in ties))
    bonds = [b.without(held) for b in bonds]
    joints = usable_joints(joints, supports, ties, bonds)
    whole = Touching(tuple(supports), tuple(joints))
    forces: dict[str, Forces] = {}
    body: dict[str, Forces] = {}
    accelerations: dict[str, Vec3 | None] = {}
    for case in cases:
        f, acceleration = applied.case_loads(mesh, case, ties)
        forces[case.name], accelerations[case.name] = f, acceleration
        body[case.name] = {} if acceleration is None else applied.body_forces(mesh, bodies, acceleration)

    # each run factors its own matrix: the pool lends the memory for as many at once as it can spare
    unknowns = 3 * len(mesh.nodes)
    push_only = whole.searched
    # a gap closes under a larger load: the contact of a support with play doesn't scale with it
    scalable = not any(s.clearance for s in supports)
    regions = supports
    seed = seed if push_only else None
    preload = applied.preload_forces(mesh, spec.supports)
    base_of: dict[str, tuple[str, float]] = {}
    bases: list[str] = []
    for case in cases:
        for earlier in bases:
            k = (
                None
                if accelerations[case.name] or accelerations[earlier]
                else proportional(forces[earlier], forces[case.name])
            )
            # a reversed load changes the contact; a preload doesn't scale with the load
            if k is not None and not preload and (not push_only or (k > 0 and scalable)):
                base_of[case.name] = (earlier, k)
                break
        else:
            bases.append(case.name)

    need = solve_memory_gb(mesh, bonds, joints)
    with pool.acquire(need, need * len(bases), f"{tag}", log, unknowns) as lease:
        settle_solves, settle_cpu, start, clamped, notes = 0, 0.0, None, None, []
        if preload:
            seeded = None if seed is None or seed.settled is None else _seed(seed, seed.settled, mesh, whole, log)
            whole, start, clamped, settle_solves, settle_cpu = _settle(
                whole, preload, mesh, bodies, ties, solver, work / tag, log, bonds, seeded, limit_s
            )
            notes += _contact_notes("preload alone", whole, start, clamped)
        at_once = min(lease.runs, len(bases))
        if at_once < len(bases):
            log(
                f"    {len(bases)} load cases, {at_once} at a time: one run takes ~{need:.0f} GB "
                f"of the {pool.memory_budget_gb():.0f} GB the solves may take"
            )
        threads = max(1, min(MAX_THREADS, os.cpu_count() or 1) // at_once)

        run = partial(
            _solve_case,
            mesh=mesh,
            bodies=bodies,
            whole=whole,
            ties=ties,
            forces=forces,
            accelerations=accelerations,
            solver=solver,
            inp_stem=work / tag,
            threads=threads,
            log=log,
            bonds=bonds,
            limit_s=limit_s,
        )
        # after a preload, a case starts from the contact the preload made on this mesh
        starts = {
            case: start if seed is None or preload else _seed(seed, seed.touched(case), mesh, whole, log, case)
            for case in bases
        }
        stop = threading.Event()
        with ThreadPoolExecutor(max_workers=at_once) as executor:
            futures = [executor.submit(run, case, start=starts[case], stop=stop) for case in bases]
            try:
                failure = _first_failure(futures)
            except BaseException:  # interrupted (Ctrl-C, SIGTERM): stop the solves instead of waiting for them
                _stop_all(futures, stop)
                raise
            if failure is not None:
                if len(bases) > 1:
                    log(f"    a load case failed ({str(failure)[:70]}); stopping the others")
                _stop_all(futures, stop)
                raise _crash(futures) or failure
        solved = dict(zip(bases, (f.result() for f in futures), strict=True))
        results: dict[str, Results] = {}
        ended: dict[str, Touching] = {}
        for case in cases:
            base, k = base_of.get(case.name, (case.name, 1.0))
            if base != case.name:
                log(f"    {case.name}: {k:g} × {base} (linear, not solved again)")
            results[case.name] = solved[base][0].scaled(k) if base != case.name else solved[base][0]
            if clamped is not None:  # the limits judge how the load moves the clamped part
                results[case.name] = results[case.name].moved_from(clamped)
            ended[case.name] = solved[base][1]
            notes += _contact_notes(case.name, whole, solved[base][1], results[case.name])
        solves = settle_solves + sum(n for _, _, n, _ in solved.values())
        slowest = max([settle_cpu, *(cpu for _, _, _, cpu in solved.values())])
        return Solved(
            mesh,
            results,
            forces,
            body,
            solves,
            ties,
            {case: list(touching.supports) for case, touching in ended.items()},
            notes,
            [mesh],
            regions=regions,
            settled=start,
            slowest_cpu_s=slowest,
            joints={case: touching.joints for case, touching in ended.items()},
        )


def _first_failure[T](futures: Sequence[Future[T]]) -> BaseException | None:
    """The exception of the first of ``futures`` to fail, as soon as one does; ``None`` if all succeed.
    Waits in short slices: a blocked wait would hold off Ctrl-C until a solve ended."""
    while True:
        done, pending = wait(futures, timeout=WAIT_SLICE_S, return_when=FIRST_EXCEPTION)
        failure = next((f.exception() for f in futures if f in done and f.exception() is not None), None)
        if failure is not None or not pending:
            return failure


def _crash[T](futures: Sequence[Future[T]]) -> SolverCrashError | None:
    """The first crash of CalculiX among ``futures``, once all have ended: another failure at the same time must not
    hide it."""
    wait(futures)
    errors = (f.exception() for f in futures if not f.cancelled())
    return next((error for error in errors if isinstance(error, SolverCrashError)), None)


def _seed(
    seed: Solved,
    contact: Touching,
    mesh: Mesh,
    whole: Touching,
    log: Callable[[str], None],
    name: str = "preload",
) -> Touching:
    """The contact a case ended with on the ``seed``'s mesh, as a start on ``mesh``."""
    mapped = Touching(
        tuple(map_contact(seed.mesh, seed.regions, contact.supports, mesh, whole.supports)),
        tuple(map_gaps(seed.mesh, contact.joints, mesh, whole.joints)),
    )
    log(f"    {name}: contact search starts from the {len(seed.mesh.tets)}-tet mesh's ({mapped.nodes} nodes)")
    return mapped


def _contact_notes(name: str, whole: Touching, now: Touching, results: Results) -> list[str]:
    """How much of each push-only support and of each contact is in contact, and what the contacts'
    fastenings carry."""
    notes = [
        f"{name}: {len(b.nodes) / len(a.nodes):.0%} of push-only support {a.name} in contact"
        for a, b in zip(whole.supports, now.supports, strict=True)
        if a.push_only
    ]
    for joint in now.joints:
        touching = sum(g.area for g in joint.gaps if g.node in joint.closed) / sum(g.area for g in joint.gaps)
        carried = [
            f"{fastening} pulls {across:.4g} N" + (f" and holds {along:.4g} N along the faces" if along else "")
            for fastening, (across, along) in fastening_forces(joint, results.reaction).items()
        ]
        notes.append(f"{name}: " + ", ".join([f"{touching:.0%} of contact {joint.name} in contact", *carried]))
    return notes


def _settle(
    whole: Touching,
    preload: Forces,
    mesh: Mesh,
    bodies: Sequence[Body],
    ties: Sequence[RigidTie],
    solver: str,
    inp_stem: Path,
    log: Callable[[str], None],
    bonds: Sequence[BondTie] = (),
    start: Touching | None = None,
    limit_s: float | None = None,
) -> tuple[Touching, Touching, Results, int, float]:
    """Solve the screws' preloads alone, their head seats free along the screw (the contact search
    starting from ``start``, if given): ``whole`` with each seat then held where it settled,
    the contact the preload made, its results, the solves taken and the CPU seconds of the slowest."""
    loose = []
    for s in whole.supports:
        if s.preload is not None:
            free = force_axis(s.preload)
            x, y, z = (c and i != free for i, c in enumerate(s.constrain))
            s = dataclasses.replace(s, constrain=(x, y, z), preload=None)
        loose.append(s)
    name = "preload"
    results, contact, solves, slowest = _solve_case(
        name,
        mesh,
        bodies,
        Touching(tuple(loose), whole.joints),
        ties,
        {name: preload},
        {name: None},
        solver,
        inp_stem,
        max(1, min(MAX_THREADS, os.cpu_count() or 1)),
        log,
        start=start,
        bonds=bonds,
        limit_s=limit_s,
    )
    settled = []
    for s in whole.supports:
        if s.preload is not None:
            along = force_axis(s.preload)
            assert along is not None
            s = dataclasses.replace(s, settled=tuple((n, results.displacement[n][along]) for n in sorted(s.nodes)))
        settled.append(s)
    return dataclasses.replace(whole, supports=tuple(settled)), contact, results, solves, slowest
