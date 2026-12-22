"""What a STEP file is made of, independent of the backend: a tree of named parts with placements."""

from collections.abc import Hashable
from dataclasses import dataclass
from typing import Any

from cadder.types import Matrix


@dataclass(frozen=True)
class StepNode:
    """A part (``solid``) or an assembly (``children``) in a STEP file.

    ``placement`` is where it is in its parent's frame (a rigid 4×4 matrix: put a mirror image's
    mirrored geometry in the leaf instead). Leaves with equal ``key`` share one shape in the file,
    however often they are placed (the default key is the solid's identity). ``color``
    repaints every face of a leaf; ``name`` is the instance's, ``product`` the part's.
    """

    name: str
    solid: Any = None  #: a backend's ``Solid``: only an exact one can be written
    children: tuple[StepNode, ...] = ()
    placement: Matrix | None = None
    color: str | None = None
    key: Hashable | None = None
    product: str | None = None  #: the shape's name in the file (default: ``name``; instances of one part share it)

    def __post_init__(self) -> None:
        if (self.solid is None) == (not self.children):
            raise ValueError(f"STEP node {self.name!r} is a part (a solid) or an assembly (children), not both")
