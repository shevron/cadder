"""Hinges: two flat leaves turning on a pin. Dimensions in mm.

A hinge is bought as one piece but its leaves move apart, so it is two parts: :class:`Hinge`,
the fixed leaf with the knuckle and pin (the bill-of-materials line for the whole hinge), and
its :meth:`Hinge.moving_leaf`, reference geometry placed with what it is screwed to (a door).

Model frame of both (the hinge opened flat, 180°): the pin on the X axis from x = 0 to
``length``; the leaves' front faces are on z = 0 (as in a butt hinge, the pin's axis lies on
them, so the leaves close face to face), the leaves behind them, the fixed leaf along -Y and the
moving leaf along +Y; the knuckle is centered on the pin. Let flush into two flush faces (the
leaves' fronts on the faces), the hinge folds forward: the moving leaf turns about +X, and the
faces meet when it has turned 180°.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pythonscad import cylinder

from cadder.component import HandleSet
from cadder.geometry import box
from cadder.handles import Handle, face_handle
from cadder.hardware.model import DOWN, Hardware
from cadder.naming import num, slug
from cadder.part import PartKind

if TYPE_CHECKING:
    from pythonscad import Solid

#: Facets of the knuckle.
KNUCKLE_FN = 32


def _pin_handle() -> Handle:
    # a reference handle: the pin's axis, z along it
    return Handle(face_handle([0, 0, 0], (1, 0, 0), (0, 1, 0)))


@dataclass(frozen=True)
class Hinge(Hardware):
    """Hinge with leaves of any width (a butt or strap hinge): its fixed leaf, knuckle and pin.

    ``length`` along the pin; ``fixed_width`` and ``moving_width`` from the pin's axis to each
    leaf's edge; ``thickness`` of the leaves; ``knuckle_dia``. Handles: ``pin`` (reference: the
    pin's axis at x = 0, z along +X; the moving leaf turns about it, connected ``aligned``),
    ``back`` (the fixed leaf's mounting face, past the knuckle).
    """

    CATEGORY = "hinge"

    length: float
    fixed_width: float
    moving_width: float
    thickness: float
    knuckle_dia: float
    material: str = field(default="", kw_only=True)  #: on the bill of materials ("steel, zinc plated")

    def __post_init__(self) -> None:
        radius = self.knuckle_dia / 2
        if not 2 * self.thickness < self.knuckle_dia < 2 * min(self.fixed_width, self.moving_width):
            raise ValueError(f"hinge: a knuckle of {self.knuckle_dia:g} doesn't fit leaves {self.thickness:g} thick")
        if min(self.length, self.fixed_width, self.moving_width) <= radius:
            raise ValueError("hinge: the leaves must reach past the knuckle")
        super().__post_init__()

    def bom_name(self) -> str:
        name = (
            f"Hinge L{num(self.length)} W{num(self.fixed_width)}+{num(self.moving_width)} T{num(self.thickness)} "
            f"K{num(self.knuckle_dia)}"
        )
        return f"{name} {self.material}" if self.material else name

    def bom_description(self) -> str:
        name = (
            f"Hinge {num(self.length)} mm long, leaves {num(self.fixed_width)} + {num(self.moving_width)} mm wide "
            f"× {num(self.thickness)} mm, knuckle Ø{num(self.knuckle_dia)} mm"
        )
        return f"{name}, {self.material}" if self.material else name

    def ipn_parts(self) -> tuple[str, ...]:
        return (
            "HINGE",
            f"L{num(self.length)}",
            f"W{num(self.fixed_width)}-{num(self.moving_width)}",
            f"T{num(self.thickness)}",
            f"K{num(self.knuckle_dia)}",
            slug(self.material),
        )

    def knuckle(self) -> Solid:
        """The knuckle around the pin, on the X axis."""
        return cylinder(d=self.knuckle_dia, h=self.length, fn=KNUCKLE_FN).rotate([0, 90, 0])

    def leaf_solid(self, y0: float, y1: float) -> Solid:
        """A leaf between ``y0`` and ``y1``, behind the front plane."""
        return box(0, y0, -self.thickness, self.length, y1, 0)

    def back_handle(self, sign: float, width: float) -> Handle:
        """The mounting face of the leaf on the ``sign`` side of the pin, ``width`` wide."""
        y = sign * (self.knuckle_dia / 2 + width) / 2
        return Handle(face_handle([self.length / 2, y, -self.thickness], DOWN), "face")

    def build(self) -> Solid:
        return (self.leaf_solid(-self.fixed_width, 0) | self.knuckle()).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {"pin": _pin_handle(), "back": self.back_handle(-1, self.fixed_width)}

    def moving_leaf(self) -> HingeLeaf:
        """The moving leaf, opened flat in the hinge's model frame (counted with the hinge)."""
        return HingeLeaf(self)


@dataclass(frozen=True)
class HingeLeaf(Hardware):
    """A hinge's moving leaf: reference geometry, bought with its :class:`Hinge`.

    In the hinge's model frame, opened flat (along +Y). Handles: ``pin`` (as the hinge's: connect
    it to the hinge's ``pin`` with ``aligned=True`` and a :class:`~cadder.assembly.Revolute`;
    a positive angle folds it forward), ``back`` (its mounting face).
    """

    CATEGORY = "hinge"

    kind: PartKind = field(default=PartKind.REFERENCE, init=False)
    hinge: Hinge

    def bom_name(self) -> str:
        return f"{self.hinge.bom_name()} moving leaf"

    def bom_description(self) -> str:
        return f"{self.hinge.bom_description()}: moving leaf"

    def ipn_parts(self) -> tuple[str, ...]:
        return (*self.hinge.ipn_parts(), "LEAF")

    def build(self) -> Solid:
        hinge = self.hinge
        return hinge.leaf_solid(hinge.knuckle_dia / 2, hinge.moving_width).color("Silver")

    def standard_handles(self) -> dict[str, HandleSet]:
        return {"pin": _pin_handle(), "back": self.hinge.back_handle(1, self.hinge.moving_width)}
