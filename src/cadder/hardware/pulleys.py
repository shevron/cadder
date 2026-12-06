"""Rope pulleys. Dimensions in mm.

:class:`SwivelPulley`: a sheave in a block that turns about its mounting axis, so the sheave
lines up with a rope that comes in from a changing direction (a lifting cable to a swinging
door). The rope leaves along the swivel axis, away from the mount, offset by the sheave's radius.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cylinder

from cadder.component import HandleSet
from cadder.geometry import box
from cadder.handles import Handle, face_handle
from cadder.hardware.model import UP, Hardware
from cadder.naming import num

if TYPE_CHECKING:
    from pythonscad import Solid

#: Facets of the round parts.
PULLEY_FN = 32


@dataclass(frozen=True)
class SwivelPulley(Hardware):
    """Swivel pulley for wire rope: a sheave in a block that turns about its mount's axis.

    ``sheave_dia`` (over the rim), ``rope_dia`` (the groove's), ``length`` from the mount face to
    the sheave's center. Origin: the center of the mount face, the swivel axis along -Z (the
    block hangs from z = 0 down to the sheave); the sheave turns about X, in the YZ plane.
    Handles: ``mount`` (the mount face, +Z), ``sheave`` (reference: the sheave's center, z along
    its axle).
    """

    CATEGORY = "pulley"

    sheave_dia: float
    rope_dia: float
    length: float

    def __post_init__(self) -> None:
        if not 0 < 4 * self.rope_dia <= self.sheave_dia:
            raise ValueError(f"swivel pulley: a Ø{self.sheave_dia:g} sheave is too small for {self.rope_dia:g} rope")
        if self.length <= self.sheave_dia / 2:
            raise ValueError("swivel pulley: the sheave must hang below its mount")
        super().__post_init__()

    def bom_name(self) -> str:
        return f"Swivel Pulley D{num(self.sheave_dia)} R{num(self.rope_dia)} L{num(self.length)}"

    def bom_description(self) -> str:
        return (
            f"Swivel pulley, {num(self.sheave_dia)} mm sheave for {num(self.rope_dia)} mm rope, "
            f"{num(self.length)} mm to the sheave"
        )

    def ipn_parts(self) -> tuple[str, ...]:
        return ("SWIVEL", f"D{num(self.sheave_dia)}", f"R{num(self.rope_dia)}", f"L{num(self.length)}")

    @property
    def width(self) -> float:
        """The sheave's width: its groove and two flanges."""
        return 2.5 * self.rope_dia

    def build(self) -> Solid:
        radius, width = self.sheave_dia / 2, self.width
        sheave = cylinder(d=self.sheave_dia, h=width, center=True, fn=PULLEY_FN).rotate([0, 90, 0])
        sheave = sheave.translate([0, 0, -self.length])
        cheek = 2.0
        cheeks = [
            box(x0, -radius * 0.6, -self.length - radius * 0.6, x0 + cheek, radius * 0.6, -self.length + radius)
            for x0 in (-width / 2 - cheek, width / 2)
        ]
        yoke = box(
            -width / 2 - cheek,
            -radius * 0.6,
            -self.length + radius,
            width / 2 + cheek,
            radius * 0.6,
            -self.length + radius + cheek,
        )
        shank = cylinder(d=self.rope_dia * 2, h=self.length - radius - cheek, fn=PULLEY_FN).translate(
            [0, 0, -self.length + radius + cheek]
        )
        mount = cylinder(d=self.rope_dia * 4, h=cheek, fn=PULLEY_FN).translate([0, 0, -cheek])
        return (sheave | cheeks[0] | cheeks[1] | yoke | shank | mount).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "mount": Handle(face_handle([0, 0, 0], UP), "face"),
            "sheave": Handle(face_handle([0, 0, -self.length], (1, 0, 0), (0, 1, 0))),
        }
