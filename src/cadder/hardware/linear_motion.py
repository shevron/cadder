"""Linear motion: smooth shafts, SK10 shaft supports, SCS10UU bearing blocks.

Vendor table values and measurements. Dimensions in mm.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cube, cylinder, hull, linear_extrude, polygon

from cadder.component import HandleSet
from cadder.geometry import EPS
from cadder.handles import Handle, face_handle
from cadder.hardware.model import DOWN, UP, Hardware
from cadder.naming import num, num_up

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class Sk10Spec:
    """SK10 shaft end support (vendor symbol in brackets)."""

    shaft_dia: float = 10  #: [d1] shaft diameter
    shaft_height: float = 20  #: [h] shaft center above the mounting surface (confirmed)
    side: float = 21  #: [E] center to side (= width / 2)
    width: float = 42  #: [W] overall width, across the shaft
    length: float = 13.1  #: [L] thickness along the shaft (measured; the table says 14)
    height: float = 37.5  #: [F] overall height
    base_thickness: float = 6  #: [G] base flange thickness
    body_width: float = 18  #: [P] width of the upright body
    #: [B] mounting-hole spacing: from the measured 2 mm between hole edge and narrow edge
    #: (hole Ø5.5, centered along the length); the vendor table says 32
    hole_pitch: float = 32.5
    base_chamfer: float = 1  #: measured roughly: both narrow edges. ASSUMED: top edges
    hole_dia: float = 5.5  #: [S] mounting holes (2 × M5)
    clamp_screw_size: float = 4  #: clamping bolt
    mount_screw_size: float = 5  #: mounting bolts
    mass_g: float = 24


@dataclass(frozen=True)
class Scs10uuSpec:
    """SCS10UU linear bearing block (vendor table; height and top face measured)."""

    shaft_dia: float = 10
    shaft_height: float = 13  #: [h] shaft center above the block base
    width: float = 40  #: [W] across the shaft
    length: float = 35  #: [L] along the shaft
    height: float = 26.5  #: [F] overall height (measured; the table says 26)
    top_thickness: float = 8  #: [T] top mounting section thickness
    hole_pitch_x: float = 28  #: [B] top hole spacing across the shaft
    hole_pitch_y: float = 21  #: [C] top hole spacing along the shaft
    top_hole_screw_size: float = 5  #: [S1] top holes, M5 threaded
    top_hole_depth: float = 12  #: [L1] M5 thread depth
    base_hole_dia: float = 4.3  #: [S2] base holes (M4 from below)
    mass_g: float = 92
    # Top face (measured): two raised flats along the full length, one each side of
    # the shaft, with a shallow recess between them; the M5 holes fall inside the flats.
    flat_width: float = 10
    recess_width: float = 17
    recess_depth: float = 1

    @property
    def top_chamfer(self) -> float:
        """Chamfer on each edge of each flat (0.75). ASSUMED: even split."""
        return (self.width - 2 * self.flat_width - self.recess_width) / 4

    @property
    def flat_x(self) -> float:
        """Flat center across the shaft (bracket contact strips): 14."""
        return self.recess_width / 2 + self.top_chamfer + self.flat_width / 2


SK10_SPEC = Sk10Spec()
SCS10UU_SPEC = Scs10uuSpec()

FRONT = (0, -1, 0)
BACK = (0, 1, 0)


def _bore_faces(length: float, height: float, dia: float) -> dict[str, Handle]:
    """``bore_front`` and ``bore_back``: the faces of a block around a shaft along Y."""
    return {
        "bore_front": Handle(face_handle([0, -length / 2, height], FRONT), "bore", dia, symmetric=True),
        "bore_back": Handle(face_handle([0, length / 2, height], BACK), "bore", dia, symmetric=True),
    }


@dataclass(frozen=True)
class Shaft(Hardware):
    """Smooth hardened shaft (optical axis), cut to ``length``.

    Origin: start of the shaft on its axis; runs along +Y. Handles: ``start``, ``end``.
    """

    CATEGORY = "linear motion"

    length: float
    dia: float = 10

    def bom_name(self) -> str:
        return f"Shaft D{num(self.dia)} L{num_up(self.length)}"

    def bom_description(self) -> str:
        return f"Linear shaft, {num(self.dia)} mm diameter, cut to {num_up(self.length)} mm"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("SHAFT", f"D{num(self.dia)}", f"L{num_up(self.length)}")

    def build(self) -> Solid:
        return cylinder(d=self.dia, h=self.length, fn=32).rotate([-90, 0, 0]).color("WhiteSmoke")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {
            "start": Handle(face_handle([0, 0, 0], FRONT), "shaft_end", self.dia, symmetric=True),
            "end": Handle(face_handle([0, self.length, 0], BACK), "shaft_end", self.dia, symmetric=True),
        }


@dataclass(frozen=True)
class Sk10(Hardware):
    """SK10 shaft support. Origin: mounting surface under the shaft axis, at mid-thickness;
    shaft along Y.

    Handles: ``base`` (the mounting surface), ``bore_front``, ``bore_back``, ``holes`` (2, on
    top of the base flange), ``base_holes`` (the same 2 holes where they leave the base).
    """

    CATEGORY = "linear motion"

    def bom_name(self) -> str:
        return "SK10 Shaft Support"

    def bom_description(self) -> str:
        return "SK10 shaft support for a 10 mm shaft"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("SK10",)

    def build(self) -> Solid:
        spec = SK10_SPEC
        chamfer = spec.base_chamfer
        base = hull(
            cube([spec.width - 2 * chamfer, spec.length, spec.base_thickness]).translate(
                [-spec.width / 2 + chamfer, -spec.length / 2, 0]
            ),
            cube([spec.width, spec.length, spec.base_thickness - chamfer]).translate(
                [-spec.width / 2, -spec.length / 2, 0]
            ),
        )
        body = base | cube([spec.body_width, spec.length, spec.height]).translate(
            [-spec.body_width / 2, -spec.length / 2, 0]
        )
        bore = (
            cylinder(d=spec.shaft_dia, h=spec.length + 2, center=True, fn=32)
            .rotate([90, 0, 0])
            .translate([0, 0, spec.shaft_height])
        )
        slit = cube([1, spec.length + 2, spec.height]).translate([-0.5, -spec.length / 2 - 1, spec.shaft_height])
        holes = [
            cylinder(d=spec.hole_dia, h=spec.base_thickness + 2, fn=24).translate([sx * spec.hole_pitch / 2, 0, -1])
            for sx in (-1, 1)
        ]
        return (body - bore - slit - holes).color("Gainsboro")

    def standard_handles(self) -> dict[str, HandleSet]:
        spec = SK10_SPEC
        holes = tuple(
            Handle(
                face_handle([sx * spec.hole_pitch / 2, 0, spec.base_thickness], UP),
                "hole",
                spec.mount_screw_size,
                symmetric=True,
            )
            for sx in (-1, 1)
        )
        base_holes = tuple(
            Handle(face_handle([sx * spec.hole_pitch / 2, 0, 0], DOWN), "hole", spec.mount_screw_size, symmetric=True)
            for sx in (-1, 1)
        )
        return {
            "base": Handle(face_handle([0, 0, 0], DOWN), "face"),
            "holes": holes,
            "base_holes": base_holes,
            **_bore_faces(spec.length, spec.shaft_height, spec.shaft_dia),
        }


@dataclass(frozen=True)
class Scs10uu(Hardware):
    """SCS10UU linear bearing block. Origin: block base plane under the shaft axis, at
    mid-length; shaft along Y.

    Handles: ``base``, ``top`` (the top face's center, x along the shaft: where a carriage
    plate sits), ``top_holes`` (4, threaded M5, on the top flats), ``bore_front``,
    ``bore_back``.
    """

    CATEGORY = "linear motion"

    def bom_name(self) -> str:
        return "SCS10UU Linear Bearing Block"

    def bom_description(self) -> str:
        return "SCS10UU linear bearing block for a 10 mm shaft"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("SCS10UU",)

    def build(self) -> Solid:
        spec = SCS10UU_SPEC
        chamfer = spec.top_chamfer
        recess = polygon(
            [
                [-spec.recess_width / 2 - chamfer, EPS],
                [spec.recess_width / 2 + chamfer, EPS],
                [spec.recess_width / 2, -spec.recess_depth],
                [-spec.recess_width / 2, -spec.recess_depth],
            ]
        ).translate([0, spec.height, 0])
        edge_chamfers = [
            polygon([[0, EPS], [-sx * chamfer, EPS], [0, -chamfer]]).translate([sx * spec.width / 2, spec.height, 0])
            for sx in (-1, 1)
        ]
        top_cuts = linear_extrude([recess, *edge_chamfers], height=spec.length + 2, center=True).rotate([90, 0, 0])
        # the block is modeled with its LM10UU bushing in place, so the bore is the shaft's
        bore = (
            cylinder(d=spec.shaft_dia, h=spec.length + 2, center=True, fn=40)
            .rotate([90, 0, 0])
            .translate([0, 0, spec.shaft_height])
        )
        holes = [
            cylinder(d=spec.top_hole_screw_size * 0.85, h=spec.top_hole_depth + 1, fn=16).translate(
                [sx * spec.hole_pitch_x / 2, sy * spec.hole_pitch_y / 2, spec.height - spec.top_hole_depth]
            )
            for sx in (-1, 1)
            for sy in (-1, 1)
        ]
        block = cube([spec.width, spec.length, spec.height]).translate([-spec.width / 2, -spec.length / 2, 0])
        return (block - top_cuts - bore - holes).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        spec = SCS10UU_SPEC
        top_holes = tuple(
            Handle(
                face_handle([sx * spec.hole_pitch_x / 2, sy * spec.hole_pitch_y / 2, spec.height], UP),
                "threaded_hole",
                spec.top_hole_screw_size,
                symmetric=True,
                extra={"depth": spec.top_hole_depth},
            )
            for sx in (-1, 1)
            for sy in (-1, 1)
        )
        return {
            "base": Handle(face_handle([0, 0, 0], DOWN), "face"),
            "top": Handle(face_handle([0, 0, spec.height], UP, (0, 1, 0)), "scs_top"),
            "top_holes": top_holes,
            **_bore_faces(spec.length, spec.shaft_height, spec.shaft_dia),
        }
