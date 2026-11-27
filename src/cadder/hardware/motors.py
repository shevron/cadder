"""NEMA17 stepper motor and FeeTech FT90M hobby servo. Dimensions in mm."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cube, cylinder, hull, linear_extrude, square

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class Nema17Spec:
    """NEMA17 stepper dimensions."""

    width: float = 42.3
    length: float = 39.2  #: body length, typical motor on hand (measured)
    length_short: float = 33.5  #: shorter motors on hand (measured)
    length_max: float = 48  #: clearance envelope: longest common NEMA17. DESIGN
    hole_pitch: float = 31  #: M3 holes, square pattern
    hole_depth: float = 4.5  #: ASSUMED
    boss_dia: float = 22  #: pilot boss
    boss_height: float = 2
    shaft_dia: float = 5
    shaft_length: float = 22.6  #: from the face, 39.2 mm motor (measured)
    #: Shortest shaft of the supported motors (the 33.5 mm body); belt lines must work with it.
    shaft_length_min: float = 19
    shaft_flat: float = 0.5  #: D-cut depth. ASSUMED
    chamfer: float = 4  #: corner chamfer (visual)
    mass_g: float = 280  #: ASSUMED


@dataclass(frozen=True)
class ServoSpec:
    """FeeTech FT90M micro servo (metal gears, digital; T3.6)."""

    #: L × W × H below the gear boss: 25.5 overall (measured, excludes the spline) minus
    #: the 3.8 boss.
    body: tuple[float, float, float] = (23.2, 12.1, 21.7)
    tab_length: float = 32.5  #: overall length across the tabs (measured)
    tab_thickness: float = 1.6  #: measured
    tab_z: float = 17.0  #: tab underside above the body bottom (measured)
    hole_pitch: float = 28.5  #: measured
    hole_dia: float = 1.8  #: measured
    shaft_offset: float = 5.9  #: shaft axis from the body end (measured)
    top_height: float = 3.8  #: gear boss above the body (measured)
    #: spline above the gear boss; not measured, it ends inside the fitted horn. ASSUMED
    shaft_height: float = 3.0
    mass_g: float = 13.5  #: vendor figure, confirmed by the user
    #: Single-sided horn (supplied with the servo, measured): shaft center to tip, and
    #: 4 holes along the arm; the last is ``horn_last_hole`` from the tip.
    horn_length: float = 17.0
    horn_hole_pitch: float = 2.5
    horn_holes: int = 4
    horn_last_hole: float = 1.9
    horn_thickness: float = 1.5  #: arm thickness (measured)
    horn_gap: float = 2.4  #: gear boss ↔ arm underside, horn pushed fully onto the spline (measured)
    #: gear boss ↔ top of the fitted horn's center, spline included, horn screw not (measured)
    horn_height: float = 4.5
    horn_center_dia: float = 7.0  #: raised center. ASSUMED

    @property
    def horn_center_raise(self) -> float:
        """How far the horn's center stands proud of the arm, away from the servo."""
        return self.horn_height - self.horn_gap - self.horn_thickness


NEMA17_SPEC = Nema17Spec()
FT90M_SPEC = ServoSpec()


def nema17(length: float = NEMA17_SPEC.length) -> Solid:
    """NEMA17. Origin: center of the mounting face (base of the boss); shaft +Z, body -Z."""
    outline = square([NEMA17_SPEC.width - 2 * NEMA17_SPEC.chamfer] * 2, center=True).offset(
        delta=NEMA17_SPEC.chamfer, chamfer=True
    )
    body = linear_extrude(outline, height=length).translate([0, 0, -length])
    holes = [
        cylinder(d=3, h=NEMA17_SPEC.hole_depth + 1, fn=12).translate(
            [sx * NEMA17_SPEC.hole_pitch / 2, sy * NEMA17_SPEC.hole_pitch / 2, -NEMA17_SPEC.hole_depth]
        )
        for sx in (-1, 1)
        for sy in (-1, 1)
    ]
    flat = cube([5, 10, 16]).translate(
        [NEMA17_SPEC.shaft_dia / 2 - NEMA17_SPEC.shaft_flat, -5, NEMA17_SPEC.shaft_length - 15]
    )
    shaft = cylinder(d=NEMA17_SPEC.shaft_dia, h=NEMA17_SPEC.shaft_length, fn=24) - flat
    boss = cylinder(d=NEMA17_SPEC.boss_dia, h=NEMA17_SPEC.boss_height, fn=48)
    return (body - holes).color("#2a2a2a") | (boss | shaft).color("Silver")


def servo_ft90m() -> Solid:
    """Servo. Origin: center of the body's bottom face; shaft at the +X end, pointing +Z."""
    length, width, height = FT90M_SPEC.body
    body = cube([length, width, height]).translate([-length / 2, -width / 2, 0])
    tab_holes = [
        cylinder(d=FT90M_SPEC.hole_dia, h=FT90M_SPEC.tab_thickness + 2, fn=12).translate(
            [sx * FT90M_SPEC.hole_pitch / 2, 0, FT90M_SPEC.tab_z - 1]
        )
        for sx in (-1, 1)
    ]
    tabs = (
        cube([FT90M_SPEC.tab_length, width, FT90M_SPEC.tab_thickness]).translate(
            [-FT90M_SPEC.tab_length / 2, -width / 2, FT90M_SPEC.tab_z]
        )
        - tab_holes
    )
    shaft_x = length / 2 - FT90M_SPEC.shaft_offset
    gear_housing = cylinder(d=width, h=FT90M_SPEC.top_height, fn=32).translate([shaft_x, 0, height])
    spline = cylinder(d=4.8, h=FT90M_SPEC.shaft_height, fn=16).translate([shaft_x, 0, height + FT90M_SPEC.top_height])
    return (body | tabs | gear_housing).color("RoyalBlue") | spline.color("White")


def servo_horn() -> Solid:
    """FT90M single-sided horn. Origin: shaft axis in the plane of the arm's outer face (away
    from the servo); arm toward +X, thickness along +Z (toward the servo), raised center
    toward -Z. Fitted, the arm's inner face is ``horn_gap`` above the gear boss.
    """
    thickness = FT90M_SPEC.horn_thickness
    hub = cylinder(d=FT90M_SPEC.horn_center_dia, h=thickness, fn=32)
    arm = hull(
        cylinder(d=FT90M_SPEC.horn_center_dia, h=thickness, fn=32),
        cylinder(d=3.4, h=thickness, fn=24).translate([FT90M_SPEC.horn_length - 1.7, 0, 0]),
    )
    center = cylinder(d=FT90M_SPEC.horn_center_dia, h=FT90M_SPEC.horn_center_raise, fn=32).translate(
        [0, 0, -FT90M_SPEC.horn_center_raise]
    )
    holes = [
        cylinder(d=1.2, h=thickness + 2, fn=12).translate(
            [FT90M_SPEC.horn_length - FT90M_SPEC.horn_last_hole - i * FT90M_SPEC.horn_hole_pitch, 0, -1]
        )
        for i in range(FT90M_SPEC.horn_holes)
    ]
    return ((hub | arm | center) - holes).color("WhiteSmoke")
