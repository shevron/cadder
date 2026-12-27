"""The sheets of one stock: pieces packed by :mod:`cadder.cutplan.sheets`, then laid out with their
cuts and offcuts as :class:`~cadder.cutplan.model.Sheet`."""

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace

from cadder.cutlist import CutRow
from cadder.cutplan.bars import UNIT, units
from cadder.cutplan.model import Bar, Offcut, PlanOptions, Sheet, SheetCut, SheetPlacement
from cadder.cutplan.on_hand import Boards, OnHand, by_priority
from cadder.cutplan.request import Layout, Order
from cadder.cutplan.sheets import (
    ANY_CUTS,
    Box,
    CutNode,
    CutRules,
    Packed,
    cut_tree,
    fill_sheets,
    pack_sheets,
    repetition,
)
from cadder.cutplan.spec import SheetSize, SheetSpec

_Piece = tuple[int, int, int, bool]  #: label, extent along x, along y, may turn
_Region = tuple[int, int]
_STAGES = {Layout.RIP_FIRST: "yxy", Layout.CROSSCUT_FIRST: "xyx"}


@dataclass(frozen=True)
class _Layout:
    """A way to cut one stock: each sheet's size and what is on it, and the pieces on no sheet."""

    sheets: list[tuple[SheetSize, Packed]]
    uncut: list[int]
    no_single_size: bool = False  #: every piece left fits some sheet on sale, but no size holds them all


def plan_sheets(
    spec: SheetSpec,
    for_sale: Sequence[SheetSize],
    by_label: Mapping[int, CutRow],
    options: PlanOptions,
    on_hand: Sequence[OnHand] = (),
) -> Boards:
    """The sheets of one stock: the ones ``on_hand`` are filled first, by priority, and what is left is
    cut from sheets ``for_sale``."""
    return _SheetPlanner(spec, for_sale, by_label, options, on_hand).plan()


class _SheetPlanner:
    """Plans the sheets of one stock.

    A piece's x side is the one along the grain (:attr:`~cadder.part.CutPiece.lengthwise`): with
    ``grain`` it stays along the sheet's length, without it the piece may turn."""

    def __init__(
        self,
        spec: SheetSpec,
        for_sale: Sequence[SheetSize],
        by_label: Mapping[int, CutRow],
        options: PlanOptions,
        on_hand: Sequence[OnHand],
    ) -> None:
        self.spec, self.for_sale, self.by_label, self.options = spec, for_sale, by_label, options
        self.kerf, self.trim = units(spec.kerf_mm), units(spec.trim_mm)
        longest = options.cutting.max_cut_mm
        self.rules = CutRules(
            _STAGES.get(options.cutting.layout or Layout.FREE, ""),
            units(longest) + self.kerf if longest else None,
            options.cutting.order is Order.MIDDLE_OUT,
        )
        self.tiers = by_priority(on_hand)
        self.ready = [item for tier in self.tiers for item in tier]
        self.pieces: list[_Piece] = []
        for label, row in by_label.items():
            length, width = units(row.piece.length_mm), units(row.piece.width_mm or 0)
            along, across = (length, width) if row.piece.lengthwise or not spec.grain else (width, length)
            self.pieces += [(label, along, across, not spec.grain and along != across)] * row.count
        self.items = [(along + self.kerf, across + self.kerf, turns) for _, along, across, turns in self.pieces]

    def plan(self) -> Boards:
        """The best of the ways to fill the sheets on hand, each with the cheapest sheets for the rest."""
        best = min(self._layouts(), key=self._key)
        sheets = [
            _build_sheet(
                size,
                sheet.boxes,
                self.pieces,
                self.by_label,
                self.spec,
                self.kerf,
                self.trim,
                sheet.ready is not None,
                self.rules,
            )
            for size, sheet in best.sheets
        ]
        used = tuple(self.ready[sheet.ready] for _, sheet in best.sheets if sheet.ready is not None)
        return Boards(_collapse_sheets(sheets), used, self._problem(best))

    def _layouts(self) -> Iterator[_Layout]:
        """Each way to fill the sheets on hand, with the rest on sheets to buy; and all of it packed at
        once, as filling the sheets on hand first can leave pieces that need one more sheet."""
        everything = range(len(self.items))
        unsold = [index for index in everything if not any(self._fits(size, index) for size in self.for_sale)]
        if not self.ready:
            yield self._bought([], everything)
            return
        regions = [[self._region(_size(item)) for item in tier] for tier in self.tiers]
        effort, seed, rules = self.options.effort, self.options.seed, self.rules
        for filling in fill_sheets(self.items, regions, effort, seed, rules, unsold):
            yield self._bought([self._tidied(sheet) for sheet in filling.sheets], filling.rest)
        for size in self.for_sale:
            if all(self._fits(size, index) for index in everything):
                ready = [region for tier in regions for region in tier]
                for shuffled in self._searches(size):
                    packed = pack_sheets(self.items, self._region(size), effort, seed, ready, rules, shuffled)
                    yield _Layout([self._sized(size, sheet) for sheet in packed], [])

    def _bought(self, filled: Sequence[Packed], rest: Sequence[int]) -> _Layout:
        """The sheets on hand as ``filled``, and the cheapest sheets found for the ``rest``."""
        sheets = [(_size(self.ready[sheet.ready or 0]), sheet) for sheet in filled]
        members = [index for index in rest if any(self._fits(size, index) for size in self.for_sale)]
        uncut = [index for index in rest if index not in set(members)]
        if not members:
            return _Layout(sheets, uncut)
        found = []
        for size in sorted(self.for_sale, key=_area):
            if all(self._fits(size, index) for index in members):
                for shuffled in self._searches(size):
                    packed = self._pack(members, size, self.options.effort, shuffled)
                    found.append(_Layout([*sheets, *(self._sized(size, sheet) for sheet in packed)], uncut))
        return min(found, key=self._key) if found else _Layout(sheets, list(rest), no_single_size=True)

    def _key(self, layout: _Layout) -> tuple[object, ...]:
        """Smaller is better: what is not cut, the cuts that are too long, the cost, then as much as
        possible cut from the sheets on hand by priority, the sheets, the cuts, the
        material handled (only middle-out), the smaller sheets on hand, and how unlike the cuts are."""
        cut = [0] * len(self.ready)
        for _, sheet in layout.sheets:
            if sheet.ready is not None:
                cut[sheet.ready] = sum(self._piece_area(box.index) for box in sheet.boxes)
        amounts = iter(cut)
        return (
            sum(self._piece_area(index) for index in layout.uncut),
            sum(self._cuts(sheet)[0] for _, sheet in layout.sheets),
            sum(_sheet_price(self.spec, size) for size, sheet in layout.sheets if sheet.ready is None),
            tuple(-sum(next(amounts) for _ in tier) for tier in self.tiers),
            len(layout.sheets),
            sum(self._cuts(sheet)[1] for _, sheet in layout.sheets),
            sum(self._cuts(sheet)[2] for _, sheet in layout.sheets),
            sum(_area(size) for size, sheet in layout.sheets if sheet.ready is not None),
            repetition([self._tree(sheet) for _, sheet in layout.sheets]),
        )

    def _problem(self, layout: _Layout) -> str:
        """Why pieces are not cut that were to be cut from a sheet to buy."""
        if not layout.uncut or not self.for_sale:
            return ""
        if layout.no_single_size:
            return "no single sheet size holds every piece"
        largest = max(self.for_sale, key=_area)
        rows = [self.by_label[label] for label in sorted({self.pieces[index][0] for index in layout.uncut})]
        names = ", ".join(f"{row.part} ({row.piece.size} mm)" for row in rows)
        trim = 2 * self.spec.trim_mm
        return (
            f"{names} larger than the largest sheet "
            f"({largest.length_mm - trim:g} × {largest.width_mm - trim:g} mm usable)"
        )

    def _pack(self, members: Sequence[int], size: SheetSize, effort: int, shuffled: bool = True) -> list[Packed]:
        """New sheets of ``size`` with the pieces ``members``."""
        items = [self.items[index] for index in members]
        packed = pack_sheets(items, self._region(size), effort, self.options.seed, (), self.rules, shuffled)
        return [_renumbered(sheet, members) for sheet in packed]

    def _searches(self, size: SheetSize) -> tuple[bool, ...]:
        """With and without shuffled orders, to pack sheets of ``size``. The search does not know prices:
        with a cheaper size on sale, the layout with fewer cuts that shuffled orders find may leave no
        sheet that can be a cheaper one."""
        price = _sheet_price(self.spec, size)
        return (True, False) if any(_sheet_price(self.spec, other) < price for other in self.for_sale) else (True,)

    def _sized(self, size: SheetSize, sheet: Packed) -> tuple[SheetSize, Packed]:
        """The sheet with its size: its own if it is on hand, or a cheaper one if its pieces fit one."""
        if sheet.ready is not None:
            return _size(self.ready[sheet.ready]), sheet
        members = [box.index for box in sheet.boxes]
        for smaller in sorted(self.for_sale, key=lambda other: (_sheet_price(self.spec, other), _area(other))):
            if _sheet_price(self.spec, smaller) < _sheet_price(self.spec, size) and all(
                self._fits(smaller, index) for index in members
            ):
                again = self._pack(members, smaller, max(1, self.options.effort // 4))
                if len(again) == 1 and self._cuts(again[0])[0] <= self._cuts(sheet)[0]:
                    return smaller, again[0]
        return size, sheet

    def _tidied(self, sheet: Packed) -> Packed:
        """A sheet on hand with the same pieces laid out for fewer cuts, if there is such a layout."""
        members = [box.index for box in sheet.boxes]
        items, effort = [self.items[index] for index in members], max(1, self.options.effort // 4)
        again = pack_sheets(items, sheet.region, effort, self.options.seed, (), self.rules)
        if len(again) > 1 or self._rank(again[0]) >= self._rank(sheet):
            return sheet
        return replace(_renumbered(again[0], members), ready=sheet.ready)

    def _cuts(self, sheet: Packed) -> tuple[int, int, int]:
        """How many cuts of a sheet are too long, how many there are, and the material they handle."""
        cuts = self._tree(sheet)
        return self.rules.long_cuts(cuts), len(cuts), self.rules.handled(cuts)

    def _rank(self, sheet: Packed) -> tuple[int, ...]:
        """Smaller is better, for two layouts of the same pieces on a sheet."""
        return *self._cuts(sheet), *repetition([self._tree(sheet)])

    def _tree(self, sheet: Packed) -> list[CutNode]:
        """The cuts of a sheet."""
        return cut_tree((0, 0, *sheet.region), sheet.boxes, self.rules)[0]

    def _region(self, size: SheetSize) -> _Region:
        """What can be used of a sheet, and a kerf (:mod:`cadder.cutplan.sheets`)."""
        return (
            units(size.length_mm) - 2 * self.trim + self.kerf,
            units(size.width_mm) - 2 * self.trim + self.kerf,
        )

    def _fits(self, size: SheetSize, index: int) -> bool:
        (length, width), (along, across, may_turn) = self._region(size), self.items[index]
        return (along <= length and across <= width) or (may_turn and across <= length and along <= width)

    def _piece_area(self, index: int) -> int:
        _, along, across, _ = self.pieces[index]
        return along * across


def _size(item: OnHand) -> SheetSize:
    return SheetSize(item.stock.length_mm, item.stock.width_mm or 0)


def _renumbered(sheet: Packed, members: Sequence[int]) -> Packed:
    """A sheet packed from some of the pieces, with their numbers among all of them."""
    return replace(sheet, boxes=[replace(box, index=members[box.index]) for box in sheet.boxes])


def _area(size: SheetSize) -> float:
    return size.length_mm * size.width_mm


def _sheet_price(spec: SheetSpec, size: SheetSize) -> float:
    """What a sheet costs: its price, or its area if some size has none."""
    if size.price is not None and all(other.price is not None for other in spec.sizes):
        return size.price
    return size.length_mm * size.width_mm


def _build_sheet(
    size: SheetSize,
    boxes: Sequence[Box],
    pieces: Sequence[tuple[int, int, int, bool]],
    by_label: Mapping[int, CutRow],
    spec: SheetSpec,
    kerf: int,
    trim: int,
    from_stock: bool = False,
    rules: CutRules = ANY_CUTS,
) -> Sheet:
    """A sheet with its packed ``boxes``: the pieces, the cuts to make them in order, the offcuts."""
    region = (0, 0, units(size.length_mm) - 2 * trim + kerf, units(size.width_mm) - 2 * trim + kerf)
    nodes, free = cut_tree(region, boxes, rules)

    def mm(value: int) -> float:
        return value / UNIT

    def placed(box: Box) -> SheetPlacement:
        label = pieces[box.index][0]
        outline = by_label[label].piece.outline
        length, width = mm(box.width - kerf), mm(box.height - kerf)
        rotated = outline is not None and outline.quarter_turn_needed(length, width)
        return SheetPlacement(
            label,
            by_label[label].part,
            mm(trim + box.x),
            mm(trim + box.y),
            length,
            width,
            box.turned,
            outline.area_mm2 if outline else 0.0,
            rotated,
        )

    placements = tuple(placed(box) for box in sorted(boxes, key=lambda box: (box.y, box.x)))
    cuts = []
    for node in nodes:
        x, y, width, height = node.region
        if node.axis == "x":  # the line x = at: the mark is the end of what lies before it
            cuts.append(
                SheetCut(
                    node.number,
                    "x",
                    mm(trim + node.at - kerf),
                    mm(node.at - kerf - x),
                    mm(trim + y),
                    mm(trim + y + height - kerf),
                    (mm(trim + x), mm(trim + y), mm(width - kerf), mm(height - kerf)),
                    rules.breaks(node.axis, node.region),
                )
            )
        else:
            cuts.append(
                SheetCut(
                    node.number,
                    "y",
                    mm(trim + node.at - kerf),
                    mm(node.at - kerf - y),
                    mm(trim + x),
                    mm(trim + x + width - kerf),
                    (mm(trim + x), mm(trim + y), mm(width - kerf), mm(height - kerf)),
                    rules.breaks(node.axis, node.region),
                )
            )
    offcuts = tuple(
        Offcut(
            mm(trim + x),
            mm(trim + y),
            mm(width - kerf),
            mm(height - kerf),
            mm(min(width, height) - kerf) > spec.min_offcut_mm,
        )
        for x, y, width, height in sorted(free, key=lambda rect: (rect[1], rect[0]))
        if width > kerf and height > kerf
    )
    return Sheet(size, mm(trim), mm(kerf), spec.grain, placements, tuple(cuts), offcuts, from_stock)


def _collapse_sheets(sheets: Sequence[Sheet]) -> tuple[tuple[Bar | Sheet, int], ...]:
    """Identical sheets (the same size, the same pieces in the same places) as one with a count;
    the ones from stock first."""
    layouts = tuple[tuple[int, float, float, bool], ...]
    counts: Counter[tuple[bool, float, int, layouts]] = Counter()
    first: dict[tuple[bool, float, int, layouts], Sheet] = {}
    for sheet in sheets:
        layout = tuple((p.label, p.x_mm, p.y_mm, p.turned) for p in sheet.placements)
        key = (not sheet.from_stock, -sheet.size.length_mm * sheet.size.width_mm, -len(layout), layout)
        counts[key] += 1
        first.setdefault(key, sheet)
    return tuple((first[key], counts[key]) for key in sorted(counts))
