"""Ball and linear bearings. Dimensions in mm."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cylinder

from cadder.component import HandleSet
from cadder.hardware.model import Hardware, end_faces
from cadder.naming import num, slug

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class Bearing(Hardware):
    """Bearing: bore, outer diameter, width (length for linear bearings).

    Origin: center of one face, axis +Z. Handles: ``bottom``, ``top`` (size: the bore).
    """

    CATEGORY = "bearing"

    bore: float
    outer_dia: float
    width: float
    code: str = ""  #: designation ("608")

    @property
    def spec(self) -> str:
        """The code, or the bore, outer diameter and width: "608", "4x13x5"."""
        return self.code or f"{num(self.bore)}x{num(self.outer_dia)}x{num(self.width)}"

    def bom_name(self) -> str:
        return f"Bearing {self.spec}"

    def bom_description(self) -> str:
        return (
            f"Ball bearing {self.spec}: {num(self.bore)} mm bore, {num(self.outer_dia)} mm outer diameter, "
            f"{num(self.width)} mm wide"
        )

    def ipn_parts(self) -> tuple[str, ...]:
        return (slug(self.spec),)

    def build(self) -> Solid:
        body = cylinder(d=self.outer_dia, h=self.width, fn=48)
        bore = cylinder(d=self.bore, h=self.width + 2, fn=32).translate([0, 0, -1])
        return (body - bore).color("LightSteelBlue")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(self.width, "bearing_face", self.bore)


B608 = Bearing(8, 22, 7, "608")
B625 = Bearing(5, 16, 5, "625")
B623 = Bearing(3, 10, 4, "623")
LM6UU = Bearing(6, 12, 19, "LM6UU")
LM8UU = Bearing(8, 15, 24, "LM8UU")
LM10UU = Bearing(10, 19, 29, "LM10UU")
