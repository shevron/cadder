"""What every hardware part has in common: :class:`Hardware`, and helpers for its handles."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar

from cadder.component import HandleSet
from cadder.handles import Handle, face_handle
from cadder.part import PurchasedPart
from cadder.types import Vec3

if TYPE_CHECKING:
    from pythonscad import Solid

DOWN: Vec3 = (0, 0, -1)
UP: Vec3 = (0, 0, 1)


@dataclass(frozen=True)
class Hardware(PurchasedPart):
    """A vendor part whose fields are its spec: ``SocketHeadScrew(5, 42)``.

    A subclass gives its fields, :meth:`designation` (the name: what to buy), :meth:`build` (the
    geometry) and :meth:`standard_handles`; the name, description and handles follow from them.
    Equal hardware is interchangeable: one bill-of-materials line, one mesh.
    """

    #: bill-of-materials group: fastener, bearing, linear motion, motor, belt, extrusion...
    CATEGORY: ClassVar[str] = ""

    name: str = field(init=False, default="")
    description: str = field(init=False, default="")
    handles: Mapping[str, HandleSet] = field(init=False, default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Name, description and handles from the fields."""
        object.__setattr__(self, "name", self.designation())
        object.__setattr__(self, "description", _first_sentence(type(self).__doc__ or ""))
        object.__setattr__(self, "handles", self.standard_handles())

    def designation(self) -> str:
        """What to buy: "SHCS M5×42 (ISO 4762)"; equal designations are interchangeable."""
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
