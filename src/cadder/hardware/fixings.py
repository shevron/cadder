"""Simple fixings of furniture and frames: angle brackets and screw-on feet. Dimensions in mm."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cadder.cad import cube, cylinder
from cadder.component import HandleSet
from cadder.handles import Handle, face_handle
from cadder.hardware.model import UP, Hardware, end_faces
from cadder.naming import num

if TYPE_CHECKING:
    from cadder.cad import Solid


@dataclass(frozen=True)
class CornerBracket(Hardware):
    """Steel angle bracket for an inside corner. Origin: the corner, at the bracket's lower edge; the
    legs run along +X and +Y, the width up +Z. Its screw holes are not modeled. Handles: ``x_leg``,
    ``y_leg`` (the faces against the corner's sides)."""

    CATEGORY = "bracket"

    leg: float = 40
    width: float = 30
    thickness: float = 3

    def bom_name(self) -> str:
        return f"Angle Bracket {num(self.leg)}x{num(self.leg)}x{num(self.width)}x{num(self.thickness)}"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("ANGLE", f"{num(self.leg)}x{num(self.width)}x{num(self.thickness)}")

    def build(self) -> Solid:
        along_x = cube([self.leg, self.thickness, self.width])
        return (along_x | cube([self.thickness, self.leg, self.width])).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "x_leg": Handle(face_handle([0, 0, 0], (0, -1, 0), UP), "face"),
            "y_leg": Handle(face_handle([0, 0, 0], (-1, 0, 0), UP), "face"),
        }


@dataclass(frozen=True)
class FurnitureFoot(Hardware):
    """Screw-on plastic furniture foot. Origin: center of its underside. Handles: ``bottom``
    (the floor), ``top`` (against the furniture)."""

    CATEGORY = "foot"

    dia: float
    height: float

    def bom_name(self) -> str:
        return f"Furniture Foot D{num(self.dia)}x{num(self.height)}"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("GLIDE", f"D{num(self.dia)}x{num(self.height)}")

    def build(self) -> Solid:
        return cylinder(d=self.dia, h=self.height).color("DimGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(self.height, "face", self.dia)
