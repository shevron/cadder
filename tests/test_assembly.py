"""Assemblies by connected handles: placements, joints, checks, the bill of materials."""

import json

import numpy as np
import pytest
from demo.project import PROJECT
from demo.slide import COVER, RAIL, SCREW, SLED, SLED_ASSEMBLY, SLIDE_ASSEMBLY, TAB, TAB_RIGHT, cover
from pythonscad import cube

from cadder.assembly import Assembly, AssemblyBuilder, Fixed, Parameter, Revolute, registration_problems
from cadder.handles import Handle, face_handle, handle, mate_placement
from cadder.hardware import metric
from cadder.part import Part
from cadder.testing import bounding_box, connected_groups, volume


def _origin(matrix: list[list[float]]) -> list[float]:
    return [row[3] for row in matrix[:3]]


def _assembly(define, *parameters: Parameter) -> Assembly:
    return Assembly(name="test", description="", define=define, parameters=parameters)


# --- placements ----------------------------------------------------------------------------------


def test_the_sled_slides_along_the_rail():
    for position in (0, 20, 80):
        model = SLIDE_ASSEMBLY.model(position=position)
        assert _origin(model.placement("sled/sled")) == pytest.approx([position, 0, 5])  # on the rail's top


def test_sub_assembly_parts_follow_their_parent():
    model = SLIDE_ASSEMBLY.model(position=30)
    assert _origin(model.placement("sled/cover")) == pytest.approx([30, 0, 15])  # on the sled's top
    assert _origin(model.placement("sled/screw_1")) == pytest.approx([45, 5, 17])  # on the cover's 2nd hole


def test_screw_seats_flush_on_the_cover():
    model = SLED_ASSEMBLY.model()
    screw = next(p for p in model.walk() if p.path == "screw_0")
    low, high = bounding_box(screw.part.solid().align(screw.placement))
    assert high[2] == pytest.approx(12 + metric(3).head_height)  # head on the cover's top (z = 12)
    assert low[2] == pytest.approx(12 - SCREW.length)


def test_mirrored_pair_sits_on_both_sides():
    """The mirrored tab's left-handed handle mates by a rigid motion: it isn't mirrored back."""
    model = SLED_ASSEMBLY.model()
    left, right = model.placement("tab"), model.placement("tab_right")
    for placement in (left, right):
        assert np.linalg.det(np.asarray(placement)[:3, :3]) == pytest.approx(1)
    left_box = bounding_box(TAB.solid().align(left))
    right_box = bounding_box(TAB_RIGHT.solid().align(right))
    assert left_box[0][1] == pytest.approx(10) and right_box[1][1] == pytest.approx(0)  # outside the sled
    assert right_box[0][2] == pytest.approx(left_box[0][2])  # both upright


def test_the_assembly_holds_together():
    solids = SLIDE_ASSEMBLY.model().solids()
    assert len(solids) == 7
    assert len(connected_groups(solids)) == 1


def test_mating_a_left_handed_handle_is_a_rigid_motion():
    mirrored = Handle(face_handle([4, 0, 5], (0, -1, 0))).transformed(
        [[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    )
    placement = mate_placement(face_handle([0, 0, 0], (0, 0, 1)), mirrored.matrix)
    assert np.linalg.det(np.asarray(placement)[:3, :3]) == pytest.approx(1)


def test_ground_by_a_handle():
    def define(asm: AssemblyBuilder) -> None:
        asm.ground(SLED, "holes[0]", at=handle([10, 0, 0]))

    placement = _assembly(define).model().placement("sled")
    assert _origin(placement) == pytest.approx([5, -5, -10])  # the hole's handle (5, 5, 10) at (10, 0, 0)


ARM = Part(
    name="arm",
    description="",
    builder=lambda: cube([20, 2, 2]),
    handles={"pivot": Handle(face_handle([0, 1, 0], (0, 0, -1)))},
)


def test_revolute_turns_about_the_target_axis():
    def define(asm: AssemblyBuilder, angle: float) -> None:
        sled = asm.ground(SLED)
        asm.add(ARM).connect("pivot", sled.handle("holes", 0), Revolute(angle, limits=(0, 180)))

    model = _assembly(define, Parameter("angle", 0)).model
    for angle, direction in ((0, [1, 0, 0]), (90, [0, 1, 0]), (180, [-1, 0, 0])):
        placement = np.asarray(model(angle=angle).placement("arm"))
        assert placement[:3, :3] @ np.array([1, 0, 0]) == pytest.approx(np.array(direction), abs=1e-9)
        pivot = placement @ np.array([0, 1, 0, 1])
        assert pivot[:3] == pytest.approx(np.array([5, 5, 10]), abs=1e-9)  # the pivot stays on the hole


# --- checks --------------------------------------------------------------------------------------


def test_matching_hole_patterns_pass():
    assert SLIDE_ASSEMBLY.model().problems() == []
    assert PROJECT.assembly_problems() == []


def test_a_misaligned_hole_is_reported():
    wide = cover(pitch=12, name="wide_cover")

    def define(asm: AssemblyBuilder) -> None:
        sled = asm.ground(SLED)
        lid = asm.add(wide)
        lid.connect(lid.handle("holes_bottom", 0), sled.handle("holes", 0))
        lid.connect(lid.handle("holes_bottom", 1), sled.handle("holes", 1), check=True)

    problems = _assembly(define).model().problems()
    assert problems == ["wide_cover.holes_bottom[1] doesn't line up with sled.holes[1]: 2.00 mm off"]


def test_joint_and_parameter_limits_are_reported():
    problems = SLIDE_ASSEMBLY.model(position=90).problems()
    assert any("outside 0..80" in p for p in problems)  # the parameter
    assert any("Slider at 90 mm, outside its limits 0..80" in p for p in problems)  # the joint


def test_problems_of_a_sub_assembly_carry_its_path():
    def define(asm: AssemblyBuilder) -> None:
        asm.ground(SLIDE_ASSEMBLY, position=99)

    assert all(p.startswith("slide/") for p in _assembly(define).model().problems())


def test_unregistered_printed_parts_are_reported():
    model = SLIDE_ASSEMBLY.model()
    assert registration_problems(model, PROJECT.parts()) == []
    parts = {name: part for name, part in PROJECT.parts().items() if name != "tab_right"}
    assert registration_problems(model, parts) == ["sled/tab_right: printed part tab_right is not a registered part"]


@pytest.mark.parametrize(
    ("define", "message"),
    [
        (lambda asm: asm.add(SLED), "nothing is grounded"),
        (lambda asm: (asm.ground(RAIL), asm.add(SLED)), "neither grounded nor connected"),
        (
            lambda asm: (
                rail := asm.ground(RAIL),
                sled := asm.add(SLED),
                sled.connect("rear", rail.handle("start"), Fixed(aligned=True)),
                sled.connect("rear", rail.handle("start"), Fixed(aligned=True)),
            ),
            "placed twice",
        ),
        (
            lambda asm: (
                asm.ground(RAIL),
                a := asm.add(COVER, name="a"),
                b := asm.add(COVER, name="b"),
                a.connect(a.handle("holes_top", 0), b.handle("holes_bottom", 0)),
                b.connect(b.handle("holes_bottom", 0), a.handle("holes_top", 0)),
            ),
            "loop",
        ),
    ],
)
def test_badly_placed_instances_raise(define, message):
    with pytest.raises(ValueError, match=message):
        _assembly(define).model()


def test_kinds_must_fit_when_connecting():
    def define(asm: AssemblyBuilder) -> None:
        sled = asm.ground(SLED)
        asm.add(SCREW).connect("seat", sled.handle("side_left"))

    with pytest.raises(ValueError, match="screw_seat handle doesn't connect to a face"):
        _assembly(define).model()


def test_unknown_handles_and_parameters_raise():
    with pytest.raises(KeyError, match="no handle 'nope'"):
        _assembly(lambda asm: asm.ground(SLED).handle("nope")).model()
    with pytest.raises(TypeError, match="no parameter speed"):
        SLIDE_ASSEMBLY.model(speed=1)


# --- outputs -------------------------------------------------------------------------------------


def test_bill_of_materials_counts_equal_parts_once():
    bom = {part.name: count for part, count in SLIDE_ASSEMBLY.model().bom()}
    assert bom == {"SHCS M3×8 (ISO 4762)": 2, "cover": 1, "rail": 1, "sled": 1, "tab": 1, "tab_right": 1}


def test_instance_names_are_unique():
    def define(asm: AssemblyBuilder) -> None:
        asm.ground(RAIL)
        asm.place(SCREW, at=handle([0, 0, 0]))
        asm.place(SCREW, at=handle([10, 0, 0]))

    names = [i.name for i in _assembly(define).model().instances]
    assert names == ["rail", "shcs_m3_8_iso_4762", "shcs_m3_8_iso_4762_1"]


def test_model_as_plain_data():
    data = json.loads(json.dumps(SLIDE_ASSEMBLY.model().to_dict()))
    assert data["parameters"][0] | {} == {
        "type": "parameter",
        "name": "position",
        "default": 20,
        "unit": "mm",
        "range": [0, 80],
        "description": "the sled's rear face from the rail's start",
        "value": 20,
    }
    sled = data["instances"][1]
    assert sled["class"] == "Assembly" and sled["model"]["exposed"]["rear"]["kind"] == "slide"
    assert data["connections"][0]["joint"] == {
        "type": "Slider",
        "offset": 0.0,
        "angle": 0.0,
        "aligned": True,
        "value": 20,
        "limits": [0, 80],
    }


def test_legacy_assemblies_still_give_solids():
    stack = PROJECT.assemblies()["stack"]
    assert len(stack.solids()) == 2
    with pytest.raises(TypeError, match="list of solids"):
        stack.model()


def test_an_assembly_needs_one_definition():
    with pytest.raises(ValueError, match="either `define` or `build`"):
        Assembly(name="x", description="")
    part = Part(name="p", description="", builder=lambda: cube(1))
    assert volume(part.solid()) == pytest.approx(1)
