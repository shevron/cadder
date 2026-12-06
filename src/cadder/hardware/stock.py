"""Metal stock cut to length: rectangular and round tube, angle and flat bar. Dimensions in mm.

Each section is a 2D profile (``*_section``) and a :class:`~cadder.hardware.model.Hardware`
class for a plain piece cut to length: a cut part (:attr:`~cadder.part.PartKind.CUT`), on the cut
list with its section, material (``material="S235"``, optional) and length. A project that
drills, notches or welds stock into a part of its own builds that part from the section
(:func:`along_x`) and its own cuts, as a ``Part(kind=PartKind.CUT, stock=tube.section())``.

Model frame of every piece: it runs along +X from x = 0 to ``length``. Tubes and flat bar are
centered on the X axis, ``width`` along Y and ``height`` (or ``thickness``) along Z; an angle's
heel (the outside corner) is on the X axis, its legs along +Y and +Z. Corner radii are not
modeled: the sections are sharp-cornered, which overstates the area of a rolled section by a few
percent.

Handles: ``start`` (-X) and ``end`` (+X), on the end faces, x along +Y. They are reference
handles (no kind: the axis of a tube has no material on it), so they connect to anything.
"""

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pythonscad import circle, linear_extrude, square

from cadder.component import HandleSet
from cadder.handles import Handle, face_handle
from cadder.hardware.model import Hardware
from cadder.naming import ascii_name, num_up, slug
from cadder.part import CutPiece, PartKind

if TYPE_CHECKING:
    from pythonscad import Solid

#: Facets of round tube.
ROUND_FN = 48


def rect_tube_section(width: float, height: float, wall: float) -> Solid:
    """A rectangular tube's section, centered: ``width`` along X, ``height`` along Y."""
    return square([width, height], center=True) - square([width - 2 * wall, height - 2 * wall], center=True)


def round_tube_section(outer_dia: float, wall: float) -> Solid:
    """A round tube's section, centered."""
    return circle(d=outer_dia, fn=ROUND_FN) - circle(d=outer_dia - 2 * wall, fn=ROUND_FN)


def angle_section(leg_x: float, leg_y: float, thickness: float) -> Solid:
    """An angle's section: the heel at the origin, legs along +X and +Y."""
    return square([leg_x, thickness]) | square([thickness, leg_y])


def flat_bar_section(width: float, thickness: float) -> Solid:
    """A flat bar's section, centered: ``width`` along X, ``thickness`` along Y."""
    return square([width, thickness], center=True)


def along_x(section: Solid, length: float) -> Solid:
    """A section extruded along +X from x = 0 to ``length``: the section's X becomes Y and its Y
    becomes Z (the model frame of the pieces in this module)."""
    return linear_extrude(section, height=length).rotate([90, 0, 90])


def _end_handles(length: float) -> dict[str, HandleSet]:
    return {
        "start": Handle(face_handle([0, 0, 0], (-1, 0, 0), (0, 1, 0))),
        "end": Handle(face_handle([length, 0, 0], (1, 0, 0), (0, 1, 0))),
    }


@dataclass(frozen=True)
class Stock(Hardware):
    """A piece of stock cut to length (a base for the sections below)."""

    CATEGORY = "stock"

    kind: PartKind = field(default=PartKind.CUT, init=False)
    material: str = field(default="", kw_only=True)  #: its name on the cut list ("S235", "6060-T6")

    def section(self) -> str:
        """What the piece is cut from: "Square tube 40×40×2 S235"."""
        name = self.section_designation()
        return f"{name} {self.material}" if self.material else name

    def section_designation(self) -> str:
        """The section without its material: "Square tube 40×40×2"."""
        raise NotImplementedError

    def bom_name(self) -> str:
        return f"{ascii_name(self.section())} L{num_up(self.length_mm)}"

    def bom_description(self) -> str:
        return f"{self.section()}, cut to {num_up(self.length_mm)} mm"

    def ipn_parts(self) -> tuple[str, ...]:
        return (slug(self.section_designation()), slug(self.material), f"L{num_up(self.length_mm)}")

    def cut_piece(self) -> CutPiece:
        """Its cut list entry, from its fields."""
        return CutPiece(self.section_designation(), self.material, self.length_mm)

    @property
    def area(self) -> float:
        """Section area (mm²)."""
        raise NotImplementedError

    @property
    def length_mm(self) -> float:
        """Length of the piece."""
        raise NotImplementedError

    def mass_kg(self, density_g_cm3: float) -> float:
        """Mass of the piece in a material of ``density_g_cm3``."""
        return self.area * self.length_mm * density_g_cm3 * 1e-6


@dataclass(frozen=True)
class RectTube(Stock):
    """Rectangular (or square) hollow section cut to length: width (Y), height (Z), wall.

    Centered on the X axis, from x = 0 to ``length``. Handles: ``start``, ``end``.
    """

    width: float
    height: float
    wall: float
    length: float

    def __post_init__(self) -> None:
        if not 0 < 2 * self.wall < min(self.width, self.height):
            raise ValueError(f"tube {self.width:g}×{self.height:g}: wall {self.wall:g} doesn't fit")
        super().__post_init__()

    def section_designation(self) -> str:
        shape = "Square" if self.width == self.height else "Rectangular"
        return f"{shape} tube {self.width:g}×{self.height:g}×{self.wall:g}"

    @property
    def area(self) -> float:
        return self.width * self.height - (self.width - 2 * self.wall) * (self.height - 2 * self.wall)

    @property
    def length_mm(self) -> float:
        return self.length

    def build(self) -> Solid:
        return along_x(rect_tube_section(self.width, self.height, self.wall), self.length).color("SlateGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return _end_handles(self.length)


@dataclass(frozen=True)
class RoundTube(Stock):
    """Round tube cut to length: outer diameter, wall.

    Centered on the X axis, from x = 0 to ``length``. Handles: ``start``, ``end``.
    """

    outer_dia: float
    wall: float
    length: float

    def __post_init__(self) -> None:
        if not 0 < 2 * self.wall < self.outer_dia:
            raise ValueError(f"tube Ø{self.outer_dia:g}: wall {self.wall:g} doesn't fit")
        super().__post_init__()

    def section_designation(self) -> str:
        return f"Round tube Ø{self.outer_dia:g}×{self.wall:g}"

    @property
    def area(self) -> float:
        inner = self.outer_dia - 2 * self.wall
        return math.pi / 4 * (self.outer_dia**2 - inner**2)

    @property
    def length_mm(self) -> float:
        return self.length

    def build(self) -> Solid:
        return along_x(round_tube_section(self.outer_dia, self.wall), self.length).color("SlateGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return _end_handles(self.length)


@dataclass(frozen=True)
class AngleBar(Stock):
    """Angle (L section) cut to length: leg along Y, leg along Z, thickness.

    The heel on the X axis, from x = 0 to ``length``; legs along +Y and +Z. Handles: ``start``,
    ``end`` (on the heel).
    """

    leg_y: float
    leg_z: float
    thickness: float
    length: float

    def __post_init__(self) -> None:
        if not 0 < self.thickness < min(self.leg_y, self.leg_z):
            raise ValueError(f"angle {self.leg_y:g}×{self.leg_z:g}: thickness {self.thickness:g} doesn't fit")
        super().__post_init__()

    def section_designation(self) -> str:
        return f"Angle {self.leg_y:g}×{self.leg_z:g}×{self.thickness:g}"

    @property
    def area(self) -> float:
        return (self.leg_y + self.leg_z - self.thickness) * self.thickness

    @property
    def length_mm(self) -> float:
        return self.length

    def build(self) -> Solid:
        return along_x(angle_section(self.leg_y, self.leg_z, self.thickness), self.length).color("SlateGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return _end_handles(self.length)


@dataclass(frozen=True)
class FlatBar(Stock):
    """Flat bar cut to length: width (Y), thickness (Z).

    Centered on the X axis, from x = 0 to ``length``. Handles: ``start``, ``end``.
    """

    width: float
    thickness: float
    length: float

    def section_designation(self) -> str:
        return f"Flat bar {self.width:g}×{self.thickness:g}"

    @property
    def area(self) -> float:
        return self.width * self.thickness

    @property
    def length_mm(self) -> float:
        return self.length

    def build(self) -> Solid:
        return along_x(flat_bar_section(self.width, self.thickness), self.length).color("SlateGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return _end_handles(self.length)
