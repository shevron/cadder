"""Panel-mount connectors: a C14 mains inlet and the XT60E-F DC connector. Dimensions in mm.

Inlet frame: origin at the center of the cutout on the panel's outer face, the long side of the
cutout along ``x``, the body behind the panel along -z. XT60 frame: origin at the center of the
flange's front face, the body along -y (toward the wires).
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import circle, cube, cylinder, hull, linear_extrude, polygon, square, union

from cadder.component import HandleSet
from cadder.geometry import box
from cadder.handles import Handle, face_handle
from cadder.hardware.model import Hardware

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class C14InletSpec:
    """Screw-mounted C14 inlet with fuse drawer and lighted rocker switch (measured on one
    unit, except where marked).

    The flange is an elongated hexagon with rounded corners: flat ends across the body's long
    side, pointed across its short side, where the two screw holes sit. Behind the flange the
    body's side walls turn diagonal at the bottom (the C14 socket's shape) and narrow to 15.2;
    the push-on tabs stand out behind that.
    """

    cutout: tuple[float, float] = (47.3, 27.3)  #: the body: long × short side (measured)
    body_height: float = 16.7  #: body behind the flange (measured)
    tabs: float = 9  #: ASSUMED: the push-on tabs behind the body
    flange: tuple[float, float] = (58.8, 49.5)  #: across the flats (long) × across the points
    flange_flat: float = 32  #: ASSUMED: length of the flat ends (the hexagon's short sides)
    flange_thickness: float = 2.2
    #: screw holes: (long, short) offsets from the center: at the pointed ends, 40 apart
    hole_xy: tuple[tuple[float, float], ...] = ((0, 20), (0, -20))
    hole_dia: float = 4  #: the flange's holes (measured): M3 screws
    hole_screw_size: float = 3
    #: room the push-on connectors and the bends of their wires need behind the tabs (ASSUMED)
    connector_room: float = 15

    @property
    def depth(self) -> float:
        """Body plus tabs behind the panel."""
        return self.body_height + self.tabs


C14_INLET_SPEC = C14InletSpec()


@dataclass(frozen=True)
class Xt60Spec:
    """Amass XT60E-F, the flanged female: screwed onto the face of a panel, its body through a
    cutout. Measured where marked; the rest is ASSUMED (the Amass drawing gives no dimensions).
    Sizes are width (along the flange's long side) × height; lengths run from the flange's front
    face back toward the wires.
    """

    flange: tuple[float, float] = (34.2, 15.8)  #: measured
    flange_thickness: float = 3.1  #: measured
    hole_spacing: float = 25.0  #: the two holes, on the flange's long axis (measured)
    hole_dia: float = 3.2  #: ASSUMED: takes M3 screws
    hole_screw_size: float = 3  #: countersunk M3 screws and nuts come with it
    countersink_dia: float = 6.0  #: ASSUMED: 90°, on the front face, for an M3 countersunk head
    body: tuple[float, float] = (19.0, 11.6)  #: behind the flange: the panel cutout (measured)
    body_length: float = 12.2  #: behind the flange (measured)
    body_radius: float = 3  #: the two corners of one narrow side
    cups: tuple[float, float] = (15.5, 7.0)  #: ASSUMED: the solder cups behind the body
    cups_length: float = 5.0  #: ASSUMED
    mating_depth: float = 0.0  #: ASSUMED: the mating face flush with the flange's front


XT60_SPEC = Xt60Spec()


@dataclass(frozen=True)
class C14Inlet(Hardware):
    """C14 mains inlet with fuse drawer and lighted switch, screwed to a panel. Origin: the
    center of the cutout on the panel's outer face; flange on the panel (z ≥ 0), body behind it
    (z < 0), the cutout's long side along x.

    Handles: ``holes`` (2, the flange's screw holes on its underside, on the panel),
    ``screw_seats`` (2, the same holes on the flange's top face).
    """

    CATEGORY = "electrical"

    spec: C14InletSpec = C14_INLET_SPEC

    def bom_name(self) -> str:
        return "C14 Inlet Fuse Switch Screw Mount"

    def bom_description(self) -> str:
        return "C14 mains inlet with fuse drawer and lighted rocker switch, screw mount"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("C14", "FUSE-SWITCH", "SCREW")

    def build(self) -> Solid:
        spec = self.spec
        half_x, half_y = spec.flange[0] / 2, spec.flange[1] / 2
        flat_y = spec.flange_flat / 2
        outline = polygon(
            [[-half_x, -flat_y], [0, -half_y], [half_x, -flat_y], [half_x, flat_y], [0, half_y], [-half_x, flat_y]]
        )
        flange = linear_extrude(outline, height=spec.flange_thickness)
        for x, y in spec.hole_xy:
            flange = flange - cylinder(d=spec.hole_dia, h=spec.flange_thickness + 2, fn=16).translate([x, y, -1])
        body = cube([*spec.cutout, spec.body_height]).translate(
            [-spec.cutout[0] / 2, -spec.cutout[1] / 2, -spec.body_height]
        )
        tabs = cube([spec.cutout[0] - 10, 15.2, spec.tabs]).translate([-spec.cutout[0] / 2 + 5, -7.6, -spec.depth])
        return (flange | body | tabs).color("#111")

    def standard_handles(self) -> dict[str, HandleSet]:
        spec = self.spec
        size = spec.hole_screw_size
        return {
            "holes": tuple(
                Handle(face_handle([x, y, 0], (0, 0, -1)), "hole", size, symmetric=True) for x, y in spec.hole_xy
            ),
            "screw_seats": tuple(
                Handle(face_handle([x, y, spec.flange_thickness], (0, 0, 1)), "hole", size, symmetric=True)
                for x, y in spec.hole_xy
            ),
        }


def xt60_body_section(width: float, height: float, radius: float) -> Solid:
    """2D outline of the XT60E-F's body (or its cutout), centered: ``width`` along x, the two
    corners of the +x narrow side rounded."""
    corners = union(
        *(circle(r=radius, fn=32).translate([width / 2 - radius, s * (height / 2 - radius)]) for s in (-1, 1))
    )
    return hull(union(square([width - radius, height]).translate([-width / 2, -height / 2]), corners))


@dataclass(frozen=True)
class Xt60Female(Hardware):
    """Amass XT60E-F flanged female connector. Origin: the center of the flange's front face;
    the body toward -y, the flange's long side along x, its short side along z, the body's
    rounded side toward +x.

    Handles: ``holes`` (2, the flange's screw holes on its back face, on the panel),
    ``countersinks`` (2, their 90° countersinks' entrances on its front face).
    """

    CATEGORY = "electrical"

    spec: Xt60Spec = XT60_SPEC

    def bom_name(self) -> str:
        return "XT60E-F Flanged Female Connector"

    def bom_description(self) -> str:
        return "Amass XT60E-F flanged female connector"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("XT60E-F",)

    def build(self) -> Solid:
        spec = self.spec
        flange_w, flange_h = spec.flange
        t = spec.flange_thickness
        flange = box(-flange_w / 2, -t, -flange_h / 2, flange_w / 2, 0, flange_h / 2)
        sink = (spec.countersink_dia - spec.hole_dia) / 2
        for x in (-spec.hole_spacing / 2, spec.hole_spacing / 2):
            hole = cylinder(d=spec.hole_dia, h=t + 2, fn=16).translate([0, 0, -1]) | cylinder(
                d1=spec.hole_dia, d2=spec.countersink_dia + 0.02, h=sink + 0.01, fn=24
            ).translate([0, 0, t - sink])
            flange = flange - hole.rotate([-90, 0, 0]).translate([x, -t, 0])
        body_w, body_h = spec.body
        body = (
            linear_extrude(xt60_body_section(body_w, body_h, spec.body_radius), height=spec.body_length + 0.01)
            .rotate([90, 0, 0])
            .translate([0, -t + 0.01, 0])
        )
        cups_w, cups_h = spec.cups
        back = t + spec.body_length
        cups = box(-cups_w / 2, -back - spec.cups_length, -cups_h / 2, cups_w / 2, -back + 0.01, cups_h / 2)
        return union(flange, body, cups).color("Gold")

    def standard_handles(self) -> dict[str, HandleSet]:
        spec = self.spec
        xs = (-spec.hole_spacing / 2, spec.hole_spacing / 2)
        return {
            "holes": tuple(
                Handle(face_handle([x, -spec.flange_thickness, 0], (0, -1, 0)), "hole", spec.hole_screw_size, True)
                for x in xs
            ),
            "countersinks": tuple(
                Handle(face_handle([x, 0, 0], (0, 1, 0)), "countersink", spec.hole_screw_size, True) for x in xs
            ),
        }
