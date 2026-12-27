"""Metric fasteners: socket head and countersunk screws, hex bolts and nuts, washers, wood and
V-slot T-nuts. Dimensions in mm.

A constructor takes the fastener's own dimensions, so it can make any: ``HexNut(7, 11, 5.5)``. A
class method per standard takes them from its table: ``HexNut.iso4032(4)``,
``SocketHeadScrew.din7984(5, 25)``. The tables (:data:`ISO_4032`...) are by thread size, and a row
has the constructor's arguments in their order. ``dataclasses.replace`` changes any other field of the
result, such as its ``bom``.

A bolt's length is chosen from those that are sold: ``HexBolt.iso4017(8, stock_length(37.5))`` is
M8x40 (:func:`through_nut_length` for a bolt with a nut).

A screw's ``seat`` handle is where it meets the hole's handle (the underside of a cap screw's
head), its z axis down the shank. A countersunk screw's head is flush with the surface instead:
its ``head`` handle mates with ``aligned=True``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, NamedTuple, Self

from cadder.cad import cube, cylinder
from cadder.component import HandleSet
from cadder.geometry import cos_deg
from cadder.hardware.model import DOWN, UP, Hardware, axial_handle, end_faces
from cadder.naming import join, num, slug

if TYPE_CHECKING:
    from cadder.cad import Solid


# --- dimensions by standard and thread size -----------------------------------


class NutSize(NamedTuple):
    """A hex nut's dimensions."""

    across_flats: float
    height: float


class SocketHeadSize(NamedTuple):
    """A socket head cap screw's head."""

    head_dia: float
    head_height: float
    key: float  #: hex key size (across flats)


class HexHeadSize(NamedTuple):
    """A hex bolt's head."""

    across_flats: float
    head_height: float


class WasherSize(NamedTuple):
    """A washer's dimensions."""

    inner_dia: float
    outer_dia: float
    thickness: float


#: hex nuts. M3 is as measured, within the standard's limits (nominal: 5.5 and 2.4): printed nut
#: slots are tuned to it (:class:`cadder.printing.Tolerances`)
ISO_4032: dict[float, NutSize] = {
    2: NutSize(4, 1.6),
    2.5: NutSize(5, 2),
    3: NutSize(5.4, 2.25),
    4: NutSize(7, 3.2),
    5: NutSize(8, 4.7),
    6: NutSize(10, 5.2),
    8: NutSize(13, 6.8),
    10: NutSize(16, 8.4),
    12: NutSize(18, 10.8),
    16: NutSize(24, 14.8),
    20: NutSize(30, 18),
}

#: socket head cap screws
ISO_4762: dict[float, SocketHeadSize] = {
    2: SocketHeadSize(3.8, 2, 1.5),
    2.5: SocketHeadSize(4.5, 2.5, 2),
    3: SocketHeadSize(5.5, 3, 2.5),
    4: SocketHeadSize(7, 4, 3),
    5: SocketHeadSize(8.5, 5, 4),
    6: SocketHeadSize(10, 6, 5),
    8: SocketHeadSize(13, 8, 6),
    10: SocketHeadSize(16, 10, 8),
    12: SocketHeadSize(18, 12, 10),
    16: SocketHeadSize(24, 16, 14),
    20: SocketHeadSize(30, 20, 17),
}

#: low-head cap screws: ISO 4762's head diameter on a lower head, with a smaller hex key
DIN_7984: dict[float, SocketHeadSize] = {
    3: SocketHeadSize(5.5, 2, 2),
    4: SocketHeadSize(7, 2.8, 2.5),
    5: SocketHeadSize(8.5, 3.5, 3),
    6: SocketHeadSize(10, 4, 4),
    8: SocketHeadSize(13, 5, 5),
    10: SocketHeadSize(16, 6, 7),
    12: SocketHeadSize(18, 7, 8),
    16: SocketHeadSize(24, 9, 12),
    20: SocketHeadSize(30, 11, 14),
}

#: hex head bolts, fully threaded
ISO_4017: dict[float, HexHeadSize] = {
    2: HexHeadSize(4, 1.4),
    2.5: HexHeadSize(5, 1.7),
    3: HexHeadSize(5.5, 2),
    4: HexHeadSize(7, 2.8),
    5: HexHeadSize(8, 3.5),
    6: HexHeadSize(10, 4),
    8: HexHeadSize(13, 5.3),
    10: HexHeadSize(16, 6.4),
    12: HexHeadSize(18, 7.5),
    16: HexHeadSize(24, 10),
    20: HexHeadSize(30, 12.5),
}

#: flat washers
ISO_7089: dict[float, WasherSize] = {
    2: WasherSize(2.2, 5, 0.3),
    2.5: WasherSize(2.7, 6, 0.5),
    3: WasherSize(3.2, 7, 0.5),
    4: WasherSize(4.3, 9, 0.8),
    5: WasherSize(5.3, 10, 1),
    6: WasherSize(6.4, 12, 1.6),
    8: WasherSize(8.4, 16, 1.6),
    10: WasherSize(10.5, 20, 2),
    12: WasherSize(13, 24, 2.5),
    16: WasherSize(17, 30, 3),
    20: WasherSize(21, 37, 3),
}

#: large washers, for wood
ISO_7093: dict[float, WasherSize] = {
    3: WasherSize(3.2, 9, 0.8),
    4: WasherSize(4.3, 12, 1),
    5: WasherSize(5.3, 15, 1),
    6: WasherSize(6.4, 18, 1.6),
    8: WasherSize(8.4, 24, 2),
    10: WasherSize(10.5, 30, 2.5),
    12: WasherSize(13, 37, 3),
    16: WasherSize(17, 50, 3),
    20: WasherSize(21, 60, 4),
}

#: the coarse thread's pitch
COARSE_PITCH: dict[float, float] = {
    2: 0.4,
    2.5: 0.45,
    3: 0.5,
    4: 0.7,
    5: 0.8,
    6: 1,
    8: 1.25,
    10: 1.5,
    12: 1.75,
    16: 2,
    20: 2.5,
}


def by_size[Row](table: Mapping[float, Row], size: float, standard: str) -> Row:
    """The row of ``standard``'s ``table`` for thread size ``size``; a :class:`ValueError` that
    names the known sizes if there is none."""
    try:
        return table[size]
    except KeyError:
        raise ValueError(f"No {standard} data for M{size:g}; known: {sorted(table)}") from None


#: what a ``grade`` says in a description: strength class of steel, or stainless steel
GRADES: dict[str, str] = {
    "A2": "A2 stainless steel",
    "A4": "A4 stainless steel",
    "4.8": "grade 4.8 steel",
    "8.8": "grade 8.8 steel",
    "10.9": "grade 10.9 steel",
    "12.9": "grade 12.9 steel",
}


def grade_text(grade: str) -> str:
    """A ``grade`` as a description says it ("" if unspecified)."""
    return GRADES.get(grade, grade)


#: the usual stock lengths of metric screws and bolts (the preferred series of ISO 888, without
#: the lengths few shops carry)
STOCK_LENGTHS: tuple[float, ...] = (
    *(4, 5, 6, 8, 10, 12, 16),
    *range(20, 75, 5),
    *range(80, 170, 10),
    *(180, 200),
)


def stock_length(minimum: float, maximum: float | None = None) -> float:
    """The shortest stock length of at least ``minimum``; a :class:`ValueError` if there is none, or
    if it is over ``maximum`` (where a longer bolt would stick out or bottom out)."""
    length = next((length for length in STOCK_LENGTHS if length >= minimum - 1e-6), None)
    if length is None:
        raise ValueError(f"No stock length of {num(minimum)} mm or more (the longest is {STOCK_LENGTHS[-1]:g})")
    if maximum is not None and length > maximum + 1e-6:
        raise ValueError(f"No stock length from {num(minimum)} to {num(maximum)} mm (the next is {num(length)})")
    return length


def through_nut_length(size: float, grip: float, threads: float = 1) -> float:
    """The least length of a bolt that goes through ``grip`` (all that is clamped, washers included)
    into an ISO 4032 hex nut: the nut's height and ``threads`` full threads past it (one is the usual
    minimum)."""
    nut_height = by_size(ISO_4032, size, "ISO 4032").height
    return grip + nut_height + threads * by_size(COARSE_PITCH, size, "coarse thread")


# --- parts (models for fit checks and visuals only) ---------------------------


class FastenerType(NamedTuple):
    """What a kind of fastener is called in a bill of materials."""

    name: str  #: "SHCS"
    description: str  #: "socket-head cap screw"
    code: str  #: the IPN's segment


@dataclass(frozen=True)
class StandardFastener(Hardware):
    """A fastener that may follow a standard. One that does is named by it ("ISO 4032 Hex Nut M4");
    any other by its dimensions ("Hex Nut M7 AF11 H5.5")."""

    CATEGORY = "fastener"
    TYPE: ClassVar[FastenerType]
    #: the standards that have their own name for the type
    STANDARD_TYPES: ClassVar[Mapping[str, FastenerType]] = {}

    size: float  #: nominal thread diameter
    standard: str = field(default="", kw_only=True)  #: "ISO 4032": "" for dimensions of its own
    grade: str = field(default="", kw_only=True)  #: "A2", "12.9"...: "" leaves the material out

    @property
    def spec(self) -> str:
        """The thread, and a screw's length: "M5x16"."""
        return f"M{num(self.size)}"

    def dimensions(self) -> tuple[str, ...]:
        """The other dimensions, which a standard would give: ("AF7", "H3.2")."""
        raise NotImplementedError

    def _type(self) -> FastenerType:
        return self.STANDARD_TYPES.get(self.standard, self.TYPE)

    def _own_dimensions(self) -> tuple[str, ...]:
        return () if self.standard else self.dimensions()

    def bom_name(self) -> str:
        return join(self.standard, self._type().name, self.spec, *self._own_dimensions(), self.grade)

    def bom_description(self) -> str:
        what = join(self.standard, self._type().description)
        size = f"{self.spec} mm" if "x" in self.spec else self.spec
        return join(what[0].upper() + what[1:], size, *self._own_dimensions(), grade_text(self.grade), sep=", ")

    def ipn_parts(self) -> tuple[str, ...]:
        standard = slug(self.standard).replace("-", "")
        return (self._type().code, standard, self.spec, *self._own_dimensions(), self.grade)


@dataclass(frozen=True)
class SocketHeadScrew(StandardFastener):
    """Socket head cap screw: any, or by :meth:`iso4762` or :meth:`din7984` (low head).

    Origin: center of the underside of the head; shank points down -Z. Handles: ``seat`` (under
    the head), ``tip`` (end of the shank).
    """

    TYPE = FastenerType("SHCS", "socket-head cap screw", "SHCS")
    STANDARD_TYPES: ClassVar = {"DIN 7984": FastenerType("LHCS", "low-head cap screw", "LHCS")}

    length: float
    head_dia: float
    head_height: float
    key: float  #: hex key size (across flats); not modeled

    @classmethod
    def iso4762(cls, size: float, length: float, grade: str = "") -> Self:
        """The standard socket head cap screw."""
        return cls(size, length, *by_size(ISO_4762, size, "ISO 4762"), standard="ISO 4762", grade=grade)

    @classmethod
    def din7984(cls, size: float, length: float, grade: str = "") -> Self:
        """The low-head cap screw."""
        return cls(size, length, *by_size(DIN_7984, size, "DIN 7984"), standard="DIN 7984", grade=grade)

    @property
    def spec(self) -> str:
        """The thread and length: "M5x16"."""
        return f"M{num(self.size)}x{num(self.length)}"

    def dimensions(self) -> tuple[str, ...]:
        return f"HD{num(self.head_dia)}", f"HH{num(self.head_height)}", f"K{num(self.key)}"

    def build(self) -> Solid:
        head = cylinder(d=self.head_dia, h=self.head_height)
        shank = cylinder(d=self.size, h=self.length).translate([0, 0, -self.length])
        return (head | shank).color("DimGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "seat": axial_handle(0, DOWN, "screw_seat", self.size),
            "tip": axial_handle(-self.length, DOWN, "screw_tip", self.size),
        }


@dataclass(frozen=True)
class CountersunkScrew(Hardware):
    """Countersunk (90°) screw. Origin: center of the head's top face; shank points down -Z.

    Handles: ``head`` (the head's top face; it mates with a countersink's entrance handle with
    ``aligned=True``, flush with the surface), ``tip``.
    """

    CATEGORY = "fastener"

    size: float
    length: float
    head_dia: float
    grade: str = ""

    @property
    def spec(self) -> str:
        """The thread and length: "M5x30"."""
        return f"M{num(self.size)}x{num(self.length)}"

    def bom_name(self) -> str:
        return join("Countersunk Screw", self.spec, self.grade)

    def bom_description(self) -> str:
        return join(
            "Countersunk (90°) screw",
            f"{self.spec} mm",
            f"head Ø{num(self.head_dia)} mm",
            grade_text(self.grade),
            sep=", ",
        )

    def ipn_parts(self) -> tuple[str, ...]:
        return ("CSK", self.spec, self.grade)

    def build(self) -> Solid:
        head_height = (self.head_dia - self.size) / 2
        head = cylinder(d1=self.size, d2=self.head_dia, h=head_height).translate([0, 0, -head_height])
        shank = cylinder(d=self.size, h=self.length - head_height + 0.01).translate([0, 0, -self.length])
        return (head | shank).color("DimGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "head": axial_handle(0, UP, "countersunk_seat", self.size),
            "tip": axial_handle(-self.length, DOWN, "screw_tip", self.size),
        }


@dataclass(frozen=True)
class HexBolt(StandardFastener):
    """Hex head bolt, fully threaded: any, or by :meth:`iso4017`. Origin: center of the head's
    underside, the shank down -Z. Handles: ``seat`` (under the head), ``tip`` (end of the shank)."""

    TYPE = FastenerType("Hex Bolt", "hex head bolt", "HEX")

    length: float
    across_flats: float  #: the head's
    head_height: float

    @classmethod
    def iso4017(cls, size: float, length: float, grade: str = "") -> Self:
        """The standard fully threaded bolt."""
        return cls(size, length, *by_size(ISO_4017, size, "ISO 4017"), standard="ISO 4017", grade=grade)

    @property
    def spec(self) -> str:
        """The thread and length: "M8x40"."""
        return f"M{num(self.size)}x{num(self.length)}"

    @property
    def across_corners(self) -> float:
        """The head's width across corners."""
        return self.across_flats / cos_deg(30)

    def dimensions(self) -> tuple[str, ...]:
        return f"AF{num(self.across_flats)}", f"HH{num(self.head_height)}"

    def build(self) -> Solid:
        head = cylinder(d=self.across_corners, h=self.head_height, sides=6)
        shank = cylinder(d=self.size, h=self.length).translate([0, 0, -self.length])
        return (head | shank).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "seat": axial_handle(0, DOWN, "screw_seat", self.size),
            "tip": axial_handle(-self.length, DOWN, "screw_tip", self.size),
        }


@dataclass(frozen=True)
class HexNut(StandardFastener):
    """Hex nut: any, or by :meth:`iso4032`. Origin: center of the bottom face, axis +Z, a corner on
    +X.

    Handles: ``bottom``, ``top`` (the faces; x toward a corner, so the clocking matters).
    """

    TYPE = FastenerType("Hex Nut", "hex nut", "NUT")

    across_flats: float
    height: float

    @classmethod
    def iso4032(cls, size: float, grade: str = "") -> Self:
        """The standard nut."""
        return cls(size, *by_size(ISO_4032, size, "ISO 4032"), standard="ISO 4032", grade=grade)

    @property
    def across_corners(self) -> float:
        """The width across corners."""
        return self.across_flats / cos_deg(30)

    def dimensions(self) -> tuple[str, ...]:
        return f"AF{num(self.across_flats)}", f"H{num(self.height)}"

    def build(self) -> Solid:
        body = cylinder(d=self.across_corners, h=self.height, sides=6)
        bore = cylinder(d=self.size, h=self.height + 2).translate([0, 0, -1])
        return (body - bore).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(self.height, "nut", self.size, symmetric=False)


@dataclass(frozen=True)
class Washer(StandardFastener):
    """Flat washer: any, or by :meth:`iso7089` or :meth:`iso7093` (large, for wood); ``size`` is the
    bolt's. Origin: center of the bottom face, axis +Z. Handles: ``bottom``, ``top``."""

    TYPE = FastenerType("Washer", "flat washer", "WSH")
    STANDARD_TYPES: ClassVar = {"ISO 7093": FastenerType("Large Washer", "large washer", "WSH")}

    inner_dia: float
    outer_dia: float
    thickness: float

    @classmethod
    def iso7089(cls, size: float, grade: str = "") -> Self:
        """The standard flat washer."""
        return cls(size, *by_size(ISO_7089, size, "ISO 7089"), standard="ISO 7089", grade=grade)

    @classmethod
    def iso7093(cls, size: float, grade: str = "") -> Self:
        """The large washer, for wood."""
        return cls(size, *by_size(ISO_7093, size, "ISO 7093"), standard="ISO 7093", grade=grade)

    def dimensions(self) -> tuple[str, ...]:
        return f"ID{num(self.inner_dia)}", f"OD{num(self.outer_dia)}", f"T{num(self.thickness)}"

    def build(self) -> Solid:
        body = cylinder(d=self.outer_dia, h=self.thickness)
        bore = cylinder(d=self.inner_dia, h=self.thickness + 2).translate([0, 0, -1])
        return (body - bore).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(self.thickness, "washer", self.size)


@dataclass(frozen=True)
class WoodTNut(Hardware):
    """Pronged T-nut for wood (its prongs are not modeled). The default dimensions are a typical
    M8 one's, ASSUMED: give all of them for another size. Origin: center of the flange's outer
    face, the barrel down -Z. Handles: ``seat`` (the flange's underside), ``thread`` (the barrel's
    end, where a bolt enters), ``top``."""

    CATEGORY = "fastener"

    size: float = 8
    flange_dia: float = 22
    flange_thickness: float = 1.5
    barrel_dia: float = 10
    barrel_length: float = 11

    def bom_name(self) -> str:
        return f"Wood T-Nut M{num(self.size)}x{num(self.barrel_length)}"

    def bom_description(self) -> str:
        return f"Pronged T-nut for wood, M{num(self.size)}, {num(self.barrel_length)} mm barrel"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("TNUT", "WOOD", f"M{num(self.size)}x{num(self.barrel_length)}")

    def build(self) -> Solid:
        total = self.flange_thickness + self.barrel_length
        flange = cylinder(d=self.flange_dia, h=self.flange_thickness).translate([0, 0, -self.flange_thickness])
        barrel = cylinder(d=self.barrel_dia, h=total).translate([0, 0, -total])
        bore = cylinder(d=self.size, h=total + 2).translate([0, 0, -total - 1])
        return ((flange | barrel) - bore).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        total = self.flange_thickness + self.barrel_length
        return {
            "seat": axial_handle(-self.flange_thickness, DOWN, "nut", self.size),
            "thread": axial_handle(-total, DOWN, "threaded_hole", self.size),
            "top": axial_handle(0, UP, "nut", self.size),
        }


@dataclass(frozen=True)
class TNut(Hardware):
    """Drop-in T-nut for the 6 mm slot of 2020/2040 V-slot (simplified plate).

    Origin: center of the top face; axis along Z, the plate lies in XY (long side along X).
    Handles: ``top`` (against the slot's lips, x along the slot), ``bottom``.
    """

    CATEGORY = "fastener"

    size: float
    thickness: float = 4.0

    def bom_name(self) -> str:
        return f"T-Nut M{num(self.size)} V-Slot 20"

    def bom_description(self) -> str:
        return f"Drop-in T-nut, M{num(self.size)}, for the 6 mm slot of 20 mm V-slot"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("TNUT", "VSLOT20", f"M{num(self.size)}")

    def build(self) -> Solid:
        plate = cube([11, 9.5, self.thickness]).translate([-5.5, -4.75, -self.thickness])
        bore = cylinder(d=self.size, h=self.thickness + 2).translate([0, 0, -self.thickness - 1])
        return (plate - bore).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "top": axial_handle(0, UP, "nut", self.size, symmetric=False),
            "bottom": axial_handle(-self.thickness, DOWN, "nut", self.size, symmetric=False),
        }


@dataclass(frozen=True)
class Spring(Hardware):
    """Compression spring as a plain tube. Origin: center of the bottom face, axis +Z.

    Handles: ``bottom``, ``top`` (size: the inner diameter, what it slides over).
    """

    CATEGORY = "spring"

    outer_dia: float
    inner_dia: float
    length: float

    @property
    def spec(self) -> str:
        """The outer and inner diameter and the length: "OD9 ID6 L5"."""
        return f"OD{num(self.outer_dia)} ID{num(self.inner_dia)} L{num(self.length)}"

    def bom_name(self) -> str:
        return f"Compression Spring {self.spec}"

    def bom_description(self) -> str:
        return (
            f"Compression spring, outer Ø{num(self.outer_dia)} mm, inner Ø{num(self.inner_dia)} mm, "
            f"{num(self.length)} mm long"
        )

    def ipn_parts(self) -> tuple[str, ...]:
        return ("COMP", *self.spec.split())

    def build(self) -> Solid:
        outer = cylinder(d=self.outer_dia, h=self.length)
        inner = cylinder(d=self.inner_dia, h=self.length + 2).translate([0, 0, -1])
        return (outer - inner).color("SteelBlue")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(self.length, "spring", self.inner_dia)
