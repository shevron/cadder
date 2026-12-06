"""Limit switches: the mechanical endstop board of Creality-type 3D printers. Dimensions in mm.

The board: 20 wide × 20.3 long × 1.5 thick, two M3 mounting holes 15 apart across the width at
the rear (connector) end, hole edges 1 mm from the sides and 1.5 mm from the rear edge
(measured). The connector, on the component side at the rear, is 10 wide × 7.2 long × 5.6 high
(normal to the board), 2 mm of it past the rear edge; a plug slides onto it from the rear, so
the space behind it must stay free.

The micro switch lies across the board's width at the front edge, its body protruding 1 mm past
the edge: 13 wide × 6.3 along the board × 5.3 above it. A thin metal lever (3.8 wide × 0.3
thick) is hinged at the *left* end of the body's front face (board seen from above, connector at
the rear) and sweeps diagonally to the right: at rest its tip is 5 mm past the board's front
edge, fully pressed 1.5 mm. A trigger pushing the lever toward the board (along the board's
length) presses it.

Model frame: origin at the front edge of the board's bottom face, centered across the width;
``u`` = right (x), ``v`` = toward the front (y), ``w`` = up (z, from the board's bottom face;
the components are on the +w side).
"""

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonscad import cube, cylinder

from cadder.component import HandleSet
from cadder.handles import FLIP, Handle
from cadder.hardware.model import Hardware

if TYPE_CHECKING:
    from pythonscad import Solid


@dataclass(frozen=True)
class EndstopSpec:
    """Endstop board, switch and lever dimensions, and how a design uses them (the fields
    marked "design", which a project sets with ``dataclasses.replace``)."""

    #: length (front-rear) × width × thickness (measured)
    pcb: tuple[float, float, float] = (20.3, 20, 1.5)
    hole_pitch: float = 15  #: across the width (measured)
    hole_screw_size: float = 3
    hole_dia: float = 3.0  #: = 20 - 15 - 2 × 1 mm edge distance
    hole_from_rear: float = 1.5  #: edge of the hole to the rear edge (measured)
    body: tuple[float, float, float] = (13, 6.3, 5.3)  #: across × along the board × above it
    body_overhang: float = 1.0  #: body front face past the board's front edge (measured)
    body_u: float = 2.5  #: body center, right of the board center. ASSUMED (from photos)
    lever_length: float = 13.5  #: hinge to tip. ASSUMED (from photos)
    lever_width: float = 3.8  #: across the board's normal (measured)
    lever_thickness: float = 0.3
    pivot_inset: float = 1.2  #: hinge from the body's left end. ASSUMED (from photos)
    rest_protrusion: float = 5.0  #: lever tip past the board's front edge at rest (measured)
    pressed_protrusion: float = 1.5  #: ... fully pressed (measured)
    connector: tuple[float, float, float] = (10, 7.2, 5.6)  #: width × length × height (measured)
    connector_overhang: float = 2  #: connector past the rear edge (measured)
    #: design: how far in from the lever tip the trigger presses
    contact_inset: float = 4.0
    #: design: the share of the lever's travel at the contact point that the trigger uses at the
    #: end of travel (the switch's click point is ASSUMED to lie below it)
    press_fraction: float = 0.75
    #: design: free space behind the connector for a plug and the bend of its wires, and the
    #: clearance around the plug's sides and top
    plug_length: float = 15
    plug_clearance: float = 2

    @property
    def thickness(self) -> float:
        """Board underside to the top of the tallest part (body or connector)."""
        return self.pcb[2] + max(self.body[2], self.connector[2])

    @property
    def plug_keepout_v(self) -> float:
        """Rear end of the plug keep-out, behind the front edge (negative)."""
        return -(self.pcb[0] + self.connector_overhang + self.plug_length)

    @property
    def hole_v(self) -> float:
        """Hole center line, along the board (negative = behind the front edge)."""
        return -(self.pcb[0] - self.hole_from_rear - self.hole_dia / 2)

    @property
    def pivot_u(self) -> float:
        """Lever hinge, across the board."""
        return self.body_u - self.body[0] / 2 + self.pivot_inset

    @property
    def lever_z(self) -> float:
        """Lever center above the board's bottom face (centered on the body). ASSUMED"""
        return self.pcb[2] + self.body[2] / 2

    @property
    def contact_s(self) -> float:
        """Distance of the trigger contact point from the hinge, along the lever."""
        return self.lever_length - self.contact_inset

    def lever_angle(self, protrusion: float) -> float:
        """Lever angle (radians) from the board's width axis for a tip ``protrusion``."""
        return math.asin((protrusion - self.body_overhang) / self.lever_length)

    @property
    def contact_u(self) -> float:
        """Trigger contact across the board, with the lever at rest."""
        return self.pivot_u + self.contact_s * math.cos(self.lever_angle(self.rest_protrusion))

    @property
    def contact_rest_v(self) -> float:
        """Lever surface at the contact point, past the board's front edge, at rest."""
        return self.body_overhang + self.contact_s * math.sin(self.lever_angle(self.rest_protrusion))

    @property
    def contact_travel(self) -> float:
        """Lever travel at the contact point, rest to fully pressed."""
        return self.contact_s * (
            math.sin(self.lever_angle(self.rest_protrusion)) - math.sin(self.lever_angle(self.pressed_protrusion))
        )

    @property
    def trigger_v(self) -> float:
        """Trigger tip past the board's front edge at the end of travel."""
        return self.contact_rest_v - self.press_fraction * self.contact_travel


ENDSTOP_SPEC = EndstopSpec()


@dataclass(frozen=True)
class EndstopBoard(Hardware):
    """Mechanical endstop board with a lever microswitch. Origin: the front edge of the board's
    bottom face (see :mod:`cadder.hardware.switches`).

    Handles: ``bottom`` (the origin, facing away from the components).
    """

    CATEGORY = "electronics"

    spec: EndstopSpec = ENDSTOP_SPEC
    pressed: bool = False  #: the lever pressed (the trigger at the end of its travel)

    def bom_name(self) -> str:
        return "Endstop Board Lever Microswitch"

    def bom_description(self) -> str:
        return "Endstop board with a lever microswitch (3D-printer type)"

    def ipn_parts(self) -> tuple[str, ...]:
        return ("ENDSTOP", "LEVER")

    def build(self) -> Solid:
        spec = self.spec
        length, width, thickness = spec.pcb
        holes = [
            cylinder(d=spec.hole_dia, h=thickness + 2, fn=16).translate([su * spec.hole_pitch / 2, spec.hole_v, -1])
            for su in (-1, 1)
        ]
        pcb = (cube([width, length, thickness]).translate([-width / 2, -length, 0]) - holes).color("Black")
        body_width, body_height, body_depth = spec.body
        body = (
            cube([body_width, body_height, body_depth])
            .translate([spec.body_u - body_width / 2, spec.body_overhang - body_height, thickness])
            .color("#222")
        )
        connector_width, connector_length, connector_height = spec.connector
        connector = (
            cube([connector_width, connector_length, connector_height])
            .translate([-connector_width / 2, -length - spec.connector_overhang, thickness])
            .color("White")
        )
        protrusion = spec.pressed_protrusion if self.pressed else spec.rest_protrusion
        lever = (
            cube([spec.lever_length, spec.lever_thickness, spec.lever_width])
            .translate([0, -spec.lever_thickness / 2, -spec.lever_width / 2])
            .rotate([0, 0, math.degrees(spec.lever_angle(protrusion))])
            .translate([spec.pivot_u, spec.body_overhang, spec.lever_z])
            .color("Silver")
        )
        return pcb | body | connector | lever

    def standard_handles(self) -> dict[str, HandleSet]:
        return {"bottom": Handle(FLIP, "endstop_board")}

    def keepout(self) -> Solid:
        """The space that must stay free behind the connector for a plug, in the model frame."""
        spec = self.spec
        width = spec.connector[0] + 2 * spec.plug_clearance
        rear_face = -(spec.pcb[0] + spec.connector_overhang)
        return cube(
            [width, rear_face - spec.plug_keepout_v, spec.pcb[2] + spec.connector[2] + spec.plug_clearance]
        ).translate([-width / 2, spec.plug_keepout_v, 0])
