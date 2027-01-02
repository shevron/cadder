"""Joints of a FEM spec: the supports they become on a part, what doesn't fit, and whether a screwed face slips."""

import dataclasses
import json
import math
from pathlib import Path

import numpy as np
import pytest
from demo.project import LIBRARY

from cadder.assembly import Bond, BondedCheck, Member
from cadder.cad import Solid, cube, cylinder, export
from cadder.fem.applied import SpecError
from cadder.fem.ccx import Results, Supports
from cadder.fem.evaluate import Status
from cadder.fem.joints import Clamp, PlacedJoint, Surface, friction_radius, member_surfaces, place_joints, ring_on
from cadder.fem.reasons import Code, of_slip
from cadder.fem.report import markdown
from cadder.fem.runner import RunOptions, analyze
from cadder.fem.slip import Slip, slip_of
from cadder.fem.verdicts import data_hash
from cadder.handles import Handle, face_handle, handle
from cadder.joints import AnyJoint, Glued, JointError, Pinned, Resting, Screwed
from cadder.part import DisplacementLimit, FemSpec, Force, LoadCase, MaterialPart, PrintedPart, Support
from cadder.regions import Box, Cylinder
from cadder.testing import project_tests
from cadder.testing.plugin import needs_solvers

#: A plate that lies on z = 0: two M4 holes through it at y = WIDE / 2, and an 8 mm one for a pin.
LONG, WIDE, THICK = 60.0, 20.0, 5.0
HOLES, PIN_X, HOLE_DIA, PIN_DIA = (10.0, 30.0), 50.0, 4.4, 8.0
#: The radius under the head of an M4 (ISO 4762).
HEAD_RADIUS = 3.5
PRELOAD_N, FRICTION = 300.0, 0.2
END = Box((LONG - 0.5, -1, -1), (LONG + 0.5, WIDE + 1, THICK + 1), facing=(1, 0, 0))
ONE_MESH = RunOptions(size=3.0, refine="never", graded=False)


def plate() -> Solid:
    solid = cube([LONG, WIDE, THICK])
    for x, dia in ((HOLES[0], HOLE_DIA), (HOLES[1], HOLE_DIA), (PIN_X, PIN_DIA)):
        solid = solid - cylinder(d=dia, h=THICK + 2).translate([x, WIDE / 2, -1])
    return solid


HANDLES = {
    "foot": Handle(face_handle([LONG / 2, WIDE / 2, 0], (0, 0, -1)), "face"),
    "screws": [Handle(face_handle([x, WIDE / 2, THICK], (0, 0, 1)), "hole", 4) for x in HOLES],
    "pin": Handle(face_handle([PIN_X, WIDE / 2, THICK], (0, 0, 1)), "hole", PIN_DIA),
}


def screwed(**changes: object) -> Screwed:
    """Both screws of the plate."""
    given = {"face": "foot", "screws": ("screws",), "preload_n": PRELOAD_N, "friction": FRICTION, "source": "a test"}
    return Screwed(**{**given, **changes})  # type: ignore[arg-type]


def plate_part(*joints: AnyJoint, load: tuple[float, float, float] = (0, 50, 0), **changes: object) -> PrintedPart:
    """The plate held by ``joints`` and loaded on its end, with ``changes`` to the part."""
    profile = LIBRARY.profile()
    given = {
        "name": "plate",
        "description": "test plate",
        "builder": plate,
        "handles": HANDLES,
        "build_direction": (0, 0, 1),
        "profile": profile,
        "material": LIBRARY.material(profile.material),
        "frame": "installed",
    }
    if "fem" not in changes:
        given["fem"] = FemSpec(
            load_cases=(LoadCase("push", "", (Force(END, load),), "test"),),
            joints=joints,
            displacement_limits=(DisplacementLimit("end", END, 5.0),),
        )
    return PrintedPart(**{**given, **changes})  # type: ignore[arg-type]


def respecified(part: PrintedPart, **changes: object) -> PrintedPart:
    """``part`` with ``changes`` to its FEM spec."""
    assert part.fem is not None
    return dataclasses.replace(part, fem=dataclasses.replace(part.fem, **changes))  # type: ignore[arg-type]


def surface(solid: Solid) -> Surface:
    points, triangles = solid.mesh(triangulate=True)
    return np.asarray(points, dtype=np.float64), np.asarray(triangles, dtype=np.int64)


def placed_on(part: MaterialPart) -> tuple[PlacedJoint, ...]:
    """The joints of ``part`` on its own geometry."""
    assert part.fem is not None
    surfaces = member_surfaces({part.name: surface(part.analysis_geometry())})
    return place_joints(part.fem, part.analysis_handles(), surfaces)


def supports_of(*joints: AnyJoint) -> dict[str, Support]:
    return {s.name: s for placed in placed_on(plate_part(*joints)) for s in placed.supports}


def test_a_resting_face_only_pushes():
    base = supports_of(Resting("foot"))["foot/base"]
    assert base.pushes == (0, 0, 1) and base.constrain == (False, False, True) and base.preload is None
    assert isinstance(base.region, Box)
    assert base.region.contains((0, 0, 0)) and base.region.contains((LONG, WIDE, 0))
    assert base.region.facing == (0, 0, -1)


def test_a_face_can_be_cut_to_its_neighbor_and_a_joint_named():
    within = Box((-5, -5, -1), (20, 50, 1))
    region = supports_of(Resting("foot", within=within, name="left"))["left/base"].region
    assert isinstance(region, Box)
    assert region.hi[:2] == (20, WIDE) and region.lo[:2] == (0, 0)


def test_a_glued_face_is_held_in_every_direction():
    (face,) = supports_of(Glued("foot", description="epoxy")).values()
    assert face.name == "foot/face" and face.constrain == (True, True, True) and not face.pushes
    assert "epoxy" in face.description


def test_a_screwed_face_is_a_base_and_for_each_screw_a_preloaded_head_and_friction():
    found = supports_of(screwed())
    assert list(found) == [
        "foot/base",
        "foot/screws[0] head",
        "foot/screws[0] friction",
        "foot/screws[1] head",
        "foot/screws[1] friction",
    ]
    assert found["foot/base"].pushes == (0, 0, 1)
    head, friction = found["foot/screws[1] head"], found["foot/screws[1] friction"]
    assert head.preload == (0, 0, -PRELOAD_N)
    assert isinstance(head.region, Cylinder) and isinstance(friction.region, Cylinder)
    assert head.region.contains((HOLES[1] + HEAD_RADIUS - 0.1, WIDE / 2, THICK))
    assert not head.region.contains((HOLES[1] + HEAD_RADIUS + 0.1, WIDE / 2, THICK))
    assert friction.constrain == (True, True, False) and friction.preload is None
    # the pressure spreads from the head at 30° through the part
    assert friction.region.radius == pytest.approx(HEAD_RADIUS + THICK * math.tan(math.radians(30)))
    assert friction.region.contains((HOLES[1] + 5, WIDE / 2, 0))


def test_a_washer_widens_the_seat():
    head = supports_of(screwed(head_dia=9.0))["foot/screws[0] head"].region
    assert isinstance(head, Cylinder)
    assert head.radius == 4.5


def test_a_pinned_hole_is_held_along_its_radius_and_along_the_pin_if_asked():
    (pin,) = supports_of(Pinned("pin")).values()
    assert pin.name == "pin/pin pin" and pin.radial == "outward"
    assert isinstance(pin.region, Cylinder)
    assert pin.region.contains((PIN_X + PIN_DIA / 2, WIDE / 2, THICK / 2))
    assert not pin.region.contains((PIN_X + PIN_DIA / 2, WIDE / 2, THICK))
    shoulder = supports_of(Pinned("pin", shoulder_dia=12))["pin/pin shoulder"]
    assert shoulder.constrain == (False, False, True) and shoulder.pushes is None
    assert shoulder.region.contains((PIN_X + 5, WIDE / 2, THICK))


def test_a_pin_in_a_hole_is_pushed_inward():
    spigot = Handle(face_handle([0, 0, 20], (0, 0, 1)), "shaft_end", 8)
    part = plate_part(Pinned("spigot"), handles={"spigot": spigot}, builder=lambda: cylinder(d=8, h=20))
    (placed,) = placed_on(part)
    (support,) = placed.supports
    assert support.radial == "inward" and support.name == "spigot/spigot bore"


def test_joints_follow_the_part_into_its_print_pose():
    part = plate_part(screwed(), frame="output", print_pose=handle([0, 0, 0], [180, 0, 0]))
    base, head, *_ = placed_on(part)[0].supports
    assert base.pushes == (0, 0, -1)
    assert head.preload == (0, 0, PRELOAD_N)


def stacked(*joints: AnyJoint) -> BondedCheck:
    """Two plates glued on each other, held by ``joints``."""
    raised = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, THICK), (0, 0, 0, 1))
    return BondedCheck(
        "stack",
        "",
        members=(
            Member("bottom", plate_part(fem=None, name="bottom")),
            Member("top", plate_part(fem=None, name="top"), raised),
        ),
        fem=FemSpec(load_cases=(LoadCase("push", "", (Force(END, (0, 5, 0)),), "test"),), joints=joints),
        bonds=(Bond("bottom", "top", Box((-1, -1, THICK - 0.5), (LONG + 1, WIDE + 1, THICK + 0.5)), "test"),),
    )


def test_a_bonded_checks_joint_names_the_member_of_its_handle():
    check = stacked(Glued("bottom/foot"))
    assert "bottom/foot" in json.dumps(check.to_dict()["fem"])
    surfaces = member_surfaces({"bottom": surface(plate()), "top": surface(plate().translate([0, 0, THICK]))})
    (placed,) = place_joints(check.fem, check.analysis_handles(), surfaces)
    assert placed.supports[0].region.contains((1, 1, 0))
    with pytest.raises(JointError, match=r"bonded check stack: .*no handle 'foot'"):
        stacked(Glued("foot"))


def hole_at(x: float, y: float, up: float = 1, size: float | None = 4) -> Handle:
    return Handle(face_handle([x, y, THICK], (0, 0, up)), "hole", size)


@pytest.mark.parametrize(
    ("joint", "changed", "message"),
    [
        (Resting("sole"), {}, r"joint sole \(Resting\): no handle 'sole' \(handles: foot, pin, screws\)"),
        (Resting("foot"), {"foot": Handle(face_handle([0, 0, 0], (0, 1, -1)))}, "a joint needs one along x, y or z"),
        (Resting("screws"), {}, "a group of 2"),
        (screwed(screws=("foot",)), {}, "needs a clearance hole"),
        (screwed(screws=("s",)), {"s": hole_at(10, 10, size=None)}, "has no size"),
        (screwed(screws=("s",)), {"s": hole_at(10, 10, up=-1)}, "on the side of the screw's head"),
    ],
)
def test_a_handle_that_a_joint_cannot_use_is_an_error_when_the_part_is_made(joint, changed, message):
    with pytest.raises(JointError, match=message) as error:
        plate_part(joint, handles={**HANDLES, **changed})
    assert str(error.value).startswith("part plate: joint ")


@pytest.mark.parametrize(
    ("joint", "changed", "message"),
    [
        (
            Resting("foot"),
            {"foot": Handle(face_handle([30, 10, 1], (0, 0, -1)))},
            "no face in the plane",
        ),
        (Resting("foot", within=Box((70, 0, -1), (80, 20, 1))), {}, "holds nothing of face foot"),
        (screwed(screws=("s",)), {"s": hole_at(20, 10)}, "the part has no hole there"),
        (screwed(screws=("s",)), {"s": hole_at(10, 10, size=6)}, "too narrow for a screw of 6 mm"),
        (screwed(screws=("s",)), {"s": hole_at(10, 10, size=4.25)}, "give head_dia"),
        (screwed(head_dia=22.0), {}, "no room for its head"),
        (screwed(within=Box((-1, -1, -1), (20, 21, 1))), {}, r"screws\[1\]: its hole is not in face foot"),
        (Pinned("pin"), {"pin": hole_at(20, 10, size=8)}, "no round hole of about Ø8 mm"),
        (Pinned("pin", shoulder_dia=22), {}, "no room for a shoulder"),
    ],
)
def test_a_joint_that_does_not_fit_the_geometry_is_an_error(joint, changed, message):
    with pytest.raises(JointError, match=message):
        placed_on(plate_part(joint, handles={**HANDLES, **changed}))


def test_a_blind_hole_does_not_come_through_the_face():
    def drilled() -> Solid:
        return cube([LONG, WIDE, THICK]) - cylinder(d=HOLE_DIA, h=THICK).translate([10, WIDE / 2, 2])

    part = plate_part(screwed(screws=("s",)), handles={**HANDLES, "s": hole_at(10, 10)}, builder=drilled)
    with pytest.raises(JointError, match="doesn't come through face foot"):
        placed_on(part)


def test_a_projects_generated_tests_find_a_joint_that_does_not_fit():
    project_tests.test_fem_joints_fit_the_part(plate_part(screwed()))
    with pytest.raises(JointError, match="no room for its head"):
        project_tests.test_fem_joints_fit_the_part(plate_part(screwed(head_dia=22.0)))


@pytest.fixture(scope="module")
def plate_stl(tmp_path_factory) -> Path:
    path: Path = tmp_path_factory.mktemp("plate") / "plate.stl"
    export(plate(), str(path))
    return path


def checked(part: PrintedPart, folder: Path, stl: Path):
    """The result of ``part`` on one mesh."""
    return analyze(part, folder, ONE_MESH, lambda _: None, stl)


def test_a_wrong_joint_stops_the_check_before_it_meshes(tmp_path, plate_stl, monkeypatch):
    monkeypatch.setattr("cadder.fem.runner._size_field", lambda *_, **__: pytest.fail("meshing began"))
    with pytest.raises(SpecError, match=r"plate: joint foot \(Screwed\): .*no room for its head"):
        checked(plate_part(screwed(head_dia=22.0)), tmp_path, plate_stl)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"preload_n": 0}, "must be > 0"),
        ({"friction": 0}, "must be > 0"),
        ({"source": " "}, "source must say"),
        ({"screws": "screws"}, "a tuple"),
        ({"screws": ()}, "a tuple"),
    ],
)
def test_a_screwed_joint_needs_its_values(changes, message):
    with pytest.raises(JointError, match=message):
        screwed(**changes)


def test_the_preload_and_friction_have_no_default():
    with pytest.raises(TypeError, match=r"preload_n.*friction.*source"):
        Screwed(face="foot", screws=("screws",))  # type: ignore[call-arg]


def test_a_spec_needs_a_support_or_a_joint_with_a_name_of_its_own():
    with pytest.raises(ValueError, match="at least one joint or support"):
        plate_part()
    with pytest.raises(ValueError, match="joint names must be unique"):
        plate_part(Resting("foot"), Glued("foot"))
    clash = respecified(plate_part(Resting("foot")), supports=(Support("foot/base", END, ""),))
    with pytest.raises(JointError, match="another support is called foot/base"):
        placed_on(clash)


def test_joints_are_hashed_with_where_their_handles_are_and_only_when_used():
    part = plate_part(Resting("foot"))
    elsewhere = Handle(face_handle([9, 9, 0], (0, 0, -1)), "face")
    moved = plate_part(Resting("foot"), handles={**HANDLES, "foot": elsewhere})
    assert data_hash(part.to_dict()) != data_hash(moved.to_dict())
    supported = respecified(part, joints=(), supports=(Support("end", END, ""),)).to_dict()["fem"]
    assert "joints" not in supported  # type: ignore[operator]


def test_the_summary_of_a_part_says_how_it_is_joined():
    fem = plate_part(screwed(description="the shelf"), Pinned("pin")).fem
    assert fem is not None
    lines = "\n".join(fem.describe())
    assert "joint foot (Screwed" in lines and "the shelf; 300 N a screw at screws, friction 0.2 (assumed)" in lines
    assert "joint pin (Pinned" in lines and "free to slide" in lines


def clamp_of(*screws: tuple[float, float, float]) -> Clamp:
    """A joint of ``screws`` with friction at 3 mm round each."""
    return Clamp((0, 0, -1), "base", ("hold",), screws, (3.0,) * len(screws))


TWO_SCREWS = clamp_of((0, 0, 0), (20, 0, 0))


def slip(clamp: Clamp, across: dict[int, tuple[float, float, float]], press: float) -> Slip:
    """The slip with friction 0.2 and a preload of 300 N when the base pushes with ``press`` and the screws hold with
    the forces ``across``, at the nodes 1 (0, 0), 2 (20, 0) and 3 (10, 50)."""
    nodes = {1: (0.0, 0.0, 0.0), 2: (20.0, 0.0, 0.0), 3: (10.0, 50.0, 0.0), 9: (5.0, 5.0, 0.0)}
    supports = [
        Supports(frozenset({9}), (False, False, True), "base", (0, 0, 1)),
        Supports(frozenset(across), (True, True, False), "hold"),
    ]
    return slip_of(clamp, 300.0, 0.2, nodes, supports, Results({}, {}, {**across, 9: (0.0, 0.0, press)}))


def test_a_force_through_the_middle_of_the_screws_is_shared_evenly():
    """80 N along x on two screws: 40 N each, and 0.2 × 300 N = 60 N holds."""
    found = slip(TWO_SCREWS, {1: (80.0, 0.0, 0.0)}, press=600)
    assert (found.demand_n, found.held_n) == (pytest.approx(40), pytest.approx(60))
    assert found.force_n == pytest.approx(80) and found.moment_n_mm == pytest.approx(0)


def test_a_force_beside_the_screws_turns_the_joint_about_them():
    """60 N along x at 50 mm beside the middle of two screws 20 mm apart: a moment of 3000 N·mm. With arms of 10 mm and
    friction at 3 mm round each, the stiffness is 2·(10² + 3²) = 218 mm². The moment puts 3000·10/218 = 137.6 N across
    each arm and 3000·3/218 = 41.3 N on the turning of the screw itself, beside 30 N of the force."""
    found = slip(TWO_SCREWS, {3: (60.0, 0.0, 0.0)}, press=600)
    assert abs(found.moment_n_mm) == pytest.approx(3000)
    assert found.demand_n == pytest.approx(math.hypot(30, 3000 * 10 / 218) + 3000 * 3 / 218)
    assert found.demand_n > found.held_n


def test_one_screw_holds_a_moment_only_by_the_friction_round_it():
    """30 N at 50 mm from the only screw: 1500 N·mm over a radius of 3 mm is 500 N, beside the 30 N."""
    found = slip(clamp_of((10, 0, 0)), {3: (30.0, 0.0, 0.0)}, press=300)
    assert found.demand_n == pytest.approx(30 + 500)


def test_forces_between_the_screws_that_cancel_out_do_not_make_them_slip():
    found = slip(TWO_SCREWS, {1: (70.0, 0.0, 0.0), 2: (-70.0, 0.0, 0.0)}, press=600)
    assert found.demand_n == pytest.approx(0)


@pytest.mark.parametrize(
    ("press", "pressed_by"), [(400, 200), (900, 300), (0, 0.3)], ids=["lifted", "pressed", "lifted off"]
)
def test_a_load_that_lifts_the_face_leaves_less_friction_and_one_that_presses_adds_none(press, pressed_by):
    assert slip(TWO_SCREWS, {1: (80.0, 0.0, 0.0)}, press).held_n == pytest.approx(0.2 * pressed_by)


@pytest.mark.parametrize(
    ("utilization", "status"),
    [(0.5, None), (0.85, None), (0.9, Status.MARGINAL), (1.0, Status.MARGINAL), (1.1, Status.FAIL)],
)
def test_slip_has_the_bands_of_the_other_criteria(utilization, status):
    reasons = of_slip("slip/foot", "push", utilization, 60 * utilization, 60.0)
    assert [(r.code, r.status) for r in reasons] == ([] if status is None else [(Code.SLIP, status)])


def test_the_friction_of_a_ring_acts_between_its_edges():
    assert friction_radius(3, 0) == pytest.approx(2)  # a full disk: two thirds
    assert friction_radius(5, 4.999) == pytest.approx(5, abs=1e-3)


def test_a_ring_over_an_edge_is_covered_by_its_share():
    square = np.array([[[0, -5, 0], [5, -5, 0], [5, 5, 0]], [[0, -5, 0], [5, 5, 0], [0, 5, 0]]], dtype=float)
    ring = ring_on(square, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 4.0)
    assert ring is not None and ring.share == pytest.approx(0.5, abs=0.02)


@needs_solvers
def test_a_screwed_joint_solves_like_its_supports_written_by_hand_and_slips_as_by_hand(tmp_path, plate_stl):
    """50 N across the plate's end, 40 mm from the middle of the screws."""
    part = plate_part(screwed(name="clamp"))
    result = checked(part, tmp_path / "joint", plate_stl)
    (placed,) = placed_on(part)
    by_hand = tuple(dataclasses.replace(s, name=f"s{number}") for number, s in enumerate(placed.supports))
    same = checked(respecified(part, joints=(), supports=by_hand), tmp_path / "hand", plate_stl)
    rows = {row.name: row for row in result.criteria}
    assert len(same.criteria) == 2
    assert all(row.value == pytest.approx(rows[row.name].value, rel=1e-6) for row in same.criteria)

    assert placed.clamp is not None
    radius, moment = placed.clamp.radii[0], 50 * (LONG - 20)
    stiffness = 2 * (10**2 + radius**2)
    # the screws lie along the lever, so the share of the force and that of the moment add up at the nearer one
    expected = 50 / 2 + moment * 10 / stiffness + moment * radius / stiffness
    slipping = rows["slip/clamp"]
    assert slipping.value == pytest.approx(expected, rel=0.01)
    assert slipping.limit == pytest.approx(FRICTION * PRELOAD_N)
    assert slipping.status is Status.FAIL and result.status is Status.FAIL
    assert [r.code for r in slipping.reasons] == [Code.SLIP]
    assert result.joints["clamp"].reactions["push"] == pytest.approx([0, -50, 0], abs=0.01)
    assert any("joint clamp: preload 300 N a screw, friction 0.2: a test" in item for item in result.assumed)
    assert "- **clamp** (Screwed)" in markdown(result)
    assert result.to_dict()["summary"]["joints"] == {"clamp": "Screwed"}  # type: ignore[index]


@needs_solvers
def test_a_load_that_lifts_a_screwed_face_takes_from_its_friction(tmp_path, plate_stl):
    """Pulled straight up between the screws with 400 N, of 2 × 300 N: the base keeps 200 N at least."""
    between = Box((15, -1, THICK - 0.5), (25, WIDE + 1, THICK + 0.5), facing=(0, 0, 1))
    lifting = (LoadCase("push", "", (Force(between, (0, 0, 400)),), "test"),)
    result = checked(respecified(plate_part(screwed()), load_cases=lifting), tmp_path, plate_stl)
    row = next(c for c in result.criteria if c.name == "slip/foot")
    press = result.reactions["push"]["foot/base"][2]
    assert 200 <= press < 600
    assert row.limit == pytest.approx(FRICTION * press / 2, rel=1e-3)


@needs_solvers
def test_a_glued_face_may_pull_and_a_fixed_one_is_remarked(tmp_path, plate_stl):
    """Lifted by its far end, the plate's underside pulls on both."""
    near = Box((-1, -1, -1), (20, WIDE + 1, 1))
    part = plate_part(Glued("foot", within=near), load=(0, 0, 5))
    fixed = Support("foot", dataclasses.replace(near, facing=(0, 0, -1)), "")
    glued = checked(part, tmp_path / "glued", plate_stl)
    held = checked(respecified(part, joints=(), supports=(fixed,)), tmp_path / "fixed", plate_stl)
    pull = glued.pulls["push"]["foot/face"]
    assert pull.may_pull and not held.pulls["push"]["foot"].may_pull
    assert pull.load_share is not None and pull.load_share > 1
    assert glued.to_dict()["summary"]["pulling_supports"] == []  # type: ignore[index]
    assert held.to_dict()["summary"]["pulling_supports"] != []  # type: ignore[index]
    assert "glued, so it may" in markdown(glued)
    ends = [next(c.value for c in r.criteria if c.name == "end") for r in (glued, held)]
    assert ends[0] == pytest.approx(ends[1], rel=0.02)


@needs_solvers
def test_a_pinned_plate_carries_what_statics_gives(tmp_path, plate_stl):
    """Pushed across its end, the plate turns on its pin against a stop at its other end."""
    edge = Box((-0.5, -0.5, -1), (1, 0.5, THICK + 1), facing=(0, -1, 0))
    stop = Support("stop", edge, "", (False, True, False))
    part = respecified(plate_part(Pinned("pin", shoulder_dia=12)), supports=(stop,))
    result = checked(part, tmp_path, plate_stl)
    at_stop = -50 * (LONG - PIN_X) / (PIN_X - 0.5) * -1
    assert result.reactions["push"]["stop"][1] == pytest.approx(at_stop, rel=0.05)
    assert result.joints["pin"].reactions["push"][1] == pytest.approx(-50 - at_stop, rel=0.05)


@needs_solvers
def test_a_resting_plate_presses_on_its_base_with_its_load(tmp_path, plate_stl):
    end = Box((-0.5, -1, -1), (0.5, WIDE + 1, THICK + 1), facing=(-1, 0, 0))
    against_sliding = Support("side", end, "", (True, True, False))
    part = respecified(plate_part(Resting("foot"), load=(0, 0, -5)), supports=(against_sliding,))
    result = checked(part, tmp_path, plate_stl)
    assert result.joints["foot"].reactions["push"][2] == pytest.approx(5, rel=1e-3)
    assert result.status is Status.PASS
