"""GT2 belt, 20T pulleys and toothed idlers. Dimensions in mm.

Pulleys and idlers from different 3D-printer vendors differ a little; these are typical
values, to be checked against the parts in hand.
"""

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cube, cylinder

from cadder.component import HandleSet
from cadder.handles import Handle, face_handle
from cadder.hardware.model import DOWN, UP, Hardware, axial_handle, end_faces
from cadder.naming import num, num_up

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class Gt2BeltSpec:
    """GT2 belt dimensions."""

    pitch: float = 2
    width: float = 6  #: the common 3D-printer width
    thickness: float = 1.38  #: total
    tooth_height: float = 0.75

    @property
    def pitch_line_from_back(self) -> float:
        """The pitch line lies 0.254 mm from the tooth roots, inside the belt back (≈ 0.38)."""
        return (self.thickness - self.tooth_height) - 0.254


GT2_SPEC = Gt2BeltSpec()


@dataclass(frozen=True)
class PulleySpec:
    """20T drive pulley (5 mm bore, grub screws)."""

    teeth: int = 20
    flange_dia: float = 16  #: ASSUMED
    length: float = 16  #: overall. ASSUMED
    hub_dia: float = 16  #: ASSUMED
    hub_length: float = 7  #: ASSUMED
    bore: float = 5

    @property
    def pitch_dia(self) -> float:
        """Pitch diameter (12.73)."""
        return self.teeth * GT2_SPEC.pitch / math.pi

    @property
    def outer_dia(self) -> float:
        """Tooth tips (≈ 12.22)."""
        return self.pitch_dia - 0.51

    @property
    def belt_z(self) -> float:
        """Belt center above the hub's motor-side face."""
        return self.hub_length + 1 + (self.length - self.hub_length - 2) / 2


@dataclass(frozen=True)
class IdlerSpec:
    """Toothed 20T idler with a bearing inside."""

    teeth: int = 20  #: ASSUMED
    bore: float = 5  #: ASSUMED
    flange_dia: float = 18  #: ASSUMED
    width: float = 8.5  #: overall, incl. flanges. ASSUMED

    @property
    def pitch_dia(self) -> float:
        """Pitch diameter."""
        return self.teeth * GT2_SPEC.pitch / math.pi


PULLEY_SPEC = PulleySpec()
IDLER_SPEC = IdlerSpec()


def steps_per_mm(
    full_steps: int = 200, microsteps: int = 16, teeth: int = PULLEY_SPEC.teeth, pitch: float = GT2_SPEC.pitch
) -> float:
    """Stepper steps per mm of belt travel: a motor of ``full_steps`` per turn (200: 1.8°) at
    ``microsteps``, driving a belt of ``pitch`` through a pulley of ``teeth``."""
    return full_steps * microsteps / (teeth * pitch)


@dataclass(frozen=True)
class Gt2Pulley(Hardware):
    """20T pulley. Origin: center of the hub's bottom face (motor side); axis +Z.

    The belt runs over z in ``[hub_length + 1, hub_length + 1 + belt width]``. Handles:
    ``bottom`` (the hub's face, onto a shaft), ``top``.
    """

    CATEGORY = "belt"

    def bom_name(self) -> str:
        return f"GT2 Pulley {PULLEY_SPEC.teeth}T B{num(PULLEY_SPEC.bore)}"

    def bom_description(self) -> str:
        return f"GT2 timing pulley, {PULLEY_SPEC.teeth} teeth, {num(PULLEY_SPEC.bore)} mm bore"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("GT2", "PLY", f"{PULLEY_SPEC.teeth}T", f"B{num(PULLEY_SPEC.bore)}")

    def build(self) -> Solid:
        spec = PULLEY_SPEC
        body = (
            cylinder(d=spec.hub_dia, h=spec.hub_length, fn=32)
            | cylinder(d=spec.flange_dia, h=1, fn=32).translate([0, 0, spec.hub_length])
            | cylinder(d=spec.outer_dia, h=spec.length - spec.hub_length, fn=40).translate([0, 0, spec.hub_length])
            | cylinder(d=spec.flange_dia, h=1, fn=32).translate([0, 0, spec.length - 1])
        )
        bore = cylinder(d=spec.bore, h=spec.length + 2, fn=20).translate([0, 0, -1])
        return (body - bore).color("Gold")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(PULLEY_SPEC.length, "bore", PULLEY_SPEC.bore)


@dataclass(frozen=True)
class Gt2Idler(Hardware):
    """Toothed idler. Origin: center, axis Z, symmetric about z = 0. Handles: ``bottom``,
    ``top`` (the flanges' faces)."""

    CATEGORY = "belt"

    def bom_name(self) -> str:
        return f"GT2 Idler {IDLER_SPEC.teeth}T B{num(IDLER_SPEC.bore)}"

    def bom_description(self) -> str:
        return f"GT2 toothed idler, {IDLER_SPEC.teeth} teeth, {num(IDLER_SPEC.bore)} mm bore"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("GT2", "IDL", f"{IDLER_SPEC.teeth}T", f"B{num(IDLER_SPEC.bore)}")

    def build(self) -> Solid:
        body = cylinder(d=IDLER_SPEC.pitch_dia - 0.5, h=IDLER_SPEC.width, center=True, fn=40)
        for sz in (-1, 1):
            body |= cylinder(d=IDLER_SPEC.flange_dia, h=1, center=True, fn=40).translate(
                [0, 0, sz * (IDLER_SPEC.width / 2 - 0.5)]
            )
        bore = cylinder(d=IDLER_SPEC.bore, h=IDLER_SPEC.width + 2, center=True, fn=20)
        return (body - bore).color("Gold")

    def standard_handles(self) -> dict[str, HandleSet]:
        half = IDLER_SPEC.width / 2
        return {
            "bottom": axial_handle(-half, DOWN, "bearing_face", IDLER_SPEC.bore),
            "top": axial_handle(half, UP, "bearing_face", IDLER_SPEC.bore),
        }


@dataclass(frozen=True)
class Gt2Belt(Hardware):
    """Straight belt run. Origin: start, running +X; width along Z, teeth at y = 0.

    Handles: ``start``, ``end`` (the cut ends, on the teeth at mid-width; x toward the back).
    """

    CATEGORY = "belt"

    length: float

    def bom_name(self) -> str:
        return f"GT2 Belt {num(GT2_SPEC.width)}mm L{num_up(self.length)}"

    def bom_description(self) -> str:
        return f"GT2 timing belt, {num(GT2_SPEC.width)} mm wide, cut to {num_up(self.length)} mm"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("GT2", f"W{num(GT2_SPEC.width)}", f"L{num_up(self.length)}")

    def build(self) -> Solid:
        return cube([self.length, GT2_SPEC.thickness, GT2_SPEC.width]).color("#111")

    def standard_handles(self) -> dict[str, HandleSet]:
        mid = GT2_SPEC.width / 2
        return {
            "start": Handle(face_handle([0, 0, mid], (-1, 0, 0), (0, 1, 0)), "belt_end", GT2_SPEC.width),
            "end": Handle(face_handle([self.length, 0, mid], (1, 0, 0), (0, 1, 0)), "belt_end", GT2_SPEC.width),
        }
