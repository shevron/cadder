"""Metric fasteners: ISO 4762 socket head cap screws, DIN 7984 low-head cap screws, ISO 4032 hex
nuts, ISO 7089 washers. Dimensions in mm.

A screw's ``seat`` handle is where it meets the hole's handle (the underside of a cap screw's
head), its z axis down the shank. A countersunk screw's head is flush with the surface instead:
its ``head`` handle mates with ``aligned=True``.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cube, cylinder

from cadder.component import HandleSet
from cadder.geometry import cos_deg
from cadder.hardware.model import DOWN, UP, Hardware, axial_handle, end_faces
from cadder.naming import join, num

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class MetricSize:
    """Dimensions of the fasteners of one metric thread size."""

    size: float  #: nominal thread diameter
    head_dia: float  #: SHCS head diameter
    head_height: float  #: SHCS head height
    nut_across_flats: float  #: hex nut across flats
    nut_height: float  #: hex nut height
    washer_outer_dia: float
    washer_thickness: float

    @property
    def nut_across_corners(self) -> float:
        """Hex nut across corners."""
        return self.nut_across_flats / cos_deg(30)


_SIZES = (
    MetricSize(
        2.5,
        head_dia=4.5,
        head_height=2.5,
        nut_across_flats=5.0,
        nut_height=2.0,
        washer_outer_dia=5.0,
        washer_thickness=0.5,
    ),
    MetricSize(
        3,
        head_dia=5.5,
        head_height=3.0,
        nut_across_flats=5.4,
        nut_height=2.25,
        washer_outer_dia=7.0,
        washer_thickness=0.5,
    ),
    MetricSize(
        4,
        head_dia=7.0,
        head_height=4.0,
        nut_across_flats=7.0,
        nut_height=3.2,
        washer_outer_dia=9.0,
        washer_thickness=0.8,
    ),
    MetricSize(
        5,
        head_dia=8.5,
        head_height=5.0,
        nut_across_flats=8.0,
        nut_height=4.7,
        washer_outer_dia=10.0,
        washer_thickness=1.0,
    ),
)
METRIC: dict[float, MetricSize] = {size.size: size for size in _SIZES}

M2_5, M3, M4, M5 = _SIZES


def metric(size: float) -> MetricSize:
    """Fastener dimensions for thread size ``size`` (e.g. ``metric(3)``)."""
    try:
        return METRIC[size]
    except KeyError:
        raise ValueError(f"No fastener data for M{size}; known: {sorted(METRIC)}") from None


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


# --- parts (models for fit checks and visuals only) ---------------------------


@dataclass(frozen=True)
class SocketHeadScrew(Hardware):
    """Socket head cap screw (ISO 4762).

    Origin: center of the underside of the head; shank points down -Z. Handles: ``seat`` (under
    the head), ``tip`` (end of the shank).
    """

    CATEGORY = "fastener"

    size: float
    length: float
    grade: str = ""  #: "A2", "12.9"...: "" leaves the material out of the name and the IPN

    @property
    def spec(self) -> str:
        """The thread and length: "M5x16"."""
        return f"M{num(self.size)}x{num(self.length)}"

    def bom_name(self) -> str:
        return join("ISO 4762 SHCS", self.spec, self.grade)

    def bom_description(self) -> str:
        return join("ISO 4762 socket-head cap screw", f"{self.spec} mm", grade_text(self.grade), sep=", ")

    def ipn_parts(self) -> tuple[str, ...]:
        return ("SHCS", "ISO4762", self.spec, self.grade)

    def build(self) -> Solid:
        metric_size = metric(self.size)
        head = cylinder(d=metric_size.head_dia, h=metric_size.head_height, fn=24)
        shank = cylinder(d=self.size, h=self.length, fn=16).translate([0, 0, -self.length])
        return (head | shank).color("DimGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "seat": axial_handle(0, DOWN, "screw_seat", self.size),
            "tip": axial_handle(-self.length, DOWN, "screw_tip", self.size),
        }


#: DIN 7984 low-head cap screws: head height (the head's diameter is ISO 4762's) and hex key size
LOW_HEAD: dict[float, tuple[float, float]] = {3: (2.0, 2.0), 4: (2.8, 2.5), 5: (3.5, 3.0)}


@dataclass(frozen=True)
class LowHeadScrew(SocketHeadScrew):
    """Low-head cap screw (DIN 7984): an ISO 4762 head diameter on a lower head, with a smaller
    hex key. Origin and handles as :class:`SocketHeadScrew`."""

    def __post_init__(self) -> None:
        if self.size not in LOW_HEAD:
            raise ValueError(f"No DIN 7984 data for M{self.size:g}; known: {sorted(LOW_HEAD)}")
        super().__post_init__()

    @property
    def head_height(self) -> float:
        """The head's height."""
        return LOW_HEAD[self.size][0]

    @property
    def key(self) -> float:
        """The hex key size (across flats)."""
        return LOW_HEAD[self.size][1]

    def bom_name(self) -> str:
        return join("DIN 7984 LHCS", self.spec, self.grade)

    def bom_description(self) -> str:
        return join("DIN 7984 low-head cap screw", f"{self.spec} mm", grade_text(self.grade), sep=", ")

    def ipn_parts(self) -> tuple[str, ...]:
        return ("LHCS", "DIN7984", self.spec, self.grade)

    def build(self) -> Solid:
        head = cylinder(d=metric(self.size).head_dia, h=self.head_height, fn=24)
        shank = cylinder(d=self.size, h=self.length, fn=16).translate([0, 0, -self.length])
        return (head | shank).color("DimGray")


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
        head = cylinder(d1=self.size, d2=self.head_dia, h=head_height, fn=24).translate([0, 0, -head_height])
        shank = cylinder(d=self.size, h=self.length - head_height + 0.01, fn=16).translate([0, 0, -self.length])
        return (head | shank).color("DimGray")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "head": axial_handle(0, UP, "countersunk_seat", self.size),
            "tip": axial_handle(-self.length, DOWN, "screw_tip", self.size),
        }


@dataclass(frozen=True)
class HexNut(Hardware):
    """Hex nut (ISO 4032). Origin: center of the bottom face, axis +Z, a corner on +X.

    Handles: ``bottom``, ``top`` (the faces; x toward a corner, so the clocking matters).
    """

    CATEGORY = "fastener"

    size: float
    grade: str = ""

    def bom_name(self) -> str:
        return join("ISO 4032 Hex Nut", f"M{num(self.size)}", self.grade)

    def bom_description(self) -> str:
        return join("ISO 4032 hex nut", f"M{num(self.size)}", grade_text(self.grade), sep=", ")

    def ipn_parts(self) -> tuple[str, ...]:
        return ("NUT", "ISO4032", f"M{num(self.size)}", self.grade)

    def build(self) -> Solid:
        metric_size = metric(self.size)
        body = cylinder(d=metric_size.nut_across_corners, h=metric_size.nut_height, fn=6)
        bore = cylinder(d=self.size, h=metric_size.nut_height + 2, fn=16).translate([0, 0, -1])
        return (body - bore).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(metric(self.size).nut_height, "nut", self.size, symmetric=False)


@dataclass(frozen=True)
class Washer(Hardware):
    """Washer (ISO 7089). Origin: center of the bottom face, axis +Z. Handles: ``bottom``,
    ``top``."""

    CATEGORY = "fastener"

    size: float
    grade: str = ""

    def bom_name(self) -> str:
        return join("ISO 7089 Washer", f"M{num(self.size)}", self.grade)

    def bom_description(self) -> str:
        return join("ISO 7089 flat washer", f"M{num(self.size)}", grade_text(self.grade), sep=", ")

    def ipn_parts(self) -> tuple[str, ...]:
        return ("WSH", "ISO7089", f"M{num(self.size)}", self.grade)

    def build(self) -> Solid:
        metric_size = metric(self.size)
        body = cylinder(d=metric_size.washer_outer_dia, h=metric_size.washer_thickness, fn=24)
        bore = cylinder(d=self.size + 0.3, h=3, fn=16).translate([0, 0, -1])
        return (body - bore).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(metric(self.size).washer_thickness, "washer", self.size)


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
        bore = cylinder(d=self.size, h=self.thickness + 2, fn=16).translate([0, 0, -self.thickness - 1])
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
        outer = cylinder(d=self.outer_dia, h=self.length, fn=32)
        inner = cylinder(d=self.inner_dia, h=self.length + 2, fn=32).translate([0, 0, -1])
        return (outer - inner).color("SteelBlue")

    def standard_handles(self) -> dict[str, HandleSet]:
        return end_faces(self.length, "spring", self.inner_dia)
