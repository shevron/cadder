"""The FEM runner against closed-form results, and its building blocks."""

import _thread
import dataclasses
import hashlib
import json
import math
import multiprocessing
import os
import re
import signal
import threading
import time
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
from demo.project import LIBRARY

from beams import LOAD_N, H, L, W, pinned_beam_spec
from cadder.assembly import AssemblyCheck, AssemblyLimit, AssemblyTerm
from cadder.cad import cube, cylinder, export
from cadder.cli import stopped_by_signals
from cadder.fem import ccx, pool, solve, verdicts
from cadder.fem.applied import (
    SpecError,
    force_on_region,
    moment_on_region,
    net_force,
    net_moment,
    rigid_load,
    with_held_loads,
)
from cadder.fem.assembly import AssemblyResult, assembly_status_lines, update_verdicts
from cadder.fem.ccx import (
    Body,
    DeckError,
    Radial,
    Results,
    RigidTie,
    SolveCancelledError,
    SolverMaterial,
    SolverMissingError,
    SolverTimeoutError,
    Supports,
    local_axes,
    run_ccx,
    scaled_limit,
    size_limit,
    write_input,
)
from cadder.fem.evaluate import (
    Status,
    Strengths,
    failure_index,
    failure_indices,
    worst,
)
from cadder.fem.mesh import Mesh, TriFace, cover_region, covered_weights, read_msh
from cadder.fem.report import fem_state, file_hash, mark_geometry, markdown, spec_hash, status_lines
from cadder.fem.result import FemResult, criterion_key
from cadder.fem.runner import (
    GRADING,
    MAX_FAR_SIZE,
    REFINEMENT,
    RunOptions,
    _excluded_nodes,
    _held_cylinders,
    _nearest_patch,
    _patch_edges,
    _size_field,
    analyze,
    ccx_limit,
)
from cadder.fem.solve import Solved, map_contact, proportional, update_contact
from cadder.fem.stl import clean_stl
from cadder.part import (
    Acceleration,
    DisplacementLimit,
    FemSpec,
    Force,
    LoadCase,
    PrintedPart,
    RigidBody,
    RigidLoad,
    RigidShiftLimit,
    RigidTiltLimit,
    Support,
    plain,
)
from cadder.regions import Box, Cylinder, Placement, clamp_zone
from cadder.testing.plugin import needs_solvers
from cadder.tools import find_ccx


def beam_part(build_direction: tuple[float, float, float]) -> PrintedPart:
    """A cantilever along x, fixed at x = 0, loaded by LOAD_N down at the free end."""
    spec = FemSpec(
        load_cases=(
            LoadCase(
                "tip",
                "",
                (
                    Force(
                        Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1), facing=(1, 0, 0)),
                        (0, 0, -LOAD_N),
                    ),
                ),
                "test",
            ),
        ),
        supports=(Support("wall", Box((-0.5, -1, -1), (0.5, W + 1, H + 1), facing=(-1, 0, 0)), ""),),
        displacement_limits=(
            DisplacementLimit("tip", Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1)), 5.0, (0, 0, 1)),
        ),
    )
    profile = LIBRARY.profile()
    return PrintedPart(
        name="beam",
        description="test beam",
        builder=lambda: cube([L, W, H]),
        build_direction=build_direction,
        profile=profile,
        material=LIBRARY.material(profile.material),
        fem=spec,
    )


def expected_tip(modulus_along_beam: float, shear_modulus: float) -> float:
    """Timoshenko tip deflection of the beam."""
    inertia = W * H**3 / 12
    bending = LOAD_N * L**3 / (3 * modulus_along_beam * inertia)
    shear = LOAD_N * L / (5 / 6 * shear_modulus * W * H)
    return bending + shear


@needs_solvers
@pytest.mark.parametrize(
    ("build", "modulus"),
    [((0, 0, 1), "e_transverse_mpa"), ((1, 0, 0), "e_axial_mpa")],
    ids=["layers flat", "layers across the beam"],
)
def test_cantilever_matches_timoshenko(tmp_path, build, modulus):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    result = analyze(
        beam_part(build),
        tmp_path,
        RunOptions(size=4.0, refine="always", graded=False),
        log=lambda _: None,
        stl=stl,
    )
    eff = beam_part(build).effective_properties()
    expected = expected_tip(eff[modulus], eff["g_axial_mpa"])
    tip = next(c for c in result.criteria if c.name == "tip")
    assert tip.value == pytest.approx(expected, rel=0.03)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]


TIP = (L, W / 2, H / 2)  #: the rigid block's reference: the middle of the beam's end face


def rigid_tip_beam_part() -> PrintedPart:
    """The cantilever of :func:`beam_part` with a rigid block on its end face, loaded through it."""
    end_face = Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1), facing=(1, 0, 0))
    spec = FemSpec(
        load_cases=(LoadCase("tip", "", (RigidLoad("block", force=(0, 0, -LOAD_N)),), "test"),),
        supports=(Support("wall", Box((-0.5, -1, -1), (0.5, W + 1, H + 1), facing=(-1, 0, 0)), ""),),
        rigid_bodies=(RigidBody("block", (end_face,), TIP, "a stiff block on the end face"),),
        rigid_limits=(
            RigidShiftLimit("drop", "block", 5.0, (0, 0, 1)),
            RigidTiltLimit("slope", "block", 5.0, (1, 0, 0)),
        ),
    )
    profile = LIBRARY.profile()
    return PrintedPart(
        name="rigid_tip_beam",
        description="test beam with a rigid block",
        builder=lambda: cube([L, W, H]),
        build_direction=(0, 0, 1),
        profile=profile,
        material=LIBRARY.material(profile.material),
        fem=spec,
    )


@needs_solvers
def test_a_rigid_body_moves_with_the_beam_end_it_is_fastened_to(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = rigid_tip_beam_part()
    result = analyze(part, tmp_path, RunOptions(size=4.0, refine="always", graded=False), lambda _: None, stl)
    properties = part.effective_properties()
    slope = math.degrees(LOAD_N * L**2 / (2 * properties["e_transverse_mpa"] * W * H**3 / 12))
    rows = {c.name: c for c in result.criteria}
    drop = expected_tip(properties["e_transverse_mpa"], properties["g_axial_mpa"])
    assert rows["drop"].value == pytest.approx(drop, rel=0.03)
    assert rows["slope"].value == pytest.approx(slope, rel=0.03)
    assert rows["slope"].unit == "°"
    assert "default_displacement" not in rows
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]


def pinned_beam_part() -> PrintedPart:
    """The beam simply supported: each end face on a rigid block held at the face's middle, free
    to turn (a pin), the far one free along the beam; a small patch on the top edge stops the
    beam spinning about its axis. Loaded by LOAD_N down at mid-span."""
    spec = pinned_beam_spec(tilt_limit=True)
    profile = LIBRARY.profile()
    return PrintedPart(
        name="pinned_beam",
        description="test beam on two pins",
        builder=lambda: cube([L, W, H]),
        build_direction=(0, 0, 1),
        profile=profile,
        material=LIBRARY.material(profile.material),
        fem=spec,
    )


@needs_solvers
def test_a_held_rigid_body_is_a_pin_that_carries_no_moment(tmp_path):
    """On two held blocks the beam bends as a simply supported one (Timoshenko) and its ends turn
    freely (PL²/16EI); the blocks' reactions balance the load."""
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = pinned_beam_part()
    result = analyze(part, tmp_path, RunOptions(size=4.0, refine="never", graded=False), lambda _: None, stl)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    eff = part.effective_properties()
    modulus, shear_modulus, inertia = eff["e_transverse_mpa"], eff["g_axial_mpa"], W * H**3 / 12
    expected = LOAD_N * L**3 / (48 * modulus * inertia) + LOAD_N * L / (4 * 5 / 6 * shear_modulus * W * H)
    middle = next(c for c in result.criteria if c.name == "middle")
    assert middle.value == pytest.approx(expected, rel=0.08)
    slope = next(c for c in result.criteria if c.name == "slope")
    assert slope.value == pytest.approx(math.degrees(LOAD_N * L**2 / (16 * modulus * inertia)), rel=0.1)
    balance = next(c for c in result.checks if c.name == "equilibrium/middle")
    found = re.search(r"reactions \(([^)]*)\)", balance.detail)
    assert found is not None, balance.detail
    assert [float(c) for c in found.group(1).split(",")] == pytest.approx([0.0, 0.0, LOAD_N], abs=1e-3)


@needs_solvers
def test_a_support_reaching_a_rigid_body_seat_leaves_its_nodes_to_the_body(tmp_path):
    """A support region that reaches a rigid body's seat (the spin stop running onto the pinned end
    face's top edge) doesn't hold the nodes the body moves: CalculiX can't do both, and the beam
    still bends as a simply supported one."""
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = pinned_beam_part()
    stop = Support("no_spin", Box((-1, -1, H - 0.5), (6, W + 1, H + 0.5), facing=(0, 0, 1)), "", (False, True, False))
    part = dataclasses.replace(part, fem=dataclasses.replace(part.fem, supports=(stop,)))
    result = analyze(part, tmp_path, RunOptions(size=4.0, refine="never", graded=False), lambda _: None, stl)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    eff = part.effective_properties()
    modulus, shear_modulus, inertia = eff["e_transverse_mpa"], eff["g_axial_mpa"], W * H**3 / 12
    expected = LOAD_N * L**3 / (48 * modulus * inertia) + LOAD_N * L / (4 * 5 / 6 * shear_modulus * W * H)
    middle = next(c for c in result.criteria if c.name == "middle")
    assert middle.value == pytest.approx(expected, rel=0.08)


def test_a_deck_keeps_within_calculix_line_limits(tmp_path):
    """CalculiX reads at most 16 entries (and 132 characters) a line: no card of a deck with many
    nodes, supports, rigid bodies and loads may run on."""
    nodes = {n: (float(n), 0.0, 0.0) for n in range(1, 401)}
    tets = [tuple(range(i, i + 10)) for i in range(1, 391, 10)]
    supports = [Supports(frozenset(range(1, 101)), (True, False, True), "seat")]
    ties = [
        RigidTie(
            f"t{i}",
            frozenset(range(101 + 10 * i, 111 + 10 * i)),
            1_000_000 + 2 * i,
            1_000_001 + 2 * i,
            (0.0, 0.0, 0.0),
            (True, True, i % 2 == 0),
        )
        for i in range(30)
    ]
    deck = tmp_path / "case.inp"
    write_input(
        deck, Mesh(nodes, tets, [], 1.0), (), supports, {n: (0.0, 0.0, -1.0) for n in range(300, 401)}, ties=ties
    )
    lines = deck.read_text().splitlines()
    long = [ln for ln in lines if len(ln) > 132 or len(ln.split(",")) > 16]
    assert not long, long[:3]
    start = lines.index("*NSET, NSET=TIEPOINTS") + 1
    assert lines[start : start + 60] == [str(n) for tie in ties for n in (tie.reference_node, tie.rotation_node)]


@needs_solvers
def test_a_deck_calculix_cannot_read_is_reported_as_such(tmp_path):
    """A card CalculiX can't read is a deck error (no other mesh helps), with its message whole."""
    deck = tmp_path / "long.inp"
    deck.write_text(
        "\n".join(
            [
                "*NODE",
                "1,0,0,0",
                "2,1,0,0",
                "3,0,1,0",
                "4,0,0,1",
                "*ELEMENT, TYPE=C3D4, ELSET=EALL",
                "1,1,2,3,4",
                "*NSET, NSET=FIX",
                ",".join(str(n) for n in range(1, 30)),
                "*MATERIAL, NAME=M",
                "*ELASTIC",
                "1000,0.3",
                "*SOLID SECTION, ELSET=EALL, MATERIAL=M",
                "*STEP",
                "*STATIC",
                "*BOUNDARY",
                "1,1,3",
                "*END STEP",
            ]
        )
        + "\n"
    )
    with pytest.raises(DeckError, match="more than 16 entries"):
        run_ccx(deck)


def test_a_held_rigid_body_is_described_and_hashed_only_when_held():
    body = RigidBody("pin", (Box((0, 0, 0), (1, 1, 1)),), (0.0, 0.0, 0.0), "a pin")
    assert "held" not in json.dumps(plain(body))
    held = dataclasses.replace(body, held=(False, True, True))
    assert plain(held)["held"] == [False, True, True]
    spec = FemSpec((LoadCase("a", "", (), "test"),), (), rigid_bodies=(held,))
    assert any("held along yz" in line for line in spec.describe())


def test_a_rigid_load_away_from_the_reference_adds_its_couple():
    tie = RigidTie("motor", frozenset({1, 2}), 10, 11, (0.0, 0.0, 0.0))
    forces = rigid_load(tie, RigidLoad("motor", force=(2.0, 0.0, 0.0), moment=(0, 0, 1.0), point=(0.0, 3.0, 0.0)))
    assert forces[10] == (2.0, 0.0, 0.0)
    assert forces[11] == pytest.approx((0.0, 0.0, 1.0 - 6.0))
    assert net_force(forces, ties=[tie]) == (2.0, 0.0, 0.0)


def test_rigid_limits_judge_a_point_on_the_body_and_the_tilt_of_its_axis():
    body = RigidBody("motor", (Box((0, 0, 0), (1, 1, 1)),), (0.0, 0.0, 0.0), "")
    rotation = (0.0, 0.0, math.radians(1.0))
    tip = RigidShiftLimit("tip", "motor", 1.0, (0, 1, 0), point=(10.0, 0.0, 0.0))
    assert tip.value(body, (0.0, 0.5, 0.0), rotation) == pytest.approx(0.5 + 10 * math.radians(1.0))
    assert RigidTiltLimit("tilt", "motor", 1.0, (1, 0, 0)).value(body, (0, 0, 0), rotation) == pytest.approx(1.0)
    assert RigidTiltLimit("spin", "motor", 1.0, (0, 0, 1)).value(body, (0, 0, 0), rotation) == pytest.approx(0.0)


def test_a_rigid_load_or_limit_must_name_a_rigid_body():
    support = (Support("wall", Box((0, 0, 0), (1, 1, 1)), ""),)
    with pytest.raises(ValueError, match="no rigid body"):
        FemSpec((LoadCase("a", "", (RigidLoad("motor"),), "test"),), support)
    tilt = RigidTiltLimit("t", "motor", 1, (1, 0, 0))
    with pytest.raises(ValueError, match="rigid body"):
        FemSpec((LoadCase("a", "", (), "test"),), support, rigid_limits=(tilt,))


def test_a_clamp_zone_is_a_ring_on_the_face_under_the_pressure_cone():
    zone = clamp_zone((0.0, 5.0, 0.0), (0, -1, 0), head_dia=5.5, grip=5.0, hole_dia=3.4)
    assert zone.facing == (0, -1, 0)
    assert zone.inner_radius == pytest.approx(1.7)
    assert 2.75 < zone.radius < 2.75 + 5.0


def resting_beam_part(load_z: float) -> PrintedPart:
    """The cantilever of :func:`beam_part`, its bottom face resting on a base (a push-only
    support), loaded at the free end by ``load_z`` (up > 0)."""
    beam = beam_part((0, 0, 1))
    assert beam.fem is not None
    tip_face = Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1), facing=(1, 0, 0))
    bottom = Box((-1, -1, -0.5), (L + 1, W + 1, 0.5), facing=(0, 0, -1))
    spec = dataclasses.replace(
        beam.fem,
        load_cases=(LoadCase("tip", "", (Force(tip_face, (0, 0, load_z)),), "test"),),
        supports=(
            *beam.fem.supports,
            Support("base", bottom, "resting on a base", constrain=(False, False, True), pushes=(0, 0, 1)),
        ),
    )
    return dataclasses.replace(beam, fem=spec)


def screwed_beam_part() -> PrintedPart:
    """The resting beam of :func:`resting_beam_part`, lifted at its tip but screwed down there."""
    lifted = resting_beam_part(LOAD_N)
    assert lifted.fem is not None
    head = Box((L - 10, -1, H - 0.5), (L, W + 1, H + 0.5), facing=(0, 0, 1))
    screw = Support("screw", head, "a screw's head", constrain=(False, False, True), preload=(0, 0, -5 * LOAD_N))
    return dataclasses.replace(lifted, fem=dataclasses.replace(lifted.fem, supports=(*lifted.fem.supports, screw)))


@needs_solvers
def test_a_push_only_support_lets_go_where_the_part_lifts_and_holds_where_it_presses(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False, seed_contact=False)  # how a search starts
    lifted = analyze(resting_beam_part(LOAD_N), tmp_path / "up", options, lambda _: None, stl)
    pressed = analyze(resting_beam_part(-LOAD_N), tmp_path / "down", options, lambda _: None, stl)
    free = analyze(beam_part((0, 0, 1)), tmp_path / "free", options, lambda _: None, stl)
    tip = {
        name: next(c.value for c in r.criteria if c.name == "tip")
        for name, r in (("lifted", lifted), ("pressed", pressed), ("free", free))
    }
    assert tip["lifted"] == pytest.approx(tip["free"], rel=1e-3)
    assert tip["pressed"] < 0.01 * tip["free"]
    assert lifted.mesh["solves"] == 1  # the wall holds it, so it starts out of contact
    assert pressed.mesh["solves"] > 1  # and takes back the faces it presses into the base
    assert any("push-only support base in contact" in n for n in lifted.notes)
    assert all(c.ok for c in lifted.checks + pressed.checks)


@needs_solvers
def test_a_screw_preload_keeps_a_part_on_its_base_until_a_load_lifts_it(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False)
    lifted, clamped = resting_beam_part(LOAD_N), screwed_beam_part()
    free = analyze(lifted, tmp_path / "free", options, lambda _: None, stl)
    held = analyze(clamped, tmp_path / "held", options, lambda _: None, stl)
    tip = {name: next(c.value for c in r.criteria if c.name == "tip") for name, r in (("free", free), ("held", held))}
    assert tip["held"] < 0.05 * tip["free"]
    assert any(n.startswith("preload alone:") for n in held.notes)
    assert all(c.ok for c in held.checks), [c.detail for c in held.checks if not c.ok]


def test_contact_is_judged_per_face_and_takes_back_faces_pressed_into_the_base():
    mesh = _plate_mesh()  # face A (1, 2, 3, 5, 6, 7) and face B (1, 3, 4, 7, 9, 8)
    wall = Supports(frozenset({4}), (True, True, True), "wall")
    base = Supports(frozenset(range(1, 10)), (False, False, True), "base", (0, 0, 1))
    pushes = {1: -1.0, 2: -1.0, 3: -1.0, 5: 3.0, 6: 3.0, 7: 2.0, 4: -50.0, 8: -2.0, 9: -2.0}
    still = {n: (0.0, 0.0, 0.0) for n in mesh.nodes}
    first = Results(still, {}, {n: (0.0, 0.0, f) for n, f in pushes.items()})
    updated = update_contact(mesh, [wall, base], [wall, base], first)
    # A pushes as a whole though its corner node 2 pulls; B pulls and goes; the wall keeps node 4
    assert updated == [wall, dataclasses.replace(base, nodes=frozenset({1, 2, 3, 4, 5, 6, 7}))]
    pressed = Results({**still, 8: (0.0, 0.0, -0.1), 9: (0.0, 0.0, -0.1)}, {}, {5: (0.0, 0.0, 1.0)})
    assert update_contact(mesh, [wall, base], updated, pressed)[1].nodes == base.nodes


def test_a_support_pushes_along_a_constrained_axis_and_is_serialized_only_when_it_does():
    region = Box((0, 0, 0), (1, 1, 1))
    with pytest.raises(ValueError, match="pushes"):
        Support("base", region, "", constrain=(False, False, True), pushes=(1, 0, 0))
    with pytest.raises(ValueError, match="pushes"):
        Support("base", region, "", pushes=(0, 1, 1))
    with pytest.raises(ValueError, match="preload"):
        Support("head", region, "", constrain=(True, True, False), preload=(0, 0, -100))
    with pytest.raises(ValueError, match="preload"):
        Support("head", region, "", preload=(0, 1, -100))
    assert "pushes" not in plain(Support("wall", region, ""))
    assert "preload" not in plain(Support("wall", region, ""))
    assert plain(Support("base", region, "", pushes=(0, 0, 1)))["pushes"] == [0, 0, 1]


def test_read_msh_drops_nodes_left_in_no_element(tmp_path):
    """A collapsed element is dropped with its nodes; every node left belongs to a tetrahedron."""
    corners = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    mids = [(0.5, 0, 0), (0, 0.5, 0), (0, 0, 0.5), (0.5, 0.5, 0), (0, 0.5, 0.5), (0.5, 0, 0.5)]
    points = corners + mids + [(0, 0, 0)] + [(5, 5, 5)] * 3 + [(7, 7, 7)]
    nodes = "".join(f"{i} {x} {y} {z}\n" for i, (x, y, z) in enumerate(points, start=1))
    # Tet 1 is sound; tet 2 uses node 11, a copy of node 1 that also lies on its edge to
    # node 12 (a copy of node 13): it collapses once the copies are merged.
    tet1 = "1 11 2 0 0 " + " ".join(str(n) for n in range(1, 11))
    tet2 = "2 11 2 0 0 11 12 13 14 12 13 14 13 14 12"
    msh = tmp_path / "m.msh"
    msh.write_text(
        f"$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n{len(points)}\n{nodes}$EndNodes\n"
        f"$Elements\n2\n{tet1}\n{tet2}\n$EndElements\n"
    )

    mesh = read_msh(msh, 1.0)

    assert len(mesh.tets) == 1
    assert set(mesh.nodes) == {n for tet in mesh.tets for n in tet}


def test_clean_stl_drops_slivers_and_makes_normals_outward(tmp_path):
    src = tmp_path / "a.stl"
    export(cube(10), str(src))
    text = src.read_text()
    sliver = "facet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 5 0 0\nvertex 10 0 0\nendloop\nendfacet\n"
    src.write_text(text.replace("endsolid", sliver + "endsolid", 1))
    clean = clean_stl(src, tmp_path / "b.stl")
    assert clean.dropped >= 1
    assert clean.volume_mm3 == pytest.approx(1000)


def test_local_axes_are_orthonormal_with_the_material_axis_last():
    for build in [(0, 0, 1), (1, 0, 0), (0.3, -0.5, 0.8)]:
        e1, e2, e3 = local_axes(build)
        for a, b in [(e1, e2), (e1, e3), (e2, e3)]:
            assert sum(x * y for x, y in zip(a, b, strict=True)) == pytest.approx(0, abs=1e-12)
        n = math.sqrt(sum(c * c for c in build))
        assert e3 == pytest.approx(tuple(c / n for c in build))


def test_failure_index_of_simple_states():
    allow = Strengths(axial=10.0, transverse=20.0, shear=5.0)
    fi, mode = failure_index((10, 0, 0, 0, 0, 0), (0, 0, 1), allow)
    assert (fi, mode) == (pytest.approx(0.5), "transverse")
    fi, mode = failure_index((0, 0, 8, 0, 0, 0), (0, 0, 1), allow)
    assert (fi, mode) == (pytest.approx(0.8), "axial")
    fi, _ = failure_index((0, 0, -8, 0, 0, 0), (0, 0, 1), allow)
    assert fi == pytest.approx(0.0)  # compression along the axis is not a delamination
    fi, mode = failure_index((8, 0, 0, 0, 0, 0), (1, 0, 0), allow)
    assert (fi, mode) == (pytest.approx(0.8), "axial")  # x is the material axis here
    fi, mode = failure_index((0, 0, 0, 0, 4, 0), (0, 0, 1), allow)
    assert (fi, mode) == (pytest.approx(0.8), "axial")  # shear in a plane containing the axis


def test_compression_across_the_axis_has_its_own_strength():
    wood = Strengths(axial=10.0, transverse=0.5, shear=5.0, transverse_compression=4.0)
    fi, mode = failure_index((-2, 0, 0, 0, 0, 0), (0, 0, 1), wood)
    assert (fi, mode) == (pytest.approx(0.5), "transverse")  # crushing: 2 of 4
    fi, _ = failure_index((0.25, 0, 0, 0, 0, 0), (0, 0, 1), wood)
    assert fi == pytest.approx(0.5)  # splitting: 0.25 of 0.5
    fi, _ = failure_index((0.25, -2, 0, 0, 0, 0), (0, 0, 1), wood)
    assert fi == pytest.approx(0.5)  # both at once: the worse of the two
    same = Strengths(axial=10.0, transverse=4.0, shear=5.0)
    assert failure_index((-2, 0, 0, 0, 0, 0), (0, 0, 1), same)[0] == pytest.approx(0.5)  # default: as tension


def test_isotropic_material_is_judged_by_von_mises():
    allow = Strengths(axial=250.0, transverse=250.0, shear=250 / math.sqrt(3), isotropic=True)
    fi, mode = failure_index((0, 0, -125, 0, 0, 0), (0, 0, 1), allow)
    assert (fi, mode) == (pytest.approx(0.5), "von Mises")  # compression counts too
    fi, _ = failure_index((0, 0, 0, 100, 0, 0), (0, 0, 1), allow)
    assert fi == pytest.approx(100 * math.sqrt(3) / 250)


def test_the_worst_status_wins():
    assert worst([Status.PASS, Status.FAIL, Status.MARGINAL]) is Status.FAIL
    assert worst([Status.FAIL, Status.INCONCLUSIVE]) is Status.INCONCLUSIVE


def _plate_mesh() -> Mesh:
    """Two triangles of a unit-ish square plate in z = 0, facing +z, with mid-edge nodes."""
    nodes = {
        1: (0.0, 0.0, 0.0),
        2: (10.0, 0.0, 0.0),
        3: (10.0, 10.0, 0.0),
        4: (0.0, 10.0, 0.0),
        5: (5.0, 0.0, 0.0),
        6: (10.0, 5.0, 0.0),
        7: (5.0, 5.0, 0.0),
        8: (0.0, 5.0, 0.0),
        9: (5.0, 10.0, 0.0),
    }
    faces = [
        TriFace((1, 2, 3, 5, 6, 7), (20 / 3, 10 / 3, 0), (0, 0, 1), 50.0),
        TriFace((1, 3, 4, 7, 9, 8), (10 / 3, 20 / 3, 0), (0, 0, 1), 50.0),
    ]
    return Mesh(nodes, [], faces, 5.0)


def test_force_and_couple_distribution_are_exact():
    mesh, region = _plate_mesh(), Box((-1, -1, -1), (11, 11, 1))
    forces = force_on_region(mesh, region, (3.0, 0.0, -6.0), "test")
    assert [sum(f[i] for f in forces.values()) for i in range(3)] == pytest.approx([3, 0, -6])
    couple = moment_on_region(mesh, region, (0.0, 0.0, 12.0), "test")
    assert [sum(f[i] for f in couple.values()) for i in range(3)] == pytest.approx([0, 0, 0], abs=1e-9)
    torque = sum(mesh.nodes[n][0] * f[1] - mesh.nodes[n][1] * f[0] for n, f in couple.items())
    assert torque == pytest.approx(12.0)


def test_a_held_node_carries_the_load_on_it_along_the_axes_it_is_held_rigidly():
    loads = {1: (3.0, 4.0, 5.0), 2: (1.0, 1.0, 1.0), 3: (2.0, 2.0, 2.0), 10: (6.0, 7.0, 8.0)}
    supports = [
        Supports(frozenset({1}), (True, False, False)),
        Supports(frozenset({2}), (False, True, True), stiffness=2.0),  # its springs give the whole force
        Supports(frozenset({2, 4}), (False, False, True)),  # but this one holds node 2 rigidly along z
    ]
    block = RigidTie("block", frozenset({5}), 10, 11, (0.0, 0.0, 0.0), held=(False, True, False))
    taken = {n: (10.0, 10.0, 10.0) for n in (1, 2, 3, 4)}  # no force reported on the block's reference
    whole = with_held_loads(Results({}, {}, taken), supports, [block], loads).reaction
    assert whole == {
        1: (7.0, 10.0, 10.0),
        2: (10.0, 10.0, 9.0),
        3: (10.0, 10.0, 10.0),
        4: (10.0, 10.0, 10.0),
        10: (0.0, -7.0, 0.0),
    }


def test_net_moment_counts_levers_and_the_couples_on_rigid_ties():
    mesh = Mesh({1: (2.0, 0.0, 0.0)}, [], [], 1.0)
    tie = RigidTie("motor", frozenset({1}), 2, 3, (0.0, 3.0, 0.0))
    forces = {1: (0.0, 5.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (7.0, 0.0, 0.0)}
    assert net_moment(mesh, forces, np.array([1.0, 0.0, 0.0]), [tie]).tolist() == [7.0, 0.0, 5.0 - 3.0]


def test_covered_area_is_the_region_not_the_triangles():
    region = Box((2, 2, -1), (8, 8, 1), facing=(0, 0, 1))
    whole = Box((-1, -1, -1), (11, 11, 1))
    assert sum(covered_weights(cover_region(_plate_mesh(), whole)).values()) == pytest.approx(100.0)
    part = sum(covered_weights(cover_region(_plate_mesh(), region, sample_count=24)).values())
    assert part == pytest.approx(36.0, rel=0.1)


def test_proportional_cases_are_detected():
    base = {1: (3.0, 0.0, 0.0), 2: (0.0, -4.0, 1.0)}
    assert proportional(base, {1: (4.5, 0.0, 0.0), 2: (0.0, -6.0, 1.5)}) == pytest.approx(1.5)
    assert proportional(base, {1: (3.0, 0.0, 0.0), 2: (0.0, -4.0, 2.0)}) is None
    assert proportional(base, {1: (3.0, 0.0, 0.0)}) is None


@needs_solvers
def test_a_far_from_limit_check_uses_one_mesh_and_one_solve(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = beam_part((0, 0, 1))
    result = analyze(part, tmp_path, RunOptions(size=4.0, graded=False), lambda _: None, stl)
    assert result.mesh["solves"] == 1
    assert not any(c.name.startswith("convergence") for c in result.checks)


def near_and_far_beam_part(far: str) -> PrintedPart:
    """The cantilever with a tip limit its ``near`` case uses about 80 % of on the coarse mesh, and a
    ``far`` case well below every limit: a side load (``far="side"``), or a third of ``near`` (``"scaled"``,
    listed first: on the coarse mesh ``near`` is a multiple of it, not solved)."""
    part = beam_part((0, 0, 1))
    near = dataclasses.replace(part.fem.load_cases[0], name="near")
    load = near.loads[0]
    vector = (0, LOAD_N, 0) if far == "side" else (0, 0, -LOAD_N / 3)
    other = dataclasses.replace(near, name="far", loads=(dataclasses.replace(load, vector=vector),))
    limit = dataclasses.replace(part.fem.displacement_limits[0], limit_mm=3.3)
    cases = (near, other) if far == "side" else (other, near)
    return dataclasses.replace(part, fem=dataclasses.replace(part.fem, load_cases=cases, displacement_limits=(limit,)))


@needs_solvers
@pytest.mark.parametrize("far", ["side", "scaled"])
def test_only_the_load_cases_near_a_limit_are_solved_on_the_fine_mesh(tmp_path, far):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = near_and_far_beam_part(far)
    lines: list[str] = []
    result = analyze(part, tmp_path / "auto", RunOptions(size=4.0, graded=False, viz=True), lines.append, stl)
    assert _solves_per_mesh(lines)["fine"] == 1
    assert {"near_sheet.png", "far_sheet.png", "near.vtu", "far.vtu"} <= {p.split("/")[-1] for p in result.pictures}
    assert result.mesh["judged_on"] == {"near": "fine", "far": "coarse"}
    assert set(result.mesh["meshes"]) == {"coarse", "fine"}
    assert [c.name for c in result.checks if c.name.startswith("convergence")] == ["convergence/near"]
    assert {c.name for c in result.checks if c.name.startswith("equilibrium")} == {
        "equilibrium/near",
        "equilibrium/far",
    }
    assert list(dict.fromkeys(c.case for c in result.criteria)) == [c.name for c in part.fem.load_cases]
    assert all(c.utilization < 0.6 for c in result.criteria if c.case == "far")
    assert any("far judged on the coarse one only" in note for note in result.notes), result.notes
    assert set(result.reactions) == {"near", "far"}
    folder = tmp_path / "auto" / "beam"
    assert {"final.msh", "coarse.msh", "final_near.frd", "final_far.frd"} <= {p.name for p in folder.iterdir()}
    assert not list(folder.glob("fine*")) and not list(folder.glob("coarse_*"))
    assert '"judged_on"' in markdown(result)

    always = analyze(
        part, tmp_path / "always", RunOptions(size=4.0, graded=False, refine="always"), lambda _: None, stl
    )
    assert always.mesh["judged_on"] == {"near": "fine", "far": "fine"}
    near = [(c.name, c.status) for c in result.criteria if c.case == "near"]
    assert near == [(c.name, c.status) for c in always.criteria if c.case == "near"]
    for c, other in zip(
        [c for c in result.criteria if c.case == "near"], [c for c in always.criteria if c.case == "near"], strict=True
    ):
        assert c.value == pytest.approx(other.value, rel=1e-3), c.name


@needs_solvers
def test_viz_writes_pictures_and_a_vtu_for_every_load_case(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, graded=False, viz=True)
    result = analyze(beam_part((0, 0, 1)), tmp_path, options, log=lambda _: None, stl=stl)
    assert not [n for n in result.notes if n.startswith("pictures not written")], result.notes
    names = {p.split("/")[-1] for p in result.pictures}
    assert {"tip_utilization.png", "tip_displacement.png", "tip_hotspot.png", "tip_sheet.png", "tip.vtu"} <= names
    assert all((tmp_path / "beam" / p).stat().st_size > 1000 for p in result.pictures)


@needs_solvers
def test_a_second_run_reports_the_change_since_the_first(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, graded=False)
    first = analyze(beam_part((0, 0, 1)), tmp_path, options, lambda _: None, stl)
    assert first.baseline == {}
    second = analyze(beam_part((1, 0, 0)), tmp_path, options, lambda _: None, stl)
    assert second.baseline["source"] == "the previous run"
    assert second.baseline["utilization"] == {criterion_key(c.name, c.case): c.utilization for c in first.criteria}
    assert "## Change since the previous run" in markdown(second)


def test_regions_test_many_points_and_normals_as_they_test_one():
    points = [(x * 0.7, y * 0.7, z * 0.7) for x in range(-6, 7) for y in range(-6, 7) for z in range(-6, 7)]
    normals = [(1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.6, 0.8, 0.0), (0.0, 1.0, 0.0)]
    regions = [
        (Box((-1, -2, -3), (2, 1, 0.5), facing=(1, 0, 0)), (0.0, 0.0, 0.0)),
        (
            Cylinder((0.5, 0, 0), (0, 0, 1), 3.0, 2.0, inner_radius=1.0, facing=(0, 1, 0), facing_tol_deg=60),
            (2.5, 0, 0),
        ),
    ]
    for region, inside in regions:
        assert region.contains_points(np.array(points)).tolist() == [region.contains(p) for p in points]
        assert region.faces_toward(np.array(normals)).tolist() == [region.matches(inside, n) for n in normals]


def test_placement_turns_vectors_boxes_and_cylinders():
    place = Placement(1, (10.0, 0.0, 0.0))
    assert place.vector((1, 0, 0)) == (0, 1, 0)
    assert place.vector((0, 1, 0)) == (-1, 0, 0)
    assert place.point((1, 2, 3)) == (8, 1, 3)
    box = place.region(Box((0, 0, 0), (2, 1, 1), facing=(1, 0, 0)))
    assert (box.lo, box.hi, box.facing) == ((9, 0, 0), (10, 2, 1), (0, 1, 0))
    cyl = place.region(Cylinder((1, 0, 0), (0, 1, 0), 1, 2))
    assert (cyl.center, cyl.axis) == ((10, 1, 0), (1, 0, 0))


def test_bearing_load_weights_faces_by_the_cosine_of_their_angle():
    nodes = {i: (float(i), 0.0, 0.0) for i in range(1, 13)}
    head_on = TriFace((1, 2, 3, 4, 5, 6), (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), 2.0)
    oblique = TriFace((7, 8, 9, 10, 11, 12), (2.0, 0.0, 0.0), (-0.5, 0.866025, 0.0), 2.0)
    mesh = Mesh(nodes, [], [head_on, oblique], 1.0)
    region = Box((0, -1, -1), (20, 1, 1))
    forces = force_on_region(mesh, region, (4.0, 0.0, 0.0), "test", bearing=True)
    on_head_on = sum(forces[n][0] for n in (1, 2, 3, 4, 5, 6))
    on_oblique = sum(forces[n][0] for n in (7, 8, 9, 10, 11, 12))
    assert on_head_on + on_oblique == pytest.approx(4.0)
    assert on_oblique / on_head_on == pytest.approx(0.5, rel=0.02)


def test_status_lines_flag_stale_and_missing_checks(tmp_path):
    part = beam_part((0, 0, 1))
    verdicts_file = tmp_path / "verdicts.toml"
    assert "never checked" in status_lines(["beam"], {"beam": part}, verdicts_file, False)[0]
    entry = f'[beam]\nverdict = "PASS"\ndate = "2026-01-01"\ngeometry = "x"\nspec = "{spec_hash(part)}"\n'
    verdicts_file.write_text(entry)
    assert "PASS (2026-01-01)" in status_lines(["beam"], {"beam": part}, verdicts_file, False)[0]
    verdicts_file.write_text(entry.replace(spec_hash(part), "old"))
    assert "STALE (spec changed" in status_lines(["beam"], {"beam": part}, verdicts_file, False)[0]
    assert "no material or FEM data" in status_lines(["other"], {}, verdicts_file, False)[0]


def test_equal_data_has_one_hash_however_its_numbers_are_written():
    assert verdicts.data_hash([484, -0.0]) == verdicts.data_hash([484.0, 0.0])
    assert verdicts.data_hash({"at": (1, 2)}) == verdicts.data_hash({"at": [1.0, 2 + 1e-12]})
    assert verdicts.data_hash([484]) != verdicts.data_hash([484.001])
    assert verdicts.data_hash([True, None, "1"]) != verdicts.data_hash([1, None, "1"])


def test_a_verdict_recorded_with_the_hash_of_the_text_stays_fresh_until_its_spec_changes(tmp_path):
    part, verdicts_file = beam_part((0, 0, 1)), tmp_path / "verdicts.toml"
    text_hash = hashlib.sha256(json.dumps(part.to_dict(), sort_keys=True).encode()).hexdigest()[:16]
    assert text_hash != spec_hash(part)
    verdicts.record(verdicts_file, "beam", {"verdict": "PASS", "date": "2026-01-01", "spec": text_hash})
    changed = dataclasses.replace(part, description="changed")
    for current, stale in ((part, []), (changed, ["spec"])):
        parts = {"beam": current}
        assert ("STALE" in status_lines(["beam"], parts, verdicts_file, False)[0]) == bool(stale)
        assert fem_state(current, parts, verdicts_file, tmp_path)["verdict"]["stale"] == stale


def test_an_assembly_verdict_is_stale_when_a_limit_changes_not_when_it_is_written_differently(tmp_path):
    def check(limit_mm: float) -> AssemblyCheck:
        play = AssemblyTerm("play", rigid_mm=0.1)
        return AssemblyCheck("stack", "", ("beam",), (AssemblyLimit("sag", limit_mm, (play,)),))

    parts, verdicts_file = {"beam": beam_part((0, 0, 1))}, tmp_path / "verdicts.toml"
    update_verdicts(verdicts_file, check(1), parts, AssemblyResult("stack"))
    assert "PASS (" in assembly_status_lines({"stack": check(1.0)}, parts, verdicts_file)[0]
    assert "STALE" in assembly_status_lines({"stack": check(1.001)}, parts, verdicts_file)[0]


def _result_folder(folder, part, stl_text="solid beam"):
    """A stand-in for an official result of ``part`` in ``folder``."""
    folder.mkdir(parents=True)
    (folder / "result.json").write_text(json.dumps({"part": part.name, "status": "PASS", "criteria": []}))
    (folder / "part.json").write_text(json.dumps(part.to_dict(), indent=2))
    (folder / "part.stl").write_text(stl_text)


def test_fem_state_gives_the_verdict_the_result_and_what_is_stale(tmp_path):
    part = beam_part((0, 0, 1))
    verdicts_file, results = tmp_path / "verdicts.toml", tmp_path / "results"
    state = fem_state(part, {"beam": part}, verdicts_file, results)
    assert (state["checked_as"], state["unchecked"], state["verdict"], state["result"]) == ("beam", None, None, None)
    _result_folder(results / "beam", part)
    geometry = file_hash(results / "beam" / "part.stl")
    verdicts_file.write_text(f'[beam]\nverdict = "PASS"\ndate = "2026-01-01"\ngeometry = "{geometry}"\nspec = "old"\n')
    state = fem_state(part, {"beam": part}, verdicts_file, results)
    assert state["verdict"] == {"verdict": "PASS", "date": "2026-01-01", "geometry": geometry, "stale": ["spec"]}
    assert state["result"]["status"] == "PASS" and state["result"]["stale"] == []
    assert state["result"]["report"] is False and state["geometry_checked"] is False
    marked = mark_geometry(state, "other")
    assert marked["verdict"]["stale"] == ["spec", "geometry"] and marked["result"]["stale"] == ["geometry"]
    assert mark_geometry(fem_state(part, {"beam": part}, verdicts_file, results), geometry)["result"]["stale"] == []


def test_fem_state_of_a_mirror_image_is_its_originals(tmp_path):
    part = beam_part((0, 0, 1))
    image = part.mirrored((0, 1, 0), name="beam_right")
    _result_folder(tmp_path / "beam", part)
    state = fem_state(image, {"beam": part, "beam_right": image}, tmp_path / "verdicts.toml", tmp_path)
    assert state["part"] == "beam_right" and state["checked_as"] == "beam" and state["result"] is not None
    other = fem_state(beam_part((0, 0, 1)).mirrored((0, 1, 0), name="lone"), {}, tmp_path / "v.toml", tmp_path)
    assert other["unchecked"] == "covered by beam" and other["result"] is None


def _record_many(path: str, start: int) -> None:
    """Record 20 entries (in a separate process: parallel `cadder fem` runs)."""
    for i in range(start, start + 20):
        verdicts.record(Path(path), f"part_{i:03}", {"verdict": "PASS"})


def test_parallel_runs_keep_every_verdict(tmp_path):
    path = tmp_path / "fem" / "verdicts.toml"
    context = multiprocessing.get_context("spawn")
    workers = [context.Process(target=_record_many, args=(str(path), 20 * k)) for k in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert sorted(verdicts.read(path)) == [f"part_{i:03}" for i in range(80)]
    assert [p.name for p in path.parent.iterdir()] == ["verdicts.toml"]  # no temp files left


def test_a_large_part_sets_its_own_mesh_size():
    part = beam_part((0, 0, 1))
    assert part.fem is not None
    default = _size_field(part.fem, None, 2000, RunOptions())
    assert default.far <= MAX_FAR_SIZE
    large = dataclasses.replace(part.fem, mesh_size_mm=8)
    sized = _size_field(large, None, 2000, RunOptions())
    assert (sized.near, sized.far) == (8, GRADING * 8)
    assert _size_field(large, None, 2000, RunOptions(size=3)).near == 3  # a diagnostic --size still wins
    assert _size_field(large, 5, 2000, RunOptions()).near == 5  # a bonded member's own size
    with pytest.raises(ValueError, match="mesh_size_mm"):
        dataclasses.replace(part.fem, mesh_size_mm=0)


def test_a_push_only_patch_is_its_contact_for_the_edge_exclusion():
    mesh, region = _plate_mesh(), Box((-1, -1, -1), (11, 11, 1), facing=(0, 0, 1))
    base = Support("base", region, "", constrain=(False, False, True), pushes=(0, 0, -1))
    spec = FemSpec((LoadCase("a", "", (), "test"),), (base,))

    def solved(contact: list[Supports]) -> Solved:
        return Solved(mesh, {}, {}, {}, 0, [], {"a": contact}, [])

    whole = _patch_edges(spec, solved([]), "a")["support base"]
    assert whole == {1, 2, 3, 4, 5, 6, 8, 9}  # the square's outline
    face_a = Supports(frozenset({1, 2, 3, 5, 6, 7}), (False, False, True), "base", (0, 0, -1))
    assert _patch_edges(spec, solved([face_a]), "a")["support base"] == {1, 2, 3, 5, 6, 7}  # face A's outline
    held = Supports(frozenset({1, 2, 3, 5, 6, 7}), (False, False, True), "base")  # not push-only
    assert _patch_edges(spec, solved([held]), "a")["support base"] == whole


def test_strength_is_not_judged_inside_or_next_to_a_held_cylinder():
    """A pin seat holds a hole all round: the nodes in the material behind it are far from the
    patch's outline (the hole's rims) but next to the held surface, so they aren't judged, and the
    distance to it is measured to the cylinder's whole surface."""
    plate = _plate_mesh()
    inside, below, away = 98, 99, 100  # not on a face: inside the material
    mesh = Mesh(
        {**plate.nodes, inside: (5.0, 5.0, -1.75), below: (5.0, 5.0, -4.0), away: (5.0, 5.0, -6.0)},
        [],
        plate.faces,
        5.0,
    )
    seat = Cylinder((5.0, 5.0, 0.0), (0, 0, 1), 2.25, 3.0)  # the disc of the plate around its middle node
    pin = RigidBody("pin", (seat,), (5.0, 5.0, 0.0), "", held=(True, True, True))
    spec = FemSpec((LoadCase("a", "", (), "test"),), (), rigid_bodies=(pin,))
    solved = Solved(mesh, {}, {}, {}, 0, [], {"a": []}, [])
    edges = _patch_edges(spec, solved, "a")
    held = _held_cylinders(spec)

    excluded = _excluded_nodes(spec, solved, "a", 1.0)
    assert {inside, below} <= excluded  # inside the seat; 1 mm below its end (within 1.5 sizes)
    assert away not in excluded  # 3 mm below its end
    assert _nearest_patch(mesh, away, edges, held) == ("rigid body pin seat #1", pytest.approx(3.0))
    assert _nearest_patch(mesh, inside, edges, held)[1] == 0.0

    contact = Support("bearing", seat, "", pushes=(0, 0, -1))  # a push-only bearing is judged as before
    bearing = FemSpec((LoadCase("a", "", (), "test"),), (contact,))
    assert inside not in _excluded_nodes(bearing, solved, "a", 1.0)
    fixed = FemSpec((LoadCase("a", "", (), "test"),), (dataclasses.replace(contact, pushes=None),))
    assert inside in _excluded_nodes(fixed, solved, "a", 1.0)


def test_cylinder_distance_is_to_its_nearest_surface():
    ring = Cylinder((0.0, 0.0, 0.0), (0, 0, 1), 4.0, 1.0, inner_radius=2.0)
    points = np.array([(3.0, 0, 0), (6.0, 0, 0), (1.0, 0, 0), (3.0, 0, 3.0), (7.0, 0, 5.0)])
    assert ring.distance_points(points) == pytest.approx([0.0, 2.0, 1.0, 2.0, 5.0])


def test_a_support_with_play_takes_faces_back_only_past_its_clearance():
    mesh = _plate_mesh()
    wall = Supports(frozenset({4}), (True, True, True), "wall")
    base = Supports(frozenset(range(1, 10)), (False, False, True), "base", (0, 0, 1), clearance=0.2)
    out = dataclasses.replace(base, nodes=frozenset())  # node 4 is the wall's, not the base's
    still = {n: (0.0, 0.0, 0.0) for n in mesh.nodes}
    near = Results({**still, **{n: (0.0, 0.0, -0.1) for n in (1, 2, 3, 5, 6, 7)}}, {}, {})
    assert update_contact(mesh, [wall, base], [wall, out], near)[1] == out  # within the play
    past = Results({**still, **{n: (0.0, 0.0, -0.3) for n in (1, 2, 3, 5, 6, 7)}}, {}, {})
    assert update_contact(mesh, [wall, base], [wall, out], past)[1].nodes == {1, 2, 3, 5, 6, 7}
    assert base.base_shift == pytest.approx(-0.2)  # held at its base, 0.2 below


def test_clearance_needs_a_push_only_support_and_is_serialized_only_when_set():
    region = Box((0, 0, 0), (1, 1, 1))
    with pytest.raises(ValueError, match="clearance"):
        Support("wall", region, "", clearance_mm=0.5)
    with pytest.raises(ValueError, match="clearance"):
        Support("base", region, "", constrain=(False, False, True), pushes=(0, 0, 1), clearance_mm=-1)
    assert "clearance_mm" not in plain(Support("base", region, "", constrain=(False, False, True), pushes=(0, 0, 1)))


@needs_solvers
def test_a_part_moves_through_its_supports_play_before_it_bears(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False)

    def tip(part: PrintedPart, out: str) -> float:
        result = analyze(part, tmp_path / out, options, lambda _: None, stl)
        assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
        return next(c.value for c in result.criteria if c.name == "tip")

    free = tip(beam_part((0, 0, 1)), "free")

    def with_play(clearance: float) -> PrintedPart:
        pressed = resting_beam_part(-LOAD_N)
        assert pressed.fem is not None
        supports = tuple(
            dataclasses.replace(s, clearance_mm=clearance) if s.pushes else s for s in pressed.fem.supports
        )
        return dataclasses.replace(pressed, fem=dataclasses.replace(pressed.fem, supports=supports))

    assert tip(with_play(2 * free), "wide") == pytest.approx(free, rel=1e-3)  # never reaches its base
    stopped = tip(with_play(free / 2), "narrow")
    assert free / 2 <= stopped < 0.75 * free  # sinks through the play, then bears


@needs_solvers
def test_a_support_with_play_starts_off_the_part_even_when_the_others_start_in_contact(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False)
    resting = resting_beam_part(-LOAD_N)
    assert resting.fem is not None
    # the wall holds it only along and across, so the base starts in contact
    wall, base = resting.fem.supports
    loose = (dataclasses.replace(wall, constrain=(True, True, False)), base)
    lid = Support(
        "lid",
        Box((-1, -1, H - 0.5), (L + 1, W + 1, H + 0.5), facing=(0, 0, 1)),
        "a lid over the part, with play",
        constrain=(False, False, True),
        pushes=(0, 0, -1),
        clearance_mm=0.5,
    )

    def run(supports: tuple[Support, ...], out: str) -> FemResult:
        part = dataclasses.replace(resting, fem=dataclasses.replace(resting.fem, supports=supports))
        result = analyze(part, tmp_path / out, options, lambda _: None, stl)
        assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
        return result

    alone, lidded = run(loose, "alone"), run((*loose, lid), "lidded")
    assert any("0% of push-only support lid in contact" in n for n in lidded.notes)
    assert lidded.mesh["solves"] == alone.mesh["solves"]
    tip = {name: next(c.value for c in r.criteria if c.name == "tip") for name, r in (("a", alone), ("l", lidded))}
    assert tip["l"] == pytest.approx(tip["a"], rel=1e-3)


@needs_solvers
def test_proportional_cases_with_play_are_solved_each_as_the_gap_closes_under_the_larger(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False)
    free = analyze(beam_part((0, 0, 1)), tmp_path / "free", options, lambda _: None, stl)
    free_tip = next(c.value for c in free.criteria if c.name == "tip")
    resting = resting_beam_part(-LOAD_N)
    assert resting.fem is not None
    light = resting.fem.load_cases[0]
    heavy = dataclasses.replace(
        light, name="heavy", loads=tuple(dataclasses.replace(f, vector=(0, 0, -3 * LOAD_N)) for f in light.loads)
    )
    supports = tuple(
        dataclasses.replace(s, clearance_mm=2 * free_tip) if s.pushes else s for s in resting.fem.supports
    )
    part = dataclasses.replace(
        resting, fem=dataclasses.replace(resting.fem, load_cases=(light, heavy), supports=supports)
    )
    lines: list[str] = []
    result = analyze(part, tmp_path / "play", options, lines.append, stl)
    tip = {c.case: c.value for c in result.criteria if c.name == "tip"}
    assert not any("not solved again" in line for line in lines)
    assert tip["tip"] == pytest.approx(free_tip, rel=1e-3)  # within the play
    assert tip["heavy"] < 0.75 * 3 * free_tip  # through the play, onto its base


def _grid_plate_mesh(divisions: int) -> Mesh:
    """A 10 mm square plate in z = 0, facing +z, of ``divisions`` × ``divisions`` squares, each
    two 6-node triangles."""
    side = 2 * divisions + 1
    step = 10.0 / (side - 1)

    def node(i: int, j: int) -> int:
        return i * side + j + 1

    nodes = {node(i, j): (i * step, j * step, 0.0) for i in range(side) for j in range(side)}
    faces = []
    for i in range(0, side - 1, 2):
        for j in range(0, side - 1, 2):
            for a, b, c in (((i, j), (i + 2, j), (i + 2, j + 2)), ((i, j), (i + 2, j + 2), (i, j + 2))):
                mid = [((p[0] + q[0]) // 2, (p[1] + q[1]) // 2) for p, q in ((a, b), (b, c), (c, a))]
                ids = tuple(node(*v) for v in (a, b, c, *mid))
                centroid = tuple(sum(nodes[node(*v)][k] for v in (a, b, c)) / 3 for k in range(3))
                faces.append(TriFace(ids, centroid, (0, 0, 1), step * step * 2))
    return Mesh(nodes, [], faces, 2 * step)


def test_coarse_contact_maps_onto_the_fine_mesh_face_by_face():
    coarse, fine = _grid_plate_mesh(2), _grid_plate_mesh(4)

    def supports(mesh: Mesh) -> list[Supports]:
        corner = min(mesh.nodes, key=lambda n: sum(mesh.nodes[n]))  # (0, 0, 0)
        wall = Supports(frozenset({corner}), (True, True, True), "wall")
        return [wall, Supports(frozenset(mesh.nodes), (False, False, True), "base", (0, 0, 1))]

    regions = supports(coarse)
    near_side = frozenset(n for f in coarse.faces if f.centroid[0] < 5 for n in f.nodes)
    contact = [regions[0], dataclasses.replace(regions[1], nodes=near_side)]
    wall, base = map_contact(coarse, regions, contact, fine, supports(fine))
    assert wall == supports(fine)[0]  # not push-only: as it is
    assert base.nodes == {n for f in fine.faces if f.centroid[0] < 5 for n in f.nodes}
    assert map_contact(coarse, regions, regions, fine, supports(fine))[1].nodes == frozenset(fine.nodes)
    released = [regions[0], dataclasses.replace(regions[1], nodes=frozenset())]
    assert map_contact(coarse, regions, released, fine, supports(fine))[1].nodes == supports(fine)[0].nodes


def _solves_per_mesh(lines: list[str]) -> dict[str, int]:
    """CalculiX runs on each mesh (rough, coarse, fine), from a check's log."""
    counts: dict[str, int] = {}
    mesh = ""
    for line in lines:
        if line.startswith("  ") and line.split()[1:2] == ["mesh:"]:
            mesh = line.split()[0]
        elif line.startswith("    solving"):
            counts[mesh] = counts.get(mesh, 0) + 1
    return counts


@needs_solvers
@pytest.mark.parametrize("part", [resting_beam_part(-LOAD_N), screwed_beam_part()], ids=["pressed", "preloaded"])
def test_each_mesh_starts_its_contact_search_from_the_rougher_ones_and_ends_where_it_would(tmp_path, part):
    stl = tmp_path / "beam.stl"
    write_box_stl(stl, FIXED_BOX)

    def run(seed: bool) -> tuple[FemResult, dict[str, int]]:
        options = RunOptions(size=4.0, refine="always", graded=False, seed_contact=seed)
        lines: list[str] = []
        result = analyze(part, tmp_path / str(seed), options, lines.append, stl)
        return result, _solves_per_mesh(lines)

    (seeded, seeded_solves), (scratch, scratch_solves) = run(True), run(False)
    assert "rough" in seeded_solves and "rough" not in scratch_solves
    assert seeded_solves["coarse"] < scratch_solves["coarse"]
    assert seeded_solves["fine"] < scratch_solves["fine"]
    for criterion, other in zip(seeded.criteria, scratch.criteria, strict=True):
        assert criterion.value == pytest.approx(other.value, rel=1e-3), criterion.name
    rough = [n for n in seeded.notes if n.startswith("push-only contact first found on a rough mesh")]
    assert len(rough) == 1
    assert [n for n in seeded.notes if n not in rough] == scratch.notes  # the same share of each in contact
    # the beam hardly moves on its base, so the two meshes' convergence check fails alike
    assert [c.ok for c in seeded.checks] == [c.ok for c in scratch.checks]


def _ccx_without_pastix(folder: Path) -> Path:
    """A stand-in ``ccx`` that fails as one built without PaStiX does when asked for it."""
    script = folder / "ccx"
    script.write_text("#!/bin/sh\necho ' *ERROR in linstatic: the PASTIX library is not linked'\nexit 201\n")
    script.chmod(0o755)
    return script


def test_a_solver_missing_from_the_ccx_binary_is_named(tmp_path, monkeypatch):
    monkeypatch.setenv("CADDER_CCX", str(_ccx_without_pastix(tmp_path)))
    (tmp_path / "case.inp").write_text("")
    with pytest.raises(SolverMissingError, match=r"PASTIX library is not linked.*CADDER_CCX"):
        run_ccx(tmp_path / "case.inp")


@needs_solvers
def test_a_solver_missing_from_the_ccx_binary_fails_without_meshing_again(tmp_path, monkeypatch):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    monkeypatch.setenv("CADDER_CCX", str(_ccx_without_pastix(tmp_path)))
    lines: list[str] = []
    options = RunOptions(size=4.0, refine="never", graded=False, solver="PASTIX")
    with pytest.raises(SolverMissingError):
        analyze(beam_part((0, 0, 1)), tmp_path / "out", options, lines.append, stl)
    assert sum("coarse mesh:" in line for line in lines) == 1
    assert not any("meshing again" in line for line in lines)


def test_a_stiffness_is_positive_not_on_a_preloaded_seat_and_serialized_only_when_set():
    region = Box((0, 0, 0), (1, 1, 1))
    with pytest.raises(ValueError, match="stiffness"):
        Support("head", region, "", preload=(0, 0, -100), stiffness_n_mm3=10)
    with pytest.raises(ValueError, match="stiffness"):
        Support("base", region, "", constrain=(False, False, True), pushes=(0, 0, 1), stiffness_n_mm3=-1)
    base = Support("base", region, "", constrain=(False, False, True), pushes=(0, 0, 1))
    assert "stiffness_n_mm3" not in plain(base)
    assert plain(dataclasses.replace(base, stiffness_n_mm3=10))["stiffness_n_mm3"] == 10


def seated_beam_part(load_z: float, clearance: float) -> PrintedPart:
    """The resting beam of :func:`resting_beam_part` on an elastic seat with play, pushed by
    ``load_z`` on its top (up > 0). Its wall holds it only along and across: the seat alone
    carries it."""
    beam = resting_beam_part(load_z)
    assert beam.fem is not None
    wall, base = beam.fem.supports
    stiffness = LOAD_N / (L * W)  # 1 mm of sinking under the load spread over the whole underside
    top = Box((-1, -1, H - 0.5), (L + 1, W + 1, H + 0.5), facing=(0, 0, 1))
    spec = dataclasses.replace(
        beam.fem,
        load_cases=(LoadCase("tip", "", (Force(top, (0, 0, load_z)),), "test"),),
        supports=(
            dataclasses.replace(wall, constrain=(True, True, False)),
            dataclasses.replace(base, stiffness_n_mm3=stiffness, clearance_mm=clearance),
        ),
    )
    return dataclasses.replace(beam, fem=spec)


#: The beam's box as 12 triangles of its corners (bits: x = L, y = W, z = H), with the diagonals
#: and order another geometry backend writes. gmsh's mesh of it is one on which CalculiX solves a
#: system with nothing holding the beam along z to a movement of 1e11 mm instead of failing.
SHUFFLED_BOX = "756 762 157 213 173 465 372 045 064 260 510 012"


#: The same box with other diagonals, fixed. A test that counts CalculiX solves on a mesh of the box
#: uses these, not the exporting backend's: the count follows the mesh, which follows them.
FIXED_BOX = "357 531 064 602 051 504 567 654 637 362 032 301"


def write_box_stl(path: Path, triangles: str) -> None:
    corners = {str(i): (L * (i >> 2 & 1), W * (i >> 1 & 1), H * (i & 1)) for i in range(8)}
    facets = (
        "facet normal 0 0 0\n outer loop\n"
        + "".join(f"  vertex {' '.join(map(str, corners[i]))}\n" for i in triangle)
        + " endloop\nendfacet\n"
        for triangle in triangles.split()
    )
    path.write_text(f"solid box\n{''.join(facets)}endsolid box\n")


@needs_solvers
@pytest.mark.parametrize("triangles", [None, SHUFFLED_BOX], ids=["exported", "shuffled"])
@pytest.mark.parametrize("clearance", [0.0, 0.5])
def test_a_part_sinks_into_an_elastic_seat_by_its_load_over_the_seat_stiffness(tmp_path, clearance, triangles):
    stl = tmp_path / "beam.stl"
    if triangles is None:
        export(cube([L, W, H]), str(stl))
    else:
        write_box_stl(stl, triangles)
    options = RunOptions(size=4.0, refine="never", graded=False)
    result = analyze(seated_beam_part(-LOAD_N, clearance), tmp_path / "seat", options, lambda _: None, stl)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]  # the seat balances it
    sink = next(c.value for c in result.criteria if c.name == "tip")
    assert sink == pytest.approx(1.0 + clearance, rel=0.02)
    assert any("100% of push-only support base in contact" in n for n in result.notes)


@needs_solvers
def test_a_load_that_lifts_a_part_off_the_only_support_along_it_is_a_spec_error(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False)
    with pytest.raises(SpecError, match=r"nothing holds the part.*slide along \(0, 0, 1\)"):
        analyze(seated_beam_part(LOAD_N, 0.5), tmp_path / "lift", options, lambda _: None, stl)


@needs_solvers
def test_a_part_held_by_an_elastic_support_moves_by_its_load_over_the_stiffness(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False)
    beam = beam_part((0, 0, 1))
    assert beam.fem is not None
    (wall,) = beam.fem.supports
    tip = Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1), facing=(1, 0, 0))
    spec = dataclasses.replace(
        beam.fem,
        load_cases=(LoadCase("pull", "", (Force(tip, (LOAD_N, 0, 0)),), "test"),),
        # 1 mm of stretch under the pull spread over the wall's face
        supports=(dataclasses.replace(wall, stiffness_n_mm3=LOAD_N / (W * H)),),
        displacement_limits=(DisplacementLimit("tip", tip, 5.0, (1, 0, 0)),),
    )
    result = analyze(dataclasses.replace(beam, fem=spec), tmp_path / "pull", options, lambda _: None, stl)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]  # the springs balance it
    stretch = next(c.value for c in result.criteria if c.name == "tip")
    assert stretch == pytest.approx(1.0, rel=0.02)


@needs_solvers
@pytest.mark.parametrize("nodal_stiffness", [270.0, 3e9])
def test_calculix_reads_a_spring_of_any_stiffness(tmp_path, nodal_stiffness):
    """CalculiX takes a ``*SPRING`` stiffness without a decimal point (270, 3e+09) for no data."""
    nodes = {
        1: (0.0, 0.0, 0.0),
        2: (10.0, 0.0, 0.0),
        3: (0.0, 10.0, 0.0),
        4: (0.0, 0.0, 10.0),
        5: (5.0, 0.0, 0.0),
        6: (5.0, 5.0, 0.0),
        7: (0.0, 5.0, 0.0),
        8: (0.0, 0.0, 5.0),
        9: (5.0, 0.0, 5.0),
        10: (0.0, 5.0, 5.0),
    }
    base = TriFace((1, 2, 3, 5, 6, 7), (10 / 3, 10 / 3, 0), (0, 0, -1), 50.0)
    mesh = Mesh(nodes, [tuple(range(1, 11))], [base], 10.0)
    body = Body("block", SolverMaterial(2000.0, 2000.0, 0.3, 0.3, 770.0, 1.0), (0.0, 0.0, 1.0), range(1))
    springs_per_face = 3
    bed = nodal_stiffness * springs_per_face / base.area
    supports = [
        Supports(frozenset(base.nodes), (False, False, True), "bed", stiffness=bed),
        Supports(frozenset({1, 2, 3}), (True, True, False), "guide"),
    ]
    deck = tmp_path / "case.inp"
    write_input(deck, mesh, [body], supports, {4: (0.0, 0.0, -LOAD_N)})
    displacement = run_ccx(deck).displacement
    assert nodal_stiffness * sum(displacement[n][2] for n in (5, 6, 7)) == pytest.approx(-LOAD_N, rel=1e-3)


def test_the_card_blocks_of_a_deck_do_not_grow_with_its_springs(tmp_path):
    """CalculiX links the blocks of cards it reads in the same turn, and may misread a deck of over
    100,000: ``*ELEMENT`` and ``*SPRING`` cards that alternate make two a spring."""

    def blocks(faces: int) -> tuple[int, int]:
        """The springs of a bed of ``faces`` faces, and the deck's changes between elements and other cards."""
        nodes = {n: (float(n), 0.0, 0.0) for n in range(1, 6 * faces + 1)}
        bed = [
            TriFace((n, n + 1, n + 2, n + 3, n + 4, n + 5), (0, 0, 0), (0, 0, -1), 1.0)
            for n in range(1, 6 * faces + 1, 6)
        ]
        support = Supports(frozenset(nodes), (True, True, True), "bed", stiffness=10.0)
        deck = tmp_path / f"{faces}.inp"
        write_input(deck, Mesh(nodes, [], bed, 1.0), (), [support], {})
        cards = [line.split(",")[0] for line in deck.read_text().splitlines() if line.startswith("*")]
        turns = [card == "*ELEMENT" for card in cards]
        return cards.count("*SPRING"), sum(a != b for a, b in pairwise(turns))

    (few, few_blocks), (many, many_blocks) = blocks(1), blocks(20)
    assert (few, many) == (9, 180)
    assert many_blocks == few_blocks


def test_bending_is_judged_against_the_bending_strength_and_the_section_mean_against_tension():
    allow = Strengths(axial=10, transverse=5, shear=100, bending=20)
    along_x = np.array([[12.0, 0, 0, 0, 0, 0]] * 3)
    means = np.array([0.0, 12.0, 4.0])  # all bending, all tension, a mix
    values, _ = failure_indices(along_x, (1, 0, 0), allow, means)
    assert values.tolist() == pytest.approx([12 / 20, 12 / 10, 4 / 10 + 8 / 20])
    plain_values, _ = failure_indices(along_x, (1, 0, 0), dataclasses.replace(allow, bending=None), means)
    assert plain_values.tolist() == pytest.approx([1.2] * 3)


@needs_solvers
def test_a_beam_with_a_bending_strength_is_judged_by_it_in_bending_and_by_tension_when_pulled(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=2.0, refine="never", graded=False)
    beam = beam_part((1, 0, 0))  # its material axis along the beam
    assert beam.fem is not None
    tip = Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1), facing=(1, 0, 0))
    strong = dataclasses.replace(beam.material, strength_bending_mpa=2 * beam.material.strength_axial_mpa)

    def utilization(part: PrintedPart, out: str) -> tuple[float, str]:
        result = analyze(part, tmp_path / out, options, lambda _: None, stl)
        row = next(c for c in result.criteria if c.name.startswith("strength/"))
        return row.utilization, row.detail

    bent, bent_detail = utilization(dataclasses.replace(beam, material=strong), "bent")
    unsplit, _ = utilization(beam, "plain")
    assert bent == pytest.approx(unsplit / 2, rel=0.1)
    assert "bending" in bent_detail
    pull = dataclasses.replace(beam.fem, load_cases=(LoadCase("tip", "", (Force(tip, (LOAD_N, 0, 0)),), "test"),))
    pulled, _ = utilization(dataclasses.replace(beam, material=strong, fem=pull), "pulled")
    pulled_plain, _ = utilization(dataclasses.replace(beam, fem=pull), "pulled_plain")
    assert pulled == pytest.approx(pulled_plain, rel=0.05)


def _fake_ccx(folder: Path, body: str) -> Path:
    """A stand-in ``ccx`` that runs the shell ``body`` (``$1``: the input's name without .inp)."""
    script = folder / "fake_ccx"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    return script


def test_a_run_over_its_cpu_limit_is_stopped_and_says_how_long_it_ran(tmp_path, monkeypatch):
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, "while :; do :; done")))
    (tmp_path / "case.inp").write_text("")
    with pytest.raises(SolverTimeoutError, match=r"case\.inp after \d+ CPU s .*limit being 1 CPU s") as caught:
        run_ccx(tmp_path / "case.inp", limit_s=1)
    assert caught.value.cpu_s >= 0.9
    assert "contact pass 3" in str(caught.value.on_pass(3))


def test_a_run_that_hangs_without_working_is_stopped_for_lack_of_cpu_progress(tmp_path, monkeypatch):
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, "exec sleep 30")))
    monkeypatch.setattr(ccx, "CCX_STALL_S", 1.0)
    (tmp_path / "case.inp").write_text("")
    began = time.monotonic()
    with pytest.raises(SolverTimeoutError, match=r"case\.inp after .*no CPU progress for 1 s") as caught:
        run_ccx(tmp_path / "case.inp", limit_s=600)
    assert time.monotonic() - began >= 1
    assert "no CPU progress" in str(caught.value.on_pass(2))


def test_a_run_that_keeps_working_is_not_stopped_for_lack_of_progress(tmp_path, monkeypatch):
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, "exec sleep 30")))
    monkeypatch.setattr(ccx, "CCX_STALL_S", 0.01)  # less than between two looks: one without progress stops it
    (tmp_path / "case.inp").write_text("")
    stop = threading.Event()
    looks: list[int] = []

    def more_each_time(pid: int) -> float:
        looks.append(pid)
        if len(looks) == 6:
            stop.set()
        return float(len(looks))

    monkeypatch.setattr(ccx, "_cpu_seconds", more_each_time)
    with pytest.raises(SolveCancelledError):  # it ran until asked to stop
        run_ccx(tmp_path / "case.inp", limit_s=600, stop=stop)


def test_the_cpu_seconds_of_a_working_process_grow():
    before = ccx._cpu_seconds(os.getpid())
    enough = time.process_time() + 0.1
    while time.process_time() < enough:
        pass
    after = ccx._cpu_seconds(os.getpid())
    assert before is not None and after is not None and after > before


def test_a_run_is_stopped_when_asked(tmp_path, monkeypatch):
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, "exec sleep 30")))
    (tmp_path / "case.inp").write_text("")
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    with pytest.raises(SolveCancelledError):  # had it run to its end, it would fail for want of results
        run_ccx(tmp_path / "case.inp", stop=stop)


def test_the_fine_limit_follows_the_coarse_runs_and_an_override_replaces_it():
    assert size_limit(1000) == size_limit(10_000) > 0  # small meshes get the floor
    assert size_limit(600_000) > size_limit(200_000) > size_limit(10_000)
    # a slower coarse run, or a finer mesh, allows a fine run more time
    assert scaled_limit(400, 60_000, 250_000) > scaled_limit(200, 60_000, 250_000) > size_limit(1000)
    assert scaled_limit(400, 60_000, 500_000) > scaled_limit(400, 60_000, 250_000)
    assert ccx_limit(RunOptions(ccx_timeout=120), 500_000) == 120
    assert ccx_limit(RunOptions(ccx_timeout=0), 500_000) is None
    assert ccx_limit(RunOptions(), 500_000) == size_limit(500_000)


@needs_solvers
def test_a_fine_mesh_out_of_time_keeps_the_coarse_results_and_is_inconclusive(tmp_path, monkeypatch):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    # the fine run ends as one over its CPU limit does; a real limit could stop the coarse one too
    fine_over_limit = f'case "$1" in fine_*) kill -XCPU $$;; esac\nexec "{find_ccx()}" "$@"'
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, fine_over_limit)))
    options = RunOptions(size=4.0, refine="always", graded=False)
    result = analyze(beam_part((0, 0, 1)), tmp_path / "out", options, lambda _: None, stl)
    assert result.status == Status.INCONCLUSIVE
    assert result.criteria and all(c.detail.endswith("coarse mesh") for c in result.criteria)
    stopped = next(c for c in result.checks if c.name == "fine mesh solved")
    assert not stopped.ok and "fine_tip.inp" in stopped.detail
    assert (tmp_path / "out" / "beam" / "result.json").is_file()


def test_the_memory_budget_is_a_share_of_the_machines(monkeypatch):
    monkeypatch.delenv(pool.MEMORY_ENV, raising=False)
    assert 0 < pool.memory_budget_gb() < os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30


@needs_solvers
def test_a_fine_mesh_too_large_for_the_memory_keeps_the_coarse_results_and_is_inconclusive(tmp_path, monkeypatch):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    estimates = iter((1.0, 50.0))  # the coarse mesh's, the fine mesh's

    monkeypatch.setattr(solve, "solve_memory_gb", lambda *_: next(estimates))
    monkeypatch.setenv(pool.MEMORY_ENV, "20")
    options = RunOptions(size=4.0, refine="always", graded=False)
    result = analyze(beam_part((0, 0, 1)), tmp_path / "out", options, lambda _: None, stl)
    assert result.status == Status.INCONCLUSIVE
    assert result.criteria and all(c.detail.endswith("coarse mesh") for c in result.criteria)
    refused = next(c for c in result.checks if c.name == "fine mesh solved")
    assert not refused.ok and "50 GB" in refused.detail
    assert any("more memory" in note for note in result.notes)


@needs_solvers
def test_load_cases_that_do_not_fit_together_solve_in_turn(tmp_path, monkeypatch):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    monkeypatch.setattr(solve, "solve_memory_gb", lambda *_: 1.0)
    monkeypatch.setenv(pool.MEMORY_ENV, "1.5")
    lines: list[str] = []
    result = analyze(two_case_beam_part(), tmp_path / "out", RunOptions(size=4.0, graded=False), lines.append, stl)
    assert any("2 load cases, 1 at a time" in line for line in lines)
    assert result.status != Status.INCONCLUSIVE


def test_sigterm_interrupts_like_ctrl_c_and_the_handlers_come_back():
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(KeyboardInterrupt, match="SIGTERM"), stopped_by_signals():
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(5)  # the signal arrives before this ends
    assert signal.getsignal(signal.SIGTERM) is before


def two_case_beam_part() -> PrintedPart:
    """The cantilever with a second load case that is not a multiple of the first (``slow``, ``bad``)."""
    part = beam_part((0, 0, 1))
    tip = part.fem.load_cases[0]
    side = dataclasses.replace(tip, loads=(dataclasses.replace(tip.loads[0], vector=(0, LOAD_N, 0)),))
    cases = (dataclasses.replace(tip, name="slow"), dataclasses.replace(side, name="bad"))
    fem = dataclasses.replace(part.fem, load_cases=cases, displacement_limits=())
    return dataclasses.replace(part, fem=fem)


@needs_solvers
def test_a_failed_load_case_stops_those_solved_beside_it(tmp_path, monkeypatch):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    fail_or_hang = (
        'case "$1" in *_bad) echo " *ERROR in linstatic: the PASTIX library is not linked"; exit 201;; esac\n'
        "exec sleep 60"
    )
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, fail_or_hang)))
    lines: list[str] = []
    began = time.monotonic()
    with pytest.raises(SolverMissingError):
        analyze(two_case_beam_part(), tmp_path / "out", RunOptions(size=4.0, graded=False), lines.append, stl)
    assert time.monotonic() - began < 30
    assert any("stopping the others" in line for line in lines)


@needs_solvers
def test_an_interrupt_stops_the_load_cases_solving_in_parallel(tmp_path, monkeypatch):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, f': > "{tmp_path}/$1.started"\nexec sleep 60')))
    over = threading.Event()
    interrupted_at: list[float] = []

    def interrupt() -> None:  # Ctrl-C once both cases are solving
        while not over.wait(0.02):
            if len(list(tmp_path.glob("*.started"))) == 2:
                interrupted_at.append(time.monotonic())
                _thread.interrupt_main()
                return

    threading.Thread(target=interrupt, daemon=True).start()
    try:
        with pytest.raises(KeyboardInterrupt):
            analyze(two_case_beam_part(), tmp_path / "out", RunOptions(size=4.0, graded=False), lambda _: None, stl)
    finally:
        over.set()
    assert time.monotonic() - interrupted_at[0] < 30


G_MM_S2 = 9810.0


def weighted_beam_part(seat: str) -> PrintedPart:
    """The cantilever under its own weight, alone and with its tip load; held by its wall
    (``"wall"``) or resting on an elastic seat that carries it (``"elastic"``)."""
    beam = beam_part((0, 0, 1)) if seat == "wall" else resting_beam_part(-LOAD_N)
    assert beam.fem is not None
    weight = Acceleration((0, 0, G_MM_S2))  # the frame accelerates up: the part weighs down
    tip = beam_part((0, 0, 1)).fem.load_cases[0]  # type: ignore[union-attr]
    cases = (LoadCase("weight", "", (weight,), "test"), LoadCase("both", "", (*tip.loads, weight), "test"))
    supports = beam.fem.supports
    if seat == "elastic":
        wall, base = supports
        supports = (
            dataclasses.replace(wall, constrain=(True, True, False)),
            dataclasses.replace(base, stiffness_n_mm3=0.01),
        )
    return dataclasses.replace(
        beam, fem=dataclasses.replace(beam.fem, load_cases=cases, supports=supports, displacement_limits=())
    )


@needs_solvers
@pytest.mark.parametrize("seat", ["wall", "elastic"])
def test_a_body_load_is_part_of_the_equilibrium_check(tmp_path, seat):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = weighted_beam_part(seat)
    options = RunOptions(size=4.0, refine="never", graded=False)
    result = analyze(part, tmp_path / "out", options, lambda _: None, stl)
    weight_n = part.material.density_g_cm3 * 1e-9 * L * W * H * G_MM_S2
    for case in ("weight", "both"):
        check = next(c for c in result.checks if c.name == f"equilibrium/{case}")
        assert check.ok, check.detail
        assert float(re.search(r"unbalance ([\d.]+)%", check.detail)[1]) < 0.1, check.detail  # type: ignore[index]
        body = re.search(r"body load \(([^)]*)\)", check.detail)
        assert body is not None, check.detail
        assert float(body[1].split(",")[2]) == pytest.approx(-weight_n, rel=0.01)


@needs_solvers
@pytest.mark.parametrize("wall_holds_z", [False, True])
def test_supports_that_share_nodes_split_the_reactions_there_per_axis(tmp_path, wall_holds_z):
    """The wall and the base both hold the nodes of the edge between them. What only the base holds
    there is the base's, and what both hold is counted once."""
    part = weighted_beam_part("elastic")
    assert part.fem is not None
    wall, base = part.fem.supports
    acceleration = 1000 * G_MM_S2  # the reactions are given to 0.001 N
    fem = dataclasses.replace(
        part.fem,
        load_cases=(LoadCase("weight", "", (Acceleration((0, 0, acceleration)),), "test"),),
        supports=(dataclasses.replace(wall, constrain=(True, True, wall_holds_z)), base),
    )
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    options = RunOptions(size=4.0, refine="never", graded=False)
    result = analyze(dataclasses.replace(part, fem=fem), tmp_path / "out", options, lambda _: None, stl)
    reactions = result.reactions["weight"]
    balance = next(c for c in result.checks if c.name == "equilibrium/weight")
    assert balance.ok, balance.detail
    held = [float(c) for c in balance.detail.split("reactions (")[1].split(")")[0].split(",")]
    assert [sum(force[i] for force in reactions.values()) for i in range(3)] == pytest.approx(held, abs=0.005)
    if not wall_holds_z:  # the base alone carries the weight, evenly: no couple about its middle
        weight_n = part.material.density_g_cm3 * 1e-9 * L * W * H * acceleration
        assert reactions["base"][2] == pytest.approx(weight_n, rel=1e-3)
        assert result.couples["weight"]["base"] == pytest.approx([0, 0, 0], abs=1e-3 * weight_n * L / 2)


#: The lever of the pin tests: a bar along x on a pin at the origin (its hole PIN_DIA across), a
#: narrow stop at STOP_X under its -y side (a wide one would carry a couple of its own), pushed
#: toward -y by LEVER_LOAD_N at LEVER_LOAD_X.
PIN_DIA, LEVER_THICKNESS, STOP_X, LEVER_LOAD_X, LEVER_LOAD_N = 8.0, 6.0, 40.0, 75.0, 100.0


def lever_part(pin: Support) -> PrintedPart:
    """A lever turning on a pin at the origin (held by ``pin``), stopped at STOP_X, a washer under
    it holding it along the pin, loaded at LEVER_LOAD_X."""
    top = Box((LEVER_LOAD_X - 2, -11, LEVER_THICKNESS - 0.5), (LEVER_LOAD_X + 2, 11, LEVER_THICKNESS + 0.5))
    stop = Box((STOP_X - 0.5, -10.5, -1), (STOP_X + 0.5, -9.5, LEVER_THICKNESS + 1), facing=(0, -1, 0))
    washer = Cylinder((0, 0, 0), (0, 0, 1), 8.0, 0.3, inner_radius=PIN_DIA / 2, facing=(0, 0, -1))
    spec = FemSpec(
        load_cases=(
            LoadCase("press", "", (Force(dataclasses.replace(top, facing=(0, 0, 1)), (0, -LEVER_LOAD_N, 0)),), "test"),
        ),
        supports=(
            pin,
            Support("stop", stop, "the stop", constrain=(False, True, False)),
            Support("washer", washer, "the washer under it", constrain=(False, False, True)),
        ),
        displacement_limits=(DisplacementLimit("tip", top, 5.0),),
    )
    profile = LIBRARY.profile()
    return PrintedPart(
        name="lever",
        description="test lever on a pin",
        builder=lever_solid,
        build_direction=(0, 0, 1),
        profile=profile,
        material=LIBRARY.material(profile.material),
        fem=spec,
    )


def lever_solid():
    """The lever: 90 x 20 x LEVER_THICKNESS, its hole at the origin."""
    bar = cube([90, 20, LEVER_THICKNESS]).translate([-10, -10, 0])
    return bar - cylinder(d=PIN_DIA, h=LEVER_THICKNESS + 2).translate([0, 0, -1])


#: The hole's wall, short of its ends so that it takes no face of the lever's top or bottom.
PIN_WALL = Cylinder(
    (0, 0, LEVER_THICKNESS / 2), (0, 0, 1), PIN_DIA / 2 + 0.5, LEVER_THICKNESS / 2 - 0.1, PIN_DIA / 2 - 0.5
)


def test_a_radial_support_is_judged_on_the_faces_whose_rim_another_support_holds():
    """A wall one element high: each of its faces has a node on the rim, which a washer holds. The
    pin still lets go of the faces it pulls and takes back those pressed into it."""
    mesh = _plate_mesh()
    rim = frozenset({1, 2, 5})
    washer = Supports(rim, (False, False, True), "washer")
    radial = Radial((5.0, -5.0, 0.0), (0.0, 0.0, 1.0), 1.0)
    pin = Supports(frozenset(mesh.nodes) - rim, (True, True, True), "pin", radial=radial, shared=rim)
    lower, upper = {3, 6, 7}, {3, 4, 7, 8, 9}  # what the pin holds of the plate's two faces
    still = dict.fromkeys(mesh.nodes, (0.0, 0.0, 0.0))

    def update(current: Supports, moves: dict[int, tuple[float, float, float]], forces) -> frozenset[int]:
        updated = update_contact(mesh, [pin, washer], [current, washer], Results({**still, **moves}, {}, forces))
        assert updated[1] == washer
        return updated[0].nodes

    # node 6 is the lower face's alone, nodes 4, 8 and 9 the upper one's
    assert update(pin, {}, {n: (0.0, 1.0, 0.0) for n in pin.nodes}) == pin.nodes
    assert update(pin, {}, {6: (0.0, -1.0, 0.0), 9: (0.0, 1.0, 0.0)}) == upper
    out = dataclasses.replace(pin, nodes=frozenset())
    assert update(out, {6: (0.0, -1.0, 0.0)}, {}) == lower
    assert map_contact(mesh, [pin], [dataclasses.replace(pin, nodes=frozenset(lower))], mesh, [pin])[0].nodes == lower


@needs_solvers
@pytest.mark.parametrize("size", [1.5, 2.4], ids=["fine", "a wall one element high"])
def test_a_radial_pin_support_carries_no_moment_so_the_stop_takes_what_statics_gives(tmp_path, size):
    """A pin holds its hole only radially and only by pushing (frictionless): the lever turns on it
    freely, so the stop's reaction is the load's moment about the pin over the stop's arm, and the
    pin bears on the half of the hole the load presses it into."""
    stl = tmp_path / "lever.stl"
    export(lever_solid(), str(stl))
    options = RunOptions(size=size, refine="never", graded=False)
    statics = LEVER_LOAD_N * LEVER_LOAD_X / STOP_X
    radial = analyze(
        lever_part(Support("pin", PIN_WALL, "", radial="outward")), tmp_path / "radial", options, lambda _: None, stl
    )
    assert all(c.ok for c in radial.checks), [c.detail for c in radial.checks if not c.ok]
    assert radial.reactions["press"]["stop"] == pytest.approx([0.0, statics, 0.0], rel=0.02, abs=0.01)
    assert radial.reactions["press"]["pin"] == pytest.approx([0.0, LEVER_LOAD_N - statics, 0.0], rel=0.03, abs=0.01)
    contact = next(n for n in radial.notes if "push-only support pin in contact" in n)
    assert 0.35 < float(re.search(r"(\d+)%", contact)[1]) / 100 < 0.65, contact  # type: ignore[index]
    assert "## Support reactions" in markdown(radial)


def _whole_load_part(held_by: str) -> tuple[PrintedPart, tuple[float, float, float]]:
    """A part whose load acts partly on the nodes that ``held_by`` holds, and the load in all."""
    acceleration = 1000 * G_MM_S2  # the reactions are given to 0.001 N
    if held_by == "pin":  # the lever weighs down on its pin: its hole's nodes carry a share themselves
        part = lever_part(Support("pin", PIN_WALL, "", radial="outward"))
        weight_n = part.material.density_g_cm3 * 1e-9 * lever_solid().volume * acceleration
        load, total = Acceleration((0, acceleration, 0)), (0.0, -weight_n, 0.0)
    elif held_by == "block":
        part = pinned_beam_part()
        load, total = RigidLoad("pin", force=(0, 0, -100.0)), (0.0, 0.0, -100.0)
    else:
        part = weighted_beam_part("wall")
        if held_by != "wall":  # on its base too
            part = resting_beam_part(-LOAD_N)
            assert part.fem is not None
            wall, base = part.fem.supports
            supports = (wall, dataclasses.replace(base, stiffness_n_mm3=1.0 if held_by == "elastic base" else 0.0))
            part = dataclasses.replace(part, fem=dataclasses.replace(part.fem, supports=supports))
        weight_n = part.material.density_g_cm3 * 1e-9 * L * W * H * acceleration
        load, total = Acceleration((0, 0, acceleration)), (0.0, 0.0, -weight_n)
    assert part.fem is not None
    cases = (LoadCase("whole", "", (load,), "test"),)
    fem = dataclasses.replace(part.fem, load_cases=cases, displacement_limits=(), rigid_limits=())
    return dataclasses.replace(part, fem=fem), total


@needs_solvers
@pytest.mark.parametrize("held_by", ["wall", "base", "elastic base", "pin", "block"])
def test_the_reactions_carry_the_load_on_the_held_nodes_too(tmp_path, held_by):
    """What the supports put on the part is all of its load, the share that acts on the nodes they
    hold included (CalculiX leaves that out of a node's reaction)."""
    part, total = _whole_load_part(held_by)
    stl = tmp_path / "part.stl"
    export(part.builder(), str(stl))
    result = analyze(part, tmp_path / "out", RunOptions(size=4.0, refine="never", graded=False), lambda _: None, stl)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    carried = [sum(force[i] for force in result.reactions["whole"].values()) for i in range(3)]
    size = max(abs(c) for c in total)
    balance = next(c.detail for c in result.checks if c.name == "equilibrium/whole")
    on_mesh = [float(c) for c in balance.split("applied (")[1].split(")")[0].split(",")]
    assert on_mesh == pytest.approx(total, abs=0.005 * size)  # a coarse mesh cuts across the round hole
    assert carried == pytest.approx([-c for c in on_mesh], abs=1e-3 * size)


@needs_solvers
def test_a_load_on_nodes_in_contact_does_not_mislead_the_contact_search(tmp_path):
    """The end face that is pressed down shares nodes with the base. Judged without the load on those
    nodes, the faces there seem to pull: they were let go, sank in, and were taken back for 26 passes."""
    stl = tmp_path / "beam.stl"
    write_box_stl(stl, FIXED_BOX)
    options = RunOptions(size=4.0 * REFINEMENT, refine="never", graded=False, seed_contact=False)
    result = analyze(resting_beam_part(-LOAD_N), tmp_path / "out", options, lambda _: None, stl)
    assert result.mesh["solves"] <= 4
    assert sum(force[2] for force in result.reactions["tip"].values()) == pytest.approx(LOAD_N, rel=0.01)


def test_a_radial_support_holds_a_cylinder_and_is_serialized_only_when_set():
    with pytest.raises(ValueError, match="radial"):
        Support("pin", Box((0, 0, 0), (1, 1, 1)), "", radial="outward")
    with pytest.raises(ValueError, match="radial"):
        Support("pin", PIN_WALL, "", radial="sideways")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="radial"):
        Support("pin", PIN_WALL, "", radial="outward", pushes=(0, 0, 1))
    with pytest.raises(ValueError, match="radial"):
        Support("pin", PIN_WALL, "", radial="outward", constrain=(True, True, False))
    assert "radial" not in plain(Support("pin", PIN_WALL, ""))
    assert plain(Support("pin", PIN_WALL, "", radial="inward"))["radial"] == "inward"


def test_a_radial_support_holds_its_nodes_along_their_radius_and_takes_their_loads_in_its_axes(tmp_path):
    """A radial support's nodes get CalculiX's cylindrical axes (dof 1 radial), held along dof 1
    only; a load on one of them is written in those axes. It pushes each node along its radius."""
    mesh = _plate_mesh()
    pin = Supports(frozenset({2, 4}), (True, True, True), "pin", radial=Radial((5.0, 5.0, 0.0), (0.0, 0.0, 1.0), 1.0))
    deck = tmp_path / "case.inp"
    write_input(deck, mesh, (), [pin], {2: (1.0, 1.0, 2.0)})
    lines = deck.read_text().splitlines()
    assert lines[lines.index("*TRANSFORM, NSET=SUP0, TYPE=C") + 1] == "5,5,0,5,5,1"
    boundary = lines[lines.index("*BOUNDARY") + 1 : lines.index("*CLOAD")]
    assert boundary == ["SUP0,1,1"]
    cload = lines[lines.index("*CLOAD") + 1 :]
    load = {int(ln.split(",")[1]): float(ln.split(",")[2]) for ln in cload if ln.startswith("2,")}
    assert load == pytest.approx({2: math.sqrt(2), 3: 2.0})  # tangential and axial at (10, 0, 0)
    assert solve.push_directions(mesh, pin)[4] == pytest.approx((-math.sqrt(0.5), math.sqrt(0.5), 0.0))
