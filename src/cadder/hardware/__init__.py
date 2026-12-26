"""Vendor parts: fasteners, bearings, belts, motors (steppers, servos, tubular motors), V-slot,
angle brackets and feet, linear motion, switches, connectors, hinges, rope pulleys, mechanisms (constant-force springs,
rotary dampers, levelling feet) and metal stock. Dimensions in mm.

Each part is a :class:`~cadder.hardware.model.Hardware` class whose fields are its spec
(``SocketHeadScrew.iso4762(5, 42)``, ``Bearing(8, 22, 7, "608")``): ``part.solid()`` is its model and
``part.handles`` its standard handles, which follow the convention of :mod:`cadder.handles` and
are listed in each class's docstring. Dimension tables are frozen ``*Spec`` dataclasses with a
module-level instance (e.g. ``SK10_SPEC``); a fastener standard's is a dict by thread size (e.g.
``ISO_4032``). Models are for fit checks and visuals only; holes
for parts are built from the specs plus the project's print tolerances
(:class:`cadder.printing.Tolerances`), never by cutting with a model. Values marked ``ASSUMED``
are catalog numbers awaiting a measurement.
"""

from cadder.hardware.bearings import B608, B623, B625, LM6UU, LM8UU, LM10UU, Bearing
from cadder.hardware.belts import GT2_SPEC, IDLER_SPEC, PULLEY_SPEC, Gt2Belt, Gt2Idler, Gt2Pulley, steps_per_mm
from cadder.hardware.electrical import C14_INLET_SPEC, XT60_SPEC, C14Inlet, Xt60Female, xt60_body_section
from cadder.hardware.fasteners import (
    COARSE_PITCH,
    DIN_7984,
    ISO_4017,
    ISO_4032,
    ISO_4762,
    ISO_7089,
    ISO_7093,
    STOCK_LENGTHS,
    CountersunkScrew,
    HexBolt,
    HexNut,
    SocketHeadScrew,
    Spring,
    TNut,
    Washer,
    WoodTNut,
    by_size,
    stock_length,
    through_nut_length,
)
from cadder.hardware.fixings import CornerBracket, FurnitureFoot
from cadder.hardware.hinges import Hinge, HingeLeaf
from cadder.hardware.linear_motion import SCS10UU_SPEC, SK10_SPEC, Scs10uu, Shaft, Sk10
from cadder.hardware.mechanisms import ConstantForceSpring, LevelingFoot, RotaryDamper
from cadder.hardware.model import Hardware
from cadder.hardware.motors import (
    FT90M_SPEC,
    NEMA17_SPEC,
    Nema17,
    ServoFt90m,
    ServoHorn,
    TubularMotor,
    horn_hole_radii,
)
from cadder.hardware.pulleys import SwivelPulley
from cadder.hardware.stock import (
    AngleBar,
    FlatBar,
    RectTube,
    RoundTube,
    Stock,
    along_x,
    angle_section,
    flat_bar_section,
    rect_tube_section,
    round_tube_section,
)
from cadder.hardware.switches import ENDSTOP_SPEC, EndstopBoard
from cadder.hardware.vslot import ECCENTRIC_SPEC, VSLOT_SPEC, VWHEEL_SPEC, EccentricSpacer, VSlot, VWheel

__all__ = [
    "B608",
    "B623",
    "B625",
    "C14_INLET_SPEC",
    "COARSE_PITCH",
    "DIN_7984",
    "ECCENTRIC_SPEC",
    "ENDSTOP_SPEC",
    "FT90M_SPEC",
    "GT2_SPEC",
    "IDLER_SPEC",
    "ISO_4017",
    "ISO_4032",
    "ISO_4762",
    "ISO_7089",
    "ISO_7093",
    "LM6UU",
    "LM8UU",
    "LM10UU",
    "NEMA17_SPEC",
    "PULLEY_SPEC",
    "SCS10UU_SPEC",
    "SK10_SPEC",
    "STOCK_LENGTHS",
    "VSLOT_SPEC",
    "VWHEEL_SPEC",
    "XT60_SPEC",
    "AngleBar",
    "Bearing",
    "C14Inlet",
    "ConstantForceSpring",
    "CornerBracket",
    "CountersunkScrew",
    "EccentricSpacer",
    "EndstopBoard",
    "FlatBar",
    "FurnitureFoot",
    "Gt2Belt",
    "Gt2Idler",
    "Gt2Pulley",
    "Hardware",
    "HexBolt",
    "HexNut",
    "Hinge",
    "HingeLeaf",
    "LevelingFoot",
    "Nema17",
    "RectTube",
    "RotaryDamper",
    "RoundTube",
    "Scs10uu",
    "ServoFt90m",
    "ServoHorn",
    "Shaft",
    "Sk10",
    "SocketHeadScrew",
    "Spring",
    "Stock",
    "SwivelPulley",
    "TNut",
    "TubularMotor",
    "VSlot",
    "VWheel",
    "Washer",
    "WoodTNut",
    "Xt60Female",
    "along_x",
    "angle_section",
    "by_size",
    "flat_bar_section",
    "horn_hole_radii",
    "rect_tube_section",
    "round_tube_section",
    "steps_per_mm",
    "stock_length",
    "through_nut_length",
    "xt60_body_section",
]  # fmt: skip
