"""Bonded checks: several parts of their own materials, glued, in one FEM model."""

import dataclasses
import json
import math
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import demo
import numpy as np
import pytest
from demo.project import LIBRARY, PROJECT
from typer.testing import CliRunner

from beams import LOAD_N, H, L, W, pinned_beam_spec  # each of the beam's two layers is H / 2 thick
from cadder.assembly import Bond, BondedCheck, Member
from cadder.assembly.bonded import joint_labels
from cadder.cad import Solid, cube, cylinder, export
from cadder.cli import make_app
from cadder.fem import runner as fem_runner
from cadder.fem.applied import SpecError
from cadder.fem.ccx import CalculixError, read_dat_displacements, read_frd, write_input
from cadder.fem.evaluate import von_mises
from cadder.fem.mesh import FineBox, Mesh, SizeField, TriFace, quadratic_mesh, read_msh
from cadder.fem.report import markdown, spec_hash, status_lines
from cadder.fem.result import FemResult
from cadder.fem.runner import RunOptions, analyze, run_checks
from cadder.handles import handle
from cadder.hardware import round_tube_section
from cadder.hardware.stock import along_x
from cadder.part import (
    Acceleration,
    DisplacementLimit,
    FemSpec,
    Force,
    LoadCase,
    MaterialPart,
    PartKind,
    RigidBody,
    RigidLoad,
    Support,
)
from cadder.regions import Box, Cylinder
from cadder.testing.plugin import needs_solvers
from cadder.types import Vec3

STEEL = LIBRARY.material("steel")
PETG = LIBRARY.material("petg")


def layer(name: str, material_name: str) -> MaterialPart:
    """One layer of the beam, L × W × H / 2, in its own frame (z its thickness)."""
    return MaterialPart(
        name=name,
        description="a layer of a glued beam",
        builder=lambda: cube([L, W, H / 2]),
        kind=PartKind.SHEET,
        material=LIBRARY.material(material_name),
        material_axis=(0, 0, 1),
    )


def glued_beam(upper_material: str = "steel", bond_region: Box | None = None) -> BondedCheck:
    """Two layers glued into a cantilever along x, fixed at x = 0, pushed down at the free end."""
    end = Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1), facing=(1, 0, 0))
    return BondedCheck(
        name="glued_beam",
        description="two glued layers as a cantilever",
        members=(
            Member("lower", layer("lower_layer", "steel"), mesh_size_mm=1.25),
            Member("upper", layer("upper_layer", upper_material), handle([0, 0, H / 2]), 1.25),
        ),
        bonds=(Bond("lower", "upper", bond_region or Box((-1, -1, H / 2 - 0.5), (L + 1, W + 1, H / 2 + 0.5)), ""),),
        fem=FemSpec(
            load_cases=(LoadCase("tip", "", (Force(end, (0, 0, -LOAD_N)),), "test"),),
            supports=(Support("wall", Box((-0.5, -1, -1), (0.5, W + 1, H + 1), facing=(-1, 0, 0)), ""),),
            displacement_limits=(DisplacementLimit("tip", Box((L - 0.5, -1, -1), (L + 0.5, W + 1, H + 1)), 5.0),),
        ),
    )


def layer_stls(folder: Path, check: BondedCheck) -> dict[str, Path]:
    """Each part's STL in its own frame, by part name."""
    found = {}
    folder.mkdir(parents=True, exist_ok=True)
    for part in check.parts():
        found[part.name] = folder / f"{part.name}.stl"
        export(cube([L, W, H / 2]), str(found[part.name]))
    return found


def tip_of(check: BondedCheck, folder: Path) -> tuple[float, list[str]]:
    """The tip's deflection and the criteria's names, from a check on a uniform mesh."""
    options = RunOptions(refine="never", graded=False)
    result = analyze(check, folder, options, lambda _: None, layer_stls(folder, check))
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    return next(c.value for c in result.criteria if c.name == "tip"), [c.name for c in result.criteria]


@needs_solvers
def test_two_glued_layers_bend_as_one_beam(tmp_path):
    """Glued, two steel layers are one beam of their whole height (Timoshenko), and a PETG layer
    on a steel one bends as their transformed section does. Each member is judged by its own
    material."""
    steel_tip, names = tip_of(glued_beam(), tmp_path / "steel")
    modulus, poisson = STEEL.e_transverse_mpa, STEEL.nu_transverse
    inertia = W * H**3 / 12
    expected = LOAD_N * L**3 / (3 * modulus * inertia) + LOAD_N * L / (5 / 6 * modulus / (2 + 2 * poisson) * W * H)
    assert steel_tip == pytest.approx(expected, rel=0.05)
    assert {"strength/lower/tip", "strength/upper/tip"} <= set(names)

    mixed_tip, _ = tip_of(glued_beam("petg"), tmp_path / "mixed")
    width = W * PETG.e_transverse_mpa / modulus  # the PETG layer (its axis z: bent across it) in steel
    areas, centers = (W * H / 2, width * H / 2), (H / 4, 3 * H / 4)
    neutral = sum(a * c for a, c in zip(areas, centers, strict=True)) / sum(areas)
    inertia = sum(
        b * (H / 2) ** 3 / 12 + a * (c - neutral) ** 2 for b, a, c in zip((W, width), areas, centers, strict=True)
    )
    assert mixed_tip == pytest.approx(LOAD_N * L**3 / (3 * modulus * inertia), rel=0.05)


@needs_solvers
def test_a_bonded_check_can_hang_on_held_rigid_bodies(tmp_path):
    """Two steel layers glued, on a pin at each end (a rigid block over both layers' end faces,
    held at its middle and free to turn), bend as one simply supported beam; the blocks'
    reactions balance the load."""
    check = glued_beam()
    spec = pinned_beam_spec()
    pinned = BondedCheck(check.name, "", check.members, check.bonds, spec)
    result = analyze(
        pinned, tmp_path, RunOptions(refine="never", graded=False), lambda _: None, layer_stls(tmp_path, pinned)
    )
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    modulus, poisson = STEEL.e_transverse_mpa, STEEL.nu_transverse
    expected = LOAD_N * L**3 / (48 * modulus * W * H**3 / 12) + LOAD_N * L / (
        4 * 5 / 6 * modulus / (2 + 2 * poisson) * W * H
    )
    assert next(c.value for c in result.criteria if c.name == "middle") == pytest.approx(expected, rel=0.08)
    for body in ("rigid body pin", "rigid body roller"):
        assert result.reactions["middle"][body] == pytest.approx([0, 0, LOAD_N / 2], abs=0.01 * LOAD_N)
    assert "rigid body pin (" in markdown(result)


@needs_solvers
def test_the_couple_a_support_carries_is_reported(tmp_path):
    """A cantilever's wall holds it with a couple too, which its force doesn't show: the report gives
    it, and the moments balance."""
    check = glued_beam()
    options = RunOptions(refine="never", graded=False)
    result = analyze(check, tmp_path, options, lambda _: None, layer_stls(tmp_path, check))
    assert result.couples["tip"]["wall"] == pytest.approx([0, -LOAD_N * L, 0], abs=0.01 * LOAD_N * L)
    assert ", couple (" in markdown(result)
    balance = next(c for c in result.checks if c.name == "moment_equilibrium/tip")
    assert balance.ok, balance.detail


def strip(start: float, end: float) -> Bond:
    """The two layers glued from x = ``start`` to ``end`` only."""
    return Bond("lower", "upper", Box((start, -1, H / 2 - 0.5), (end, W + 1, H / 2 + 0.5)), f"glued to {end:g}")


@needs_solvers
def test_each_of_several_bonds_between_the_same_members_counts(tmp_path):
    """Two layers glued on two strips: both are in the bonded area, and no strength is judged beside
    the edge of either, so the order of the bonds changes nothing."""
    near, far = strip(-1, 0.3 * L), strip(0.6 * L, L + 1)
    options = RunOptions(refine="never", graded=False)
    peaks = []
    for name, bonds in (("one", (near, far)), ("other", (far, near))):
        check = dataclasses.replace(glued_beam(), bonds=bonds)
        result = analyze(check, tmp_path / name, options, lambda _: None, layer_stls(tmp_path / name, check))
        peaks.append({c.name: c.value for c in result.criteria if c.name.startswith("strength/")})
        note = next(n for n in result.notes if "bonded area" in n)
        areas = [float(a) for a in re.findall(r"lower-upper #\d (\d+) mm²", note)]
        lengths = [0.3 * L if bond is near else 0.4 * L for bond in bonds]
        assert areas == pytest.approx([length * W for length in lengths], rel=0.1), note
    assert peaks[0] == pytest.approx(peaks[1], rel=0.01)


#: A plate held at one end with a narrow pad welded on its middle, which is pulled off that end: the force
#: enters the plate at the pad's corners.
PLATE, PAD, PAD_WIDTH, THICKNESS = 40.0, 10.0, 3.0, 2.5


def welded_pad(judged_from_mm: float | None, material: str = "steel", kind: PartKind = PartKind.SHEET) -> BondedCheck:
    """The plate and its pad, strength beside the weld judged from ``judged_from_mm``."""

    def piece(name: str, length: float, width: float) -> MaterialPart:
        return MaterialPart(
            name=name,
            description="",
            builder=lambda: cube([length, width, THICKNESS]),
            kind=kind,
            material=LIBRARY.material(material),
            material_axis=(0, 0, 1),
        )

    start = (PLATE - PAD) / 2
    held = Box((-0.1, -1, -1), (0.1, W + 1, THICKNESS + 1), facing=(-1, 0, 0))
    end = start + PAD
    pulled = Box((end - 0.1, -1, THICKNESS + 0.1), (end + 0.1, W + 1, 2 * THICKNESS + 1), facing=(1, 0, 0))
    face = Box((start - 1, -1, THICKNESS - 0.1), (start + PAD + 1, W + 1, THICKNESS + 0.1))
    return BondedCheck(
        name="welded_pad",
        description="",
        members=(
            Member("plate", piece("plate", PLATE, W)),
            Member("pad", piece("pad", PAD, PAD_WIDTH), handle([start, (W - PAD_WIDTH) / 2, THICKNESS])),
        ),
        bonds=(Bond("plate", "pad", face, "", judged_from_mm=judged_from_mm),),
        fem=FemSpec(
            load_cases=(LoadCase("pull", "", (Force(pulled, (300.0, 0, 0)),), "test"),),
            supports=(Support("held", held, ""),),
            default_displacement_limit_mm=None,
            mesh_size_mm=1.6,
        ),
    )


def pad_result(check: BondedCheck, folder: Path, refine: Literal["always", "never"] = "always") -> FemResult:
    """The check of the plate and its pad, on two meshes unless ``refine`` is ``"never"``."""
    folder.mkdir()
    stls = {part.name: folder / f"{part.name}.stl" for part in check.parts()}
    for part in check.parts():
        export(part.solid(), str(stls[part.name]))
    return analyze(check, folder, RunOptions(refine=refine), lambda _: None, stls)


@needs_solvers
def test_strength_beside_a_weld_can_be_judged_from_a_fixed_distance(tmp_path):
    """The stress at the pad's corners has no limit. Judged from half the plate's thickness it is the same on two
    meshes, and the report also gives what it would be with the usual strip left out."""
    distance = THICKNESS / 2
    result = pad_result(welded_pad(distance), tmp_path / "pad")
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    row = next(c for c in result.criteria if c.name == "strength/plate/pull")
    assert row.mesh_change is not None and abs(row.mesh_change) < 0.05, row.detail
    away = re.search(r"([\d.]+) mm from the edge of bond plate-pad", row.detail)
    assert away is not None and distance - 0.05 <= float(away[1]) < 1.5 * distance, row.detail
    assert re.search(r"judged from 1.25 mm beside bond plate-pad: .* left out it would be \d+%", row.detail), (
        row.detail
    )


@needs_solvers
def test_a_mesh_too_coarse_for_the_distance_is_inconclusive(tmp_path, monkeypatch):
    monkeypatch.setattr(fem_runner, "SHARE_OF_DISTANCE", 2.0)  # a mesher that doesn't keep to the size asked for
    monkeypatch.setattr(fem_runner, "REFINEMENT", 1.05)
    result = pad_result(welded_pad(THICKNESS / 2), tmp_path / "pad")
    checks = [c for c in result.checks if c.name.startswith("mesh beside bond plate-pad")]
    assert checks and not any(c.ok for c in checks), checks
    assert result.status.value == "INCONCLUSIVE"


def with_mesh_size(check: BondedCheck, size: float) -> BondedCheck:
    """``check`` with that element size beside each of its bonds."""
    return dataclasses.replace(check, bonds=tuple(dataclasses.replace(b, mesh_size_mm=size) for b in check.bonds))


@pytest.mark.parametrize("distance", [None, THICKNESS / 2])
@needs_solvers
def test_a_finer_mesh_beside_a_bond_leaves_the_judging_distance_alone(tmp_path, monkeypatch, distance):
    """The elements beside the bond get smaller on both meshes, and the strips left out beside patches and
    bonds stay as wide as without the setting: also the usual strip that the report compares with."""
    strips: list[float] = []
    elements: list[float] = []
    near_nodes, measure = fem_runner.near_nodes, fem_runner.size_and_wall_beside

    def noted(mesh: Mesh, edges: set[int], radius: float) -> set[int]:
        strips.append(radius)
        return near_nodes(mesh, edges, radius)

    def measured(view: Mesh, patch: Sequence[TriFace]) -> tuple[float, float]:
        elements.append(measure(view, patch)[0])
        return elements[-1], math.inf

    monkeypatch.setattr(fem_runner, "near_nodes", noted)
    monkeypatch.setattr(fem_runner, "size_and_wall_beside", measured)
    found, sizes = [], []
    for name, check in (("as_before", welded_pad(distance)), ("finer", with_mesh_size(welded_pad(distance), 0.6))):
        strips.clear()
        elements.clear()
        result = pad_result(check, tmp_path / name)
        assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
        found.append(list(strips))
        sizes.append(max(elements))
    assert found[0] and found[0] == pytest.approx(found[1])
    assert sizes[1] < 0.75 * sizes[0], sizes


@needs_solvers
def test_the_report_gives_each_members_own_judging_distance(tmp_path, monkeypatch):
    """Members with element sizes of their own are judged from different distances: the report states those that
    were used, and says where a finer mesh beside a bond leaves a member's distance larger."""
    used: set[float] = set()
    near_nodes = fem_runner.near_nodes

    def noted(mesh: Mesh, edges: set[int], radius: float) -> set[int]:
        used.add(round(radius, 1))
        return near_nodes(mesh, edges, radius)

    monkeypatch.setattr(fem_runner, "near_nodes", noted)
    same = welded_pad(None)
    plate, pad = same.members
    mixed = dataclasses.replace(same, members=(dataclasses.replace(plate, mesh_size_mm=2.4), pad))
    finer = with_mesh_size(mixed, 1.6)  # the pad's own size: only the plate's is larger
    by_distance = with_mesh_size(dataclasses.replace(mixed, bonds=welded_pad(THICKNESS / 2).bonds), 0.6)
    notes = {}
    for name, check in (("same", same), ("mixed", mixed), ("finer", finer), ("by_distance", by_distance)):
        used.clear()
        notes[name] = pad_result(check, tmp_path / name, "never").notes
        stated = next(re.search(r"supported patches \((.*?)\)", n) for n in notes[name] if "supported patches" in n)
        assert stated is not None
        distances = {float(d) for d in re.findall(r"([\d.]+) mm", stated[1])}
        assert distances == {d for d in used if d > 1.1 * THICKNESS / 2}, (name, stated[1])  # not the bond's own
        assert ("plate" in stated[1]) == (name != "same"), stated[1]
    kept = {name: [n for n in found if "Bond.judged_from_mm" in n] for name, found in notes.items()}
    assert not kept["same"] and not kept["mixed"] and not kept["by_distance"], kept
    assert "plate at bond plate-pad: 3.6 mm" in kept["finer"][0] and "pad at" not in kept["finer"][0], kept


def test_the_finer_of_a_bonds_two_sizes_is_used_and_strips_keep_theirs():
    def box(bond: Bond, options: RunOptions | None = None) -> FineBox:
        return fem_runner._size_field(spec, None, 40, options or RunOptions(), bonds={"b": bond}).finer[0]

    (bond,), spec = welded_pad(1.5).bonds, welded_pad(None).fem  # 1.5 mm: elements of 1 mm
    for size, expected in ((0.5, 0.5), (1.3, 1.0), (None, 1.0)):
        made = box(dataclasses.replace(bond, mesh_size_mm=size))
        assert (made.size, made.usual_size) == pytest.approx((expected, 1.0))
    alone = dataclasses.replace(bond, judged_from_mm=None, mesh_size_mm=0.5)
    assert (box(alone).size, box(alone).usual_size) == pytest.approx((0.5, 1.6))
    assert box(alone).low[0] <= bond.region.bounds()[0][0] - 1.5 * 1.6  # past the strip
    assert box(alone, RunOptions(quick=True)).size == pytest.approx(0.5 * fem_runner.QUICK_COARSENING)
    assert box(dataclasses.replace(alone, mesh_size_mm=9)).size == pytest.approx(1.6)  # never coarser
    fields = fem_runner._size_field(spec, None, 40, RunOptions(), bonds={"b": alone}).scaled(0.5)
    assert (fields.near, fields.finer[0].size, fields.finer[0].usual_size) == pytest.approx((0.8, 0.25, 0.8))
    assert not fem_runner._size_field(spec, None, 40, RunOptions(), bonds={"b": strip(0, 10)}).finer


@needs_solvers
def test_a_mesh_coarser_than_the_wall_beside_a_bond_is_warned_about(tmp_path):
    """The report names the member, its elements and its wall; the verdict and the sanity checks don't change."""
    check = welded_pad(None)
    stls = {part.name: tmp_path / f"{part.name}.stl" for part in check.parts()}
    for part in check.parts():
        export(part.solid(), str(stls[part.name]))
    warned = {}
    for name, coarse in (("coarse", check), ("fine", with_mesh_size(check, 1.2))):
        result = analyze(coarse, tmp_path, RunOptions(refine="never", size=5), lambda _: None, stls)
        assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
        warned[name] = [note for note in result.notes if note.startswith("WARNING, coarse mesh")]
    assert re.search(rf"plate at bond plate-pad: [\d.]+ mm, wall {THICKNESS} mm", warned["coarse"][0]), warned
    assert not warned["fine"]


def test_only_metal_is_judged_from_a_fixed_distance():
    with pytest.raises(ValueError, match="ductile metal"):
        welded_pad(1.0, "petg")
    with pytest.raises(ValueError, match="ductile metal"):
        welded_pad(1.0, kind=PartKind.PRINTED)
    with pytest.raises(ValueError, match="> 0"):
        welded_pad(0.0)


def test_a_bond_without_a_distance_keeps_its_hashed_data():
    assert "judged_from_mm" not in json.dumps(welded_pad(None).to_dict())
    assert "judged_from_mm" in json.dumps(welded_pad(1.0).to_dict())
    assert "mesh_size_mm" not in welded_pad(None).to_dict()["bonds"][0]
    sized = with_mesh_size(welded_pad(None), 0.5)
    assert sized.to_dict()["bonds"][0]["mesh_size_mm"] == 0.5
    assert any("(elements of 0.5 mm beside it)" in line for line in sized.describe())
    with pytest.raises(ValueError, match="mesh_size_mm must be > 0"):
        with_mesh_size(welded_pad(None), 0)


def upper_layer_at(placement: Sequence[Sequence[float]]) -> BondedCheck:
    """The glued beam with its upper layer placed by a matrix."""
    check = glued_beam()
    lower, upper = check.members
    return dataclasses.replace(check, members=(lower, dataclasses.replace(upper, placement=placement)))


def test_the_spec_hash_depends_on_where_a_member_is_not_on_how_its_placement_is_written():
    def placement(x: float, zero: float = 0) -> list[list[float]]:
        return [[1, zero, zero, x], [zero, 1, zero, 130], [zero, zero, 1, 430], [0, 0, 0, 1]]

    recorded = spec_hash(upper_layer_at(placement(484)))
    for same in (placement(484.0, 0.0), placement(484, -0.0), placement(484 + 1e-12, -1e-17)):
        assert spec_hash(upper_layer_at(same)) == recorded
    assert spec_hash(upper_layer_at(placement(484.001))) != recorded


def test_bonds_between_the_same_members_are_told_apart():
    check = glued_beam()
    assert joint_labels(check.bonds) == ["lower-upper"]
    several = dataclasses.replace(check, bonds=(strip(0, 10), strip(20, 30)))
    assert joint_labels(several.bonds) == ["lower-upper #1", "lower-upper #2"]
    assert "  bond lower-upper #2: glued to 30" in several.describe()


@needs_solvers
def test_a_support_reaching_a_glued_face_leaves_it_to_the_bond(tmp_path):
    """A support on the upper layer's end holds the nodes of its edge on the glued face too; it
    leaves them to the bond, so the reactions still balance the load (CalculiX leaves a tie's
    forces on a held node out of its reactions)."""
    check = glued_beam()
    upper_end = Box((L - 0.5, -1, H / 2 + 0.1), (L + 0.5, W + 1, H + 1), facing=(1, 0, 0))
    rest = Support("rest", upper_end, "", (False, False, True))
    middle = Box((L / 2 - 5, -1, H - 0.5), (L / 2 + 5, W + 1, H + 0.5), facing=(0, 0, 1))
    spec = FemSpec(
        load_cases=(LoadCase("middle", "", (Force(middle, (0, 0, -LOAD_N)),), "test"),),
        supports=(*check.fem.supports, rest),
        default_displacement_limit_mm=None,
    )
    propped = BondedCheck(check.name, "", check.members, check.bonds, spec)
    result = analyze(
        propped, tmp_path, RunOptions(refine="never", graded=False), lambda _: None, layer_stls(tmp_path, propped)
    )
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    # the wall's moment is 3/16 of the load's times L (propped, loaded at mid-span): a linear pressure over H
    assert result.pulls["middle"]["wall"].force_n == pytest.approx(1.5 * 3 / 16 * LOAD_N * L / H, rel=0.15)


@needs_solvers
def test_a_bond_needs_faces_of_both_members_that_face_each_other(tmp_path):
    side = Box((-1, -1, 0.5), (L + 1, 0.5, 2))  # the lower layer's side: nothing of the upper
    check = glued_beam(bond_region=side)
    with pytest.raises(SpecError, match="face each other"):
        analyze(check, tmp_path, RunOptions(refine="never"), lambda _: None, layer_stls(tmp_path, check))


def test_a_bonded_check_validates_its_members_and_bonds():
    check = glued_beam()
    with pytest.raises(ValueError, match="unique"):
        BondedCheck("x", "", (check.members[0], check.members[0]), (), check.fem)
    with pytest.raises(ValueError, match="two members"):
        BondedCheck("x", "", check.members, (Bond("lower", "side", check.bonds[0].region, ""),), check.fem)
    assert [p.name for p in check.parts()] == ["lower_layer", "upper_layer"]
    turned = Member("m", layer("p", "steel"), handle([0, 0, 0], [90, 0, 0]))
    assert turned.axis == pytest.approx((0, -1, 0), abs=1e-9)  # the material axis turns with the part


def test_cli_shows_a_bonded_check():
    runner = CliRunner()
    app = make_app(PROJECT)
    assert "glued_stack" in runner.invoke(app, ["part", "--list"]).output
    data = json.loads(runner.invoke(app, ["part", "glued_stack", "--json"]).output)
    assert [m["name"] for m in data["members"]] == ["plate", "block"]
    assert data["members"][1]["placement"][2][3] == 2  # the block stands on the plate
    assert data["bonds"][0]["first"] == "plate" and data["notes"] == {"fem": "docs/fem.md"}
    status = runner.invoke(app, ["fem-status", "--no-geometry"]).output
    assert "bonded glued_stack" in status


@needs_solvers
def test_a_bonded_check_records_its_verdict_and_goes_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path(demo.__file__).parents[1]))  # the parts are exported in a subprocess
    verdicts = tmp_path / "verdicts.toml"
    bonded = PROJECT.bonded_checks()
    options = RunOptions(refine="never", project=PROJECT.spec)
    (result,) = run_checks(
        PROJECT.material_parts(), ["glued_stack"], tmp_path, verdicts, options, lambda _: None, bonded=bonded
    )
    assert result.status.value == "PASS"
    assert {c.name for c in result.criteria} >= {"strength/plate/press", "strength/block/press"}
    assert (tmp_path / "glued_stack" / "member_block.stl").is_file()

    def state(checks: dict[str, BondedCheck]) -> str:
        line = status_lines([], PROJECT.parts(), verdicts, True, PROJECT.spec, checks)[0]
        return line.removeprefix("bonded glued_stack").strip()

    assert state(dict(bonded)).startswith("PASS")
    check = bonded["glued_stack"]
    moved = Member(check.members[1].name, check.members[1].part, handle([10, 5, 3]))
    changed = BondedCheck(check.name, check.description, (check.members[0], moved), check.bonds, check.fem)
    assert state({"glued_stack": changed}).startswith("STALE (spec changed")


@needs_solvers
def test_a_bonded_check_under_its_own_weight_balances_each_members_weight(tmp_path):
    """The members' weights (each its own density) are part of the equilibrium check, through
    the bond's ties."""
    check = glued_beam("petg")
    weight = Acceleration((0, 0, 9810.0))  # the frame accelerates up: the parts weigh down
    case = LoadCase("weight", "", (weight,), "test")
    check = dataclasses.replace(check, fem=dataclasses.replace(check.fem, load_cases=(case,), displacement_limits=()))
    options = RunOptions(refine="never", graded=False)
    result = analyze(check, tmp_path, options, lambda _: None, layer_stls(tmp_path, check))
    equilibrium = next(c for c in result.checks if c.name == "equilibrium/weight")
    assert equilibrium.ok, equilibrium.detail
    assert float(re.search(r"unbalance ([\d.]+)%", equilibrium.detail)[1]) < 0.1, equilibrium.detail  # type: ignore[index]
    body = re.search(r"body load \(([^)]*)\)", equilibrium.detail)
    assert body is not None, equilibrium.detail
    weights = sum(m.part.material.density_g_cm3 * 1e-9 * L * W * H / 2 * 9810.0 for m in check.members)
    assert float(body[1].split(",")[2]) == pytest.approx(-weights, rel=0.01)


#: A round tube butting a square plate as wide as it, cut square and welded all round, and the push across its end (N)
TUBE_DIA, TUBE_WALL, TUBE_LENGTH, TUBE_LOAD_N = 48.3, 2.6, 200.0, 300.0
PLATE_WIDTH, PLATE_THICKNESS = 50.0, 3.0


def welded_tube(at: Vec3 = (0, 0, 0), size: float = 5.0) -> tuple[BondedCheck, dict[str, Solid]]:
    """The tube along -x from the plate's front face at ``at``, a cantilever on the plate, which is held at
    its back; and each part's solid by name."""
    x, y, z = at
    radius, half = TUBE_DIA / 2 + 1, PLATE_WIDTH / 2 + 1
    solids = {
        "plate": cube([PLATE_THICKNESS, PLATE_WIDTH, PLATE_WIDTH]).translate([0, -PLATE_WIDTH / 2, -PLATE_WIDTH / 2]),
        "tube": along_x(round_tube_section(TUBE_DIA, TUBE_WALL), TUBE_LENGTH),
    }
    parts = {
        name: MaterialPart(
            name=name, description="", builder=lambda solid=solid: solid, material=STEEL, material_axis=(0, 0, 1)
        )
        for name, solid in solids.items()
    }
    end, back = (
        Box((face - 0.5, y - half, z - half), (face + 0.5, y + half, z + half), facing=(side, 0, 0))
        for face, side in ((x - TUBE_LENGTH, -1), (x + PLATE_THICKNESS, 1))
    )
    check = BondedCheck(
        name="welded_tube",
        description="a tube welded on a plate",
        members=(
            Member("plate", parts["plate"], handle([x, y, z])),
            Member("tube", parts["tube"], handle([x - TUBE_LENGTH, y, z])),
        ),
        # reaches past the plate's edges, so it holds faces of the plate's sides and the tube's wall too
        bonds=(Bond("plate", "tube", Box((x - 1, y - radius, z - radius), (x + 1, y + radius, z + radius)), ""),),
        fem=FemSpec(
            load_cases=(LoadCase("tip", "", (Force(end, (0, 0, -TUBE_LOAD_N)),), "test"),),
            supports=(Support("back", back, ""),),
            displacement_limits=(DisplacementLimit("tip", dataclasses.replace(end, facing=None), 5.0, (0, 0, 1)),),
            mesh_size_mm=size,
        ),
    )
    return check, solids


def exported(folder: Path, solids: dict[str, Solid]) -> dict[str, Path]:
    """Each solid's STL, by the same name."""
    found = {}
    for name, solid in solids.items():
        found[name] = folder / f"{name}.stl"
        export(solid, str(found[name]))
    return found


def deck_nodes_of(deck: Path) -> dict[int, tuple[float, ...]]:
    """The nodes' positions in a CalculiX deck."""
    found = {}
    for line in deck.read_text().splitlines()[1:]:
        if line.startswith("*"):
            break
        node, *position = line.split(",")
        found[int(node)] = tuple(float(c) for c in position)
    return found


def deck_nodes(folder: Path) -> tuple[dict[int, tuple[float, ...]], str]:
    """The nodes' positions in the one CalculiX deck of ``folder``, and the rest of the deck."""
    (deck,) = folder.glob("*.inp")
    return deck_nodes_of(deck), deck.read_text().split("*ELEMENT", 1)[1]


def tied_nodes(folder: Path) -> list[tuple[float, ...]]:
    """Where the nodes are that the bond in the deck of ``folder`` ties: the ones its equations set."""
    nodes, rest = deck_nodes(folder)
    return [nodes[n] for n in {int(card.splitlines()[2].split(",")[0]) for card in rest.split("*EQUATION")[1:]}]


def moved_by_calculix(folder: Path) -> float:
    """How far (mm) CalculiX moved any node of the mesh in ``folder`` before solving it."""
    given, _ = deck_nodes(folder)
    (results,) = folder.glob("*.frd")
    solved = {}
    for line in results.read_text().split("    2C", 1)[1].splitlines()[1:]:
        if line.startswith(" -3"):
            break
        solved[int(line[3:13])] = tuple(float(line[i : i + 12]) for i in range(13, 49, 12))
    return max(math.dist(position, given[n]) for n, position in solved.items())


@needs_solvers
def test_a_square_cut_tube_welded_on_a_flat_face_bends_as_theory_says(tmp_path):
    """The joint's region also holds faces at right angles to it, and most of the plate's nodes in it miss the tube's
    thin wall. CalculiX moved some of those nodes onto the wall, which can turn elements inside out, and tied them
    there. Now it ties the tube's nodes, all of them on its end, and moves none."""
    check, solids = welded_tube(at=(3335.0, 0.0, 1174.85))
    log: list[str] = []
    options = RunOptions(refine="never", graded=False)
    result = analyze(check, tmp_path, options, log.append, exported(tmp_path, solids))
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    assert not [line for line in log if "failed" in line]
    folder = tmp_path / check.name
    assert moved_by_calculix(folder) < 0.01  # the results' rounding
    rings = [math.dist(p, (3335.0, 0.0, 1174.85)) for p in tied_nodes(folder)]
    assert len(rings) > 100
    # in the end's plane, on its ring (a facet's middle is a little inside the circle)
    assert min(rings) > TUBE_DIA / 2 - TUBE_WALL - 0.5 and max(rings) < TUBE_DIA / 2 + 0.01
    modulus, shear_modulus = STEEL.e_transverse_mpa, STEEL.e_transverse_mpa / (2 + 2 * STEEL.nu_transverse)
    inner = TUBE_DIA - 2 * TUBE_WALL
    inertia, area = math.pi / 64 * (TUBE_DIA**4 - inner**4), math.pi / 4 * (TUBE_DIA**2 - inner**2)
    bending = TUBE_LOAD_N * TUBE_LENGTH**3 / (3 * modulus * inertia)
    shear = TUBE_LOAD_N * TUBE_LENGTH / (0.5 * shear_modulus * area)  # a thin ring's shear factor
    tip = next(c for c in result.criteria if c.name == "tip")
    assert tip.value == pytest.approx(bending + shear, rel=0.05)


@needs_solvers
def test_round_faces_that_fit_are_tied_all_round_though_their_facets_leave_a_gap(tmp_path):
    """A rod in a hole, on a coarse mesh whose facets don't line up: nodes all round it are tied, and none is moved
    to close the gap."""
    radius, side, depth = 24.0, 80.0, 30.0
    block = cube([side, side, depth]).translate([-side / 2, -side / 2, 0]) - cylinder(r=radius, h=depth + 2).translate(
        [0, 0, -1]
    )
    solids = {"block": block, "rod": cylinder(r=radius, h=depth).rotate([0, 0, 7])}
    members = tuple(
        Member(
            name,
            MaterialPart(name=name, description="", builder=lambda s=s: s, material=STEEL, material_axis=(0, 0, 1)),
        )
        for name, s in solids.items()
    )
    hole = Cylinder((0, 0, depth / 2), (0, 0, 1), radius + 1.5, depth / 2 + 1, radius - 1.5)
    top = Cylinder((0, 0, depth), (0, 0, 1), radius - 4, 0.5, facing=(0, 0, 1))
    wall = Box((-side / 2 - 0.5, -side, -1), (-side / 2 + 0.5, side, depth + 1), facing=(-1, 0, 0))
    spec = FemSpec(
        load_cases=(LoadCase("push", "", (Force(top, (0, 0, -1000)),), "test"),),
        supports=(Support("wall", wall, ""),),
        default_displacement_limit_mm=None,
    )
    check = BondedCheck("rod_in_hole", "", members, (Bond("block", "rod", hole, ""),), spec)
    options = RunOptions(size=14, refine="never", graded=False)
    result = analyze(check, tmp_path, options, lambda _: None, exported(tmp_path, solids))
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    assert moved_by_calculix(tmp_path / check.name) < 0.01
    turns = sorted(math.degrees(math.atan2(y, x)) for x, y, _ in tied_nodes(tmp_path / check.name))
    assert max(b - a for a, b in zip(turns, [*turns[1:], turns[0] + 360], strict=True)) < 25  # no arc is left out


BORE, PIN_LENGTH, HUB, HUB_WIDTH = 10.0, 50.0, 15.0, 80.0


def pin_in_plate() -> tuple[BondedCheck, dict[str, Solid], MaterialPart]:
    """A pin welded in a plate's hole and pushed sideways at its end, each part's solid by name, and the
    same shape as one part."""
    hole = cylinder(r=BORE, h=HUB + 2).translate([0, 0, -1])
    solids = {
        "plate": cube([HUB_WIDTH, HUB_WIDTH, HUB]).translate([-HUB_WIDTH / 2, -HUB_WIDTH / 2, 0]) - hole,
        "pin": cylinder(r=BORE, h=PIN_LENGTH).rotate([0, 0, 7]),  # its facets don't line up with the hole's
    }
    edge = Box((-HUB_WIDTH / 2 - 0.1, -HUB_WIDTH, -1), (-HUB_WIDTH / 2 + 0.1, HUB_WIDTH, HUB + 1), facing=(-1, 0, 0))
    end = Cylinder((0, 0, PIN_LENGTH), (0, 0, 1), BORE + 1, 0.1, facing=(0, 0, 1))
    spec = FemSpec(
        load_cases=(LoadCase("push", "", (Force(end, (0, 3000.0, 0)),), "test"),),
        supports=(Support("edge", edge, ""),),
        default_displacement_limit_mm=None,
        mesh_size_mm=2.5,
    )
    solids["whole"] = solids["plate"] + solids["pin"]
    parts = {
        name: MaterialPart(
            name=name,
            description="",
            builder=lambda solid=solid: solid,
            material=STEEL,
            material_axis=(0, 0, 1),
            fem=spec if name == "whole" else None,
        )
        for name, solid in solids.items()
    }
    bond = Bond("plate", "pin", Cylinder((0, 0, HUB / 2), (0, 0, 1), BORE + 0.5, HUB / 2, BORE - 0.5), "")
    members = (Member("plate", parts["plate"]), Member("pin", parts["pin"], mesh_size_mm=4))
    return BondedCheck("pin_in_plate", "", members, (bond,), spec), solids, parts["whole"]


def with_flat_elements(mesh: Mesh) -> Mesh:
    """``mesh`` with elements laid on the plate's bore, each over two facets that meet away from its rims, as
    a mesher leaves some."""
    third: dict[frozenset[int], list[int]] = {}
    for face in mesh.faces:
        a, b, c = face.nodes[:3]
        for ends, other in (((a, b), c), ((b, c), a), ((c, a), b)):
            third.setdefault(frozenset(ends), []).append(other)
    tets, used = [tet[:4] for tet in mesh.tets], set[int]()
    for edge, others in third.items():
        corners = (*edge, *others)
        points = [mesh.nodes[n] for n in corners]
        x, y, z = ((p + q) / 2 for p, q in zip(*points[2:], strict=True))
        on_bore = all(abs(math.hypot(*p[:2]) - BORE) < 0.05 for p in points)
        turned = math.hypot(x, y) < BORE - 0.03  # not two halves of a flat facet
        if on_bore and turned and 4 < z < HUB - 4 and not used.intersection(corners):
            used.update(corners)
            tets.append(corners)
    assert len(tets) > len(mesh.tets)
    numbers = {n: index for index, n in enumerate(mesh.nodes)}
    connected = np.array([[numbers[n] for n in tet] for tet in tets], dtype=np.int32)
    return quadratic_mesh(np.array(list(mesh.nodes.values())), connected, mesh.size)


@needs_solvers
def test_the_stress_on_a_tied_bore_is_that_of_the_same_shape_in_one_body(tmp_path, monkeypatch):
    """A mesher may leave elements that lie flat on a round face. Tied to the pin there, their stress was over ten
    times that of one body and governed the check; without them the plate's strength is as in one body."""
    check, solids, whole = pin_in_plate()
    stls = exported(tmp_path, solids)
    make_mesh = fem_runner.mesh_stl

    def leaves_flat_elements(stl: Path, sizes: SizeField, work: Path, name: str, first: int = 0) -> Mesh:
        mesh = make_mesh(stl, sizes, work, name, first)
        return with_flat_elements(mesh) if name.endswith("_plate") else mesh

    options = RunOptions(refine="never", graded=False)
    analyze(whole, tmp_path, options, lambda _: None, stls["whole"])
    monkeypatch.setattr(fem_runner, "mesh_stl", leaves_flat_elements)
    result = analyze(check, tmp_path, options, lambda _: None, stls)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    assert any("lay flat on a round bonded face" in note for note in result.notes), result.notes

    mesh = read_msh(tmp_path / "whole" / "final.msh", 2.5)
    stress = read_frd(tmp_path / "whole" / "final_push.frd").stress
    left_out = 1.5 * 2.5
    beside = [
        n
        for n, (x, y, z) in mesh.nodes.items()
        for off in [math.hypot(x, y) - BORE]
        if -0.3 < off < 6 and z < HUB + 0.01 and math.hypot(off, min(z, HUB - z)) >= left_out
    ]
    expected = float(von_mises(np.array([stress[n] for n in beside])).max())
    row = next(c for c in result.criteria if c.name == "strength/plate/push")
    judged = re.search(r"von Mises ([\d.]+) MPa", row.detail)
    assert judged is not None and float(judged[1]) == pytest.approx(expected, rel=0.3), (row.detail, expected)


HUB_TORQUE_NMM, HUB_THICKNESS, HUB_RADIUS = 490e3, 20.0, 45.0
SHAFT_WALL, SHAFT_LENGTH = 4.0, 150.0


@needs_solvers
@pytest.mark.parametrize("fit_gap", [0.0, 0.2])
def test_a_plate_welded_round_a_twisted_tube_takes_its_whole_torque(tmp_path, fit_gap):
    """The joint turns with the tube's end. A tie without an arm across the gaps between the two round faces (their
    facets', or one that is drawn) strained it by that turn, lost some of the torque and put false stress in the plate:
    the plate has the shear stress of a disk that carries a torque from its bore to its rim, and the tube turns as
    theory says."""
    radius = TUBE_DIA / 2
    bore = cylinder(r=radius + fit_gap, h=HUB_THICKNESS + 2).translate([0, 0, -1])
    inside = cylinder(r=radius - SHAFT_WALL, h=SHAFT_LENGTH + 2).translate([0, 0, -1])
    tube = cylinder(r=radius, h=SHAFT_LENGTH) - inside
    solids = {"hub": cylinder(r=HUB_RADIUS, h=HUB_THICKNESS) - bore, "tube": tube.rotate([0, 0, 7])}
    start = SHAFT_LENGTH - HUB_THICKNESS
    members = tuple(
        Member(name, MaterialPart(name=name, description="", builder=lambda s=solid: s, material=STEEL), handle(at))
        for (name, solid), at in zip(solids.items(), ([0, 0, start], [0, 0, 0]), strict=True)
    )
    middle: Vec3 = (0, 0, start + HUB_THICKNESS / 2)
    joint, rim = (Cylinder(middle, (0, 0, 1), r + 1, HUB_THICKNESS / 2, r - 1) for r in (radius, HUB_RADIUS))
    spec = FemSpec(
        load_cases=(LoadCase("twist", "", (RigidLoad("rim", moment=(0, 0, HUB_TORQUE_NMM)),), "test"),),
        supports=(Support("end", Cylinder((0, 0, 0), (0, 0, 1), radius + 1, 0.1, facing=(0, 0, -1)), ""),),
        rigid_bodies=(RigidBody("rim", (rim,), middle, ""),),
        default_displacement_limit_mm=None,
        mesh_size_mm=5,
    )
    check = BondedCheck("hub_on_tube", "", members, (Bond("tube", "hub", joint, ""),), spec)
    options = RunOptions(refine="never", graded=False)
    result = analyze(check, tmp_path, options, lambda _: None, exported(tmp_path, solids))

    balance = next(c for c in result.checks if c.name == "moment_equilibrium/twist")
    held = re.search(r"reactions \(([^)]*)\)", balance.detail)
    assert held is not None and float(held[1].split(",")[2]) == pytest.approx(-HUB_TORQUE_NMM, rel=0.002)

    folder = tmp_path / check.name
    stress = read_frd(folder / "final_twist.frd").stress
    middle_of_plate = {
        n: math.hypot(x, y)
        for n, (x, y, z) in read_msh(folder / "final_mesh_hub.msh", 5).nodes.items()
        if radius + 5 < math.hypot(x, y) < HUB_RADIUS - 5 and abs(z - middle[2]) < HUB_THICKNESS / 4
    }
    expected = [math.sqrt(3) * HUB_TORQUE_NMM / (2 * math.pi * r**2 * HUB_THICKNESS) for r in middle_of_plate.values()]
    ratio = von_mises(np.array([stress[n] for n in middle_of_plate])) / expected
    assert ratio.mean() == pytest.approx(1, rel=0.05)
    judged = next(c.value for c in result.criteria if c.name == "strength/hub/twist")
    # the torque goes in unevenly along the bore: more than the mean stress there, but not several times
    at_bore = math.sqrt(3) * HUB_TORQUE_NMM / (2 * math.pi * radius**2 * HUB_THICKNESS)
    assert judged * STEEL.strength_transverse_mpa / spec.safety_factor < 3 * at_bore

    shear_modulus = STEEL.e_transverse_mpa / (2 + 2 * STEEL.nu_transverse)
    polar = math.pi / 2 * (radius**4 - (radius - SHAFT_WALL) ** 4)
    *_, turned = read_dat_displacements(folder / "final_twist.dat").values()  # the rim's rotation node
    assert turned[2] == pytest.approx(HUB_TORQUE_NMM * start / (shear_modulus * polar), rel=0.05)


@needs_solvers
def test_bonds_that_overlap_at_a_square_corner_take_no_element_off(tmp_path):
    """A block glued in an angle's corner on both legs: the bonds' regions overlap there, so some flat faces
    are in both. A face and itself are not two neighbors on a round face: the elements behind stay."""
    leg, thick, side = 20.0, 3.0, 12.0
    solids = {"angle": cube([leg, W, thick]) + cube([thick, W, leg]), "block": cube([side, W, side])}
    members = tuple(
        Member(name, MaterialPart(name=name, description="", builder=lambda s=solid: s, material=STEEL), placed)
        for (name, solid), placed in zip(solids.items(), (handle([0, 0, 0]), handle([thick, 0, thick])), strict=True)
    )
    end = thick + side + 1
    below = Bond("angle", "block", Box((thick - 1, -1, thick - 1), (end, W + 1, thick + 1)), "")
    beside = Bond("angle", "block", Box((thick - 1, -1, thick - 1), (thick + 1, W + 1, end)), "")
    top = Box((0, -1, thick + side - 0.1), (end, W + 1, thick + side + 0.1), facing=(0, 0, 1))
    spec = FemSpec(
        load_cases=(LoadCase("push", "", (Force(top, (100.0, 0, 0)),), "test"),),
        supports=(Support("floor", Box((-1, -1, -0.1), (leg + 1, W + 1, 0.1), facing=(0, 0, -1)), ""),),
        default_displacement_limit_mm=None,
        mesh_size_mm=2.5,
    )
    check = BondedCheck("corner", "", members, (below, beside), spec)
    result = analyze(check, tmp_path, RunOptions(refine="never"), lambda _: None, exported(tmp_path, solids))
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    assert not [note for note in result.notes if "lay flat" in note]


@needs_solvers
def test_a_bond_whose_faces_are_mostly_too_far_apart_is_refused(tmp_path):
    """The upper layer tilts off the lower one, by 1 mm at the far end: glued near the wall only, it is not the
    joint that the check describes."""
    check = glued_beam(bond_region=Box((-1, -1, H / 2 - 0.5), (L + 1, W + 1, H / 2 + 1.5)))
    tilted = dataclasses.replace(check.members[1], placement=handle([0, 0, H / 2], [0, -0.6, 0]))
    check = dataclasses.replace(check, members=(check.members[0], tilted))
    with pytest.raises(SpecError, match="close enough to be tied"):
        analyze(check, tmp_path, RunOptions(refine="never"), lambda _: None, layer_stls(tmp_path, check))


def test_an_error_of_calculix_is_reported_when_no_other_mesh_can_be_made(tmp_path, monkeypatch):
    """Both programs are replaced: a mesh that CalculiX rejects can't be made on purpose."""
    make_mesh = fem_runner.mesh_stl

    def only_the_first(stl: Path, sizes: SizeField, work: Path, name: str, first: int = 0) -> Mesh:
        if first:
            raise RuntimeError("no mesh of layer.stl with any setting")
        return make_mesh(stl, sizes, work, name, first)

    def fails(*_: object) -> None:
        raise CalculixError("CalculiX failed on coarse_tip.inp: nonpositive jacobian")

    monkeypatch.setattr(fem_runner, "mesh_stl", only_the_first)
    monkeypatch.setattr(fem_runner, "solve_cases", fails)
    check = glued_beam()
    with pytest.raises(RuntimeError, match=r"nonpositive jacobian.*no mesh of layer\.stl"):
        analyze(check, tmp_path, RunOptions(refine="never"), lambda _: None, layer_stls(tmp_path, check))


def test_a_deck_keeps_the_mesh_as_it_is_far_from_the_origin(tmp_path):
    """Six digits moved a mid-edge node 3 m out by up to 0.005 mm, enough to turn a flat element inside out."""
    position = (3335.0012, -13.8146, 1181.2774)
    write_input(tmp_path / "far.inp", Mesh({1: position}, [], [], 1.0), [], [], {})
    assert deck_nodes_of(tmp_path / "far.inp")[1] == pytest.approx(position, abs=1e-6)
