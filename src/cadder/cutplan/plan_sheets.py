"""The sheets of one stock: pieces packed by :mod:`cadder.cutplan.sheets`, then laid out with their
cuts and offcuts as :class:`~cadder.cutplan.model.Sheet`."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace

from cadder.cutlist import CutRow
from cadder.cutplan.bars import UNIT, units
from cadder.cutplan.inventory import Leftover, used_once
from cadder.cutplan.model import Bar, GroupPlan, Offcut, PlanOptions, Sheet, SheetCut, SheetPlacement
from cadder.cutplan.sheets import Box, Packed, cut_tree, pack_sheets
from cadder.cutplan.spec import SheetSize, SheetSpec


def plan_sheets(
    stock: str,
    material: str,
    spec: SheetSpec,
    by_label: Mapping[int, CutRow],
    options: PlanOptions,
    leftovers: Sequence[Leftover] = (),
) -> GroupPlan | str:
    """The sheets of one stock, or what is wrong with it.

    A piece's x side is the one along the grain (:attr:`~cadder.part.CutPiece.lengthwise`): with
    ``grain`` it stays along the sheet's length, without it the piece may turn."""
    kerf, trim = units(spec.kerf_mm), units(spec.trim_mm)
    pieces: list[tuple[int, int, int, bool]] = []  # label, extent along x, along y, may turn
    for label, row in by_label.items():
        length, width = units(row.piece.length_mm), units(row.piece.width_mm or 0)
        along, across = (length, width) if row.piece.lengthwise or not spec.grain else (width, length)
        pieces += [(label, along, across, not spec.grain and along != across)] * row.count

    def fits(size: SheetSize, piece: tuple[int, int, int, bool]) -> bool:
        usable_length, usable_width = units(size.length_mm) - 2 * trim, units(size.width_mm) - 2 * trim
        _, along, across, may_turn = piece
        return (along <= usable_length and across <= usable_width) or (
            may_turn and across <= usable_length and along <= usable_width
        )

    largest = max(spec.sizes, key=lambda size: size.length_mm * size.width_mm)
    too_big = sorted({piece[0] for piece in pieces if not fits(largest, piece)})
    if too_big:
        names = ", ".join(f"{by_label[label].part} ({by_label[label].piece.size} mm)" for label in too_big)
        usable = f"{largest.length_mm - 2 * spec.trim_mm:g} × {largest.width_mm - 2 * spec.trim_mm:g}"
        return f"{names} larger than the largest sheet ({usable} mm usable)"
    candidates = [size for size in spec.sizes if all(fits(size, piece) for piece in pieces)]
    if not candidates:
        return "no single sheet size holds every piece"

    def region_of(size: SheetSize) -> tuple[int, int]:
        return units(size.length_mm) - 2 * trim + kerf, units(size.width_mm) - 2 * trim + kerf

    items = [(along + kerf, across + kerf, may_turn) for _, along, across, may_turn in pieces]
    on_hand: list[tuple[SheetSize, Leftover | None]] = [
        (size, None) for size in spec.sizes for _ in range(size.on_hand)
    ]
    on_hand += [(SheetSize(item.length_mm, item.width_mm or 0), item) for item in leftovers for _ in range(item.count)]
    on_hand.sort(key=lambda pair: _area(pair[0]))
    ready = [region_of(size) for size, _ in on_hand]

    def cheapest(size: SheetSize, sheet: Packed) -> tuple[SheetSize, Packed]:
        """The sheet on a cheaper size of stock, if its pieces fit one."""
        members = [box.index for box in sheet.boxes]
        for smaller in sorted(spec.sizes, key=lambda other: (_sheet_price(spec, other), _area(other))):
            if _sheet_price(spec, smaller) >= _sheet_price(spec, size) or not all(
                fits(smaller, pieces[i]) for i in members
            ):
                continue
            again = pack_sheets(
                [items[i] for i in members],
                region_of(smaller),
                max(1, options.effort // 4),
                options.seed,
                (),
                options.strips,
            )
            if len(again) == 1:
                boxes = [replace(box, index=members[box.index]) for box in again[0].boxes]
                return smaller, Packed(boxes, region_of(smaller), None)
        return size, sheet

    best: list[Sheet] | None = None
    best_key: tuple[float, int, int, int] | None = None
    best_used: tuple[Leftover, ...] = ()
    for size in sorted(candidates, key=_area):
        packed = pack_sheets(items, region_of(size), options.effort, options.seed, ready, options.strips)
        boards = [
            (on_hand[sheet.ready][0], sheet) if sheet.ready is not None else cheapest(size, sheet) for sheet in packed
        ]
        sheets = [
            _build_sheet(
                board_size, sheet.boxes, pieces, by_label, spec, kerf, trim, sheet.ready is not None, options.strips
            )
            for board_size, sheet in boards
        ]
        bought = [board_size for board_size, sheet in boards if sheet.ready is None]
        key = (
            sum(_sheet_price(spec, board_size) for board_size in bought),
            len(bought),
            len(sheets),
            sum(len(sheet.cuts) for sheet in sheets),
        )
        if best_key is None or key < best_key:
            best, best_key = sheets, key
            taken = [on_hand[sheet.ready][1] for _, sheet in boards if sheet.ready is not None]
            best_used = used_once([item for item in taken if item is not None])
    assert best is not None
    return GroupPlan(stock, material, spec, _collapse_sheets(best), best_used)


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
    strips: bool = False,
) -> Sheet:
    """A sheet with its packed ``boxes``: the pieces, the cuts to make them in order, the offcuts."""
    region = (0, 0, units(size.length_mm) - 2 * trim + kerf, units(size.width_mm) - 2 * trim + kerf)
    nodes, free = cut_tree(region, boxes, strips)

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
