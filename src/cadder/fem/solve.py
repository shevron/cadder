"""Solving the load cases of a part (or of bonded parts) on one mesh: scaling proportional cases, in parallel, and
finding where push-only supports stay in contact."""

import dataclasses
import os
import threading
import time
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
    Results,
    RigidTie,
    SolverTimeoutError,
    Supports,
    run_ccx,
    spring_axes,
    springs,
    with_spring_reactions,
    write_input,
)
from cadder.fem.mesh import Mesh, TriFace
from cadder.fem.mobility import Hold, free_motions, null_motions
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
#: Memory (GB) one run of CalculiX's direct solver (SPOOLES) takes: ``GB · (unknowns / AT) ^
#: EXPONENT``, fitted to C3D10 meshes of a bonded check (macOS arm64, 2026-12): ~5 GB at 1.07 M
#: unknowns, ~30 GB at 3.7 M (its factor fills in faster than the mesh grows)
SOLVE_MEMORY = (5.0, 1.07e6, 1.43)
Forces = dict[int, Vec3]


def _stop_all[T](futures: Sequence[Future[T]], stop: threading.Event) -> None:
    """Stop the running solves (``stop``) and drop the ones still waiting for a turn."""
    stop.set()
    for future in futures:
        future.cancel()


def solve_memory_gb(unknowns: int) -> float:
    """Memory (GB) one CalculiX run on ``unknowns`` unknowns is estimated to take (:data:`SOLVE_MEMORY`)."""
    gb, at, exponent = SOLVE_MEMORY
    return float(gb * (unknowns / at) ** exponent)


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
    #: (``"bond <first>-<second>"``)
    bonded: dict[str, tuple[list[TriFace], list[TriFace]]] = dataclasses.field(default_factory=dict)
    #: the supports as applied, before any contact was found: each one's whole region
    regions: list[Supports] = dataclasses.field(default_factory=list)
    #: the supports as the screws' preloads alone left them (``None``: no preload)
    settled: list[Supports] | None = None
    slowest_cpu_s: float = 0.0  #: CPU seconds of the slowest CalculiX run on this mesh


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
    mid-edge nodes carry forces of opposite sign. Equal to ``active`` once contact is found."""
    updated = []
    for support, current in zip(supports, active, strict=True):
        if not support.push_only:
            updated.append(current)
            continue
        toward = push_directions(mesh, support)
        held = held_along(support, supports)
        faces = [f.nodes for f in mesh.faces if support.nodes.issuperset(f.nodes)]
        touching = [f for f in faces if current.nodes.issuperset(f)]
        shares: dict[int, int] = {}
        for face in touching:
            for n in face:
                shares[n] = shares.get(n, 0) + 1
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


def holds(mesh: Mesh, supports: Sequence[Supports], ties: Sequence[RigidTie] = ()) -> list[Hold]:
    """What holds the part in the deck of ``supports`` and ``ties``: each node along the axes it
    is held rigidly, each spring's node along its axis, a radial support's along its radius."""
    rigid = applied.held_axes([s for s in supports if s.radial is None], ties, springs=False)
    points = {**mesh.nodes, **{t.reference_node: t.point for t in ties}}
    axes: list[Vec3] = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    rows = [(points[n], axes[i]) for n, held in rigid.items() for i in range(3) if held[i]]
    for support in supports:
        if support.radial is not None:
            rows += [(mesh.nodes[n], support.radial.push(mesh.nodes[n])) for n in support.nodes]
    if any(spring_axes(s) for s in supports):
        rows += [(mesh.nodes[s.node], axes[s.axis]) for s in springs(mesh, supports)]
    if not rows:
        return []
    return [Hold("supports", np.array([p for p, _ in rows]), np.array([d for _, d in rows]))]


def held_without_contact(mesh: Mesh, supports: Sequence[Supports], ties: Sequence[RigidTie] = ()) -> bool:
    """Whether the supports that are not push-only hold the part still on their own (no rigid
    motion is left free), so its push-only ones may start out of contact."""
    return not null_motions(holds(mesh, [s for s in supports if not s.push_only], ties))[0].shape[1]


def hold_part(
    name: str,
    mesh: Mesh,
    supports: Sequence[Supports],
    active: Sequence[Supports],
    ties: Sequence[RigidTie],
    load: Forces,
) -> list[Supports]:
    """``active`` with enough of the push-only supports (of ``supports``, their whole regions) in
    contact to hold the part. A state that leaves it free to move must not be solved: CalculiX
    need not notice the singular system, and returns movements set by round-off. So contact is
    taken on the faces the ``load`` (of case ``name``: nodal forces, the ties' couples included)
    drives the part into; where it drives it neither way, on the faces of one side. Raises
    :class:`~cadder.fem.applied.SpecError` if no push-only support resists."""
    active = list(active)
    positions = {**mesh.nodes, **{t.reference_node: t.point for t in ties}}
    couples = {t.rotation_node for t in ties}
    while True:
        free, center, scale = null_motions(holds(mesh, active, ties))
        if not free.shape[1]:
            return active
        work = np.zeros(6)  # the load's work along a unit shift and turn
        size = 0.0
        for n, f in load.items():
            if n in couples:
                work[3:] += np.array(f) / scale
                size += float(np.linalg.norm(f)) / scale
            else:
                work[:3] += f
                work[3:] += np.cross(np.array(positions[n]) - center, f) / scale
                size += float(np.linalg.norm(f))
        drive = free @ (free.T @ work)
        if np.linalg.norm(drive) > DRIVE_TOL * size:
            motions = [drive]
        else:  # nothing moves it along the free motions: rest it against one side
            first = free[:, 0] * np.sign(free[np.argmax(np.abs(free[:, 0])), 0])
            motions = [first, -first]
        for motion in motions:
            resisting = [
                _take_contact(mesh, s, a, supports, motion, center, scale)
                for s, a in zip(supports, active, strict=True)
            ]
            if resisting != active:
                active = resisting
                break
        else:
            left = "; ".join(free_motions(holds(mesh, active, ties)))
            raise applied.SpecError(
                f"{name}: nothing holds the part against its loads: it can {left}, and no push-only support resists"
            )


def _take_contact(
    mesh: Mesh,
    support: Supports,
    current: Supports,
    supports: Sequence[Supports],
    motion: NDArray[np.float64],
    center: NDArray[np.float64],
    scale: float,
) -> Supports:
    """``current`` with the faces of the push-only ``support`` that the rigid ``motion`` (see
    :func:`~cadder.fem.mobility.null_motions`) moves into their base taken into contact."""
    if not support.push_only or not support.nodes:
        return current
    toward = push_directions(mesh, support)
    nodes = sorted(support.nodes)
    moves = motion[:3] + np.cross(motion[3:], np.array([mesh.nodes[n] for n in nodes]) - center) / scale
    into = {n: -_along(move, toward[n]) for n, move in zip(nodes, moves, strict=True)}
    least = DRIVE_TOL * float(np.linalg.norm(moves, axis=1).max())
    taken = {
        n
        for f in mesh.faces
        if support.nodes.issuperset(f.nodes) and sum(into[n] for n in f.nodes) / len(f.nodes) > least
        for n in f.nodes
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
        coarse_faces = [f for f in coarse.faces if region.nodes.issuperset(f.nodes)]
        fine_faces = [f for f in fine.faces if support.nodes.issuperset(f.nodes)]
        nodes: set[int] = set()
        if coarse_faces and fine_faces:
            active = np.array([touching.nodes.issuperset(f.nodes) for f in coarse_faces])
            centroids = np.array([f.centroid for f in coarse_faces])
            nearest = _nearest(np.array([f.centroid for f in fine_faces]), centroids)
            nodes = {n for face, on in zip(fine_faces, active[nearest], strict=True) if on for n in face.nodes}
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
    supports: Sequence[Supports],
    ties: Sequence[RigidTie],
    forces: Mapping[str, Forces],
    accelerations: Mapping[str, Vec3 | None],
    solver: str,
    inp_stem: Path,
    threads: int,
    log: Callable[[str], None],
    start: Sequence[Supports] | None = None,
    bonds: Sequence[BondTie] = (),
    limit_s: float | None = None,
    stop: threading.Event | None = None,
) -> tuple[Results, list[Supports], int, float]:
    """Write and solve one load case (its input file is ``<inp_stem>_<name>.inp``), again until
    its push-only supports hold only nodes in contact (from those in ``start``, if given: a contact
    found before), each run within ``limit_s`` CPU seconds and stopped when ``stop`` is set; the
    results, those supports, the number of solves and the CPU seconds of the slowest."""
    inp = inp_stem.with_name(f"{inp_stem.name}_{name}.inp")
    active = list(supports)
    if start is not None:
        active = [
            s if not s.push_only else dataclasses.replace(s, nodes=b.nodes)
            for s, b in zip(supports, start, strict=True)
        ]
    elif held_without_contact(mesh, supports, ties):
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
    held = partial(hold_part, name, mesh, supports, ties=ties, load=load)
    active = held(active)
    seen: list[list[Supports]] = []
    changes: list[int] = []  # for each state in ``seen``, the nodes its own solve would change
    settle_on: list[Supports] | None = None  # a cycle's state, solved once more and kept
    slowest = 0.0
    for solves in range(1, MAX_CONTACT_SOLVES + 1):
        write_input(inp, mesh, bodies, active, forces[name], accelerations[name], solver, ties, bonds)
        log(
            f"    solving {name} on {len(mesh.tets)} tets ({threads} threads)"
            + (f", contact pass {solves}" if solves > 1 else "")
        )
        began = time.monotonic()
        try:
            results = with_spring_reactions(run_ccx(inp, threads, limit_s, stop), mesh, active)
        except SolverTimeoutError as exc:
            raise exc.on_pass(solves) from exc
        slowest = max(slowest, results.cpu_s)
        took = f"{time.monotonic() - began:.0f} s, {results.cpu_s:.0f} CPU s"
        if settle_on is not None:
            return results, active, solves, slowest
        updated = held(update_contact(mesh, supports, active, results))
        changed = sum(len(a.nodes ^ u.nodes) for a, u in zip(active, updated, strict=True))
        if any(s.push_only for s in supports):
            touching = sum(len(u.nodes) for s, u in zip(supports, updated, strict=True) if s.push_only)
            log(f"    {name} pass {solves}: {changed} push-only nodes changed, {touching} in contact ({took})")
        else:
            log(f"    {name}: solved ({took})")
        if updated == active:
            return results, active, solves, slowest
        seen.append(active)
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
                return results, active, solves, slowest
            settle_on = updated = seen[best]
        active = updated
    raise RuntimeError(f"{name}: no stable contact of the push-only supports in {MAX_CONTACT_SOLVES} solves")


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
) -> Solved:
    """Solve the load cases of ``spec`` (only ``cases``, if given) on ``mesh``, made of ``bodies``
    tied by ``bonds``, each CalculiX run within ``limit_s`` CPU seconds (``None``: no limit); the
    push-only supports' contact search starts from where it ended on ``seed`` (a coarser mesh of
    the same subject), if given. When a load case fails, those solved beside it are stopped."""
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
        dataclasses.replace(s, nodes=s.nodes.difference(*(o.nodes for o in supports if o is not s)))
        if s.radial is not None
        else s
        for s in supports
    ]
    # a node held by a support or a rigid body is not tied as well (CalculiX can't do both)
    held = set().union(*(s.nodes for s in supports), *(t.nodes for t in ties))
    bonds = [dataclasses.replace(b, nodes=b.nodes - held) for b in bonds]
    forces: dict[str, Forces] = {}
    body: dict[str, Forces] = {}
    accelerations: dict[str, Vec3 | None] = {}
    for case in cases:
        f, acceleration = applied.case_loads(mesh, case, ties)
        forces[case.name], accelerations[case.name] = f, acceleration
        body[case.name] = {} if acceleration is None else applied.body_forces(mesh, bodies, acceleration)

    # each run factors its own matrix: the pool lends the memory for as many at once as it can spare
    unknowns = 3 * len(mesh.nodes)
    push_only = any(s.push_only for s in supports)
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

    need = solve_memory_gb(unknowns)
    with pool.acquire(need, need * len(bases), f"{tag}", log, unknowns) as lease:
        settle_solves, settle_cpu, start, clamped, notes = 0, 0.0, None, None, []
        if preload:
            seeded = None if seed is None or seed.settled is None else _seed(seed, seed.settled, mesh, supports, log)
            supports, start, clamped, settle_solves, settle_cpu = _settle(
                supports, preload, mesh, bodies, ties, solver, work / tag, log, bonds, seeded, limit_s
            )
            notes += _contact_notes("preload alone", supports, start)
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
            supports=supports,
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
            case: start if seed is None or preload else _seed(seed, seed.supports[case], mesh, supports, log, case)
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
                raise failure
        solved = dict(zip(bases, (f.result() for f in futures), strict=True))
        results, active = {}, {}
        for case in cases:
            base, k = base_of.get(case.name, (case.name, 1.0))
            if base != case.name:
                log(f"    {case.name}: {k:g} × {base} (linear, not solved again)")
            results[case.name] = solved[base][0].scaled(k) if base != case.name else solved[base][0]
            if clamped is not None:  # the limits judge how the load moves the clamped part
                results[case.name] = results[case.name].moved_from(clamped)
            active[case.name] = solved[base][1]
            notes += _contact_notes(case.name, supports, solved[base][1])
        solves = settle_solves + sum(n for _, _, n, _ in solved.values())
        slowest = max([settle_cpu, *(cpu for _, _, _, cpu in solved.values())])
        return Solved(
            mesh,
            results,
            forces,
            body,
            solves,
            ties,
            active,
            notes,
            [mesh],
            regions=regions,
            settled=start,
            slowest_cpu_s=slowest,
        )


def _first_failure[T](futures: Sequence[Future[T]]) -> BaseException | None:
    """The exception of the first of ``futures`` to fail, as soon as one does; ``None`` if all succeed.
    Waits in short slices: a blocked wait would hold off Ctrl-C until a solve ended."""
    while True:
        done, pending = wait(futures, timeout=WAIT_SLICE_S, return_when=FIRST_EXCEPTION)
        failure = next((f.exception() for f in futures if f in done and f.exception() is not None), None)
        if failure is not None or not pending:
            return failure


def _seed(
    seed: Solved,
    contact: Sequence[Supports],
    mesh: Mesh,
    supports: Sequence[Supports],
    log: Callable[[str], None],
    name: str = "preload",
) -> list[Supports]:
    """The contact a case ended with on the ``seed``'s mesh, as a start on ``mesh``."""
    mapped = map_contact(seed.mesh, seed.regions, contact, mesh, supports)
    touching = sum(len(m.nodes) for s, m in zip(supports, mapped, strict=True) if s.push_only)
    log(f"    {name}: contact search starts from the {len(seed.mesh.tets)}-tet mesh's ({touching} nodes)")
    return mapped


def _contact_notes(name: str, supports: Sequence[Supports], active: Sequence[Supports]) -> list[str]:
    """How much of each push-only support is in contact."""
    return [
        f"{name}: {len(now.nodes) / len(whole.nodes):.0%} of push-only support {whole.name} in contact"
        for whole, now in zip(supports, active, strict=True)
        if whole.push_only
    ]


def _settle(
    supports: list[Supports],
    preload: Forces,
    mesh: Mesh,
    bodies: Sequence[Body],
    ties: Sequence[RigidTie],
    solver: str,
    inp_stem: Path,
    log: Callable[[str], None],
    bonds: Sequence[BondTie] = (),
    start: Sequence[Supports] | None = None,
    limit_s: float | None = None,
) -> tuple[list[Supports], list[Supports], Results, int, float]:
    """Solve the screws' preloads alone, their head seats free along the screw (the contact search
    starting from ``start``, if given): the supports with each seat then held where it settled,
    the contact the preload made, its results, the solves taken and the CPU seconds of the slowest."""
    loose = []
    for s in supports:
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
        loose,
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
    for s in supports:
        if s.preload is not None:
            along = force_axis(s.preload)
            assert along is not None
            s = dataclasses.replace(s, settled=tuple((n, results.displacement[n][along]) for n in sorted(s.nodes)))
        settled.append(s)
    return settled, contact, results, solves, slowest
