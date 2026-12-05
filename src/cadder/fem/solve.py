"""Solving the load cases of a part on one mesh: scaling proportional cases, in parallel, and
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
from cadder.fem.ccx import DEFAULT_SOLVER, Results, RigidTie, SolverMaterial, Supports, run_ccx, write_input
from cadder.fem.mesh import Mesh
from cadder.part import MaterialPart, push_axis
from cadder.types import Vec3

#: Cores CalculiX may use in total (the performance cores of a laptop).
MAX_THREADS = 8
#: Solves a load case may take to find where its push-only supports stay in contact.
MAX_CONTACT_SOLVES = 20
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
    ``active``) drops the boundary faces it pulls and takes back those pressed into its base.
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
        pressed = [
            face
            for face in faces
            if face not in push
            and sum(results.displacement[n][axis] for n in face) * sign / len(face) < -PRESS_TOL * largest_move
        ]
        nodes = {n for face in kept + pressed for n in face} | (current.nodes & held)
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
    material: SolverMaterial,
    axis: Vec3,
    supports: Sequence[Supports],
    ties: Sequence[RigidTie],
    forces: Mapping[str, Forces],
    accelerations: Mapping[str, Vec3 | None],
    solver: str,
    inp_stem: Path,
    threads: int,
    log: Callable[[str], None],
) -> tuple[Results, list[Supports], int]:
    """Write and solve one load case (its input file is ``<inp_stem>_<name>.inp``), again until
    its push-only supports hold only nodes in contact; the results, those supports and the
    number of solves."""
    inp = inp_stem.with_name(f"{inp_stem.name}_{name}.inp")
    active = list(supports)
    if held_without_contact(mesh, supports):
        # start out of contact: a face is taken back where the part presses into its base. Starting
        # in contact everywhere would peel a lifted part off its base a row of faces per solve.
        active = [
            s if s.pushes is None else dataclasses.replace(s, nodes=s.nodes & held_along(s, supports))
            for s in supports
        ]
    for solves in range(1, MAX_CONTACT_SOLVES + 1):
        write_input(inp, mesh, material, axis, active, forces[name], accelerations[name], solver, ties)
        log(
            f"    solving {name} on {len(mesh.tets)} tets ({threads} threads)"
            + (f", contact pass {solves}" if solves > 1 else "")
        )
        results = run_ccx(inp, threads)
        updated = update_contact(mesh, supports, active, results)
        if updated == active:
            return results, active, solves
        active = updated
    raise RuntimeError(f"{name}: no stable contact of the push-only supports in {MAX_CONTACT_SOLVES} solves")


def solve_cases(
    part: MaterialPart,
    mesh: Mesh,
    material: SolverMaterial,
    work: Path,
    tag: str,
    log: Callable[[str], None],
    solver: str = DEFAULT_SOLVER,
) -> Solved:
    """Solve every load case of ``part`` on ``mesh``."""
    assert part.fem is not None
    supports = applied.support_nodes(mesh, part.fem.supports)
    ties = applied.rigid_ties(mesh, part.fem.rigid_bodies)
    forces: dict[str, Forces] = {}
    body: dict[str, bool] = {}
    accelerations: dict[str, Vec3 | None] = {}
    for case in part.fem.load_cases:
        f, acceleration = applied.case_loads(mesh, case, ties)
        forces[case.name], accelerations[case.name] = f, acceleration
        body[case.name] = acceleration is not None

    push_only = any(s.pushes is not None for s in supports)
    base_of: dict[str, tuple[str, float]] = {}
    bases: list[str] = []
    for case in part.fem.load_cases:
        for earlier in bases:
            k = (
                None
                if accelerations[case.name] or accelerations[earlier]
                else proportional(forces[earlier], forces[case.name])
            )
            if k is not None and (k > 0 or not push_only):  # a reversed load changes the contact
                base_of[case.name] = (earlier, k)
                break
        else:
            bases.append(case.name)

    threads = max(1, min(MAX_THREADS, os.cpu_count() or 1) // len(bases))

    run = partial(
        _solve_case,
        mesh=mesh,
        material=material,
        axis=part.axis,
        supports=supports,
        ties=ties,
        forces=forces,
        accelerations=accelerations,
        solver=solver,
        inp_stem=work / tag,
        threads=threads,
        log=log,
    )
    with ThreadPoolExecutor(max_workers=len(bases)) as pool:
        solved = dict(zip(bases, pool.map(run, bases), strict=True))
    results, active, notes = {}, {}, []
    for case in part.fem.load_cases:
        base, k = base_of.get(case.name, (case.name, 1.0))
        if base != case.name:
            log(f"    {case.name}: {k:g} × {base} (linear, not solved again)")
        results[case.name] = solved[base][0].scaled(k) if base != case.name else solved[base][0]
        active[case.name] = solved[base][1]
        notes += [
            f"{case.name}: {len(now.nodes) / len(whole.nodes):.0%} of push-only support {whole.name} in contact"
            for whole, now in zip(supports, solved[base][1], strict=True)
            if whole.pushes is not None
        ]
    return Solved(mesh, results, forces, body, sum(solves for _, _, solves in solved.values()), ties, active, notes)
