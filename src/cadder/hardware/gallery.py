"""Every vendor-part model of :mod:`cadder.hardware`, laid out for a visual check.

Each part is placed at fixed coordinates: nothing connects. Not printable.
"""

from collections.abc import Sequence
from functools import partial

from cadder.assembly import Assembly, AssemblyBuilder
from cadder.handles import handle
from cadder.hardware.bearings import B608, B623, B625, LM6UU, LM8UU
from cadder.hardware.belts import IDLER_SPEC, Gt2Belt, Gt2Idler, Gt2Pulley
from cadder.hardware.electrical import C14Inlet, Xt60Female
from cadder.hardware.fasteners import HexBolt, HexNut, SocketHeadScrew, Washer, WoodTNut
from cadder.hardware.fixings import CornerBracket, FurnitureFoot
from cadder.hardware.hinges import Hinge
from cadder.hardware.linear_motion import Scs10uu, Shaft, Sk10
from cadder.hardware.mechanisms import ConstantForceSpring, LevelingFoot, RotaryDamper
from cadder.hardware.motors import Nema17, ServoFt90m, TubularMotor
from cadder.hardware.pulleys import SwivelPulley
from cadder.hardware.stock import AngleBar, FlatBar, RectTube, RoundTube
from cadder.hardware.switches import EndstopBoard
from cadder.hardware.vslot import VWHEEL_SPEC, VSlot, VWheel
from cadder.part import Part

GRID = 60  #: spacing of the first row


def _define_gallery(asm: AssemblyBuilder, extra: Sequence[Part]) -> None:
    """All vendor-part models laid out in rows, ``extra`` at the end of the first."""
    first_row = [
        (Sk10(), 0),
        (Scs10uu(), 0),
        (Nema17(), 0),
        (Gt2Pulley(), 0),
        (Gt2Idler(), IDLER_SPEC.width / 2),
        (VWheel(), VWHEEL_SPEC.outer_dia / 2),
        (ServoFt90m(), 0),
        (EndstopBoard(), 0),
        *((part, 0) for part in extra),
    ]
    for i, (part, z) in enumerate(first_row):
        asm.place(part, at=handle([i * GRID, 0, z]))
    for i, part in enumerate(
        (
            HexBolt.iso4017(8, 30),
            HexNut.iso4032(8),
            Washer.iso7093(8),
            WoodTNut(),
            CornerBracket(),
            FurnitureFoot(30, 15),
        )
    ):
        asm.place(part, at=handle([i * 45, -100, 30]))
    profiles = [
        (VSlot(80, (1, 2)), 0),  # 4020 upright
        (VSlot(80, (1, 1)), 100),  # 2020
        (VSlot(80, (2, 1)), 200),  # 2040 lying flat
        (Shaft(80), 300),
        (Gt2Belt(80), 340),
        (RectTube(40, 20, 2, 80), 400),
        (RoundTube(20, 2, 80), 440),
        (AngleBar(20, 20, 3, 80), 480),
        (FlatBar(20, 3, 80), 520),
    ]
    for part, x in profiles:
        asm.place(part, at=handle([x, 60, 0]))
    for i, m in enumerate((2.5, 3, 4, 5)):
        asm.place(SocketHeadScrew.iso4762(m, 12), at=handle([i * 20, -60, 12]))
        asm.place(HexNut.iso4032(m), at=handle([i * 20, -45, 0]))
        asm.place(Washer.iso7089(m), at=handle([i * 20, -30, 0]))
    for x, bearing in ((100, B608), (130, B625), (155, B623), (180, LM8UU), (205, LM6UU)):
        asm.place(bearing, at=handle([x, -60, 0]))
    asm.place(C14Inlet(), at=handle([0, -120, 0]))
    hinge = Hinge(40, 20, 30, 2, 6)
    asm.place(hinge, at=handle([100, -120, 0]))
    asm.place(hinge.moving_leaf(), at=handle([100, -120, 0]))
    asm.place(SwivelPulley(30, 3, 40), at=handle([160, -120, 40]))
    asm.place(TubularMotor(35, 200, 6, manual_override=True), at=handle([220, -120, 30], (0, 90, 0)))
    asm.place(Xt60Female(), at=handle([60, -120, 0]))
    asm.place(ConstantForceSpring(20, 12, 0.15, 18, 300), at=handle([0, -180, 0]))
    asm.place(RotaryDamper(0.05, 16, 12, 5, 6), at=handle([40, -180, 0]))
    asm.place(LevelingFoot(8, 25, 24, 18, 5000), at=handle([80, -180, 0]))


def hardware_gallery(extra: Sequence[Part] = (), name: str = "hardware_gallery") -> Assembly:
    """An assembly of every vendor-part model, plus a project's own purchased parts
    (``extra``, at the end of the first row), laid out in rows for a visual check."""
    return Assembly(
        name=name,
        description="All vendor-part models laid out in rows for a visual check",
        define=partial(_define_gallery, extra=tuple(extra)),
    )
