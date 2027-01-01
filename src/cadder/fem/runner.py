"""Run the FEM check of a part: mesh, solve every load case, judge, and write the results."""

import dataclasses
import datetime
import itertools
import json
import math
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal

import numpy as np

from cadder.assembly.bonded import Bond, BondedCheck, Contact, joint_labels
from cadder.fem import applied
from cadder.fem.ccx import (
    BOND_TOLERANCE_MM,
    DEFAULT_SOLVER,
    Body,
    BondTie,
    CalculixError,
    ContactJoint,
    Results,
    SolveError,
    SolverCrashError,
    SolverMaterial,
    SolverMemoryError,
    SolverMissingError,
    SolverTimeoutError,
    Tensor,
    scaled_limit,
    size_limit,
)
from cadder.fem.contact import (
    bond_outline,
    contact_joint,
    facet_gap,
    facing,
    flat_elements,
    nodes_on,
    size_and_wall_beside,
    tied_nodes,
)
from cadder.fem.evaluate import (
    Strengths,
    StressResult,
    displacement_value,
    near_nodes,
    stress_components,
    stress_result,
)
from cadder.fem.export import FEM_FACETS, export_part_stl
from cadder.fem.joints import PlacedJoint, member_surfaces, place_joints, with_supports
from cadder.fem.mesh import (
    ATTEMPTS,
    GMSH,
    GMSH_COLLAPSED,
    TETWILD,
    FineBox,
    Mesh,
    SizeField,
    TriFace,
    cover_region,
    merge_meshes,
    mesh_stl,
    nodes_in_region,
    patch_edge_nodes,
    without_elements,
)
from cadder.fem.mobility import Members, mechanism, moving_members
from cadder.fem.pull import support_pulls
from cadder.fem.quick import quick_refusal
from cadder.fem.reasons import RawPeak, of_criterion, of_slip, status_of
from cadder.fem.report import geometry_hash, markdown, update_verdicts
from cadder.fem.result import Check, Criterion, FailedAttempt, FemResult, JointResult, criterion_key
from cadder.fem.slip import slip_of
from cadder.fem.solve import FixedEdge, Forces, Solved, solve_cases
from cadder.fem.stl import COLLAPSE_TOL, CleanStl, clean_stl, place_stl, read_triangles
from cadder.fem.summary import block, elapsed_text
from cadder.fem.viz import node_utilization, render, write_case_data
from cadder.joints import JointError, Screwed
from cadder.part import FemSpec, LoadCase, MaterialPart
from cadder.regions import Cylinder, Region
from cadder.types import Matrix, Vec3

#: The widest gap (mm) that the facets of two round faces glued to each other may leave between them,
#: beyond the bond tolerance.
MAX_FACET_GAP_MM = 1.0
#: The fewest nodes that stand for a bond, and the least share of those where the members lie over each other.
MIN_TIED_NODES, MIN_TIED_SHARE = 3, 0.5
#: Beside a bond that says how far from it strength is judged: the element size asked for, and the
#: largest the mesh may have, as shares of that distance. With half a wall's thickness as the distance,
#: the latter is 0.4 of the thickness.
SHARE_OF_DISTANCE, MAX_SHARE_OF_DISTANCE = 1 / 1.5, 0.8
#: How much finer the second mesh of the convergence check is.
REFINEMENT = 1.6
#: Allowed change of the external work (compliance) between the two meshes.
CONVERGENCE_TOL = 0.05
#: Allowed unbalance of the reactions (forces and moments) against the applied loads (share of the load).
EQUILIBRIUM_TOL = 0.01
#: Allowed difference between mesh and STL volume.
VOLUME_TOL = 0.02
#: Element size (mm) near loads and supports for small and large parts.
SMALL_PART_SIZE, LARGE_PART_SIZE, SMALL_PART_LIMIT = 2.0, 2.2, 80.0
#: Far elements are this many times the near size (at most MAX_FAR_SIZE mm).
GRADING, MAX_FAR_SIZE = 2.5, 6.0
#: A second, finer mesh is solved when a criterion's utilization is inside this band.
REFINE_BAND = (0.6, 1.6)
#: The result of the run before, kept next to the new one for the comparison in the report.
PREVIOUS_RESULT = "previous_result.json"
#: How the name of the kept input file starts on which CalculiX crashed last. Later runs leave it there.
CRASHED_INPUT = "crashed_"
#: The log of the run, next to its result.
RUN_LOG = "run.log"
#: A quick run's mesh: its element sizes are this many times the official ones (unless ``--size``).
QUICK_COARSENING = 1.75


@dataclass(frozen=True)
class Piece:
    """One body of a check: a part, or a member of a bonded check placed in the check's frame."""

    name: str
    part: MaterialPart
    axis: Vec3  #: the material axis in the check's frame
    placement: Matrix | None = None  #: the part's analysis frame → the check's (``None``: the same)
    mesh_size_mm: float | None = None  #: its own element size near loads (``None``: the spec's)


@dataclass(frozen=True)
class Subject:
    """What a check analyzes: one part, or several bonded parts in one frame."""

    target: MaterialPart | BondedCheck
    spec: FemSpec
    pieces: tuple[Piece, ...]
    bonds: tuple[Bond, ...] = ()
    contacts: tuple[Contact, ...] = ()
    #: the spec's joints on the part's surface (:func:`with_joints`); ``spec`` then has their supports too
    joints: tuple[PlacedJoint, ...] = ()

    @property
    def name(self) -> str:
        """The check's name (the part's, or the bonded check's)."""
        return self.target.name

    @property
    def single(self) -> bool:
        """It is one part's own check."""
        return isinstance(self.target, MaterialPart)


def subject_of(target: MaterialPart | BondedCheck) -> Subject:
    """What a check of ``target`` analyzes."""
    if isinstance(target, BondedCheck):
        pieces = tuple(Piece(m.name, m.part, m.axis, m.placement, m.mesh_size_mm) for m in target.members)
        return Subject(target, target.fem, pieces, target.bonds, target.contacts)
    if target.fem is None:
        raise applied.SpecError(f"{target.name} has no FEM spec (fem_status: {target.fem_status})")
    return Subject(target, target.fem, (Piece(target.name, target, target.axis),))


def with_joints(subject: Subject, stls: Sequence[Path]) -> Subject:
    """``subject`` with the supports that the joints of its spec stand for, made on the surfaces of its pieces'
    ``stls``."""
    if not subject.spec.joints:
        return subject
    names = [piece.name for piece in subject.pieces]
    surfaces = {name: read_triangles(path) for name, path in zip(names, stls, strict=True)}
    try:
        placed = place_joints(subject.spec, subject.target.analysis_handles(), member_surfaces(surfaces))
    except JointError as error:
        raise applied.SpecError(f"{subject.name}: {error}") from error
    return dataclasses.replace(subject, spec=with_supports(subject.spec, placed), joints=placed)


@dataclass(frozen=True)
class Judged:
    """The load cases one mesh judges, and the results on that mesh."""

    tag: str  #: the mesh: ``"coarse"`` or ``"fine"``
    solved: Solved
    cases: tuple[LoadCase, ...]


def _solver_material(part: MaterialPart) -> SolverMaterial:
    """The part's effective material in solver units."""
    eff = part.effective_properties()
    mat = part.material
    return SolverMaterial(
        eff["e_axial_mpa"],
        eff["e_transverse_mpa"],
        mat.nu_axial,
        mat.nu_transverse,
        eff["g_axial_mpa"],
        mat.density_g_cm3,
    )


@dataclass(frozen=True)
class Meeting[T: (Bond, Contact)]:
    """A bond or a contact on a mesh: the faces of its first and of its second member that meet."""

    joint: T
    label: str  #: its own among the check's bonds or contacts (see :func:`joint_labels`)
    first: list[TriFace]
    second: list[TriFace]
    tolerance: float  #: how far apart (mm) the faces may be


def _faces_that_meet[T: (Bond, Contact)](
    subject: Subject, views: Sequence[Mesh], joints: Sequence[T]
) -> list[Meeting[T]]:
    """Each of ``joints`` (bonds or contacts) with the faces of its first and second member that
    meet: inside its region, facing each other. A bond's may be apart by as much as the facets of a
    round face leave between them; how far (mm) is given too."""
    names = [piece.name for piece in subject.pieces]
    found = []
    for joint, label in zip(joints, joint_labels(joints), strict=True):
        one, other = views[names.index(joint.first)], views[names.index(joint.second)]
        first = [c.face for c in cover_region(one, joint.region)]
        second = [c.face for c in cover_region(other, joint.region)]
        tolerance = BOND_TOLERANCE_MM
        if isinstance(joint, Bond):
            widest = BOND_TOLERANCE_MM + MAX_FACET_GAP_MM
            first, second = facing(first, second, widest), facing(second, first, widest)
            tolerance = min(widest, BOND_TOLERANCE_MM + max(facet_gap(one, first), facet_gap(other, second)))
        first, second = facing(first, second, tolerance), facing(second, first, tolerance)
        if not first or not second:
            kind = "bond" if isinstance(joint, Bond) else "contact"
            raise applied.SpecError(f"{kind} {label}: its region holds no faces of both members that face each other")
        found.append(Meeting(joint, label, first, second, tolerance))
    return found


def _flat_on_bonds(views: Sequence[Mesh], bonded: Sequence[Meeting[Bond]]) -> list[set[int]]:
    """The elements of each member that lie flat on a face of a bond (see :func:`flat_elements`); an empty list if
    no member has any."""
    faces = [face for meeting in bonded for face in (*meeting.first, *meeting.second)]
    found = [flat_elements(view, [f for f in faces if f.nodes[0] in view.nodes]) for view in views]
    return found if any(found) else []


def _bond_ties(
    subject: Subject,
    mesh: Mesh,
    views: Sequence[Mesh],
    bonded: Sequence[Meeting[Bond]],
) -> list[BondTie]:
    """The ties of the bonds: the nodes of one member that lie on the other's faces, tied to them. Of
    the member that has more such nodes: usually the finer mesh, but always the one whose face is inside
    the other's (the end of a tube on a plate, whose own nodes mostly miss the tube's thin wall). A node in
    several bonds is tied by the first."""
    names = [piece.name for piece in subject.pieces]
    ties: list[BondTie] = []
    taken: set[int] = set()
    for meeting in bonded:
        bond, first, second, tolerance = meeting.joint, meeting.first, meeting.second, meeting.tolerance
        one, other = names.index(bond.first), names.index(bond.second)
        on_second = tied_nodes(mesh, first, second, bond.region, tolerance)
        on_first = tied_nodes(mesh, second, first, bond.region, tolerance)
        finer = views[one].size <= views[other].size
        tie_first = (len(on_second), finer) >= (len(on_first), not finer)
        tie = BondTie(
            meeting.label,
            on_second if tie_first else on_first,
            frozenset(n for f in (*first, *second) for n in f.nodes),
        )
        _refuse_loose_bond(meeting, mesh, views[one], views[other], tie.nodes, tie_first)
        ties.append(tie.without(taken))
        taken |= tie.nodes
    return ties


def _refuse_loose_bond(
    meeting: Meeting[Bond], mesh: Mesh, one: Mesh, other: Mesh, tied: frozenset[int], tie_first: bool
) -> None:
    """Stop if the ``tied`` nodes (of the first member, with ``tie_first``) are too few to stand for the
    bond: fewer than :data:`MIN_TIED_SHARE` of the nodes that lie over the other member, the rest being too far from
    its faces, or than :data:`MIN_TIED_NODES`. The joint would be softer than it is, unnoticed."""
    bond, widest = meeting.joint, BOND_TOLERANCE_MM + MAX_FACET_GAP_MM
    first, second = ([c.face for c in cover_region(view, bond.region)] for view in (one, other))
    first, second = facing(first, second, widest), facing(second, first, widest)
    over = nodes_on(mesh, *((first, second) if tie_first else (second, first)), bond.region, widest)
    if len(tied) < max(MIN_TIED_NODES, MIN_TIED_SHARE * len(over)):
        raise applied.CoarseMeshError(
            f"bond {meeting.label}: only {len(tied)} of the {len(over)} nodes where the members lie over each other "
            "are close enough to be tied: use a finer mesh, or close the gap between the members' faces"
        )


def _fixed_edge(
    subject: Subject, mesh: Mesh, views: Sequence[Mesh], size_fields: Sequence[SizeField], meeting: Meeting[Bond]
) -> FixedEdge:
    """The edge of a bond that says how far from it strength is judged."""
    names = [piece.name for piece in subject.pieces]
    distance = meeting.joint.judged_from_mm
    assert distance is not None
    pair = [names.index(meeting.joint.first), names.index(meeting.joint.second)]
    one, other = (views[index] for index in pair)
    outline = bond_outline(mesh, ((meeting.first, other.faces), (meeting.second, one.faces)), meeting.tolerance)
    sizes = [box.usual_size for index in pair for box in size_fields[index].finer if box.label == meeting.label]
    measured = max(_face_size_near(view, mesh, outline, distance) for view in (one, other))
    return FixedEdge((meeting.joint.first, meeting.joint.second), distance, outline, max(sizes), measured)


def _face_size_near(view: Mesh, mesh: Mesh, outline: frozenset[int], distance: float) -> float:
    """The mean edge length of the surface faces of ``view`` within ``distance`` of the ``outline``'s
    nodes (0 if there are none)."""
    if not outline:
        return 0.0
    points = np.array([mesh.nodes[n] for n in outline])
    corners = view.face_corners
    centers = corners.mean(axis=1)
    low, high = points.min(axis=0) - distance, points.max(axis=0) + distance
    index = np.flatnonzero(((centers >= low) & (centers <= high)).all(axis=1))
    close = [i for i in index if np.linalg.norm(points - centers[i], axis=1).min() <= distance]
    if not close:
        return 0.0
    chosen = corners[close]
    return float(np.linalg.norm(chosen - np.roll(chosen, 1, axis=1), axis=2).mean())


def _contact_joints(
    subject: Subject,
    mesh: Mesh,
    views: Sequence[Mesh],
    touching: Sequence[Meeting[Contact]],
) -> list[ContactJoint]:
    """The joints of the contacts: the gaps are on the member with the finer mesh. Their extra nodes
    are numbered after the mesh's and the rigid bodies' two each."""
    names = [piece.name for piece in subject.pieces]
    joints: list[ContactJoint] = []
    number = max(mesh.nodes) + 1 + 2 * len(subject.spec.rigid_bodies)
    for meeting in touching:
        contact = meeting.joint
        one, other = names.index(contact.first), names.index(contact.second)
        finer = (views[one].size, one) <= (views[other].size, other)
        faces, opposite = (meeting.first, meeting.second) if finer else (meeting.second, meeting.first)
        joints.append(contact_joint(contact, meeting.label, mesh, faces, opposite, number))
        number += len(joints[-1].gaps)
    return joints


def _mesh_and_solve(
    subject: Subject,
    stls: Sequence[Path],
    size_fields: Sequence[SizeField],
    work: Path,
    tag: str,
    options: RunOptions,
    log: Callable[[str], None],
    seed: Solved | None = None,
    reference: Solved | None = None,
    cases: Sequence[LoadCase] | None = None,
    members: Members | None = None,
    *,
    attempts: list[FailedAttempt],
) -> Solved:
    """Mesh every piece and solve its load cases (only ``cases``, if given; push-only contact
    starting from ``seed``'s, if given; ``members`` that contacts let move on their own), each
    CalculiX run within the time ``reference``'s runs predict (see :func:`ccx_limit`); if CalculiX
    fails on the mesh, mesh again the next way (:data:`ATTEMPTS`), but not if it crashes. Each solve
    that fails is added to ``attempts``, whatever follows."""
    first = 0
    failed: RuntimeError | None = None  # CalculiX, on the mesh before
    while first < len(ATTEMPTS):
        began = time.monotonic()
        try:
            meshes = [
                mesh_stl(stl, sizes, work, tag if subject.single else f"{tag}_mesh_{piece.name}", first)
                for piece, stl, sizes in zip(subject.pieces, stls, size_fields, strict=True)
            ]
        except RuntimeError as exc:
            if failed is None:
                raise
            raise RuntimeError(f"{failed}; meshing another way failed too ({exc})") from failed
        mesh, views, ranges = merge_meshes(meshes)
        bonded = _faces_that_meet(subject, views, subject.bonds)
        flat = 0
        while dropped := _flat_on_bonds(views, bonded):
            flat += sum(map(len, dropped))
            views = [without_elements(view, found) for view, found in zip(views, dropped, strict=True)]
            mesh, views, ranges = merge_meshes(views)
            bonded = _faces_that_meet(subject, views, subject.bonds)
        sizes = (
            ""
            if subject.single
            else " (" + ", ".join(f"{p.name} {len(v.tets)}" for p, v in zip(subject.pieces, views, strict=True)) + ")"
        )
        limit_s = ccx_limit(options, len(mesh.tets), reference)
        each = "no limit" if limit_s is None else f"at most {limit_s:.0f} CPU s"
        by = ", ".join(sorted({m.mesher for m in meshes} - {GMSH}))
        log(f"  {tag} mesh: {len(mesh.tets)} tets{sizes}{f' by {by}' if by else ''}; CalculiX runs {each} each")
        bodies = [
            Body(piece.name, _solver_material(piece.part), piece.axis, elements, group)
            for piece, elements, group in zip(
                subject.pieces, ranges, members.groups if members else [0] * len(ranges), strict=True
            )
        ]
        touching = _faces_that_meet(subject, views, subject.contacts)
        bond_ties = _bond_ties(subject, mesh, views, bonded)
        try:
            solved = solve_cases(
                subject.spec,
                mesh,
                bodies,
                work,
                tag,
                log,
                options.solver,
                bond_ties,
                seed,
                limit_s,
                cases,
                _contact_joints(subject, mesh, views, touching),
            )
        except SolverCrashError as exc:
            kept = _keep_crashed(exc.inp)
            crash = SolverCrashError(
                f"CalculiX crashed on the {tag} mesh ({len(mesh.tets)} tets), load case {exc.case} ({exc}). Its input "
                f"is kept as {kept}. It is no fault of the mesh; the check can be run again, as a crash can be random",
                kept,
            )
            seconds = round(time.monotonic() - began, 1)
            attempts.append(FailedAttempt(tag, len(mesh.tets), exc.case, exc.kind, str(exc), seconds, kept.name))
            raise crash from exc
        except SolveError as exc:
            seconds = round(time.monotonic() - began, 1)
            attempts.append(FailedAttempt(tag, len(mesh.tets), exc.case, exc.kind, str(exc), seconds))
            strategy = max(m.strategy for m in meshes)
            if not isinstance(exc, CalculixError) or strategy + 1 >= len(ATTEMPTS):
                raise  # another mesh doesn't help, or there is none
            log(f"    CalculiX failed on the {tag} mesh ({str(exc)[:70]}); meshing again")
            first, failed = strategy + 1, exc
            continue
        solved.views = views
        solved.bonded = {f"bond {m.label}": (m.first, m.second) for m in bonded}
        solved.flat_elements = flat
        solved.touching = {f"contact {m.label}": (m.first, m.second) for m in touching}
        solved.tied_nodes = {f"bond {m.label}": len(tie.nodes) for m, tie in zip(bonded, bond_ties, strict=True)}
        solved.fixed_edges = {
            f"bond {m.label}": _fixed_edge(subject, mesh, views, size_fields, m)
            for m in bonded
            if m.joint.judged_from_mm is not None
        }
        return solved
    raise RuntimeError(f"no usable {tag} mesh of {subject.name}")


def _keep_crashed(inp: Path) -> Path:
    """Keep the deck ``inp``, on which CalculiX crashed, under a name that later runs leave alone, in place of the one
    kept before (they are tens of MB each); its new path."""
    for old in inp.parent.glob(f"{CRASHED_INPUT}*.inp"):
        old.unlink()
    return inp.replace(inp.with_name(CRASHED_INPUT + inp.name))


def _rough_contact(
    subject: Subject,
    stls: Sequence[Path],
    size_fields: Sequence[SizeField],
    work: Path,
    options: RunOptions,
    log: Callable[[str], None],
    attempts: list[FailedAttempt],
    members: Members | None = None,
) -> Solved | None:
    """The load cases solved on a mesh rougher than the coarse one, where finding the contact of
    the push-only supports and the members takes the same passes for a fraction of the cost; ``None``
    without either, when not seeding, or if the rough mesh can't be solved (the coarse one then searches
    from scratch; a crash of CalculiX stops the check). Its failed solves are added to ``attempts``."""
    if not options.seed_contact or not (subject.contacts or any(s.push_only for s in subject.spec.supports)):
        return None
    rougher = [sizes.scaled(REFINEMENT) for sizes in size_fields]
    try:
        return _mesh_and_solve(subject, stls, rougher, work, "rough", options, log, members=members, attempts=attempts)
    except SolverMissingError, SolverCrashError:
        raise
    except (RuntimeError, applied.CoarseMeshError) as exc:
        log(f"  no contact from a rough mesh ({str(exc)[:70]}); the coarse mesh searches from scratch")
        return None


def ccx_limit(options: RunOptions, tets: int, reference: Solved | None = None) -> float | None:
    """CPU seconds one CalculiX run on ``tets`` tetrahedra may take (``None``: no limit): the
    ``ccx_timeout`` asked for, else what the slowest run on ``reference`` (a coarser mesh of the
    same subject, solved on this machine) predicts, else a limit from the mesh size alone."""
    if options.ccx_timeout is not None:
        return options.ccx_timeout or None
    if reference is None or not reference.slowest_cpu_s:
        return size_limit(tets)
    return scaled_limit(reference.slowest_cpu_s, len(reference.mesh.tets), tets)


def _strengths(part: MaterialPart, sustained: bool) -> Strengths:
    """Allowable stresses for a load case (creep factor for sustained loads)."""
    eff = part.effective_properties()
    prefix = "sustained_" if sustained else ""
    return Strengths(
        eff[f"{prefix}strength_axial_mpa"],
        eff[f"{prefix}strength_transverse_mpa"],
        eff[f"{prefix}shear_strength_mpa"],
        part.material.is_isotropic,
        eff[f"{prefix}strength_transverse_compression_mpa"],
        eff.get(f"{prefix}strength_bending_mpa"),
    )


def _stress_detail(stress: Tensor, axis: Vec3, allow: Strengths, section_mean: float | None = None) -> str:
    """The stresses at a point that the failure index is made of, with their allowables (with a
    bending strength, the stress along the axis split into its section's mean and bending)."""
    principal, along, shear, equivalent = stress_components(stress, axis)
    if allow.isotropic:
        return f"von Mises {equivalent:.1f} MPa (allowable {allow.transverse:.1f})"
    if allow.bending is not None and section_mean is not None:
        tension = max(section_mean, 0.0)
        along_text = (
            f"along the material axis {along:+.1f} MPa: {tension:.1f} tension in the section (allowable "
            f"{allow.axial:.1f}) and {along - tension:+.1f} bending (allowable {allow.bending:.1f})"
        )
    else:
        along_text = f"along the material axis {along:+.1f} MPa (allowable {allow.axial:.1f} in tension)"
    return (
        f"transverse principal {principal:.1f} MPa (allowable {allow.across(principal):.1f}), {along_text} and "
        f"shear {shear:.1f} MPa (allowable {allow.shear:.1f})"
    )


def _named_regions(spec: FemSpec) -> list[tuple[str, Region]]:
    """Labeled regions of the supports and loads (where the mesh needs to be fine)."""
    named = [(f"support {sup.name}", sup.region) for sup in spec.supports]
    for body in spec.rigid_bodies:
        named += [(f"rigid body {body.name} seat #{index}", seat) for index, seat in enumerate(body.seats, start=1)]
    for case in spec.load_cases:
        for index, load in enumerate(case.loads, start=1):
            region = getattr(load, "region", None)
            if region is not None:
                named.append((f"load {case.name} #{index}", region))
    return named


def _load_regions(spec: FemSpec) -> list[Region]:
    """Regions of the loads and supports."""
    return [region for _, region in _named_regions(spec)]


def _patch_edges(spec: FemSpec, solved: Solved, case: str) -> dict[str, set[int]]:
    """Nodes on the outline of every loaded, supported and bonded patch, by label. A push-only
    support's patch is the part of it still in contact as the load case ended, since its stress
    peaks at the edge of that contact, not at the edge of the region. A bond's or a
    contact's outline is where a part ends on the other: a re-entrant corner. A fastening's is that
    of the faces it holds (all its nodes, if it holds no whole face)."""
    mesh = solved.mesh
    touching = {s.name: s for s in solved.supports.get(case, ()) if s.push_only}
    edges = {}
    for label, region in _named_regions(spec):
        faces = [c.face for c in cover_region(mesh, region)]
        held = touching.get(label.removeprefix("support ")) if label.startswith("support ") else None
        if held is not None:
            faces = [f for f in faces if held.own_nodes(f)]
        edges[label] = patch_edge_nodes(faces)
    for label, (first, second) in (solved.bonded | solved.touching).items():
        edges[label] = patch_edge_nodes(first) | patch_edge_nodes(second)
    for joint in solved.joints.get(case, ()):
        for fastened in joint.fastened:
            both = itertools.chain(*solved.touching[f"contact {joint.name}"])
            faces = [f for f in both if fastened.nodes.issuperset(f.nodes[3:])]
            outline = patch_edge_nodes(faces) or set(fastened.nodes)
            edges[f"fastening {fastened.name} of contact {joint.name}"] = outline
    return edges


def _held_cylinders(spec: FemSpec) -> dict[str, Cylinder]:
    """The cylinders that hold the part rigidly, by label: a rigid body's seats and the fixed
    (neither push-only nor elastic) supports. A cylinder holds a hole or a pin all round, so the
    stress next to the whole held surface is an artifact, not only at the patch's outline (the
    hole's rims)."""
    held = {
        f"support {sup.name}": sup.region
        for sup in spec.supports
        if isinstance(sup.region, Cylinder) and not sup.push_only and not sup.stiffness_n_mm3
    }
    for body in spec.rigid_bodies:
        for index, seat in enumerate(body.seats, start=1):
            if isinstance(seat, Cylinder):
                held[f"rigid body {body.name} seat #{index}"] = seat
    return held


def _unjudged(
    spec: FemSpec, mesh: Mesh, edges: dict[str, set[int]], size: float, distances: Mapping[str, float] | None = None
) -> set[int]:
    """Nodes within 1.5 element sizes ``size`` of a patch's outline (``edges``; within its own distance
    if ``distances`` has one) or of a cylinder that holds the part rigidly (inside it too): stress peaks
    there are artifacts."""
    radius, distances = 1.5 * size, distances or {}
    found = near_nodes(mesh, set().union(*(e for label, e in edges.items() if label not in distances)), radius)
    for label, distance in distances.items():
        found |= near_nodes(mesh, edges[label], distance)
    held = _held_cylinders(spec)
    if held:
        ids = np.fromiter(mesh.nodes, dtype=np.int64, count=len(mesh.nodes))
        points = np.array(list(mesh.nodes.values()), dtype=np.float64).reshape(-1, 3)
        for cylinder in held.values():
            found.update(ids[cylinder.distance_points(points) <= radius].tolist())
    return found


def _excluded_nodes(spec: FemSpec, solved: Solved, case: str, size: float) -> set[int]:
    """Nodes near the edges of loaded, supported (push-only ones: of their contact) and bonded
    patches, and near cylinders that hold the part rigidly, within 1.5 element sizes ``size``:
    stress peaks there are artifacts."""
    edges, distances = _judged_edges(solved, _patch_edges(spec, solved, case))
    return _unjudged(spec, solved.mesh, edges, size, distances)


def _judged_edges(solved: Solved, edges: dict[str, set[int]]) -> tuple[dict[str, set[int]], dict[str, float]]:
    """The patches' outlines (``edges``) with the exact ones of the bonds that say how far from them
    strength is judged, and those distances."""
    fixed = solved.fixed_edges
    return edges | {label: set(edge.outline) for label, edge in fixed.items()}, {
        label: edge.distance for label, edge in fixed.items()
    }


def _usual_strip_note(
    spec: FemSpec,
    solved: Solved,
    member: str,
    size: float,
    edges: dict[str, set[int]],
    judge: Callable[[set[int]], StressResult],
    safety_factor: float,
) -> str:
    """For a member with a bond that says how far from it strength is judged: that distance, and the
    utilization with the usual 1.5 element sizes left out instead."""
    own = {label: edge for label, edge in solved.fixed_edges.items() if member in edge.members}
    if not own:
        return ""
    strips = {label: 1.5 * edge.size for label, edge in solved.fixed_edges.items()}
    usual = judge(_unjudged(spec, solved.mesh, edges, size, strips))
    x, y, z = (round(c, 1) for c in solved.mesh.nodes[usual.robust_node])
    at: dict[float, list[str]] = {}
    for label, edge in own.items():
        at.setdefault(edge.distance, []).append(label)
    beside = " and ".join(
        f"{distance:g} mm beside {labels[0] if len(labels) == 1 else f'{len(labels)} bonds'}"
        for distance, labels in at.items()
    )
    widths = ", ".join(dict.fromkeys(f"{strips[label]:.2g} mm" for label in own))
    return (
        f"; judged from {beside}: with the usual 1.5 element sizes ({widths}) left out it would be "
        f"{usual.robust * safety_factor:.0%}, at {(x, y, z)}"
    )


def _bond_mesh_checks(groups: Sequence[Judged]) -> list[Check]:
    """The elements beside each bond with a distance of its own must be small enough for it."""
    return [
        Check(
            f"mesh beside {label}" + (f"/{group.tag}" if len(groups) > 1 else ""),
            edge.measured <= MAX_SHARE_OF_DISTANCE * edge.distance,
            f"elements of {edge.measured:.2g} mm, at most {MAX_SHARE_OF_DISTANCE * edge.distance:.2g} mm for strength "
            f"judged from {edge.distance:g} mm",
            value=round(edge.measured, 3),
            limit=round(MAX_SHARE_OF_DISTANCE * edge.distance, 3),
            unit="mm",
        )
        for group in groups
        for label, edge in group.solved.fixed_edges.items()
    ]


def _flat_element_note(groups: Sequence[Judged]) -> list[str]:
    """How many flat elements were taken off the bonded faces, if any."""
    flat = [
        f"{group.solved.flat_elements} of {len(group.solved.mesh.tets)} on the {group.tag} mesh"
        for group in groups
        if group.solved.flat_elements
    ]
    if not flat:
        return []
    return [
        "Elements that lay flat on a round bonded face were taken off it: tied there, they are stretched across "
        f"next to no thickness, and their stress means nothing ({' and '.join(flat)})"
    ]


def _judging_distances(subject: Subject, groups: Sequence[Judged]) -> str:
    """How far from a patch's edge strength is judged on each mesh: one distance, or each member's where they
    differ (it follows from the member's own element size)."""
    found = []
    for group in groups:
        distances = [f"{1.5 * view.size:.1f} mm" for view in group.solved.views]
        if len(set(distances)) == 1:
            text = distances[0]
        else:
            text = ", ".join(f"{p.name} {distance}" for p, distance in zip(subject.pieces, distances, strict=True))
        found.append(text + (f" on the {group.tag} mesh" if len(groups) > 1 else ""))
    return "; ".join(found)


def _kept_distance_note(subject: Subject, groups: Sequence[Judged], size_fields: Sequence[SizeField]) -> list[str]:
    """The members whose elements beside a bond are finer than their own size (``Bond.mesh_size_mm``), while
    strength is still judged from as far as their own size asks for."""
    found = []
    for group in groups:
        where = f" on the {group.tag} mesh" if len(groups) > 1 else ""
        for bond, label in zip(subject.bonds, joint_labels(subject.bonds), strict=True):
            if bond.judged_from_mm is not None:
                continue
            for piece, view, sizes in zip(subject.pieces, group.solved.views, size_fields, strict=True):
                for box in sizes.finer:
                    if box.label == label and box.size < box.usual_size:
                        allowed = 1.5 * view.size * box.size / box.usual_size
                        found.append(
                            f"{piece.name} at bond {label}: {1.5 * view.size:.1f} mm, not {allowed:.1f} mm{where}"
                        )
    if not found:
        return []
    return [
        "The finer mesh beside a bond (its `mesh_size_mm`) doesn't bring the judging distance closer: strength is "
        f"judged from 1.5 of the member's own element size, not of the elements there ({'; '.join(found)}). Higher "
        "stress closer to the bond is not in the utilization. For a weld of ductile metal under static load, "
        "`Bond.judged_from_mm` sets the distance"
    ]


def _coarse_wall_note(subject: Subject, groups: Sequence[Judged]) -> list[str]:
    """The members whose elements beside a bond are larger than the wall there, the worst first."""
    names = [piece.name for piece in subject.pieces]
    found = []
    for group in groups:
        where = f" on the {group.tag} mesh" if len(groups) > 1 else ""
        for bond, (label, sides) in zip(subject.bonds, group.solved.bonded.items(), strict=True):
            for name, patch in zip((bond.first, bond.second), sides, strict=True):
                size, wall = size_and_wall_beside(group.solved.views[names.index(name)], patch)
                if size > wall:
                    found.append((size / wall, f"{name} at {label}: {size:.2g} mm, wall {wall:.2g} mm{where}"))
    if not found:
        return []
    listed = "; ".join(text for _, text in sorted(found, key=lambda row: -row[0]))
    return [
        f"WARNING, coarse mesh: the elements beside these bonds are larger than the wall is thick ({listed}). Stress "
        "there may be far off, too high or too low, even where the two meshes agree on the stiffness. If one of them "
        "governs, or is near its limit, repeat with a finer mesh there (the bond's `mesh_size_mm`)"
    ]


def _nearest_patch(
    mesh: Mesh, node: int, edges: dict[str, set[int]], held: Mapping[str, Cylinder]
) -> tuple[str, float]:
    """The loaded or supported patch whose outline is closest to ``node``, and the distance; to a
    cylinder in ``held`` (see :func:`_held_cylinders`), the distance to its whole surface."""
    target = mesh.nodes[node]
    best = ("none", math.inf)
    for label, nodes in edges.items():
        for other in nodes:
            position = mesh.nodes[other]
            distance = math.sqrt(
                (target[0] - position[0]) ** 2 + (target[1] - position[1]) ** 2 + (target[2] - position[2]) ** 2
            )
            if distance < best[1]:
                best = (label, distance)
    for label, cylinder in held.items():
        distance = float(cylinder.distance_points(np.array([target], dtype=np.float64))[0])
        if distance < best[1]:
            best = (label, distance)
    return best


def _rounded(position: Vec3) -> Vec3:
    """A position to 0.1 mm, as results give it."""
    x, y, z = position
    return round(x, 1), round(y, 1), round(z, 1)


def _external_work(forces: Forces, results: Results) -> float:
    """Work of the applied nodal forces on the computed displacements (twice the strain energy;
    the couples on rigid ties work on their rotation)."""
    moved = {**results.displacement, **results.tie_motion}
    return sum(sum(f[i] * moved[n][i] for i in range(3)) for n, f in forces.items())


def _max_displacement(results: Results) -> float:
    """Largest displacement magnitude of a run."""
    return max(math.sqrt(sum(c * c for c in u)) for u in results.displacement.values())


@dataclass(frozen=True)
class RunOptions:
    """How a check is run."""

    size: float | None = None  #: element size near loads and supports (mm)
    refine: Literal["auto", "always", "never"] = "auto"
    graded: bool = True  #: coarse elements away from loads and supports
    solver: str = DEFAULT_SOLVER
    viz: bool = False  #: also write pictures and a .vtu per load case
    #: the project's spec (``"package.module:PROJECT"``): the part is exported in a subprocess
    project: str = ""
    #: folder of the official results a diagnostic run is compared with (``None``: compare with
    #: the previous run in the same folder)
    reference: Path | None = None
    #: push-only contact is searched first on a rougher mesh, and each finer mesh starts from the
    #: contact the one before found (``False``: every mesh from scratch, to compare)
    seed_contact: bool = True
    #: CPU seconds one CalculiX run may take (0: no limit; ``None``: from the mesh size, and on the
    #: fine mesh from how long the coarse mesh's runs took)
    ccx_timeout: float | None = None
    #: a quick run (``--quick``): a coarse mesh, never refined, results under ``_quick``, not a verdict
    quick: bool = False
    #: run an official check although the stored quick run for the same inputs failed
    bypass_quick_run: bool = False


def _size_field(
    spec: FemSpec,
    own_size: float | None,
    extent: float,
    options: RunOptions,
    fastenings: Sequence[Region] = (),
    bonds: Mapping[str, Bond] | None = None,
) -> SizeField:
    """Element sizes of a piece: fine near the loads, supports and ``fastenings``, coarser elsewhere. ``own_size``
    is a bonded member's own size near loads (``None``: the spec's). Beside those of its ``bonds`` (by
    label) that say how far from them strength is judged, the elements suit that distance, in a quick run too;
    beside those with an element size of their own, they have it where it is finer."""
    spec_size = own_size or spec.mesh_size_mm
    default = SMALL_PART_SIZE if extent <= SMALL_PART_LIMIT else LARGE_PART_SIZE
    coarsening = QUICK_COARSENING if options.quick else 1
    near = options.size or (spec_size or default) * coarsening
    finer = tuple(
        _box_beside(label, bond, near, coarsening)
        for label, bond in (bonds or {}).items()
        if bond.judged_from_mm is not None or bond.mesh_size_mm is not None
    )
    if not options.graded:
        return SizeField(near, near, finer=finer)
    far = GRADING * near if spec_size else min(GRADING * near, MAX_FAR_SIZE)
    margin = 2 * near
    boxes = []
    for region in [*_load_regions(spec), *fastenings]:
        low, high = region.bounds()
        boxes.append(
            (
                (low[0] - margin, low[1] - margin, low[2] - margin),
                (high[0] + margin, high[1] + margin, high[2] + margin),
            )
        )
    return SizeField(near, far, tuple(boxes), transition=3 * near, finer=finer)


def _box_beside(label: str, bond: Bond, near: float, coarsening: float) -> FineBox:
    """The box where the mesh suits the distance from which strength is judged beside ``bond``, or has the
    bond's own element size (times ``coarsening``) if that is finer. It reaches past the strip that is left out."""
    low, high = bond.region.bounds()
    usual, margin = near, 0.0
    if bond.judged_from_mm is not None:
        usual, margin = min(near, SHARE_OF_DISTANCE * bond.judged_from_mm), 2 * bond.judged_from_mm
    size = usual
    if bond.mesh_size_mm is not None:
        size, margin = min(usual, bond.mesh_size_mm * coarsening), max(margin, 2 * near)
    return FineBox(
        label,
        (low[0] - margin, low[1] - margin, low[2] - margin),
        (high[0] + margin, high[1] + margin, high[2] + margin),
        size,
        usual,
    )


def _strength_name(subject: Subject, piece: Piece, case: str) -> str:
    """``strength/<case>``, or for a bonded member ``strength/<member>/<case>``."""
    return f"strength/{case}" if subject.single else f"strength/{piece.name}/{case}"


def _piece_stress(solved: Solved, index: int, case: str) -> dict[int, Tensor]:
    """The nodal stresses of one piece in a load case."""
    stress = solved.results[case].stress
    return {n: stress[n] for n in solved.views[index].nodes}


def _judge(
    subject: Subject, solved: Solved, reference: Solved | None, cases: Sequence[LoadCase] | None = None
) -> list[Criterion]:
    """Strength (per piece) and displacement criteria of every load case (or of ``cases``) on one mesh."""
    spec = subject.spec
    mesh = solved.mesh
    rows = []
    for case in spec.load_cases if cases is None else cases:
        usual_edges = _patch_edges(spec, solved, case.name)
        edges, distances = _judged_edges(solved, usual_edges)
        safety_factor = case.safety_factor or spec.safety_factor
        run = solved.results[case.name]
        for index, piece in enumerate(subject.pieces):
            view = solved.views[index]
            excluded = _unjudged(spec, mesh, edges, view.size, distances)
            allow = _strengths(piece.part, case.sustained)
            judge = partial(stress_result, view, _piece_stress(solved, index, case.name), piece.axis, allow)
            stresses = judge(excluded)
            util = stresses.robust * safety_factor
            held = _held_cylinders(spec)
            patch, distance = _nearest_patch(mesh, stresses.robust_node, edges, held)
            where = _rounded(mesh.nodes[stresses.robust_node])
            note, mesh_change, raw_peak = "", None, None
            if stresses.peak * safety_factor > 1 >= util:
                beside, gap = _nearest_patch(mesh, stresses.peak_node, edges, held)
                raw_peak = RawPeak(stresses.peak * safety_factor, _rounded(mesh.nodes[stresses.peak_node]), beside)
                note = (
                    f"; raw peak {raw_peak.utilization:.2f} exceeds the limit next to a load or support edge: at "
                    f"{raw_peak.at}, {gap:.1f} mm from the edge of {beside}"
                )
            if reference:
                ref = stress_result(
                    reference.views[index],
                    _piece_stress(reference, index, case.name),
                    piece.axis,
                    allow,
                    _excluded_nodes(spec, reference, case.name, reference.views[index].size),
                )
                drift = (stresses.robust - ref.robust) / max(ref.robust, 1e-12)
                mesh_change = round(drift, 3)
                note += f"; peak stress changed {drift:+.0%} from the first mesh"
                if abs(drift) > 0.25:
                    note += " (sharp-corner singularity likely: judge with care)"
            note += _usual_strip_note(spec, solved, piece.name, view.size, usual_edges, judge, safety_factor)
            components = _stress_detail(
                run.stress[stresses.robust_node], piece.axis, allow, stresses.robust_section_mean
            )
            name = _strength_name(subject, piece, case.name)
            unit = "utilization (failure index × safety factor)"
            rows.append(
                Criterion(
                    name,
                    case.name,
                    round(util, 3),
                    1.0,
                    unit,
                    round(util, 3),
                    of_criterion(name, case.name, util, round(util, 3), 1.0, unit, where, patch, raw_peak),
                    ("" if subject.single else f"{piece.name} ({piece.part.material.name}): ")
                    + f"{stresses.robust_mode} governs at {where}, failure index "
                    f"{stresses.robust:.3f} × SF {safety_factor:g}; "
                    f"there: {components}; {distance:.1f} mm from the edge of {patch}{note}",
                    mesh_change,
                )
            )
        limits = spec.displacement_limits
        if not spec.has_limits and spec.default_displacement_limit_mm is not None:
            value, node = displacement_value(run.displacement, list(mesh.nodes), None)
            rows.append(
                _displacement_row(
                    "default_displacement",
                    case.name,
                    value,
                    spec.default_displacement_limit_mm,
                    node,
                    mesh,
                )
            )
        for lim in limits:
            if lim.load_cases and case.name not in lim.load_cases:
                continue
            nodes = nodes_in_region(mesh, lim.region)
            if not nodes:
                raise applied.SpecError(f"limit {lim.name}: the region contains no mesh nodes")
            value, node = displacement_value(run.displacement, nodes, lim.direction)
            rows.append(_displacement_row(lim.name, case.name, value, lim.limit_mm, node, mesh))
        ties = {tie.name: tie for tie in solved.ties}
        for rigid in spec.rigid_limits:
            if rigid.load_cases and case.name not in rigid.load_cases:
                continue
            translation, rotation = run.tie(ties[rigid.body])
            value = rigid.value(spec.rigid_body(rigid.body), translation, rotation)
            util = value / rigid.limit
            rows.append(
                Criterion(
                    rigid.name,
                    case.name,
                    round(value, 4),
                    rigid.limit,
                    rigid.unit,
                    round(util, 3),
                    of_criterion(rigid.name, case.name, util, round(value, 4), rigid.limit, rigid.unit),
                    f"motion of rigid body {rigid.body}",
                )
            )
        rows += _slip_rows(subject.joints, solved, case)
    return rows


def _slip_rows(joints: Sequence[PlacedJoint], solved: Solved, case: LoadCase) -> list[Criterion]:
    """Whether each screwed joint slips in a load case: the force along its face at the screw that carries most,
    against what friction holds there."""
    rows = []
    for placed in joints:
        joint = placed.joint
        if placed.clamp is None or not isinstance(joint, Screwed):
            continue
        slip = slip_of(
            placed.clamp,
            joint.preload_n,
            joint.friction,
            solved.mesh.nodes,
            solved.supports[case.name],
            solved.results[case.name],
        )
        name = f"slip/{joint.label}"
        value, limit, util = round(slip.demand_n, 3), round(slip.held_n, 3), slip.demand_n / slip.held_n
        count = len(placed.clamp.screws)
        rows.append(
            Criterion(
                name,
                case.name,
                value,
                limit,
                "N",
                round(util, 3),
                of_slip(name, case.name, util, value, limit),
                f"joint {joint.label} (Screwed) passes on {slip.force_n:.4g} N along its face and "
                f"{abs(slip.moment_n_mm):.4g} N·mm about the middle of its {count} screw{'s' if count > 1 else ''}: "
                f"{slip.demand_n:.4g} N at the one that carries most. Friction {joint.friction:g} holds "
                f"{slip.held_n:.4g} N at each (preload {joint.preload_n:g} N; the base presses on the face with "
                f"{slip.press_n:.4g} N in all)",
            )
        )
    return rows


def _joint_results(subject: Subject, reactions: Mapping[str, Mapping[str, Sequence[float]]]) -> dict[str, JointResult]:
    """What each joint of the spec was made into, and the force it puts on the part in each load case."""
    return {
        placed.joint.label: JointResult(
            placed.joint.kind,
            placed.made_of,
            [support.name for support in placed.supports],
            {
                case: [round(sum(found[s.name][i] for s in placed.supports), 3) for i in range(3)]
                for case, found in reactions.items()
            },
        )
        for placed in subject.joints
    }


def _equilibrium(cases: Sequence[LoadCase], solved: Solved) -> list[Check]:
    """Reactions must balance the loads, the body load's and those on held nodes included: their
    forces and their moments."""
    checks = []
    for case in cases:
        supports = solved.supports[case.name]
        # CalculiX reports a node's applied load as its reaction along an axis nothing holds; a held
        # rigid body's reaction is on its reference node
        held = applied.held_axes(supports, solved.ties)
        run, forces, body = solved.results[case.name], solved.forces[case.name], solved.body_forces[case.name]
        loads = dict(forces)
        for n, f in body.items():
            old = loads.get(n, (0.0, 0.0, 0.0))
            loads[n] = (old[0] + f[0], old[1] + f[1], old[2] + f[2])
        total = applied.net_force(loads, solved.ties)
        reactions = {n: applied.held_part(run.reaction.get(n, (0.0, 0.0, 0.0)), axes) for n, axes in held.items()}
        reaction = [sum(f[i] for f in reactions.values()) for i in range(3)]
        inertia = applied.net_force(body)
        scale = sum(math.sqrt(sum(c * c for c in f)) for f in forces.values()) + math.sqrt(sum(c * c for c in inertia))
        unbalance = math.sqrt(sum((total[i] + reaction[i]) ** 2 for i in range(3))) / (scale or 1.0)
        checks.append(
            Check(
                f"equilibrium/{case.name}",
                unbalance <= EQUILIBRIUM_TOL,
                f"reactions {tuple(round(c, 3) for c in reaction)} vs applied "
                f"{tuple(round(c, 3) for c in total)}"
                + (f" (body load {tuple(round(c, 3) for c in inertia)})" if body else "")
                + f": unbalance {unbalance:.2%}",
                value=round(unbalance, 4),
                limit=EQUILIBRIUM_TOL,
                unit="share of the load",
            )
        )
        checks.append(_moment_balance(case.name, solved, loads, reactions, scale))
    return checks


def _moment_balance(case: str, solved: Solved, loads: Forces, reactions: Forces, force_scale: float) -> Check:
    """The moments of the reactions must balance those of the loads, both about the middle of the
    mesh; the unbalance is a share of the loads (``force_scale``) at half the mesh's diagonal, plus the
    couples on rigid bodies."""
    points = np.array(list(solved.mesh.nodes.values()))
    low, high = points.min(axis=0), points.max(axis=0)
    about = (low + high) / 2
    ties = solved.ties
    applied_moment = applied.net_moment(solved.mesh, loads, about, ties)
    held_moment = applied.net_moment(solved.mesh, reactions, about, ties)
    couples = sum(float(np.linalg.norm(loads.get(tie.rotation_node, (0.0, 0.0, 0.0)))) for tie in ties)
    scale = force_scale * float(np.linalg.norm(high - low)) / 2 + couples
    unbalance = float(np.linalg.norm(applied_moment + held_moment)) / (scale or 1.0)
    return Check(
        f"moment_equilibrium/{case}",
        unbalance <= EQUILIBRIUM_TOL,
        f"moments of the reactions {tuple(round(float(c), 1) for c in held_moment)} vs of the loads "
        f"{tuple(round(float(c), 1) for c in applied_moment)} N·mm: unbalance {unbalance:.2%}",
        value=round(unbalance, 4),
        limit=EQUILIBRIUM_TOL,
        unit="share of the load",
    )


def _reactions(cases: Sequence[LoadCase], solved: Solved) -> dict[str, dict[str, list[float]]]:
    """The reaction on the part of each support, and of each held rigid body (``"rigid body
    <name>"``), in each of ``cases``: a support's is the sum of its
    :func:`~cadder.fem.applied.support_forces`, a body's is on its reference."""
    found: dict[str, dict[str, list[float]]] = {}
    for case in cases:
        run, supports = solved.results[case.name], solved.supports[case.name]
        found[case.name] = {}
        for support, forces in zip(supports, applied.support_forces(run, supports), strict=True):
            found[case.name][support.name] = [round(sum(f[i] for f in forces.values()), 3) for i in range(3)]
        for tie in solved.ties:
            if any(tie.held):
                force = applied.held_part(run.reaction.get(tie.reference_node, (0.0, 0.0, 0.0)), tie.held)
                found[case.name][f"rigid body {tie.name}"] = [round(c, 3) for c in force]
    return found


def _support_couples(cases: Sequence[LoadCase], solved: Solved) -> dict[str, dict[str, list[float]]]:
    """The couple each support's :func:`~cadder.fem.applied.support_forces` put on the part in each of ``cases``, about
    the middle of the faces in its region (a held rigid body's is none: it is free to turn)."""
    regions = {region.name: region.nodes for region in solved.regions}
    found: dict[str, dict[str, list[float]]] = {}
    for case in cases:
        run, supports = solved.results[case.name], solved.supports[case.name]
        found[case.name] = {}
        for support, forces in zip(supports, applied.support_forces(run, supports), strict=True):
            points = np.array([solved.mesh.nodes[n] for n in regions[support.name]]).reshape(-1, 3)
            if not len(points):  # other joints hold all its nodes
                continue
            couple = applied.net_moment(solved.mesh, forces, (points.min(axis=0) + points.max(axis=0)) / 2)
            found[case.name][support.name] = [round(float(c), 1) for c in couple]
    return found


def _convergence(cases: Sequence[LoadCase], first: Solved, second: Solved) -> list[Check]:
    """The compliance (external work) of each of ``cases`` must agree between the two meshes."""
    checks = []
    for case in cases:
        a, b = first.results[case.name], second.results[case.name]
        max_a, max_b = _max_displacement(a), _max_displacement(b)
        work_a = _external_work(first.forces[case.name], a)
        work_b = _external_work(second.forces[case.name], b)
        if work_b > 0:
            change = abs(work_b - work_a) / work_b
            metric = f"external work {work_a:.4g} → {work_b:.4g} N·mm"
        else:
            change, metric = abs(max_b - max_a) / max(max_b, 1e-12), "largest displacement"
        checks.append(
            Check(
                f"convergence/{case.name}",
                change <= CONVERGENCE_TOL,
                f"{metric} ({change:.1%} change); largest displacement {max_a:.4f} → "
                f"{max_b:.4f} mm ({abs(max_b - max_a) / max(max_b, 1e-12):.1%})",
                round(change, 4),
                round(change, 4),
                CONVERGENCE_TOL,
                "change between the meshes",
            )
        )
    return checks


def _pictures(
    subject: Subject,
    groups: Sequence[Judged],
    criteria: list[Criterion],
    work: Path,
    log: Callable[[str], None],
) -> list[str]:
    """Render pictures and a .vtu of every load case into ``work/viz``, each from the mesh that judged it."""
    spec = subject.spec
    data_files = []
    for case, final in ((case, group.solved) for group in groups for case in group.cases):
        safety_factor = case.safety_factor or spec.safety_factor
        run = final.results[case.name]
        util: dict[int, float] = {}
        hotspots = []
        for index, piece in enumerate(subject.pieces):
            allow = _strengths(piece.part, case.sustained)
            stresses = _piece_stress(final, index, case.name)
            util |= node_utilization(final.views[index], stresses, piece.axis, allow, safety_factor)
            excluded = _excluded_nodes(spec, final, case.name, final.views[index].size)
            found = stress_result(final.views[index], stresses, piece.axis, allow, excluded)
            hotspots.append((found.robust, found.robust_node))
        rows = [c for c in criteria if c.case == case.name]
        lines = [f"{subject.name} / {case.name}: {status_of([reason for c in rows for reason in c.reasons]).value}"]
        lines += [
            f"{c.name}: {c.value:g} of {c.limit:g} {c.unit.split()[0]} ({c.utilization:.0%}) {c.status.value}"
            for c in rows
        ]
        path = work / f"viz_{case.name}.json"
        write_case_data(
            path,
            part=subject.name,
            case=case.name,
            mesh=final.mesh,
            displacement=run.displacement,
            utilization=util,
            hotspot=max(hotspots)[1],
            marks=[],
            lines=lines,
        )
        data_files.append(path)
    log("  rendering pictures")
    try:
        written = render(data_files, work / "viz")
    finally:
        for path in data_files:
            path.unlink(missing_ok=True)
    return [f"viz/{f.name}" for f in written]


def _baseline(path: Path, source: str) -> dict[str, object]:
    """What a run is compared with: the verdict and utilizations of the result in ``path``."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text())
    return {
        "source": source,
        "finished": data.get("finished", ""),
        "status": data.get("status", ""),
        "utilization": {criterion_key(c["name"], c["case"]): c["utilization"] for c in data.get("criteria", [])},
    }


def _meshers(solved: Solved) -> str:
    """What made the meshes of ``solved`` (its pieces', comma-separated where they differ)."""
    return ", ".join(sorted({view.mesher for view in solved.views}))


def _mesher_notes(solved: Solved) -> list[str]:
    """What the result should say about how its mesh was made, if not by gmsh as usual."""
    meshers = {view.mesher for view in solved.views} - {GMSH}
    notes = []
    if TETWILD in meshers:
        notes.append(
            "meshed by fTetWild, as gmsh failed on the STL: its meshes differ slightly from run to run, "
            "and so do the results (by a few percent)"
        )
    if GMSH_COLLAPSED in meshers:
        notes.append(
            f"meshed by gmsh after collapsing needle triangles of the STL (moving its surface by up to "
            f"{COLLAPSE_TOL} mm), as gmsh failed on the STL itself"
        )
    return notes


def _keep_only(work: Path, groups: Sequence[Judged]) -> None:
    """Keep each load case's files from the mesh that judged it, and the other files of the last
    (finest) mesh, under the fixed name ``final``; the coarse mesh keeps its own other files (its
    mesh) when it judges a case too; delete the rest."""
    judged = {case.name: group.tag for group in groups for case in group.cases}
    for path in [*work.glob("rough*"), *work.glob("coarse*"), *work.glob("fine*")]:
        tag = path.name.split(".")[0].split("_")[0]
        rest = path.name[len(tag) :]
        case = max((name for name in judged if rest.startswith(f"_{name}")), key=len, default=None)
        if case is not None:
            keep = "final" if judged[case] == tag else None
        elif tag == groups[-1].tag:
            keep = "final"
        else:
            keep = tag if tag in judged.values() else None
        if keep is None:
            path.unlink()
        elif keep != tag:
            path.rename(path.with_name(keep + rest))


def _prepare_geometry(
    subject: Subject,
    work: Path,
    options: RunOptions,
    stl: Path | Mapping[str, Path] | None,
    log: Callable[[str], None],
) -> list[CleanStl]:
    """The cleaned STL of every piece, in the check's frame. A part is exported (in its analysis
    frame) unless ``stl`` gives it: its file, or for a bonded check its file by part name. A
    bonded check keeps each part's cleaned STL as ``part_<part>.stl`` (what its geometry hash
    is made of) and each placed member as ``member_<member>.stl``."""
    log(f"  exporting and cleaning the STL ({FEM_FACETS} facets per hole)")
    if subject.single:
        raw = stl if isinstance(stl, Path) else work / "part_raw.stl"
        if not isinstance(stl, Path):
            export_part_stl(subject.name, raw, options.project)
        return [clean_stl(raw, work / "part.stl")]
    given = stl if isinstance(stl, Mapping) else {}
    parts: dict[str, Path] = {}
    for piece in subject.pieces:
        name = piece.part.name
        if name in parts:
            continue
        raw = given.get(name) or work / f"part_{name}_raw.stl"
        if name not in given:
            export_part_stl(name, raw, options.project)
        parts[name] = clean_stl(raw, work / f"part_{name}.stl").path
    cleaned = []
    for piece in subject.pieces:
        placed = work / f"member_{piece.name}_placed.stl"
        place_stl(parts[piece.part.name], placed, piece.placement or np.eye(4).tolist())
        cleaned.append(clean_stl(placed, work / f"member_{piece.name}.stl"))
        placed.unlink()
    return cleaned


def analyze(
    target: MaterialPart | BondedCheck,
    out_dir: Path,
    options: RunOptions = RunOptions(),
    log: Callable[[str], None] = print,
    stl: Path | Mapping[str, Path] | None = None,
    attempts: list[FailedAttempt] | None = None,
) -> FemResult:
    """Check a part (or a bonded check of several) against its FEM spec; files go to
    ``out_dir/<name>/``.

    A first mesh is solved; a finer one only if a criterion is close enough to its limit for
    discretization error to matter (or if asked). ``stl`` supplies the geometry directly (tests):
    a part's file, or a bonded check's files by part name (each in its analysis frame); otherwise
    the parts are exported. The meshes whose solve fails are in the result, and are added to
    ``attempts`` as they fail, for a caller that needs them when the check can't be run.
    """
    attempts = [] if attempts is None else attempts
    subject = subject_of(target)
    started = time.time()
    work = out_dir / subject.name
    work.mkdir(parents=True, exist_ok=True)
    if (work / "result.json").is_file():
        (work / "result.json").replace(work / PREVIOUS_RESULT)
    for old in work.glob("*"):
        if old.is_file() and old.name != PREVIOUS_RESULT and not old.name.startswith(CRASHED_INPUT):
            old.unlink()
    result = FemResult(subject.name, official=not options.quick, failed_attempts=attempts)
    if options.reference is not None:
        result.baseline = _baseline(options.reference / subject.name / "result.json", "the official result")
    else:
        result.baseline = _baseline(work / PREVIOUS_RESULT, "the previous run")

    cleans = _prepare_geometry(subject, work, options, stl, log)
    subject = with_joints(subject, [c.path for c in cleans])
    spec = subject.spec
    size_fields = [
        _size_field(
            spec,
            piece.mesh_size_mm,
            max(c.bbox[1][i] - c.bbox[0][i] for i in range(3)),
            options,
            [f.region for c in subject.contacts if piece.name in (c.first, c.second) for f in c.fastenings],
            {
                label: bond
                for label, bond in zip(joint_labels(subject.bonds), subject.bonds, strict=True)
                if piece.name in (bond.first, bond.second)
            },
        )
        for piece, c in zip(subject.pieces, cleans, strict=True)
    ]
    stls = [c.path for c in cleans]
    spacing = min(sizes.near for sizes in size_fields)
    members = None
    if subject.contacts:
        surfaces = [read_triangles(path) for path in stls]
        names = [piece.name for piece in subject.pieces]
        members = moving_members(names, subject.bonds, subject.contacts, spec, surfaces, spacing)
    free = mechanism(spec, stls, spacing, members)
    if free is not None:
        raise applied.SpecError(f"{subject.name}: {free}")

    rough = _rough_contact(subject, stls, size_fields, work, options, log, attempts, members)
    first = _mesh_and_solve(
        subject, stls, size_fields, work, "coarse", options, log, rough, rough, members=members, attempts=attempts
    )
    criteria = _judge(subject, first, None)
    refined = _cases_to_refine(spec, criteria, options)
    kept = tuple(case for case in spec.load_cases if case not in refined)
    groups = [Judged("coarse", first, spec.load_cases)]
    if refined:
        log(
            f"  a criterion is within {REFINE_BAND} of its limit: refining the mesh"
            + (f" for {_names(refined)} only" if kept else "")
        )
        finer = [sizes.scaled(1 / REFINEMENT) for sizes in size_fields]
        seed = first if options.seed_contact else None
        try:
            fine = _mesh_and_solve(
                subject, stls, finer, work, "fine", options, log, seed, first, refined, members, attempts=attempts
            )
        except (SolverTimeoutError, SolverMemoryError) as exc:
            log(f"    {exc}: keeping the coarse mesh's results")
            criteria = _coarse_only(result, first, criteria, refined, exc)
        else:
            groups = [*([Judged("coarse", first, kept)] if kept else []), Judged("fine", fine, refined)]
            fine_rows = _judge(subject, fine, first, refined)
            criteria = [
                row
                for case in spec.load_cases
                for row in (fine_rows if case in refined else criteria)
                if row.case == case.name
            ]
            result.checks += _convergence(refined, first, fine)
            result.notes.append(
                f"two meshes ({len(first.mesh.tets)} and {len(fine.mesh.tets)} tets)"
                + (
                    f"; {_names(kept)} judged on the coarse one only: no criterion of "
                    f"{'it' if len(kept) == 1 else 'them'} within {REFINE_BAND} of its limit, so "
                    "refinement would not change a verdict (and there is no convergence check)"
                    if kept
                    else ""
                )
            )
    else:
        result.notes.append(
            f"single mesh ({len(first.mesh.tets)} tets): no criterion within {REFINE_BAND} of its "
            "limit, so refinement would not change a verdict"
        )
    final = groups[-1].solved
    result.notes += list(dict.fromkeys(note for group in groups for note in _mesher_notes(group.solved)))
    if rough is not None:
        result.notes.append(f"push-only contact first found on a rough mesh ({len(rough.mesh.tets)} tets)")
    result.criteria = criteria
    result.notes += _case_notes(spec, groups)
    result.checks += [check for group in groups for check in _equilibrium(group.cases, group.solved)]
    result.checks += _bond_mesh_checks(groups)
    reactions = {case: found for group in groups for case, found in _reactions(group.cases, group.solved).items()}
    result.reactions = {case.name: reactions[case.name] for case in spec.load_cases}
    result.joints = _joint_results(subject, result.reactions)
    couples = {case: found for group in groups for case, found in _support_couples(group.cases, group.solved).items()}
    result.couples = {case.name: couples[case.name] for case in spec.load_cases}
    pulls = {case.name: support_pulls(spec, case, group.solved) for group in groups for case in group.cases}
    result.pulls = {case.name: pulls[case.name] for case in spec.load_cases}
    stl_volume = sum(c.volume_mm3 for c in cleans)
    volumes = [(group.tag, group.solved.mesh.volume()) for group in groups]
    result.checks.append(
        Check(
            "volume",
            all(abs(vol - stl_volume) / stl_volume <= VOLUME_TOL for _, vol in volumes),
            ", ".join(f"{mesh + ' ' if len(volumes) > 1 else ''}mesh {vol:.0f}" for mesh, vol in volumes)
            + f" vs STL {stl_volume:.0f} mm³",
            value=round(max(abs(vol - stl_volume) / stl_volume for _, vol in volumes), 4),
            limit=VOLUME_TOL,
            unit="share of the volume",
        )
    )
    near_far = [
        {"near": f.near, "far": f.far} | {f"beside bond {box.label}": round(box.size, 3) for box in f.finer}
        for f in size_fields
    ]
    result.mesh = {
        "element_size_mm": near_far[0]
        if subject.single
        else {piece.name: sizes for piece, sizes in zip(subject.pieces, near_far, strict=True)},
        "tets": len(final.mesh.tets),
        "mesher": _meshers(final),
        "solves": (rough.solves if rough else 0) + first.solves + (final.solves if final is not first else 0),
        "stl_triangles": sum(c.triangles for c in cleans),
        "stl_triangles_dropped": sum(c.dropped for c in cleans),
        "meshes": {group.tag: len(group.solved.mesh.tets) for group in groups},
        "judged_on": {case.name: group.tag for group in groups for case in group.cases},
    }
    result.assumed = _assumed_inputs(subject)
    result.notes.append(
        "Supports are fixed constraints (push-only ones keep only the nodes in contact, radial ones hold "
        "only along the radius, elastic ones are springs; no friction "
        f"or preload{' but those of the joints' if subject.joints else ''}), loads are spread over regions; "
        f"strength is judged away from the edges of loaded and supported patches "
        f"({_judging_distances(subject, groups)})"
        + (
            " and from every cylinder that holds the part rigidly (a seat or fixed support)"
            if _held_cylinders(spec)
            else ""
        )
    )
    if subject.bonds or not (subject.single or subject.contacts):
        tied = ", ".join(
            f"{label.removeprefix('bond ')} {min(sum(f.area for f in side) for side in sides):.0f} mm² "
            f"({final.tied_nodes[label]} nodes)"
            for label, sides in final.bonded.items()
        )
        result.notes.append(
            "Members are separate meshes tied on their bonded faces (glued: no slip, no gap), "
            f"each judged by its own material; bonded area {tied or 'none'}; strength is also judged away "
            "from the outline of each bond (where a glued part ends on the other)"
        )
        result.notes += _flat_element_note(groups) + _coarse_wall_note(subject, groups)
        result.notes += _kept_distance_note(subject, groups, size_fields)
    if subject.contacts:
        areas = ", ".join(
            f"{label.removeprefix('contact ')} {min(sum(f.area for f in side) for side in sides):.0f} mm²"
            for label, sides in final.touching.items()
        )
        result.notes.append(
            f"Members in contact ({areas}) only push on each other, without friction: they slide and lift off, "
            "except where a fastening holds them. Fastenings have no tightening force and are not checked "
            "themselves (their forces are in the notes above); strength is also judged away from the outline of "
            "each contact and fastening"
        )
    result.files = {
        "stl": "part.stl" if subject.single else "member_<member>.stl",
        "mesh": "final.msh" if subject.single else "final_mesh_<member>.msh",
        "inputs": "final_<case>.inp",
        "results": "final_<case>.frd",
    }
    if len(groups) > 1:
        result.files["coarse_mesh"] = "coarse.msh" if subject.single else "coarse_mesh_<member>.msh"
    if options.viz:
        try:
            result.pictures = _pictures(subject, groups, criteria, work, log)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            result.notes.append(f"pictures not written: {exc}")
    result.seconds = round(time.time() - started, 1)
    result.finished = datetime.datetime.now().isoformat(timespec="seconds")
    _keep_only(work, groups)
    (work / "result.json").write_text(json.dumps(result.to_dict(), indent=2))
    (work / "part.json").write_text(json.dumps(target.to_dict(), indent=2))
    return result


def _cases_to_refine(spec: FemSpec, criteria: Sequence[Criterion], options: RunOptions) -> tuple[LoadCase, ...]:
    """The load cases the fine mesh solves: those with a criterion inside :data:`REFINE_BAND` on the
    coarse mesh (a case further from its limit can't change the verdict), all of them with
    ``refine="always"``, none for a quick run or with ``refine="never"``."""
    if options.quick or options.refine == "never":
        return ()
    if options.refine == "always":
        return spec.load_cases
    near = {c.case for c in criteria if REFINE_BAND[0] <= c.utilization <= REFINE_BAND[1]}
    return tuple(case for case in spec.load_cases if case.name in near)


def _names(cases: Sequence[LoadCase]) -> str:
    return ", ".join(case.name for case in cases)


def _case_notes(spec: FemSpec, groups: Sequence[Judged]) -> list[str]:
    """The solves' notes (``"<case>: ..."``, how much of each push-only support stayed in contact),
    each case's from the mesh that judged it; a note of no case (the preload's) from the finest mesh."""
    names = [case.name for case in spec.load_cases]
    notes = []
    for group in groups:
        own = {case.name for case in group.cases}
        for note in group.solved.notes:
            case = next((name for name in names if note.startswith(f"{name}: ")), None)
            if case in own or (case is None and group is groups[-1]):
                notes.append(note)
    return notes


def _coarse_only(
    result: FemResult,
    coarse: Solved,
    criteria: list[Criterion],
    refined: Sequence[LoadCase],
    why: SolverTimeoutError | SolverMemoryError,
) -> list[Criterion]:
    """The coarse mesh's ``criteria``, those of the ``refined`` cases marked as such, when the fine
    mesh couldn't be solved (out of time, or too large for the machine's memory): the check is
    inconclusive (a criterion is too close to its limit for the coarse mesh to decide it), and says why."""
    result.checks.append(Check("fine mesh solved", False, str(why)))
    stopped = (
        "was stopped at its time limit"
        if isinstance(why, SolverTimeoutError)
        else "would need more memory than the solves may take"
    )
    result.notes.append(
        f"coarse mesh only ({len(coarse.mesh.tets)} tets): the fine mesh's solve {stopped}, so the "
        f"criteria of {_names(refined)} are the coarse mesh's and can't decide a verdict this close to a limit"
    )
    names = {case.name for case in refined}
    return [
        dataclasses.replace(c, detail=f"{c.detail}; coarse mesh".lstrip("; ")) if c.case in names else c
        for c in criteria
    ]


def _displacement_row(name: str, case: str, value: float, limit: float, node: int, mesh: Mesh) -> Criterion:
    """A displacement criterion row."""
    where = _rounded(mesh.nodes[node])
    util = value / limit
    return Criterion(
        name,
        case,
        round(value, 4),
        limit,
        "mm",
        round(util, 3),
        of_criterion(name, case, util, round(value, 4), limit, "mm", where),
        f"max at {where}",
    )


def _assumed_inputs(subject: Subject) -> list[str]:
    """Inputs that are assumptions, not measurements."""
    spec = subject.spec
    items: list[str] = []
    for piece in subject.pieces:
        items += [item for item in piece.part.assumed_inputs() if item not in items]
    items += [item for joint in spec.joints for item in joint.assumed_inputs()]
    items += [f"load case {c.name}: {c.source}" for c in spec.load_cases if c.assumed]
    items += [f"limit {lim.name}" for lim in spec.displacement_limits if lim.assumed]
    items += [f"limit {rigid.name}" for rigid in spec.rigid_limits if rigid.assumed]
    return items


def run_checks(
    parts: Mapping[str, MaterialPart],
    names: list[str],
    out_dir: Path,
    verdicts: Path | None,
    options: RunOptions = RunOptions(),
    log: Callable[[str], None] = lambda text: print(text, flush=True),
    record: bool = True,
    bonded: Mapping[str, BondedCheck] | None = None,
    verbose: bool = True,
) -> list[FemResult]:
    """Check the named parts (of ``parts``, the project's parts with a material) and bonded checks
    (of ``bonded``), write reports, ``run.log`` and the verdicts file, and end each with its
    summary. With ``verbose`` the solver log goes to ``log`` as well as to ``run.log``; without it
    ``log`` gets only the summary."""
    bonded = bonded or {}
    unknown = [n for n in names if n not in parts and n not in bonded]
    if unknown:
        defined = ", ".join([*parts, *bonded])
        raise SystemExit(f"No material or FEM data: {', '.join(unknown)}. Defined: {defined}")
    targets: list[str] = []
    for name in names:
        base = parts[name].mirror_of if name in parts else None
        if base:
            log(f"{name}: exact mirror image of {base}; its check applies")
        if (base or name) not in targets:
            targets.append(base or name)
    if not options.quick and not options.bypass_quick_run and options.reference is None and record:
        refused = [
            m
            for n in targets
            if (m := quick_refusal(out_dir, bonded[n] if n in bonded else parts[n], options.project))
        ]
        if refused:
            raise SystemExit("\n".join(refused))
    results = []
    for name in targets:
        lines: list[str] = []

        def note(text: str, lines: list[str] = lines) -> None:
            lines.append(text)
            if verbose:
                log(text)

        folder = out_dir / name
        note(f"{name}:")
        began = time.monotonic()
        target: MaterialPart | BondedCheck = bonded[name] if name in bonded else parts[name]
        attempts: list[FailedAttempt] = []
        try:
            result = analyze(target, out_dir, options, note, attempts=attempts)
        except (RuntimeError, applied.SpecError) as exc:
            note(f"  check could not be run: {exc}")
            result = FemResult(
                name,
                notes=[f"the check could not be run: {exc}"],
                official=not options.quick,
                error=str(exc) or type(exc).__name__,
                failed_attempts=attempts,
            )
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "report.md").write_text(markdown(result))
            if options.quick:  # what the official run's refusal reads
                (folder / "result.json").write_text(json.dumps(result.to_dict(), indent=2))
                (folder / "part.json").write_text(json.dumps(target.to_dict(), indent=2))
            (folder / RUN_LOG).write_text("\n".join(lines) + "\n")
            results.append(result)
            log(_ended(result, folder, options))
            log(f"{name}: ended after {elapsed_text(time.monotonic() - began)}")
            continue
        (folder / "report.md").write_text(markdown(result))
        if verdicts is not None and record:
            update_verdicts(verdicts, target, result, geometry_hash(folder, target))
        results.append(result)
        (folder / RUN_LOG).write_text("\n".join(lines) + "\n")
        log(_ended(result, folder, options))
        log(f"{name}: ended after {elapsed_text(time.monotonic() - began)}")
    return results


def _ended(result: FemResult, folder: Path, options: RunOptions) -> str:
    """What a check ends with: its summary, a few lines."""
    data = result.to_dict()
    info = {
        "name": result.part,
        "stale": [],
        "official": options.reference is None and result.official,
        "quick": options.quick,
        **data["summary"],  # type: ignore[dict-item]
    }
    return block(info, data["criteria"], folder)  # type: ignore[arg-type]
