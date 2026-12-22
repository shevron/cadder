"""The stock catalog: what stock is sold in, and what cutting it takes away.

A project registers specs in ``Project.stock``, by what the cut list calls the stock
(:attr:`cadder.part.CutPiece.stock`): ``"Plywood 18 mm"``, or with the material as the cut list
prints it, ``"Square tube 20×20×2 (S235)"``. Lengths are mm, prices in the project's currency.
"""

from collections.abc import Mapping
from dataclasses import dataclass


def _check_sizes(what: str, kerf_mm: float, trim_mm: float, min_offcut_mm: float, count: int) -> None:
    if count == 0:
        raise ValueError(f"{what}: give at least one size")
    if kerf_mm < 0 or trim_mm < 0 or min_offcut_mm < 0:
        raise ValueError(
            f"{what}: kerf {kerf_mm:g}, trim {trim_mm:g} and min_offcut_mm {min_offcut_mm:g} can't be negative"
        )


@dataclass(frozen=True)
class SheetSize:
    """A size a sheet is sold in; ``on_hand`` sheets of it are already in the workshop. ``length_mm`` is
    along the grain (usually the longer side: a leftover may be wider than it is long)."""

    length_mm: float
    width_mm: float
    price: float | None = None
    on_hand: int = 0

    def __post_init__(self) -> None:
        if self.length_mm <= 0 or self.width_mm <= 0:
            raise ValueError(f"sheet {self.length_mm:g} × {self.width_mm:g}: sizes must be larger than 0")
        if self.on_hand < 0 or (self.price is not None and self.price < 0):
            raise ValueError(f"sheet {self.length_mm:g} × {self.width_mm:g}: price and on_hand can't be negative")


@dataclass(frozen=True)
class BarLength:
    """A length a bar is sold in; ``on_hand`` bars of it are already in the workshop."""

    length_mm: float
    price: float | None = None
    on_hand: int = 0

    def __post_init__(self) -> None:
        if self.length_mm <= 0:
            raise ValueError(f"bar {self.length_mm:g}: the length must be larger than 0")
        if self.on_hand < 0 or (self.price is not None and self.price < 0):
            raise ValueError(f"bar {self.length_mm:g}: price and on_hand can't be negative")


@dataclass(frozen=True)
class SheetSpec:
    """Sheet stock (plywood, MDF, plate), or a wide board: pieces are cut by guillotine cuts."""

    sizes: tuple[SheetSize, ...]
    kerf_mm: float = 3.0  #: what the saw takes away
    trim_mm: float = 0  #: squared off every edge of a new sheet (0: the edge is straight)
    grain: bool = False  #: pieces keep their x (the grain) along the sheet's length
    min_offcut_mm: float = 150  #: a leftover larger than this both ways is kept, not waste
    #: for a board (a long narrow sheet, ``grain=True``) that parts cut to length are ripped from: its
    #: thickness, so that a part's other side is the width of its strip (None: its smaller side)
    thickness_mm: float | None = None

    def __post_init__(self) -> None:
        _check_sizes("sheet stock", self.kerf_mm, self.trim_mm, self.min_offcut_mm, len(self.sizes))


@dataclass(frozen=True)
class BarSpec:
    """Stock cut to length: tube, angle, flat bar, lumber."""

    lengths: tuple[BarLength, ...]
    kerf_mm: float = 3.0
    trim_mm: float = 0  #: squared off each end of a new bar
    min_offcut_mm: float = 300  #: a leftover longer than this is kept, not waste
    #: the section looks the same after a half turn about the bar's axis (a rectangular or round
    #: tube, a flat bar) and the pieces are plain cuts (any holes come after): mitered pieces may then
    #: be cut from either face, and neighbors with parallel faces share a cut and nest into each
    #: other's wedge, which saves the section's width times the tangent of the angle per joint
    interlock: bool = False

    def __post_init__(self) -> None:
        _check_sizes("bar stock", self.kerf_mm, self.trim_mm, self.min_offcut_mm, len(self.lengths))


StockSpec = SheetSpec | BarSpec


def parse_sheet_size(text: str) -> tuple[float, float]:
    """``"2440x1220"`` (or ``2440×1220``, ``2440,1220``, either order) as (longer side, shorter side)."""
    parts = text.lower().replace("×", "x").replace(",", "x").split("x")
    if len(parts) != 2:
        raise ValueError(f"sheet size {text!r}: give it as LENGTHxWIDTH, e.g. 2440x1220")
    first, second = (float(part) for part in parts)
    return max(first, second), min(first, second)


def find_spec(catalog: Mapping[str, StockSpec], stock: str, material: str = "") -> StockSpec | None:
    """The spec of a cut list group: ``"stock (material)"`` if the catalog has it, else
    ``"stock"``; ``None`` if neither is there."""
    if material and (found := catalog.get(f"{stock} ({material})")) is not None:
        return found
    return catalog.get(stock)
