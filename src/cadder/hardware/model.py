"""What every hardware part has in common: :class:`Hardware`, and helpers for its handles."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar

from cadder.component import HandleSet
from cadder.handles import Handle, face_handle
from cadder.naming import CATEGORY_CODES, COTS
from cadder.part import PurchasedPart
from cadder.types import Vec3

if TYPE_CHECKING:
    from pythonscad import Solid

DOWN: Vec3 = (0, 0, -1)
UP: Vec3 = (0, 0, 1)


@dataclass(frozen=True)
class Hardware(PurchasedPart):
    """A vendor part whose fields are its spec: ``SocketHeadScrew(5, 42)``.

    A subclass gives its fields and the three bill-of-materials hooks: :meth:`bom_name` (what to
    buy: "ISO 4762 SHCS M5x16"), :meth:`bom_description` and :meth:`ipn_parts` (the IPN's
    segments: ``("SHCS", "ISO4762", "M5x16")`` of ``COTS-FAST-SHCS-ISO4762-M5x16``), and
    :meth:`build` (the geometry) and :meth:`standard_handles`; the name, description and handles
    follow from them. A part's ``bom`` (:class:`~cadder.naming.BomInfo`) overrides the hooks.
    Equal hardware is interchangeable: one bill-of-materials line, one mesh.

    A spec dataclass with many methods, because its equality is the point. The name, description
    and handles are set in :meth:`__post_init__` rather than being properties: they are
    :class:`~cadder.component.Component` fields that every other part passes in, and a subclass
    can't turn an inherited field into a property. ``dataclasses.replace`` recomputes them.
    """

    #: bill-of-materials group: fastener, bearing, linear motion, motor, belt, extrusion...
    CATEGORY: ClassVar[str] = ""
    #: how it is sourced, the IPN's first segment: ``COTS`` (a catalog standard, any vendor will do)
    #: or ``VEND`` (one maker's model, not substitutable)
    SOURCING: ClassVar[str] = COTS

    name: str = field(init=False, default="")
    description: str = field(init=False, default="")
    handles: Mapping[str, HandleSet] = field(init=False, default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Name, description and handles from the fields."""
        object.__setattr__(self, "name", self.bom.name or self.bom_name())
        object.__setattr__(self, "description", self.bom.description or self.bom_description())
        object.__setattr__(self, "handles", self.standard_handles())

    def bom_name(self) -> str:
        """What to buy, short, unique and ASCII: "ISO 4762 SHCS M5x42"; equal names are
        interchangeable parts."""
        raise NotImplementedError

    def bom_description(self) -> str:
        """What it is, for a person: "ISO 4762 socket-head cap screw, M5x42 mm". Defaults to
        the first sentence of the class's docstring; say more when the spec has more to say."""
        return _first_sentence(type(self).__doc__ or "")

    def ipn_prefix(self) -> str:
        """``COTS-FAST``: the sourcing and the category's code."""
        category = self.CATEGORY
        return f"{self.SOURCING}-{CATEGORY_CODES.get(category) or category.upper()[:4]}"

    def ipn_parts(self) -> tuple[str, ...]:
        """The IPN's segments after the prefix: the type, its standard, its size, its grade."""
        raise NotImplementedError

    def build(self) -> Solid:
        """The model, for fit checks and visuals."""
        raise NotImplementedError

    def standard_handles(self) -> dict[str, HandleSet]:
        """The handles every part of this kind has."""
        return {}


def _first_sentence(doc: str) -> str:
    """A docstring's first sentence, on one line."""
    paragraph = " ".join(doc.strip().split("\n\n")[0].split())
    return paragraph.split(". ")[0].removesuffix(".")


def axial_handle(z: float, normal: Vec3, kind: str, size: float, symmetric: bool = True) -> Handle:
    """A handle on the model's z axis at height ``z``, facing ``normal`` (x along +X)."""
    return Handle(face_handle([0, 0, z], normal), kind, size, symmetric)


def end_faces(height: float, kind: str, size: float, symmetric: bool = True) -> dict[str, HandleSet]:
    """``bottom`` and ``top`` handles of a round part standing on z = 0, ``height`` tall."""
    return {
        "bottom": axial_handle(0, DOWN, kind, size, symmetric),
        "top": axial_handle(height, UP, kind, size, symmetric),
    }
