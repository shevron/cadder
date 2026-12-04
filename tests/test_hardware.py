"""Hardware parts: named by their spec, compared by it, and their handles follow the convention."""

import dataclasses

import pytest

from cadder.handles import FLIP, compose
from cadder.hardware import (
    B608,
    LM8UU,
    Bearing,
    C14Inlet,
    CountersunkScrew,
    EccentricSpacer,
    EndstopBoard,
    Gt2Belt,
    Gt2Idler,
    Gt2Pulley,
    Hardware,
    HexNut,
    Nema17,
    Scs10uu,
    ServoFt90m,
    ServoHorn,
    Shaft,
    Sk10,
    SocketHeadScrew,
    Spring,
    TNut,
    VSlot,
    VWheel,
    Washer,
    Xt60Female,
    steps_per_mm,
)
from cadder.testing import bounding_box, handle_problems

PARTS: dict[str, Hardware] = {
    "endstop_board": EndstopBoard(),
    "endstop_board_pressed": EndstopBoard(pressed=True),
    "c14_inlet": C14Inlet(),
    "xt60_female": Xt60Female(),
    "shcs": SocketHeadScrew(3, 12),
    "countersunk_screw": CountersunkScrew(3, 10, 6),
    "hex_nut": HexNut(5),
    "washer": Washer(5),
    "t_nut": TNut(5),
    "spring": Spring(8, 6, 10),
    "bearing": B608,
    "linear_bearing": LM8UU,
    "gt2_pulley": Gt2Pulley(),
    "gt2_idler": Gt2Idler(),
    "gt2_belt": Gt2Belt(40),
    "shaft": Shaft(100),
    "sk10": Sk10(),
    "scs10uu": Scs10uu(),
    "nema17": Nema17(),
    "servo_ft90m": ServoFt90m(),
    "servo_horn": ServoHorn(),
    "vslot_2040": VSlot(60, (1, 2)),
    "vslot_2020": VSlot(60),
    "vwheel": VWheel(),
    "eccentric_spacer": EccentricSpacer(30),
}


@pytest.mark.parametrize("name", PARTS)
def test_part_is_described_and_its_handles_follow_the_convention(name):
    part = PARTS[name]
    assert part.name and part.description and part.CATEGORY and part.handles
    assert not part.stl  # bought, not printed
    assert handle_problems(part) == []


def test_handle_check_finds_a_flipped_handle():
    """The check has teeth: a screw seat whose z axis points into the head is reported."""
    screw = SocketHeadScrew(3, 12)
    seat = screw.handle("seat")
    flipped = dataclasses.replace(screw)
    object.__setattr__(flipped, "handles", {**screw.handles, "seat": seat.moved(compose(seat.matrix, FLIP))})
    assert [problem.split(":")[0] for problem in handle_problems(flipped)] == ["seat"]


def test_name_says_what_to_buy():
    assert SocketHeadScrew(5, 42).name == "SHCS M5×42 (ISO 4762)"
    assert B608.name == "Bearing 608"
    assert Bearing(4, 13, 5).name == "Bearing 4×13×5"
    assert VSlot(520, (1, 2)).name == "V-slot 2040 × 520"
    assert SocketHeadScrew(5, 42).description == "Socket head cap screw (ISO 4762)"


def test_equal_specs_are_one_part():
    """Equal hardware is interchangeable: equal, one bill-of-materials line, one mesh."""
    assert SocketHeadScrew(5, 42) == SocketHeadScrew(5, 42.0)
    assert len({SocketHeadScrew(5, 42), SocketHeadScrew(5, 42), SocketHeadScrew(5, 40)}) == 2
    assert Nema17() != Nema17(33.5)


def test_handles_depend_on_the_spec():
    assert SocketHeadScrew(3, 12).handle("tip").origin[2] == pytest.approx(-12)
    assert EccentricSpacer(90).handle("wheel").origin != EccentricSpacer(0).handle("wheel").origin
    assert Sk10().handle("holes", 1).size == 5


def test_vslot_end_bores_are_the_units_centers():
    beam = VSlot(100, (1, 2))
    start = [coord for found in beam.handle_group("start_bores") for coord in found.origin]
    end = [coord for found in beam.handle_group("end_bores") for coord in found.origin]
    assert start == pytest.approx([0, 10, 10, 0, 10, 30])
    assert end == pytest.approx([100, 10, 10, 100, 10, 30])
    assert beam.handle("end_bores", 0).z == pytest.approx((1, 0, 0))


def test_steps_per_mm_of_a_gt2_belt_drive():
    assert steps_per_mm() == pytest.approx(80)  # 200 steps × 16 / (20 teeth × 2 mm)
    assert steps_per_mm(200, 32, teeth=16) == pytest.approx(200)


def test_endstop_plug_keepout_lies_behind_the_connector():
    board = EndstopBoard()
    spec = board.spec
    low, high = bounding_box(board.keepout())
    assert high[1] == pytest.approx(-(spec.pcb[0] + spec.connector_overhang))
    assert low[1] == pytest.approx(spec.plug_keepout_v)
    longer = EndstopBoard(dataclasses.replace(spec, plug_length=spec.plug_length + 5))
    assert bounding_box(longer.keepout())[0][1] == pytest.approx(low[1] - 5)


def test_pressed_endstop_lever_sits_closer_to_the_board():
    rest, pressed = (bounding_box(EndstopBoard(pressed=p).solid())[1][1] for p in (False, True))
    assert rest == pytest.approx(EndstopBoard().spec.rest_protrusion, abs=0.3)
    assert pressed < rest
