"""Contacts in a bonded check: members that press on each other but slide and lift, and fastenings."""

import dataclasses
from pathlib import Path

import pytest

from beams import LOAD_N, H, L, W  # each of the beam's two layers is H / 2 thick
from cadder.assembly import BondedCheck, Contact, Fastening, Member
from cadder.cad import cube, cylinder, export
from cadder.fem.applied import SpecError
from cadder.fem.result import FemResult
from cadder.fem.runner import RunOptions, analyze
from cadder.handles import compose, handle
from cadder.part import DisplacementLimit, FemSpec, Force, LoadCase, RigidBody, Support
from cadder.regions import Box, Cylinder
from cadder.testing.plugin import needs_solvers
from cadder.types import Matrix, Vec3
from test_bonded import STEEL, glued_beam, layer, layer_stls

LAYER = H / 2
MODULUS = STEEL.e_transverse_mpa
#: Stiffness (N/mm) of one layer as a cantilever loaded at its end
LAYER_STIFFNESS = 3 * MODULUS * W * LAYER**3 / 12 / L**3
FACE = Box((-1, -1, LAYER - 0.1), (L + 1, W + 1, LAYER + 0.1))
TOP = Box((-1, -1, H - 0.1), (L + 1, W + 1, H + 0.1), facing=(0, 0, 1))
WALL = Box((-0.5, -99, -99), (0.5, 99, 99), facing=(-1, 0, 0))
UPPER_END = Box((L - 0.5, -1, LAYER + 0.1), (L + 0.5, W + 1, H + 1))
LOWER_END = Box((L - 0.5, -1, -1), (L + 0.5, W + 1, LAYER - 0.1))
#: the last 4 mm of the contact, as a fastening's place
LAST = Box((L - 4, -1, 0), (L + 1, W + 1, H))


def case(name: str, region: Box, force: Vec3) -> LoadCase:
    """A load case of one force."""
    return LoadCase(name, "", (Force(region, force),), "test")


def stacked(force: Vec3, *fastenings: Fastening, stiffness: float = 0.0) -> BondedCheck:
    """Two steel layers lying on each other as cantilevers along x, fixed at x = 0, with ``force`` on
    the upper one's end. The meshes don't match."""
    return BondedCheck(
        name="stacked",
        description="two stacked layers",
        members=(
            Member("lower", layer("lower_layer", "steel"), mesh_size_mm=4.5),
            Member("upper", layer("upper_layer", "steel"), handle([0, 0, LAYER]), 3.6),
        ),
        bonds=(),
        contacts=(Contact("lower", "upper", FACE, "", fastenings, stiffness),),
        fem=FemSpec(
            load_cases=(case("tip", dataclasses.replace(UPPER_END, facing=(1, 0, 0)), force),),
            supports=(Support("wall", WALL, ""),),
            displacement_limits=(
                DisplacementLimit("lower_tip", LOWER_END, 5.0),
                DisplacementLimit("upper_tip", UPPER_END, 5.0),
            ),
        ),
    )


def resting(fastenings: tuple[Fastening, ...], *supports: Support, stiffness: float = 0.0) -> BondedCheck:
    """The upper layer lying on the lower one, which is held from below, and pressed down by 1 MPa."""
    below = Support("floor", Box((-1, -1, -0.1), (L + 1, W + 1, 0.1), facing=(0, 0, -1)), "")
    fem = FemSpec(
        load_cases=(case("press", TOP, (0, 0, -L * W)),),
        supports=(below, *supports),
        displacement_limits=(DisplacementLimit("top", TOP, 5.0, (0, 0, 1)),),
    )
    return dataclasses.replace(stacked((0, 0, -LOAD_N), *fastenings, stiffness=stiffness), fem=fem)


def solve(check: BondedCheck, folder: Path) -> tuple[dict[str, float], FemResult]:
    """The displacement criteria's values, and the result, of a check on a uniform mesh."""
    options = RunOptions(refine="never", graded=False, seed_contact=False)
    result = analyze(check, folder, options, lambda _: None, layer_stls(folder / "stl", check))
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    return {c.name: c.value for c in result.criteria}, result


def carried_n(result: FemResult, before: str) -> float:
    """The force that a note of the result gives after the words ``before``."""
    note = next(note for note in result.notes if before in note)
    return float(note.split(before)[1].split()[0])


@needs_solvers
@pytest.mark.parametrize("stiffness", [0.0, 1e4])
def test_two_stacked_beams_that_slide_have_the_sum_of_their_stiffnesses(tmp_path, stiffness):
    """Pressed together but free to slide, two equal beams bend side by side."""
    tips, result = solve(stacked((0, 0, -LOAD_N), stiffness=stiffness), tmp_path)
    assert tips["upper_tip"] == pytest.approx(LOAD_N / (2 * LAYER_STIFFNESS), rel=0.03)
    assert tips["lower_tip"] == pytest.approx(tips["upper_tip"], rel=0.01)
    assert result.reactions["tip"]["wall"] == pytest.approx([0, 0, LOAD_N], abs=2e-3 * LOAD_N)


@needs_solvers
def test_the_same_beams_glued_have_the_composite_stiffness(tmp_path):
    """Tied, they are one beam of twice the height: four times as stiff as when they slide."""
    check = dataclasses.replace(stacked((0, 0, -LOAD_N)), contacts=(), bonds=glued_beam().bonds)
    tips, _ = solve(check, tmp_path)
    assert tips["upper_tip"] == pytest.approx(LOAD_N / (8 * LAYER_STIFFNESS), rel=0.05)


@needs_solvers
def test_a_lifted_beam_comes_off_the_other(tmp_path):
    tips, result = solve(stacked((0, 0, LOAD_N)), tmp_path)
    assert tips["upper_tip"] == pytest.approx(LOAD_N / LAYER_STIFFNESS, rel=0.03)
    assert tips["lower_tip"] == pytest.approx(0, abs=1e-6)
    assert "tip: 0% of contact lower-upper in contact" in result.notes


@needs_solvers
@pytest.mark.parametrize(("pull", "slip"), [(0.0, 0.0), (LAYER_STIFFNESS, 0.0), (0.0, 1.0)])
def test_a_fastening_holds_a_lifted_beam(tmp_path, pull, slip):
    """Lifted by its end, the upper beam takes the lower one along through the fastening there: with
    half the load if that is rigid, with a third if it is as stiff as each beam. A slip stiffness
    too small to carry shear changes nothing."""
    end = Fastening("end", LAST, pull_n_mm=pull, slip_n_mm=slip)
    tips, result = solve(stacked((0, 0, LOAD_N), end), tmp_path)
    carried = LOAD_N / 3 if pull else LOAD_N / 2
    assert tips["lower_tip"] == pytest.approx(carried / LAYER_STIFFNESS, rel=0.06)
    assert tips["upper_tip"] == pytest.approx((LOAD_N - carried) / LAYER_STIFFNESS, rel=0.06)
    assert carried_n(result, "end pulls ") == pytest.approx(carried, rel=0.06)


@needs_solvers
def test_a_fastening_with_slip_stiffness_carries_shear(tmp_path):
    """A screw near the free ends that gives along the faces: the axial force it puts in the layers
    takes back the slip that their bending opens there, but for its own."""
    slip = 2e4
    tips, result = solve(stacked((0, 0, -LOAD_N), Fastening("end", LAST, slip_n_mm=slip)), tmp_path)
    inertia, area = W * LAYER**3 / 12, W * LAYER
    reach = L - 2  # the middle of the fastening
    opened = LAYER * LOAD_N * (L * reach - reach**2 / 2) / (2 * MODULUS * inertia)
    shear = opened / (LAYER**2 * reach / (2 * MODULUS * inertia) + 2 * reach / (MODULUS * area) + 1 / slip)
    assert carried_n(result, " and holds ") == pytest.approx(shear, rel=0.05)
    stiffened = shear * LAYER * reach * (L - reach / 2) / (2 * MODULUS * inertia)
    assert tips["upper_tip"] == pytest.approx(LOAD_N / (2 * LAYER_STIFFNESS) - stiffened, rel=0.05)


def rolled(check: BondedCheck, roll: Matrix) -> BondedCheck:
    """``check`` with its members turned by ``roll`` about the beam's length, the upper one pressed
    across its faces at the middle of its end."""
    ends = Box((L - 0.5, -20, -20), (L + 0.5, 20, 20))
    middle = tuple(float(sum(roll[i][k] * c for k, c in enumerate((L, W / 2, 1.5 * LAYER)))) for i in range(3))
    end = Cylinder((middle[0], middle[1], middle[2]), (1, 0, 0), 1.2, 0.5, facing=(1, 0, 0))
    force = (0.0, -LOAD_N * float(roll[1][2]), -LOAD_N * float(roll[2][2]))
    fem = dataclasses.replace(
        check.fem,
        load_cases=(case("tip", end, force),),
        displacement_limits=(DisplacementLimit("tip", ends, 5.0),),
    )
    everywhere = Box((-1, -20, -20), (L + 1, 20, 20))
    return dataclasses.replace(
        check,
        members=tuple(dataclasses.replace(m, placement=compose(roll, m.placement)) for m in check.members),
        contacts=tuple(dataclasses.replace(c, region=everywhere) for c in check.contacts),
        fem=fem,
    )


@needs_solvers
def test_contact_works_on_faces_across_no_axis(tmp_path):
    """The stack rolled by 30° bends as the one that isn't."""
    tips, _ = solve(rolled(stacked((0, 0, -LOAD_N)), handle([0, 0, 0], [30, 0, 0])), tmp_path)
    assert tips["tip"] == pytest.approx(LOAD_N / (2 * LAYER_STIFFNESS), rel=0.03)


@needs_solvers
def test_a_member_may_rest_on_another(tmp_path):
    """Nothing but the contact holds the upper layer up, and nothing but the fastening's slip
    stiffness holds it along the faces. An elastic contact gives by the pressure over its stiffness."""
    screw = Fastening("screw", Box((40, 2, 0), (60, 8, H)), pull_n_mm=10, slip_n_mm=1000)
    rigid, _ = solve(resting((screw,)), tmp_path / "rigid")
    elastic, result = solve(resting((screw,), stiffness=100.0), tmp_path / "elastic")
    assert elastic["top"] - rigid["top"] == pytest.approx(1 / 100.0, rel=0.03)
    assert result.reactions["press"]["floor"][2] == pytest.approx(L * W, rel=1e-3)


@needs_solvers
def test_a_member_that_nothing_holds_is_named(tmp_path):
    """A fastening in a slot doesn't stop the upper layer sliding."""
    with pytest.raises(SpecError, match=r"free to move: upper can slide in any direction across \(0, 0, 1\)"):
        solve(resting((Fastening("slot", LAST),)), tmp_path)


@needs_solvers
def test_a_member_that_the_load_lifts_off_is_named(tmp_path):
    guide = Support("guide", Box((-0.5, -1, LAYER + 0.1), (0.5, W + 1, H + 1)), "", (True, True, False))
    check = resting((), guide)
    fem = dataclasses.replace(check.fem, load_cases=(case("lift", TOP, (0, 0, LOAD_N)),))
    with pytest.raises(SpecError, match="lift: nothing holds a member against the loads: upper can"):
        solve(dataclasses.replace(check, fem=fem), tmp_path)


@needs_solvers
def test_contact_beside_a_held_rigid_body_balances(tmp_path):
    """The lower layer's end is on a held rigid block whose seat shares nodes with the contact: what
    the contact puts on them is in the block's reaction."""
    seat = Box((-0.5, -1, -1), (0.5, W + 1, LAYER + 0.05), facing=(-1, 0, 0))
    upper_wall = Box((-0.5, -1, LAYER + 0.1), (0.5, W + 1, H + 1), facing=(-1, 0, 0))
    prop = Box((L - 2, -1, -0.1), (L + 1, W + 1, 0.1), facing=(0, 0, -1))
    near = Box((2, -1, H - 0.1), (12, W + 1, H + 0.1), facing=(0, 0, 1))
    check = stacked((0, 0, -LOAD_N))
    fem = dataclasses.replace(
        check.fem,
        load_cases=(case("near", near, (0, 0, -LOAD_N)),),
        supports=(Support("wall", upper_wall, ""), Support("prop", prop, "", (False, True, True))),
        rigid_bodies=(RigidBody("block", (seat,), (0, W / 2, 0), "", held=(True, True, True)),),
    )
    solve(dataclasses.replace(check, fem=fem), tmp_path)


@needs_solvers
def test_each_of_several_contacts_between_the_same_members_counts(tmp_path):
    """The upper layer lies on the lower one in two places, screwed down at each: each contact has its
    own note, area and fastening."""
    places = [Box((start, -1, LAYER - 0.1), (end, W + 1, LAYER + 0.1)) for start, end in ((-1, 40), (60, L + 1))]
    check = stacked((0, 0, -LOAD_N))
    contacts = tuple(Contact("lower", "upper", place, "", (Fastening("screw", place),)) for place in places)
    _, result = solve(dataclasses.replace(check, contacts=contacts), tmp_path)
    for label in ("lower-upper #1", "lower-upper #2"):
        assert any(f"of contact {label} in contact, screw pulls" in note for note in result.notes)
        assert any(f"{label} " in note and "mm²" in note for note in result.notes)


@needs_solvers
def test_a_fastening_round_a_pinned_hole_passes_its_force_to_the_pin(tmp_path):
    """The lower layer has a pin in a hole, the upper one is only screwed to it round that hole: a
    pull along the faces goes through the screw into the pin. The nodes at the hole's rim have the
    pin's cylindrical axes in CalculiX."""
    pull, slip = 100.0, 1e4
    # solid, as a coarse mesh cuts across the hole's round wall; short of the upper layer, whose face
    # it would hold too
    pin = Cylinder((L / 2, W / 2, LAYER / 2), (0, 0, 1), 2.1, LAYER / 2 - 0.1)
    side = Box((-0.5, -1, -1), (0.5, W + 1, LAYER - 0.1), facing=(-1, 0, 0))
    floors = [
        Support(f"floor_{x}", Box((x, -1, -0.1), (x + 31, W + 1, 0.1), facing=(0, 0, -1)), "", (False, False, True))
        for x in (-1, 70)  # clear of the hole's rim
    ]
    screw = Fastening("screw", Box((L / 2 - 6, -1, 0), (L / 2 + 6, W + 1, H)), slip_n_mm=slip)
    clip = Fastening("clip", FACE)  # the pull is off the pin's height: it would bend the layers apart
    check = resting((screw, clip))
    end = dataclasses.replace(UPPER_END, facing=(1, 0, 0))
    fem = dataclasses.replace(
        check.fem,
        load_cases=(case("pull", end, (pull, 0, 0)),),
        supports=(
            *floors,
            Support("pin", pin, "", radial="outward"),
            Support("no_turn", side, "", (False, True, False)),
        ),
        displacement_limits=(DisplacementLimit("end", UPPER_END, 5.0, (1, 0, 0)),),
    )
    check = dataclasses.replace(check, fem=fem)
    stls = layer_stls(tmp_path / "stl", check)
    hole = cylinder(r=2, h=3 * LAYER, center=True).translate([L / 2, W / 2, LAYER / 2])
    export(cube([L, W, LAYER]) - hole, str(stls["lower_layer"]))
    options = RunOptions(refine="never", graded=False, seed_contact=False)
    result = analyze(check, tmp_path, options, lambda _: None, stls)
    assert all(c.ok for c in result.checks), [c.detail for c in result.checks if not c.ok]
    assert result.reactions["pull"]["pin"][0] == pytest.approx(-pull, rel=0.01)
    assert carried_n(result, " and holds ") == pytest.approx(pull, rel=0.01)
    stretch = pull * (L / 2) / (MODULUS * W * LAYER)
    assert next(c.value for c in result.criteria if c.name == "end") == pytest.approx(pull / slip + stretch, rel=0.1)


def test_a_check_without_contacts_keeps_its_hashed_data():
    """A verdict recorded before contacts existed stays fresh; a contact is part of what is hashed."""
    assert "contacts" not in glued_beam().to_dict()
    assert "contacts" in stacked((0, 0, 1)).to_dict()


def test_contacts_are_validated():
    check = stacked((0, 0, 1))
    with pytest.raises(ValueError, match="two members"):
        dataclasses.replace(check, contacts=(Contact("lower", "side", FACE, ""),))
    with pytest.raises(ValueError, match="unique"):
        Contact("lower", "upper", FACE, "", (Fastening("a", LAST), Fastening("a", LAST)))
    with pytest.raises(ValueError, match=">= 0"):
        Contact("lower", "upper", FACE, "", (Fastening("a", LAST, slip_n_mm=-1),))
