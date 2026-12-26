"""Assemblies by connected handles: placements, joints, checks, the bill of materials."""

import json

import numpy as np
import pytest
from demo.project import PROJECT, TAG
from demo.slide import COVER, RAIL, SCREW, SLED, SLED_ASSEMBLY, SLIDE_ASSEMBLY, TAB, TAB_RIGHT, cover

from cadder.assembly import Assembly, AssemblyBuilder, Fixed, Parameter, Revolute, registration_problems
from cadder.cad import cube
from cadder.handles import Handle, face_handle, handle, mate_placement
from cadder.hardware import ISO_4032, ISO_4762
from cadder.hardware.gallery import hardware_gallery
from cadder.part import Part
from cadder.testing import bounding_box, connected_groups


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
    assert high[2] == pytest.approx(12 + ISO_4762[3].head_height)  # head on the cover's top (z = 12)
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
    assert bom == {"ISO 4762 SHCS M3x8": 2, "cover": 1, "rail": 1, "sled": 1, "tab": 1, "tab_right": 1}


def test_instance_names_are_unique():
    def define(asm: AssemblyBuilder) -> None:
        asm.ground(RAIL)
        asm.place(SCREW, at=handle([0, 0, 0]))
        asm.place(SCREW, at=handle([10, 0, 0]))

    names = [i.name for i in _assembly(define).model().instances]
    assert names == ["rail", "iso_4762_shcs_m3x8", "iso_4762_shcs_m3x8_1"]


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


def test_stack_puts_the_block_on_the_plate():
    stack = PROJECT.assemblies()["stack"]
    solids = stack.solids()
    assert len(solids) == 4  # with the leg under the plate and the floor under that
    low, high = bounding_box(solids[1])
    assert list(low) == pytest.approx([10, 5, 2]) and list(high) == pytest.approx([30, 15, 12])


def test_an_assembly_needs_a_definition():
    with pytest.raises(TypeError):
        Assembly(name="x", description="")  # type: ignore[call-arg]


# --- mirror-image models, handedness, pattern checks ---------------------------------------------

from cadder.assembly import handedness_problems  # noqa: E402
from cadder.handles import mirror_matrix  # noqa: E402

#: The right-hand sled: modeled as the left one, printed (and real) as its mirror image
SLED_RIGHT_MODEL = Part(
    name="sled_right",
    description="",
    builder=SLED.builder,
    handles=SLED.handles,
    print_pose=mirror_matrix((1, 0, 0)),
)


def test_a_mirror_image_model_mates_mirrored():
    assert SLED_RIGHT_MODEL.model_mirrored and not SLED.model_mirrored

    def define(asm: AssemblyBuilder) -> None:
        rail = asm.ground(RAIL)
        asm.add(SLED_RIGHT_MODEL).connect("rear", rail.handle("start"), Fixed(aligned=True))

    model = _assembly(define).model()
    placement = np.asarray(model.placement("sled_right"))
    assert np.linalg.det(placement[:3, :3]) == pytest.approx(-1)
    rear = SLED_RIGHT_MODEL.handle("rear").transformed(placement.tolist())
    assert rear.origin == pytest.approx(RAIL.handle("start").origin)  # on the rail's start face
    assert rear.z == pytest.approx(RAIL.handle("start").z)  # aligned
    assert handedness_problems(model) == []


def test_parts_placed_as_their_mirror_image_are_reported():
    def define(asm: AssemblyBuilder) -> None:
        asm.ground(RAIL, at=mirror_matrix((1, 0, 0)))  # a bought part can't be mirrored
        asm.place(SLED_RIGHT_MODEL, at=handle([0, 0, 10]))  # a right-hand part drawn left-handed

    problems = handedness_problems(_assembly(define).model())
    assert problems == [
        "rail: rail is placed as its mirror image",
        "sled_right: sled_right is placed unmirrored, but its model is the mirror image",
    ]


def test_pattern_checks_ignore_the_order():
    def define(asm: AssemblyBuilder, pitch: float) -> None:
        sled = asm.ground(SLED)
        lid = asm.add(cover(pitch=pitch, name=f"cover_{pitch:g}"))
        lid.connect(lid.handle("holes_bottom", 1), sled.handle("holes", 1))
        asm.check_group(tuple(reversed(lid.handles("holes_bottom"))), sled.handles("holes"))

    test = _assembly(define, Parameter("pitch", 10))
    assert test.model().problems() == []
    problems = test.model(pitch=12).problems()
    assert problems == ["cover_12.holes_bottom[0] lines up with none of sled.holes[0], sled.holes[1]"]


# --- fasten: screws with a length check -----------------------------------------------------------

from cadder.hardware import CountersunkScrew, HexNut, SocketHeadScrew  # noqa: E402

#: a 5 mm plate with two M3 holes 10 apart (handles on both faces), on a block with two blind
#: threaded holes 6 deep
FASTEN_PLATE = Part(
    name="fasten_plate",
    description="",
    builder=lambda: cube([20, 10, 5]),
    handles={
        "top": tuple(Handle(face_handle([x, 5, 5], (0, 0, 1)), "hole", 3, True) for x in (5, 15)),
        "bottom": tuple(Handle(face_handle([x, 5, 0], (0, 0, -1)), "hole", 3, True) for x in (5, 15)),
        "sink": Handle(face_handle([5, 5, 5], (0, 0, 1)), "countersink", 3, True),
    },
)
FASTEN_BLOCK = Part(
    name="fasten_block",
    description="",
    builder=lambda: cube([20, 10, 10]),
    handles={
        "holes": tuple(
            Handle(face_handle([x, 5, 10], (0, 0, 1)), "threaded_hole", 3, True, {"depth": 6}) for x in (15, 5)
        ),
    },
)


def _fastened(screw_length: float, *, into: str = "nut", engage: float | None = None) -> list[str]:
    def define(asm: AssemblyBuilder) -> None:
        plate = asm.ground(FASTEN_PLATE)
        if into == "nut":
            nut = asm.add(HexNut.iso4032(3))
            nut.connect("top", plate.handle("bottom", 0))
            thread = nut.handle("top")
        else:
            thread = asm.place(FASTEN_BLOCK, at=handle([0, 0, -10])).handles("holes")
        asm.fasten(SocketHeadScrew.iso4762(3, screw_length), plate.handle("top", 0), thread=thread, engage=engage)

    return _assembly(define).model().problems()


def test_fasten_checks_the_screw_reaches_through_the_nut():
    nut = ISO_4032[3].height
    assert _fastened(5 + nut) == []
    (problem,) = _fastened(6)
    assert "too short" in problem and f"needs {nut:g}" in problem
    assert _fastened(6, engage=1) == []


def test_fasten_sees_a_nut_behind_a_sub_assemblys_handle():
    """A nut in a sub-assembly, exposed there: the screw still needs the nut's height."""

    def define_nut(asm: AssemblyBuilder) -> None:
        nut = asm.ground(HexNut.iso4032(3), name="nut")
        asm.expose("thread", nut.handle("top"))

    nut_unit = _assembly(define_nut)

    def define(asm: AssemblyBuilder, length: float) -> None:
        plate = asm.ground(FASTEN_PLATE)
        nut = asm.add(nut_unit)
        nut.connect("thread", plate.handle("bottom", 0))
        asm.fasten(SocketHeadScrew.iso4762(3, length), plate.handle("top", 0), thread=nut.handle("thread"))

    assembly = _assembly(define, Parameter("length", 10, "mm"))
    nut_height = ISO_4032[3].height
    assert assembly.model(length=5 + nut_height).problems() == []
    (problem,) = assembly.model(length=6).problems()
    assert f"needs {nut_height:g}" in problem


def test_fasten_finds_the_hole_on_the_axis_and_checks_its_depth():
    """The hole numbered second is on the screw's axis; the screw must bite 3 mm (its
    diameter) and stop within the 6 mm depth."""
    assert _fastened(5 + 3, into="block") == []
    assert _fastened(5 + 6, into="block") == []
    assert "too short" in _fastened(5 + 2, into="block")[0]
    (problem,) = _fastened(5 + 8, into="block")
    assert "2.00 mm too long" in problem and "holes[1]" in problem


def test_fasten_reports_a_thread_off_the_axis():
    def define(asm: AssemblyBuilder) -> None:
        plate = asm.ground(FASTEN_PLATE)
        nut = asm.add(HexNut.iso4032(3))
        nut.connect("top", plate.handle("bottom", 1))
        asm.fasten(SocketHeadScrew.iso4762(3, 10), plate.handle("top", 0), thread=nut.handle("top"))

    (problem,) = _assembly(define).model().problems()
    assert "10.00 mm off the screw's axis" in problem


def test_fasten_sinks_a_countersunk_head_flush():
    def define(asm: AssemblyBuilder) -> None:
        plate = asm.ground(FASTEN_PLATE)
        nut = asm.add(HexNut.iso4032(3))
        nut.connect("top", plate.handle("bottom", 0))
        asm.fasten(CountersunkScrew(3, 10, 6), plate.handle("sink"), thread=nut.handle("top"), name="screw")

    model = _assembly(define).model()
    assert model.problems() == []
    assert model.placement("screw")[2][3] == pytest.approx(5)  # the head's top on the face


def test_fasten_needs_a_screw():
    def define(asm: AssemblyBuilder) -> None:
        plate = asm.ground(FASTEN_PLATE)
        asm.fasten(HexNut.iso4032(3), plate.handle("top", 0), thread=plate.handle("bottom", 0))

    with pytest.raises(TypeError, match="needs `seat`"):
        _assembly(define).model()


def test_press_nuts_seats_a_nut_in_each_trap_and_returns_their_threads():
    def define(asm: AssemblyBuilder) -> None:
        plate = asm.ground(FASTEN_PLATE)
        threads = asm.press_nuts(plate.handles("bottom"), "nut")
        (single,) = asm.press_nuts((plate.handle("top", 1),), "top_nut")
        assert [ref.instance for ref in (*threads, single)] == ["nut_0", "nut_1", "top_nut"]
        asm.fasten(SocketHeadScrew.iso4762(3, 5 + ISO_4032[3].height), plate.handle("top", 0), thread=threads[0])

    model = _assembly(define).model()
    assert model.problems() == []
    assert dict(model.bom())[HexNut.iso4032(3)] == 3


def test_hardware_gallery_builds_with_a_projects_own_parts():
    model = hardware_gallery(extra=[TAG]).model()
    assert model.problems() == []
    assert TAG in {placed.part for placed in model.walk()}
