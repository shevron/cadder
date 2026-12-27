"""Hardware parts: named by their spec, compared by it, and their handles follow the convention."""

import dataclasses
import math
from functools import partial

import pytest

from cadder.handles import FLIP, compose
from cadder.hardware import (
    B608,
    COARSE_PITCH,
    DIN_7984,
    ISO_4017,
    ISO_4032,
    ISO_4762,
    ISO_7089,
    ISO_7093,
    LM8UU,
    AngleBar,
    Bearing,
    C14Inlet,
    ConstantForceSpring,
    CornerBracket,
    CountersunkScrew,
    EccentricSpacer,
    EndstopBoard,
    FlatBar,
    FurnitureFoot,
    Gt2Belt,
    Gt2Idler,
    Gt2Pulley,
    Hardware,
    HexBolt,
    HexNut,
    Hinge,
    LevelingFoot,
    Nema17,
    RectTube,
    RotaryDamper,
    RoundTube,
    Scs10uu,
    ServoFt90m,
    ServoHorn,
    Shaft,
    Sk10,
    SocketHeadScrew,
    Spring,
    SwivelPulley,
    TNut,
    TubularMotor,
    VSlot,
    VWheel,
    Washer,
    WoodTNut,
    Xt60Female,
    steps_per_mm,
    stock_length,
    through_nut_length,
)
from cadder.part import CutPiece, PartKind
from cadder.testing import bounding_box, handle_problems, shell_count, volume

PARTS: dict[str, Hardware] = {
    "endstop_board": EndstopBoard(),
    "endstop_board_pressed": EndstopBoard(pressed=True),
    "c14_inlet": C14Inlet(),
    "xt60_female": Xt60Female(),
    "shcs": SocketHeadScrew.iso4762(3, 12),
    "low_head_screw": SocketHeadScrew.din7984(5, 25),
    "countersunk_screw": CountersunkScrew(3, 10, 6),
    "hex_bolt": HexBolt.iso4017(8, 30),
    "large_washer": Washer.iso7093(8),
    "wood_t_nut": WoodTNut(),
    "corner_bracket": CornerBracket(),
    "furniture_foot": FurnitureFoot(30, 15),
    "hex_nut": HexNut.iso4032(5),
    "own_shcs": SocketHeadScrew(7, 20, 12, 5, 5),
    "own_hex_bolt": HexBolt(7, 20, 11, 4.8),
    "own_hex_nut": HexNut(7, 11, 5.5),
    "own_washer": Washer(7, 7.4, 14, 1.2),
    "hex_nut_m10": HexNut.iso4032(10),
    "washer": Washer.iso7089(5),
    "washer_m10": Washer.iso7089(10),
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
    "rect_tube": RectTube(60, 40, 2, 100),
    "round_tube": RoundTube(60, 3, 100),
    "angle_bar": AngleBar(50, 40, 5, 100),
    "flat_bar": FlatBar(40, 5, 100),
    "hinge": Hinge(40, 40, 150, 3, 10),
    "hinge_leaf": Hinge(40, 40, 150, 3, 10).moving_leaf(),
    "swivel_pulley": SwivelPulley(50, 4, 70),
    "tubular_motor": TubularMotor(45, 540, 20, manual_override=True),
    "constant_force_spring": ConstantForceSpring(40, 20, 0.25, 28, 800),
    "rotary_damper": RotaryDamper(0.1, 20, 14, 6, 8),
    "leveling_foot": LevelingFoot(8, 25, 24, 18, 5000),
}


@pytest.mark.parametrize("name", PARTS)
def test_part_is_described_and_its_handles_follow_the_convention(name):
    part = PARTS[name]
    assert part.name and part.description and part.CATEGORY and part.handles
    assert not part.kind.printed  # bought (or cut from bought stock), not printed
    assert handle_problems(part) == []


def test_handle_check_finds_a_flipped_handle():
    """The check has teeth: a screw seat whose z axis points into the head is reported."""
    screw = SocketHeadScrew.iso4762(3, 12)
    seat = screw.handle("seat")
    flipped = dataclasses.replace(screw)
    object.__setattr__(flipped, "handles", {**screw.handles, "seat": seat.moved(compose(seat.matrix, FLIP))})
    assert [problem.split(":")[0] for problem in handle_problems(flipped)] == ["seat"]


def test_name_says_what_to_buy():
    assert SocketHeadScrew.iso4762(5, 42).name == "ISO 4762 SHCS M5x42"
    assert B608.name == "Bearing 608"
    assert Bearing(4, 13, 5).name == "Bearing 4x13x5"
    assert VSlot(520, (1, 2)).name == "V-Slot 2040 L520"
    assert SocketHeadScrew.iso4762(5, 42).description == "ISO 4762 socket-head cap screw, M5x42 mm"


def test_low_head_screw():
    """DIN 7984: the ISO 4762 head's diameter on a lower head; an unknown size is refused."""
    low, iso = SocketHeadScrew.din7984(5, 25), SocketHeadScrew.iso4762(5, 25)
    assert low.name == "DIN 7984 LHCS M5x25"
    assert (low.head_height, low.key) == (3.5, 3.0)
    (lo, hi), (iso_lo, iso_hi) = bounding_box(low.solid()), bounding_box(iso.solid())
    assert hi[2] == 3.5 and iso_hi[2] == 5 and hi[0] - lo[0] == iso_hi[0] - iso_lo[0]
    assert low != iso
    with pytest.raises(ValueError, match="DIN 7984"):
        SocketHeadScrew.din7984(2.5, 10)


def test_a_fastener_of_any_dimensions_is_named_by_them():
    """No standard, no table: the constructor takes every dimension, and the names tell two apart."""
    nut = HexNut(7, 11, 5.5, grade="A2")
    assert nut.name == "Hex Nut M7 AF11 H5.5 A2"
    assert nut.description == "Hex nut, M7, AF11, H5.5, A2 stainless steel"
    assert nut.bom_entry().ipn == "COTS-FAST-NUT-M7-AF11-H5.5-A2"
    low, high = bounding_box(nut.solid())
    assert (high[1] - low[1], high[2] - low[2]) == pytest.approx((11, 5.5))
    assert HexBolt(7, 20, 11, 4.8).name == "Hex Bolt M7x20 AF11 HH4.8"
    assert SocketHeadScrew(7, 20, 12, 5, 5).name == "SHCS M7x20 HD12 HH5 K5"
    assert Washer(7, 7.4, 14, 1.2).name == "Washer M7 ID7.4 OD14 T1.2"


def test_a_standard_gives_the_dimensions_and_the_name():
    nut = HexNut.iso4032(4)
    assert (nut.size, nut.across_flats, nut.height, nut.standard) == (4, 7, 3.2, "ISO 4032")
    assert nut.name == "ISO 4032 Hex Nut M4"
    assert nut != HexNut(4, 7, 3.2)  # the standard is part of what to buy
    large = Washer.iso7093(8)
    assert (large.name, large.bom_entry().ipn) == ("ISO 7093 Large Washer M8", "COTS-FAST-WSH-ISO7093-M8")
    assert HexBolt.iso4017(8, 40, "8.8").bom_entry().ipn == "COTS-FAST-HEX-ISO4017-M8x40-8.8"


@pytest.mark.parametrize(
    ("table", "make"),
    [
        (ISO_4032, HexNut.iso4032),
        (ISO_4762, partial(SocketHeadScrew.iso4762, length=20)),
        (DIN_7984, partial(SocketHeadScrew.din7984, length=20)),
        (ISO_4017, partial(HexBolt.iso4017, length=20)),
        (ISO_7089, Washer.iso7089),
        (ISO_7093, Washer.iso7093),
    ],
)
def test_every_size_of_a_standard_builds_and_an_unknown_one_is_refused(table, make):
    for size in table:
        assert size in COARSE_PITCH
        assert handle_problems(make(size)) == []
    with pytest.raises(ValueError, match=r"data for M7; known: "):
        make(7)


def test_equal_specs_are_one_part():
    """Equal hardware is interchangeable: equal, one bill-of-materials line, one mesh."""
    assert SocketHeadScrew.iso4762(5, 42) == SocketHeadScrew.iso4762(5, 42.0)
    assert len({SocketHeadScrew.iso4762(5, 42), SocketHeadScrew.iso4762(5, 42), SocketHeadScrew.iso4762(5, 40)}) == 2
    assert Nema17() != Nema17(33.5)


def test_handles_depend_on_the_spec():
    assert SocketHeadScrew.iso4762(3, 12).handle("tip").origin[2] == pytest.approx(-12)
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


@pytest.mark.parametrize(
    ("piece", "name", "low", "high"),
    [
        (RectTube(60, 40, 2, 100), "Rectangular tube 60x40x2 L100", (0, -30, -20), (100, 30, 20)),
        (RectTube(40, 40, 2, 100), "Square tube 40x40x2 L100", (0, -20, -20), (100, 20, 20)),
        (RoundTube(60, 3, 100), "Round tube D60x3 L100", (0, -30, -30), (100, 30, 30)),
        (AngleBar(50, 40, 5, 100), "Angle 50x40x5 L100", (0, 0, 0), (100, 50, 40)),
        (FlatBar(40, 5, 100), "Flat bar 40x5 L100", (0, -20, -2.5), (100, 20, 2.5)),
    ],
)
def test_stock_runs_along_x_with_its_section_as_named(piece, name, low, high):
    assert piece.name == name
    assert piece.CATEGORY == "stock"
    box = bounding_box(piece.solid())
    assert box[0] == pytest.approx(low, abs=0.01)
    assert box[1] == pytest.approx(high, abs=0.01)
    assert volume(piece.solid()) == pytest.approx(piece.area * 100, rel=0.01)  # round: facets
    assert piece.handle("end").origin == pytest.approx((100, 0, 0))


def test_stock_mass_and_impossible_sections():
    assert RectTube(60, 40, 2, 1000).mass_kg(7.85) == pytest.approx(0.384 * 7.85)
    with pytest.raises(ValueError, match="wall"):
        RectTube(20, 20, 10, 100)
    with pytest.raises(ValueError, match="thickness"):
        AngleBar(20, 20, 20, 100)


def test_stock_is_a_cut_part_whose_cut_piece_comes_from_its_fields():
    tube = RectTube(40, 40, 2, 600, material="S235")
    assert tube.kind is PartKind.CUT
    assert tube.name == "Square tube 40x40x2 S235 L600"
    assert tube.cut_piece() == CutPiece("Square tube 40×40×2", "S235", 600)
    assert tube != RectTube(40, 40, 2, 600)  # the material sets it apart on the bill of materials


def test_a_hinge_is_bought_once_and_its_moving_leaf_folds_forward_about_the_pin():
    hinge = Hinge(40, 40, 150, 3, 10, material="steel")
    leaf = hinge.moving_leaf()
    assert hinge.kind.listed and not leaf.kind.listed  # one bill-of-materials line per hinge
    assert hinge.name == "Hinge L40 W40+150 T3 K10 steel"
    low, high = bounding_box(hinge.solid())
    assert (low[1], high[1], low[2], high[2]) == pytest.approx((-40, 5, -5, 5), abs=0.1)
    low, high = bounding_box(leaf.solid())
    assert (low[1], high[1], low[2], high[2]) == pytest.approx((5, 150, -3, 0))  # fronts on the pin
    assert leaf.handle("pin").matrix == hinge.handle("pin").matrix
    folded = bounding_box(leaf.solid().rotate([90, 0, 0]))  # forward: +Y turns to +Z
    assert folded[1][2] == pytest.approx(150)
    shut = bounding_box(leaf.solid().rotate([180, 0, 0]))  # closed: face to face with the fixed leaf
    assert (shut[0][2], shut[0][1]) == pytest.approx((0, -150))


@pytest.mark.parametrize("dims", [(40, 40, 150, 3, 5), (40, 4, 150, 3, 10), (4, 40, 150, 3, 10)])
def test_a_hinge_whose_knuckle_or_leaves_do_not_fit_is_refused(dims):
    with pytest.raises(ValueError):
        Hinge(*dims)


def test_a_swivel_pulley_hangs_its_sheave_below_the_mount_on_the_swivel_axis():
    pulley = SwivelPulley(50, 4, 70)
    assert pulley.name == "Swivel Pulley D50 R4 L70"
    low, high = bounding_box(pulley.solid())
    assert (low[2], high[2]) == pytest.approx((-95, 0), abs=0.1)  # the sheave's bottom to the mount
    assert (low[1], high[1]) == pytest.approx((-25, 25), abs=0.1)  # the sheave turns in YZ
    assert pulley.handle("sheave").origin == pytest.approx((0, 0, -70))
    with pytest.raises(ValueError):
        SwivelPulley(12, 4, 70)  # a sheave under 4 rope diameters


def test_a_tubular_motor_runs_its_body_from_the_head_with_the_crank_eye_outside():
    motor = TubularMotor(45, 540, 20, manual_override=True)
    assert motor.name == "Tubular Motor D45 20Nm L540 Manual Override"
    low, high = bounding_box(motor.solid())
    assert (low[2], high[2]) == pytest.approx((-6, 540), abs=0.1)
    assert high[0] == pytest.approx(motor.head / 2, abs=0.5)
    assert motor.handle("crank").origin == pytest.approx((0, 0, -6))
    assert "crank" not in TubularMotor(45, 540, 20).standard_handles()
    with pytest.raises(ValueError):
        TubularMotor(45, 10, 20)


def test_a_constant_force_spring_coils_its_extension_on_its_drum_and_pays_out_from_its_side():
    spring = ConstantForceSpring(40, 20, 0.25, 28, 800)
    assert spring.name == "Constant Force Spring F40 W20 T0.25 D28 L800"
    # the strip's extension and 1.5 turns on the drum, wound as an annulus of the strip's thickness
    wound = 800 + 1.5 * math.pi * 28
    assert math.pi * (spring.outer_dia**2 - 28**2) / 4 == pytest.approx(wound * 0.25)
    low, high = bounding_box(spring.solid())
    assert (low[2], high[2]) == pytest.approx((-10, 10), abs=0.1)
    assert high[0] == pytest.approx(spring.outer_dia / 2, abs=0.1)
    strip = spring.handle("strip")
    assert strip.origin == pytest.approx((spring.outer_dia / 2, 0, 0))
    assert strip.z == pytest.approx((0, 1, 0))
    with pytest.raises(ValueError):
        ConstantForceSpring(40, 20, 0.5, 28, 800)  # a drum under 100 strip thicknesses


def test_a_rotary_damper_stands_on_its_mount_with_its_shaft_up():
    damper = RotaryDamper(0.1, 20, 14, 6, 8)
    low, high = bounding_box(damper.solid())
    assert (low[2], high[2]) == pytest.approx((0, 22), abs=0.1)
    assert damper.handle("shaft").origin == pytest.approx((0, 0, 22))
    with pytest.raises(ValueError):
        RotaryDamper(0.1, 6, 14, 6, 8)  # the shaft as thick as the body


def test_a_leveling_foot_stands_on_its_pad_with_its_stud_up():
    foot = LevelingFoot(8, 25, 24, 18, 5000)
    assert foot.name == "Levelling Foot M8x25 D24 H18"
    low, high = bounding_box(foot.solid())
    assert (low[2], high[2]) == pytest.approx((0, 43), abs=0.1)
    assert (low[0], high[0]) == pytest.approx((-12, 12), abs=0.2)
    assert foot.handle("stud").origin == pytest.approx((0, 0, 18))
    with pytest.raises(ValueError):
        LevelingFoot(8, 25, 6, 18, 5000)  # a pad narrower than its stud


def test_name_description_and_handles_follow_the_spec():
    """They are Component fields set from the spec: a copy with another spec gets its own."""
    screw = SocketHeadScrew.iso4762(5, 42)
    longer = dataclasses.replace(screw, length=50)
    assert longer.name != screw.name and longer.description != screw.description
    assert longer.handle("tip").origin[2] == pytest.approx(-50)
    with pytest.raises(TypeError, match="init=False"):
        dataclasses.replace(screw, name="other")
    assert hash(screw) == hash(SocketHeadScrew.iso4762(5, 42))


@pytest.mark.parametrize("name", PARTS)
def test_every_hardware_solid_is_one_piece(name):
    assert shell_count(PARTS[name].solid()) == 1


@pytest.mark.parametrize("spec", [(8, 25, 24, 18, 5000), (12, 30, 50, 30, 9000), (10, 40, 40, 22, 1000)])
def test_a_leveling_foot_is_one_piece_whatever_its_size(spec):
    # the ball's polar facet lies below its nominal top by more than 0.01 mm when the ball is large
    assert shell_count(LevelingFoot(*spec).solid()) == 1


def test_stock_length_rounds_up_to_what_is_sold() -> None:
    """The next length that is sold, never a shorter one, and none over the maximum."""
    assert [stock_length(x) for x in (29.5, 30, 30.1, 66, 75)] == [30, 30, 35, 70, 80]
    with pytest.raises(ValueError, match="No stock length from 31"):
        stock_length(31, maximum=34)
    with pytest.raises(ValueError, match="or more"):
        stock_length(500)


def test_a_bolt_through_a_nut_is_long_enough() -> None:
    """The grip, the nut and one thread past it, rounded up."""
    minimum = through_nut_length(8, grip=36)
    assert minimum == pytest.approx(36 + 6.8 + 1.25)
    assert stock_length(minimum) == 45
