"""Solving the load cases of a part (or of bonded parts) on one mesh: scaling proportional cases, in parallel, and
finding where push-only supports stay in contact."""

import dataclasses
import os
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np

from cadder.fem import applied
from cadder.fem.ccx import (
    DEFAULT_SOLVER,
    Body,
    BondTie,
    Results,
    RigidTie,
    Supports,
    run_ccx,
    with_spring_reactions,
    write_input,
)
from cadder.fem.mesh import Mesh, TriFace
from cadder.part import FemSpec, force_axis, push_axis
from cadder.types import Vec3

#: Cores CalculiX may use in total (the performance cores of a laptop).
MAX_THREADS = 8
#: Solves a load case may take to find where its push-only supports stay in contact.
MAX_CONTACT_SOLVES = 40
#: A push-only face is released when it pulls more than this share of the largest face force, and
#: taken back when it moves into its base by more than this share of the largest movement.
PULL_TOL, PRESS_TOL = 1e-3, 1e-3

Forces = dict[int, Vec3]


@dataclass
class Solved:
    """Results of every load case on one mesh."""

    mesh: Mesh
    results: dict[str, Results]
    forces: dict[str, Forces]
    body_load: dict[str, bool]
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
    """The nodes the other, fixed ``supports`` hold along the push-only ``support``'s axis."""
    axis = push_axis(support.pushes) if support.pushes is not None else None
    assert axis is not None
    return {n for other in supports if other.pushes is None and other.constrain[axis] for n in other.nodes}


def update_contact(
    mesh: Mesh, supports: Sequence[Supports], active: Sequence[Supports], results: Results
) -> list[Supports]:
    """The supports for the next solve: each push-only support (of ``supports``, as solved in
    ``active``) drops the boundary faces it pulls and takes back those pressed into its base (past
    its clearance, if it has play).
    Contact is judged per face (the net force on its nodes, each node's force shared among its
    faces in contact), not per node: under an even pressure a quadratic face's corner and
    mid-edge nodes carry forces of opposite sign. Equal to ``active`` once contact is found."""
    updated = []
    for support, current in zip(supports, active, strict=True):
        axis = None if support.pushes is None else push_axis(support.pushes)
        if axis is None:
            updated.append(current)
            continue
        assert support.pushes is not None
        sign = support.pushes[axis]
        held = held_along(support, supports)
        faces = [f.nodes for f in mesh.faces if support.nodes.issuperset(f.nodes)]
        touching = [f for f in faces if current.nodes.issuperset(f)]
        shares: dict[int, int] = {}
        for face in touching:
            for n in face:
                shares[n] = shares.get(n, 0) + 1
        push = {
            face: sum(results.reaction.get(n, (0.0, 0.0, 0.0))[axis] * sign / shares[n] for n in face if n not in held)
            for face in touching
        }
        largest_push = max((abs(v) for v in push.values()), default=0.0)
        largest_move = max((abs(u[axis]) for u in results.displacement.values()), default=0.0)
        kept = [face for face in touching if push[face] > PULL_TOL * largest_push]
        # pressed into its base: moved toward it past the support's play
        pressed = [
            face
            for face in faces
            if face not in push
            and sum(results.displacement[n][axis] for n in face) * sign / len(face)
            < -support.clearance - PRESS_TOL * largest_move
        ]
        nodes = {n for face in kept + pressed for n in face} | (current.nodes & held)
        if support.clearance or support.stiffness:  # the nodes a fixed support holds stay its alone
            nodes -= held
        updated.append(dataclasses.replace(current, nodes=frozenset(nodes)))
    return updated


def held_without_contact(mesh: Mesh, supports: Sequence[Supports]) -> bool:
    """Whether the supports that are not push-only hold the part still on their own (no rigid
    motion is left free), so its push-only ones may start out of contact."""
    rows = []
    for support in supports:
        if support.pushes is not None:
            continue
        for n in support.nodes:
            x, y, z = mesh.nodes[n]
            # the node's motion along each constrained axis under the 3 shifts and 3 small turns
            motion = ((1, 0, 0, 0, z, -y), (0, 1, 0, -z, 0, x), (0, 0, 1, y, -x, 0))
            rows += [motion[i] for i in range(3) if support.constrain[i]]
    return len(rows) >= 6 and int(np.linalg.matrix_rank(np.array(rows, dtype=float))) == 6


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
) -> tuple[Results, list[Supports], int]:
    """Write and solve one load case (its input file is ``<inp_stem>_<name>.inp``), again until
    its push-only supports hold only nodes in contact (from those in ``start``, if given); the
    results, those supports and the number of solves."""
    inp = inp_stem.with_name(f"{inp_stem.name}_{name}.inp")
    active = list(supports)
    if start is not None:
        active = [
            s if s.pushes is None else dataclasses.replace(s, nodes=b.nodes)
            for s, b in zip(supports, start, strict=True)
        ]
    elif held_without_contact(mesh, supports):
        # start out of contact: a face is taken back where the part presses into its base. Starting
        # in contact everywhere would peel a lifted part off its base a row of faces per solve.
        active = [
            s
            if s.pushes is None
            else dataclasses.replace(s, nodes=frozenset() if s.stiffness else s.nodes & held_along(s, supports))
            for s in supports
        ]
    # a support with play starts off the part, whatever the others do: in contact, its nodes would
    # be put its whole play away from where they are
    active = [dataclasses.replace(s, nodes=frozenset()) if s.clearance else s for s in active]
    seen: list[list[Supports]] = []
    changes: list[int] = []  # for each state in ``seen``, the nodes its own solve would change
    settle_on: list[Supports] | None = None  # a cycle's state, solved once more and kept
    for solves in range(1, MAX_CONTACT_SOLVES + 1):
        write_input(inp, mesh, bodies, active, forces[name], accelerations[name], solver, ties, bonds)
        log(
            f"    solving {name} on {len(mesh.tets)} tets ({threads} threads)"
            + (f", contact pass {solves}" if solves > 1 else "")
        )
        results = with_spring_reactions(run_ccx(inp, threads), mesh, active)
        if settle_on is not None:
            return results, active, solves
        updated = update_contact(mesh, supports, active, results)
        if updated == active:
            return results, active, solves
        seen.append(active)
        changes.append(sum(len(a.nodes ^ u.nodes) for a, u in zip(active, updated, strict=True)))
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
                return results, active, solves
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
) -> Solved:
    """Solve every load case of ``spec`` on ``mesh``, made of ``bodies`` tied by ``bonds``."""
    supports = applied.support_nodes(mesh, spec.supports)
    # a glued face is inside the joint: a support region reaching it doesn't hold it (CalculiX
    # would leave the bond's forces on such a node out of the reactions)
    glued = frozenset().union(*(b.glued for b in bonds))
    supports = [dataclasses.replace(s, nodes=s.nodes - glued) for s in supports]
    ties = applied.rigid_ties(mesh, spec.rigid_bodies)
    # a node held by a support or a rigid body is not tied as well (CalculiX can't do both)
    held = set().union(*(s.nodes for s in supports), *(t.nodes for t in ties))
    bonds = [dataclasses.replace(b, nodes=b.nodes - held) for b in bonds]
    forces: dict[str, Forces] = {}
    body: dict[str, bool] = {}
    accelerations: dict[str, Vec3 | None] = {}
    for case in spec.load_cases:
        f, acceleration = applied.case_loads(mesh, case, ties)
        forces[case.name], accelerations[case.name] = f, acceleration
        body[case.name] = acceleration is not None

    push_only = any(s.pushes is not None for s in supports)
    preload = applied.preload_forces(mesh, spec.supports)
    settle_solves, start, clamped, notes = 0, None, None, []
    if preload:
        supports, start, clamped, settle_solves = _settle(
            supports, preload, mesh, bodies, ties, solver, work / tag, log, bonds
        )
        notes += _contact_notes("preload alone", supports, start)
    base_of: dict[str, tuple[str, float]] = {}
    bases: list[str] = []
    for case in spec.load_cases:
        for earlier in bases:
            k = (
                None
                if accelerations[case.name] or accelerations[earlier]
                else proportional(forces[earlier], forces[case.name])
            )
            # a reversed load changes the contact; a preload doesn't scale with the load
            if k is not None and not preload and (k > 0 or not push_only):
                base_of[case.name] = (earlier, k)
                break
        else:
            bases.append(case.name)

    threads = max(1, min(MAX_THREADS, os.cpu_count() or 1) // len(bases))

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
        start=start,
        bonds=bonds,
    )
    with ThreadPoolExecutor(max_workers=len(bases)) as pool:
        solved = dict(zip(bases, pool.map(run, bases), strict=True))
    results, active = {}, {}
    for case in spec.load_cases:
        base, k = base_of.get(case.name, (case.name, 1.0))
        if base != case.name:
            log(f"    {case.name}: {k:g} × {base} (linear, not solved again)")
        results[case.name] = solved[base][0].scaled(k) if base != case.name else solved[base][0]
        if clamped is not None:  # the limits judge how the load moves the clamped part
            results[case.name] = results[case.name].moved_from(clamped)
        active[case.name] = solved[base][1]
        notes += _contact_notes(case.name, supports, solved[base][1])
    solves = settle_solves + sum(n for _, _, n in solved.values())
    return Solved(mesh, results, forces, body, solves, ties, active, notes, [mesh])


def _contact_notes(name: str, supports: Sequence[Supports], active: Sequence[Supports]) -> list[str]:
    """How much of each push-only support is in contact."""
    return [
        f"{name}: {len(now.nodes) / len(whole.nodes):.0%} of push-only support {whole.name} in contact"
        for whole, now in zip(supports, active, strict=True)
        if whole.pushes is not None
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
) -> tuple[list[Supports], list[Supports], Results, int]:
    """Solve the screws' preloads alone, their head seats free along the screw: the supports with
    each seat then held where it settled, the contact the preload made, its results and the
    solves taken."""
    loose = []
    for s in supports:
        if s.preload is not None:
            free = force_axis(s.preload)
            x, y, z = (c and i != free for i, c in enumerate(s.constrain))
            s = dataclasses.replace(s, constrain=(x, y, z), preload=None)
        loose.append(s)
    name = "preload"
    results, contact, solves = _solve_case(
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
        bonds=bonds,
    )
    settled = []
    for s in supports:
        if s.preload is not None:
            along = force_axis(s.preload)
            assert along is not None
            s = dataclasses.replace(s, settled=tuple((n, results.displacement[n][along]) for n in sorted(s.nodes)))
        settled.append(s)
    return settled, contact, results, solves
