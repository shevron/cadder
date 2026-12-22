"""Bought mechanism parts: springs that pull with a constant force, rotary dampers and levelling
feet. Dimensions in mm, forces in N, torques in N·m.

:class:`ConstantForceSpring`: a prestressed steel strip wound on itself, which pulls with nearly
the same force over its whole extension (a counterbalance for a sliding part). Its coil turns on
a drum; the strip pays out from the coil's side.

:class:`RotaryDamper`: a viscous damper whose shaft resists turning in proportion to its speed,
for a drum or pinion that should move slowly.

:class:`LevelingFoot`: a swivelling pad on a threaded stud, screwed into the part it carries; the
stud's thread sets the height.
"""

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cadder.cad import cylinder, sphere
from cadder.component import HandleSet
from cadder.geometry import box
from cadder.handles import Handle, face_handle
from cadder.hardware.model import DOWN, UP, Hardware, axial_handle
from cadder.naming import num

if TYPE_CHECKING:
    from cadder.cad import Solid


@dataclass(frozen=True)
class ConstantForceSpring(Hardware):
    """Constant-force spring: a steel strip coiled on itself that pulls with ``force`` (N) over its
    ``extension`` (mm).

    ``width`` and ``thickness`` of the strip, ``drum_dia`` the drum it is wound on (its own inner
    diameter when relaxed is a little smaller). Origin: the coil's center; it turns about Z,
    centered on z = 0. The strip leaves the coil at +X, tangent to it, paying out along +Y.
    Handles: ``drum`` (reference: the coil's axis, along Z), ``strip`` (where the strip leaves
    the fully wound coil, its normal the direction it pays out, +Y).
    """

    CATEGORY = "spring"

    force: float
    width: float
    thickness: float
    drum_dia: float
    extension: float

    def __post_init__(self) -> None:
        if min(self.force, self.width, self.thickness, self.drum_dia, self.extension) <= 0:
            raise ValueError("constant-force spring: every dimension and the force must be positive")
        if self.drum_dia < 100 * self.thickness:
            # the strip yields on a tighter drum (catalogs ask ~100-120 strip thicknesses)
            raise ValueError(
                f"constant-force spring: a Ø{self.drum_dia:g} drum is too small for a {self.thickness:g} strip"
            )
        super().__post_init__()

    @property
    def spec(self) -> str:
        """Force, strip and drum: "F40 W20 T0.3 D28 L800"."""
        return (
            f"F{num(self.force)} W{num(self.width)} T{self.thickness:g} D{num(self.drum_dia)} L{num(self.extension)}"
        )

    def bom_name(self) -> str:
        return f"Constant Force Spring {self.spec}"

    def bom_description(self) -> str:
        return (
            f"Constant-force spring, {num(self.force)} N over {num(self.extension)} mm, strip "
            f"{num(self.width)} × {self.thickness:g} mm, on a Ø{num(self.drum_dia)} mm drum"
        )

    def ipn_parts(self) -> tuple[str, ...]:
        return ("CFORCE", *self.spec.split())

    @property
    def outer_dia(self) -> float:
        """The coil's diameter, fully wound: the strip's extension (and ~1.5 turns more, that
        stay on the drum) wound in layers on the drum."""
        wound = self.extension + 1.5 * math.pi * self.drum_dia
        return math.sqrt(self.drum_dia**2 + 4 * wound * self.thickness / math.pi)

    def build(self) -> Solid:
        r = self.outer_dia / 2
        w = self.width
        coil = cylinder(r=r, h=w, center=True) - cylinder(d=self.drum_dia, h=w + 2, center=True)
        tail = box(r - self.thickness, 0, -w / 2, r, r, w / 2)
        return (coil | tail).color("SteelBlue")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "drum": Handle(face_handle([0, 0, 0], UP)),
            "strip": Handle(face_handle([self.outer_dia / 2, 0, 0], (0, 1, 0), (0, 0, 1))),
        }


@dataclass(frozen=True)
class RotaryDamper(Hardware):
    """Rotary damper: a viscous damper whose shaft resists turning with ``torque`` (N·m) at its
    rated speed, either way.

    ``body_dia`` × ``body_length``, its shaft ``shaft_dia`` × ``shaft_length`` out of the body's
    top. Origin: the center of the body's bottom (its mounting face), the axis along +Z.
    Handles: ``mount`` (the bottom face, -Z), ``shaft`` (the shaft's end, +Z; size: its diameter).
    """

    CATEGORY = "damper"

    torque: float
    body_dia: float
    body_length: float
    shaft_dia: float
    shaft_length: float

    def __post_init__(self) -> None:
        if min(self.torque, self.body_dia, self.body_length, self.shaft_dia, self.shaft_length) <= 0:
            raise ValueError("rotary damper: every dimension and the torque must be positive")
        if self.shaft_dia >= self.body_dia:
            raise ValueError("rotary damper: the shaft must be thinner than the body")
        super().__post_init__()

    @property
    def spec(self) -> str:
        """Torque and size: "T0.1 D20 L14 S6"."""
        return f"T{num(self.torque)} D{num(self.body_dia)} L{num(self.body_length)} S{num(self.shaft_dia)}"

    def bom_name(self) -> str:
        return f"Rotary Damper {self.spec}"

    def bom_description(self) -> str:
        return (
            f"Rotary damper, {num(self.torque)} N·m, both ways, body Ø{num(self.body_dia)} × "
            f"{num(self.body_length)} mm, Ø{num(self.shaft_dia)} mm shaft"
        )

    def ipn_parts(self) -> tuple[str, ...]:
        return ("ROTARY", *self.spec.split())

    @property
    def length(self) -> float:
        """Overall, the body and its shaft."""
        return self.body_length + self.shaft_length

    def build(self) -> Solid:
        body = cylinder(d=self.body_dia, h=self.body_length)
        shaft = cylinder(d=self.shaft_dia, h=self.shaft_length).translate([0, 0, self.body_length])
        return (body | shaft).color("DimGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "mount": axial_handle(0, DOWN, "face", self.body_dia),
            "shaft": axial_handle(self.length, UP, "shaft", self.shaft_dia),
        }


@dataclass(frozen=True)
class LevelingFoot(Hardware):
    """Levelling foot: a pad that swivels on a ball at the end of a threaded stud.

    ``thread`` (metric, the stud's size), ``stud_length`` from the ball, ``base_dia`` its pad,
    ``base_height`` from the floor to the stud's root (the ball's top), ``rating`` its static
    load (N). Origin: the center of the pad's bottom (the floor), the stud along +Z. Handles:
    ``floor`` (the pad's bottom, -Z), ``stud`` (the stud's root, +Z; size: the thread).
    """

    CATEGORY = "foot"

    thread: float
    stud_length: float
    base_dia: float
    base_height: float
    rating: float

    def __post_init__(self) -> None:
        if min(self.thread, self.stud_length, self.base_dia, self.base_height, self.rating) <= 0:
            raise ValueError("levelling foot: every dimension and the rating must be positive")
        if self.base_dia <= self.thread or self.base_height <= self.thread / 2:
            raise ValueError("levelling foot: the pad must be wider than the stud and hold its ball")
        super().__post_init__()

    @property
    def spec(self) -> str:
        """Thread, stud and pad: "M8x25 D24 H18"."""
        return f"M{num(self.thread)}x{num(self.stud_length)} D{num(self.base_dia)} H{num(self.base_height)}"

    def bom_name(self) -> str:
        return f"Levelling Foot {self.spec}"

    def bom_description(self) -> str:
        return (
            f"Levelling foot, swivelling, M{num(self.thread)} × {num(self.stud_length)} mm stud, "
            f"Ø{num(self.base_dia)} mm non-slip pad, {num(self.base_height)} mm to the stud, "
            f"static load ≥ {num(self.rating)} N"
        )

    def ipn_parts(self) -> tuple[str, ...]:
        return ("LEVEL", *self.spec.split())

    def build(self) -> Solid:
        pad_top = self.base_height * 0.4
        ball_r = min(self.thread * 0.8, (self.base_height - pad_top) / 2)
        center = self.base_height - ball_r
        pad = cylinder(d=self.base_dia, h=pad_top)
        cup = cylinder(d=self.base_dia * 0.8, h=center - pad_top + 0.01).translate([0, 0, pad_top - 0.01])
        ball = sphere(r=ball_r).translate([0, 0, center])
        stud = cylinder(d=self.thread, h=self.stud_length).translate([0, 0, self.base_height - 0.01])
        # The stud touches the ball only at its top, and a faceted ball's top lies lower than its radius
        # says, so a thin pin through the ball into the stud ties them together (it is inside both).
        pin_top = self.base_height + min(1.0, self.stud_length / 2)
        pin = cylinder(d=self.thread / 10, h=pin_top - center).translate([0, 0, center])
        return (pad | cup | ball | stud | pin).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "floor": axial_handle(0, DOWN, "face", self.base_dia),
            "stud": axial_handle(self.base_height, UP, "thread", self.thread),
        }
