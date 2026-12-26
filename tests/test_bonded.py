"""Bonded checks: several parts of their own materials, glued, in one FEM model."""

import dataclasses
import json
import re
from pathlib import Path

import demo
import pytest
from demo.project import LIBRARY, PROJECT
from typer.testing import CliRunner

from beams import LOAD_N, H, L, W, pinned_beam_spec  # each of the beam's two layers is H / 2 thick
from cadder.assembly import Bond, BondedCheck, Member
from cadder.assembly.bonded import joint_labels
from cadder.cad import cube, export
from cadder.cli import make_app
from cadder.fem.applied import SpecError
from cadder.fem.report import markdown, status_lines
from cadder.fem.runner import RunOptions, analyze, run_checks
from cadder.handles import handle
from cadder.part import (
    Acceleration,
    DisplacementLimit,
    FemSpec,
    Force,
    LoadCase,
    MaterialPart,
    PartKind,
    Support,
)
from cadder.regions import Box
from cadder.testing.plugin import needs_solvers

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
