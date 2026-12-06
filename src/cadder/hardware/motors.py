"""NEMA17 stepper motor, FeeTech FT90M hobby servo and roller-shutter tubular motors. Dimensions
in mm."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cube, cylinder, hull, linear_extrude, square

from cadder.component import HandleSet
from cadder.handles import Handle, face_handle
from cadder.hardware.model import DOWN, UP, Hardware, axial_handle
from cadder.naming import VEND, num

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class Nema17Spec:
    """NEMA17 stepper dimensions."""

    width: float = 42.3
    length: float = 39.2  #: body length, a typical 40 mm motor (measured)
    length_short: float = 33.5  #: a common short motor (measured)
    length_max: float = 48  #: clearance envelope: longest common NEMA17. DESIGN
    hole_pitch: float = 31  #: M3 holes, square pattern
    hole_depth: float = 5  #: M3 thread depth (measured, 2026-12-02)
    boss_dia: float = 22  #: pilot boss
    boss_height: float = 2
    shaft_dia: float = 5
    shaft_length: float = 22.6  #: from the face, 39.2 mm motor (measured)
    #: Shaft of the short motor (the 33.5 mm body): a design that takes both must work with it.
    shaft_length_min: float = 19
    shaft_flat: float = 0.5  #: D-cut depth. ASSUMED
    chamfer: float = 4  #: corner chamfer (visual)
    mass_g: float = 280  #: ASSUMED


@dataclass(frozen=True)
class ServoSpec:
    """FeeTech FT90M micro servo (metal gears, digital)."""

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
    mass_g: float = 13.5  #: vendor figure, confirmed by weighing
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


@dataclass(frozen=True)
class Nema17(Hardware):
    """NEMA17 stepper. Origin: center of the mounting face (base of the boss); shaft +Z, body
    -Z.

    Handles: ``face`` (the mounting face; x along a side of the hole square), ``holes`` (4,
    threaded M3), ``boss`` (the pilot boss's top, where the shaft leaves it), ``shaft_tip``.
    """

    CATEGORY = "motor"

    length: float = NEMA17_SPEC.length  #: body length

    def bom_name(self) -> str:
        return f"NEMA17 Stepper L{num(self.length)}"

    def bom_description(self) -> str:
        return f"NEMA17 stepper motor, {num(self.length)} mm body"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("NEMA17", f"L{num(self.length)}")

    def build(self) -> Solid:
        spec = NEMA17_SPEC
        outline = square([spec.width - 2 * spec.chamfer] * 2, center=True).offset(delta=spec.chamfer, chamfer=True)
        body = linear_extrude(outline, height=self.length).translate([0, 0, -self.length])
        holes = [
            cylinder(d=3, h=spec.hole_depth + 1, fn=12).translate(
                [sx * spec.hole_pitch / 2, sy * spec.hole_pitch / 2, -spec.hole_depth]
            )
            for sx in (-1, 1)
            for sy in (-1, 1)
        ]
        flat = cube([5, 10, 16]).translate([spec.shaft_dia / 2 - spec.shaft_flat, -5, spec.shaft_length - 15])
        shaft = cylinder(d=spec.shaft_dia, h=spec.shaft_length, fn=24) - flat
        boss = cylinder(d=spec.boss_dia, h=spec.boss_height, fn=48)
        return (body - holes).color("#2a2a2a") | (boss | shaft).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        spec = NEMA17_SPEC
        half_pitch = spec.hole_pitch / 2
        holes = tuple(
            Handle(
                face_handle([sx * half_pitch, sy * half_pitch, 0], UP),
                "threaded_hole",
                3,
                True,
                {"depth": spec.hole_depth},
            )
            for sx in (-1, 1)
            for sy in (-1, 1)
        )
        return {
            "face": Handle(face_handle([0, 0, 0], UP), "nema17_face"),
            "holes": holes,
            "boss": axial_handle(spec.boss_height, UP, "shaft", spec.shaft_dia),
            "shaft_tip": axial_handle(spec.shaft_length, UP, "shaft_end", spec.shaft_dia),
        }


@dataclass(frozen=True)
class ServoFt90m(Hardware):
    """FeeTech FT90M micro servo. Origin: center of the body's bottom face; shaft at the +X
    end, pointing +Z.

    Handles: ``bottom``, ``tabs`` (2, the mounting holes on the tabs' undersides),
    ``tab_tops`` (2, the same holes on the tabs' top faces, which sit on a mounting wall),
    ``horn`` (where the fitted horn's arm sits: ``horn_gap`` above the gear boss, x along the
    body).
    """

    CATEGORY = "motor"
    SOURCING = VEND

    def bom_name(self) -> str:
        return "FT90M Micro Servo"

    def bom_description(self) -> str:
        return "FeeTech FT90M micro servo, metal gears, digital"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("FT90M",)

    def build(self) -> Solid:
        spec = FT90M_SPEC
        length, width, height = spec.body
        body = cube([length, width, height]).translate([-length / 2, -width / 2, 0])
        tab_holes = [
            cylinder(d=spec.hole_dia, h=spec.tab_thickness + 2, fn=12).translate(
                [sx * spec.hole_pitch / 2, 0, spec.tab_z - 1]
            )
            for sx in (-1, 1)
        ]
        tab_plate = cube([spec.tab_length, width, spec.tab_thickness])
        tabs = tab_plate.translate([-spec.tab_length / 2, -width / 2, spec.tab_z]) - tab_holes
        shaft_x = length / 2 - spec.shaft_offset
        gear_housing = cylinder(d=width, h=spec.top_height, fn=32).translate([shaft_x, 0, height])
        spline = cylinder(d=4.8, h=spec.shaft_height, fn=16).translate([shaft_x, 0, height + spec.top_height])
        return (body | tabs | gear_housing).color("RoyalBlue") | spline.color("White")

    def standard_handles(self) -> dict[str, HandleSet]:
        spec = FT90M_SPEC
        length, _, height = spec.body
        shaft_x = length / 2 - spec.shaft_offset
        horn_z = height + spec.top_height + spec.horn_gap
        return {
            "bottom": Handle(face_handle([0, 0, 0], DOWN), "face"),
            "tabs": tuple(
                Handle(face_handle([sx * spec.hole_pitch / 2, 0, spec.tab_z], DOWN), "hole", symmetric=True)
                for sx in (-1, 1)
            ),
            "tab_tops": tuple(
                Handle(face_handle([sx * spec.hole_pitch / 2, 0, spec.tab_z + spec.tab_thickness], UP), "servo_tab")
                for sx in (-1, 1)
            ),
            "horn": Handle(face_handle([shaft_x, 0, horn_z], UP), "servo_horn"),
        }


@dataclass(frozen=True)
class ServoHorn(Hardware):
    """FT90M single-sided horn. Origin: shaft axis in the plane of the arm's outer face (away
    from the servo); arm toward +X, thickness along +Z (toward the servo), raised center toward
    -Z. Fitted, the arm's inner face is ``horn_gap`` above the gear boss.

    Handles: ``servo`` (the arm's inner face on the shaft axis; mates with the servo's ``horn``),
    ``holes`` (the arm's holes on its outer face, from the tip inward).
    """

    CATEGORY = "motor"
    SOURCING = VEND

    def bom_name(self) -> str:
        return "FT90M Servo Horn Single-Sided"

    def bom_description(self) -> str:
        return "FeeTech FT90M single-sided servo horn"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("FT90M", "HORN")

    def build(self) -> Solid:
        spec = FT90M_SPEC
        thickness = spec.horn_thickness
        hub = cylinder(d=spec.horn_center_dia, h=thickness, fn=32)
        arm = hull(
            cylinder(d=spec.horn_center_dia, h=thickness, fn=32),
            cylinder(d=3.4, h=thickness, fn=24).translate([spec.horn_length - 1.7, 0, 0]),
        )
        center = cylinder(d=spec.horn_center_dia, h=spec.horn_center_raise, fn=32).translate(
            [0, 0, -spec.horn_center_raise]
        )
        holes = [cylinder(d=1.2, h=thickness + 2, fn=12).translate([radius, 0, -1]) for radius in horn_hole_radii()]
        return ((hub | arm | center) - holes).color("WhiteSmoke")

    def standard_handles(self) -> dict[str, HandleSet]:
        spec = FT90M_SPEC
        holes = tuple(
            Handle(face_handle([radius, 0, 0], DOWN), "hole", symmetric=True) for radius in horn_hole_radii()
        )
        return {"servo": Handle(face_handle([0, 0, spec.horn_thickness], UP), "servo_horn"), "holes": holes}


def horn_hole_radii() -> list[float]:
    """The horn's hole radii (from the shaft axis), from the tip inward."""
    spec = FT90M_SPEC
    return [spec.horn_length - spec.horn_last_hole - i * spec.horn_hole_pitch for i in range(spec.horn_holes)]


@dataclass(frozen=True)
class TubularMotor(Hardware):
    """Roller-shutter tubular motor: a geared motor in a tube that slides into a roller tube and
    turns it, its head held by a bracket at the tube's end; optionally with a manual override
    (a crank eye on the head, for a crank rod when the power is off).

    ``dia`` of the body, ``length`` from the head's mount face to the body's end, ``torque``
    (N·m, rated). Origin: the center of the head's mount face; the body along +Z. Handles:
    ``mount`` (the head's mount face, -Z, onto the bracket), ``crank`` (reference: the override's
    eye, -Z; only with ``manual_override``).
    """

    CATEGORY = "motor"

    dia: float
    length: float
    torque: float
    manual_override: bool = False
    head_dia: float = 0  #: the head's diameter; 0: 1.4 × the body's
    head_length: float = 15

    def __post_init__(self) -> None:
        if not 0 < self.head_length < self.length:
            raise ValueError("tubular motor: the head must be shorter than the motor")
        super().__post_init__()

    def bom_name(self) -> str:
        override = " Manual Override" if self.manual_override else ""
        return f"Tubular Motor D{num(self.dia)} {num(self.torque)}Nm L{num(self.length)}{override}"

    def bom_description(self) -> str:
        override = ", manual override" if self.manual_override else ""
        size = f"Ø{num(self.dia)} mm, {num(self.torque)} N·m, {num(self.length)} mm long"
        return f"Roller-shutter tubular motor, {size}{override}"

    def ipn_parts(self) -> tuple[str, ...]:
        return (
            "TUBULAR",
            f"D{num(self.dia)}",
            f"T{num(self.torque)}",
            f"L{num(self.length)}",
            "MO" if self.manual_override else "",
        )

    @property
    def head(self) -> float:
        """The head's diameter."""
        return self.head_dia or 1.4 * self.dia

    def build(self) -> Solid:
        head = cylinder(d=self.head, h=self.head_length, fn=48)
        body = cylinder(d=self.dia, h=self.length - self.head_length, fn=48).translate([0, 0, self.head_length])
        motor = head.color("WhiteSmoke") | body.color("Silver")
        if self.manual_override:
            eye = cylinder(d=12, h=6, fn=6).translate([0, 0, -6])
            motor = motor | eye.color("#2a2a2a")
        return motor

    def standard_handles(self) -> dict[str, HandleSet]:
        handles: dict[str, HandleSet] = {"mount": Handle(face_handle([0, 0, 0], DOWN), "face")}
        if self.manual_override:
            handles["crank"] = Handle(face_handle([0, 0, -6], DOWN))
        return handles
