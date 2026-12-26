"""The data model of a cut plan: what to buy and where each piece and cut is.

Plain frozen data, in mm. A *board* is a bar (:class:`Bar`) or a sheet (:class:`Sheet`); a
:class:`GroupPlan` holds the boards of one stock as layouts with a count (identical boards are one
layout). Both kinds give the same accounting in their own unit (mm of length, or mm² of area):
``bought_amount`` = ``pieces_amount`` + ``kerf_amount`` + ``kept_amount`` + ``waste_amount``.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise

from cadder.cutplan.inventory import Leftover, merge, subtract
from cadder.cutplan.request import CutRequest, CuttingRules
from cadder.cutplan.spec import BarLength, BarSpec, SheetSize, SheetSpec
from cadder.miters import NO_MITER, Miter
from cadder.outlines import Outline


@dataclass(frozen=True)
class PlanOptions:
    """What the caller may change about a plan."""

    kerf_mm: float | None = None  #: replaces every spec's kerf
    seed: int = 0
    effort: int = 100  #: restarts of the search (not a time: the plan must not depend on the machine)
    default_bar_mm: float | None = None  #: the length of bars for bar stock without a spec
    default_sheet_mm: tuple[float, float] | None = None  #: the size (longer side first) of sheets without a spec
    cutting: CuttingRules = field(default_factory=CuttingRules)  #: which cuts sheets are cut by
    buy: bool = True  #: buy what the stock on hand doesn't hold (False: those pieces are not cut)


@dataclass(frozen=True)
class PartLine:
    """A part on the cut list, as the drawings number it: its longer side, and its shorter one
    if it is cut from sheet."""

    label: int
    part: str
    stock: str
    material: str
    length_mm: float
    count: int
    width_mm: float | None = None
    start_miter: Miter = NO_MITER  #: a bar piece's ends
    end_miter: Miter = NO_MITER
    outline: Outline | None = None  #: a sheet part's true shape, if it is not a rectangle


# --- bars --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Placement:
    """A piece on a bar: from ``start_mm`` (from the bar's left end) for ``length_mm``."""

    label: int
    part: str
    start_mm: float
    length_mm: float  #: long point to long point if an end is mitered
    start_miter: Miter = NO_MITER  #: the ends as the piece lies in the bar (see ``orientation``)
    end_miter: Miter = NO_MITER
    #: its start is shared with the end of the piece before: one cut makes both (interlocking miters)
    joined: bool = False
    #: ``""``: as modeled; ``"flipped"``: half a turn about the bar's axis, ``"reversed"``: end for
    #: end, or both (only for stock that ``interlock``s)
    orientation: str = ""


@dataclass(frozen=True)
class Cut:
    """A cut, ``at_mm`` from the bar's left end (the end of the piece: saw on the waste side; for a
    mitered end, at its long point), with the saw at ``angle_deg`` from square (0: a square cut)."""

    number: int
    at_mm: float
    angle_deg: float = 0.0
    #: it ends the piece before and starts the next one (their faces are parallel)
    shared: bool = False
    #: the piece of the bar it divides: where that starts (from the bar's left end), and how long it is
    piece_start_mm: float = 0.0
    piece_length_mm: float = 0.0

    @property
    def offset_mm(self) -> float:
        """Where the cut is, from the left end of the piece it divides."""
        return self.at_mm - self.piece_start_mm


@dataclass(frozen=True)
class Bar:
    """One bar and what is cut from it."""

    size: BarLength
    trim_mm: float  #: taken off each end
    kerf_mm: float  #: along the bar (at the steepest miter of the stock, if any is mitered)
    placements: tuple[Placement, ...]
    cuts: tuple[Cut, ...]
    offcut_mm: float  #: what is left after the last cut
    reusable: bool  #: the offcut is long enough to keep
    from_stock: bool = False  #: a bar already in the workshop, not bought

    @property
    def from_the_left(self) -> bool:
        """The cuts are made from the left end to the right, so that end stays there to measure from."""
        return all(before.at_mm <= after.at_mm for before, after in pairwise(self.cuts))

    @property
    def pieces_mm(self) -> float:
        """The length of the pieces' material: each piece's length less half the setback of each of its
        mitered ends (the wedge is not there), as a bar section's mean length."""
        return sum(
            placement.length_mm - (placement.start_miter.setback_mm + placement.end_miter.setback_mm) / 2
            for placement in self.placements
        )

    @property
    def wedge_mm(self) -> float:
        """The wedges of mitered ends that no neighbor nests into (as a mean length): half the setback
        of each end that does not share its cut with the next piece."""
        total = 0.0
        for index, placement in enumerate(self.placements):
            if not placement.joined:
                total += placement.start_miter.setback_mm / 2
            if index + 1 == len(self.placements) or not self.placements[index + 1].joined:
                total += placement.end_miter.setback_mm / 2
        return total

    @property
    def kerf_total_mm(self) -> float:
        """What the cuts took away (the last one, of an offcut shorter than a kerf, took less)."""
        return self.size.length_mm - 2 * self.trim_mm - self.pieces_mm - self.wedge_mm - self.offcut_mm

    @property
    def waste_mm(self) -> float:
        """What is neither a piece, a kept offcut nor kerf: the trimmed ends, the wedges of mitered ends
        and a short remainder."""
        return 2 * self.trim_mm + self.wedge_mm + (0 if self.reusable else self.offcut_mm)

    @property
    def bought_amount(self) -> float:
        """The bar's length."""
        return self.size.length_mm

    @property
    def pieces_amount(self) -> float:
        """The length of the pieces."""
        return self.pieces_mm

    @property
    def kerf_amount(self) -> float:
        """The length the cuts took."""
        return self.kerf_total_mm

    @property
    def kept_amount(self) -> float:
        """The offcut, if it is long enough to keep."""
        return self.offcut_mm if self.reusable else 0

    @property
    def waste_amount(self) -> float:
        """The trimmed ends and a short remainder."""
        return self.waste_mm


# --- sheets ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SheetPlacement:
    """A piece on a sheet: its lower left corner at (``x_mm``, ``y_mm``) from the sheet's, ``length_mm``
    along x (the sheet's long side, the grain) and ``width_mm`` along y. ``turned``: 90° from how the
    part lies on the cutting sheet (its x along the grain), so only where grain does not matter."""

    label: int
    part: str
    x_mm: float
    y_mm: float
    length_mm: float
    width_mm: float
    turned: bool
    #: a shaped part (not a rectangle): ``length_mm`` × ``width_mm`` is the box around it, ``area_mm2``
    #: its own area, and ``rotated``: it lies a quarter turn counterclockwise from its own frame
    area_mm2: float = 0.0
    rotated: bool = False

    @property
    def material_mm2(self) -> float:
        """The area of the piece itself: its shape's, or the whole box."""
        return self.area_mm2 or self.length_mm * self.width_mm


@dataclass(frozen=True)
class SheetCut:
    """A cut through the whole of ``region`` (``x_mm``, ``y_mm``, ``length_mm``, ``width_mm``: the
    piece of sheet it divides). ``axis`` "x": along the line x = ``at_mm`` (a crosscut, across the
    sheet's length); "y": along y = ``at_mm`` (a rip, along it). ``at_mm`` is the end of what lies
    before the cut (saw on the waste side), ``offset_mm`` the same from the region's edge;
    the cut runs from ``start_mm`` to ``end_mm`` along the other axis."""

    number: int
    axis: str
    at_mm: float
    offset_mm: float
    start_mm: float
    end_mm: float
    region: tuple[float, float, float, float]
    too_long: bool = False  #: longer than the longest cut the workshop can make (``max_cut_mm``)

    @property
    def length_mm(self) -> float:
        """How long the cut is."""
        return self.end_mm - self.start_mm


@dataclass(frozen=True)
class Offcut:
    """What is left of a sheet where no piece goes: a rectangle, worth keeping if ``reusable``."""

    x_mm: float
    y_mm: float
    length_mm: float
    width_mm: float
    reusable: bool

    @property
    def area_mm2(self) -> float:
        """Its area."""
        return self.length_mm * self.width_mm


@dataclass(frozen=True)
class Sheet:
    """One sheet and what is cut from it."""

    size: SheetSize
    trim_mm: float  #: squared off each edge
    kerf_mm: float
    grain: bool
    placements: tuple[SheetPlacement, ...]
    cuts: tuple[SheetCut, ...]
    offcuts: tuple[Offcut, ...]
    from_stock: bool = False  #: a sheet already in the workshop, not bought

    @property
    def bought_amount(self) -> float:
        """The sheet's area (mm²)."""
        return self.size.length_mm * self.size.width_mm

    @property
    def pieces_amount(self) -> float:
        """The area of the pieces."""
        return sum(placement.material_mm2 for placement in self.placements)

    @property
    def kept_amount(self) -> float:
        """The area of the offcuts worth keeping."""
        return sum(offcut.area_mm2 for offcut in self.offcuts if offcut.reusable)

    @property
    def waste_amount(self) -> float:
        """The trimmed edges, the small offcuts and what is cut out of shaped pieces' boxes."""
        usable = (self.size.length_mm - 2 * self.trim_mm) * (self.size.width_mm - 2 * self.trim_mm)
        cutouts = sum(p.length_mm * p.width_mm - p.material_mm2 for p in self.placements)
        small = sum(offcut.area_mm2 for offcut in self.offcuts if not offcut.reusable)
        return self.bought_amount - usable + cutouts + small

    @property
    def kerf_amount(self) -> float:
        """The area the saw took."""
        return self.bought_amount - self.pieces_amount - self.kept_amount - self.waste_amount


Board = Bar | Sheet


@dataclass(frozen=True)
class GroupPlan:
    """The boards of one stock (and material): ``(board, how many identical)``."""

    stock: str
    material: str
    spec: BarSpec | SheetSpec
    boards: tuple[tuple[Bar | Sheet, int], ...]
    #: the leftovers of the inventory file this group is cut from (:mod:`cadder.cutplan.inventory`)
    leftovers_used: tuple[Leftover, ...] = ()

    @property
    def title(self) -> str:
        """``"Square tube 20×20×2 (S235)"``, as the cut list prints it."""
        return self.stock + (f" ({self.material})" if self.material else "")

    @property
    def kind(self) -> str:
        """``"bar"`` or ``"sheet"``."""
        return "sheet" if isinstance(self.spec, SheetSpec) else "bar"

    @property
    def noun(self) -> str:
        """What its boards are called: ``"bar"``, ``"sheet"``, or ``"board"`` (a sheet with a thickness
        given: a plank that parts are ripped from)."""
        if isinstance(self.spec, SheetSpec):
            return "board" if self.spec.thickness_mm is not None else "sheet"
        return "bar"

    @property
    def board_count(self) -> int:
        """How many bars or sheets are cut (from stock on hand and bought)."""
        return sum(count for _, count in self.boards)

    @property
    def from_stock_count(self) -> int:
        """How many of them are already in the workshop."""
        return sum(count for board, count in self.boards if board.from_stock)


@dataclass(frozen=True)
class PurchaseLine:
    """Stock to buy: ``count`` bars of ``length_mm``, or sheets of ``length_mm`` × ``width_mm``."""

    stock: str
    material: str
    length_mm: float
    width_mm: float | None
    count: int
    price: float | None  #: of one

    @property
    def cost(self) -> float | None:
        """``count × price``, if there is a price."""
        return None if self.price is None else self.count * self.price

    @property
    def size(self) -> str:
        """``"3000"`` or ``"2440 × 1220"``."""
        text = f"{self.length_mm:.2f}".rstrip("0").rstrip(".")
        if self.width_mm is None:
            return text
        return f"{text} × {self.width_mm:.2f}".rstrip("0").rstrip(".")


@dataclass(frozen=True)
class CutPlan:
    """What to buy and how to cut it. ``problems`` are what could not be planned (no spec for a
    stock, a piece larger than every sheet); ``notes`` are what was left out on purpose."""

    name: str
    parts: tuple[PartLine, ...]
    groups: tuple[GroupPlan, ...]
    problems: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    options: PlanOptions = PlanOptions()
    request: CutRequest | None = None  #: what was asked, if the plan was made from a request

    @property
    def uncut(self) -> tuple[PartLine, ...]:
        """The pieces asked for that are on no board, by part: ``problems`` say why, unless the plan was
        asked not to buy."""
        cut = Counter(
            placement.label
            for group in self.groups
            for board, count in group.boards
            for placement in board.placements
            for _ in range(count)
        )
        return tuple(replace(line, count=left) for line in self.parts if (left := line.count - cut[line.label]))

    def purchase(self) -> list[PurchaseLine]:
        """The stock to buy, by stock and size (not what is cut from stock on hand)."""
        return self._lines(from_stock=False)

    def stock_used(self) -> list[PurchaseLine]:
        """The stock on hand that is used, by stock and size (``price`` ``None``: it is not bought)."""
        return self._lines(from_stock=True)

    def _lines(self, from_stock: bool) -> list[PurchaseLine]:
        lines = []
        for group in self.groups:
            counts: Counter[BarLength | SheetSize] = Counter()
            for board, count in group.boards:
                if board.from_stock == from_stock:
                    counts[board.size] += count
            for size, count in sorted(counts.items(), key=lambda item: (item[0].length_mm, _width(item[0]))):
                width = _width(size) or None
                price = None if from_stock else size.price
                lines.append(PurchaseLine(group.stock, group.material, size.length_mm, width, count, price))
        return lines

    def leftovers_kept(self) -> tuple[Leftover, ...]:
        """The offcuts worth keeping that this plan leaves, as inventory entries."""
        kept = []
        for group in self.groups:
            for board, count in group.boards:
                if isinstance(board, Bar):
                    if board.reusable:
                        kept.append(Leftover(group.title, board.offcut_mm, None, count))
                else:
                    kept += [
                        Leftover(group.title, offcut.length_mm, offcut.width_mm, count)
                        for offcut in board.offcuts
                        if offcut.reusable
                    ]
        return merge(kept)

    def leftovers_used(self) -> tuple[Leftover, ...]:
        """The leftovers of the inventory this plan cuts from."""
        return merge(item for group in self.groups for item in group.leftovers_used)

    def inventory_after(self, inventory: Sequence[Leftover]) -> tuple[Leftover, ...]:
        """The inventory once this plan is cut: what it had, less what was used, plus the offcuts kept."""
        return merge([*subtract(inventory, self.leftovers_used()), *self.leftovers_kept()])

    @property
    def total_cost(self) -> float | None:
        """The price of everything to buy; ``None`` if some stock has no price."""
        costs = [line.cost for line in self.purchase()]
        return None if any(cost is None for cost in costs) else sum(c for c in costs if c is not None)


def _width(size: BarLength | SheetSize) -> float:
    return size.width_mm if isinstance(size, SheetSize) else 0
