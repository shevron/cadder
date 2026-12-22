"""The planner: the cut list's rows and the stock catalog in, a :class:`~cadder.cutplan.model.CutPlan` out.

:func:`plan` packs each group of stock (bars with :mod:`cadder.cutplan.bars`, sheets with
:mod:`cadder.cutplan.sheets`) into the sizes the catalog lists, and returns what to buy, the
pieces and cuts of every board, and what could not be planned (``problems``). It does no I/O: the
text, CSV, JSON and PDF are made from the plan by :mod:`cadder.cutplan.report` and
:mod:`cadder.cutplan.draw`.
"""

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from cadder.cutlist import CutRow, stock_groups
from cadder.cutplan.bars import UNIT, fill_on_hand, pack, units
from cadder.cutplan.interlock import pack as interlock_pack
from cadder.cutplan.inventory import Leftover, merge
from cadder.cutplan.model import (
    Bar,
    Cut,
    CutPlan,
    GroupPlan,
    Offcut,
    PartLine,
    Placement,
    PlanOptions,
    Sheet,
    SheetCut,
    SheetPlacement,
)
from cadder.cutplan.sheets import Box, Packed, cut_tree, pack_sheets
from cadder.cutplan.spec import BarLength, BarSpec, SheetSize, SheetSpec, StockSpec, find_spec
from cadder.miters import Miter, joint_saving, kerf_at, orientations
from cadder.part import CutPiece


def plan(
    rows: Sequence[CutRow],
    catalog: Mapping[str, StockSpec],
    options: PlanOptions | None = None,
    name: str = "",
    inventory: Sequence[Leftover] = (),
) -> CutPlan:
    """The cut plan of ``rows`` (:func:`cadder.cutlist.cut_list`) from the stock in ``catalog``
    (``Project.stock()``) and the ``inventory`` of leftovers (:func:`cadder.cutplan.inventory.load_inventory`),
    which is cut first and never bought."""
    options = options or PlanOptions()
    labels = {id(row): number for number, row in enumerate(rows, 1)}
    pieces = {labels[id(row)]: row.piece for row in rows}  # as planned: a strip ripped from a board has a width
    problems: list[str] = []
    notes: list[str] = []
    groups: list[GroupPlan] = []
    for (stock, material), members in stock_groups(rows).items():
        title = stock + (f" ({material})" if material else "")
        by_label = {labels[id(row)]: row for row in members}
        sheet_rows = [row.piece.width_mm is not None for row in members]
        if any(sheet_rows) and not all(sheet_rows):
            problems.append(f"{title}: some parts are cut to length and some from sheet")
            continue
        spec = _spec_for(catalog, stock, material, all(sheet_rows), options)
        if spec is not None and isinstance(spec, SheetSpec) and not any(sheet_rows):
            strips = {label: _strip(row, spec) for label, row in by_label.items()}
            wrong = [f"{by_label[label].part}: {strip}" for label, strip in strips.items() if isinstance(strip, str)]
            if wrong:
                problems.append(f"{title}: its stock is a board, but " + "; ".join(wrong))
                continue
            by_label = {
                label: replace(row, piece=strip)
                for (label, row), strip in zip(by_label.items(), strips.values(), strict=True)
                if not isinstance(strip, str)
            }
            pieces.update({label: row.piece for label, row in by_label.items()})
            sheet_rows = [True] * len(members)
        if spec is None:
            problems.append(_missing(title, all(sheet_rows)))
        elif isinstance(spec, SheetSpec) != all(sheet_rows):
            stock_is, parts_are = (
                ("sheet", "cut to length") if isinstance(spec, SheetSpec) else ("bars", "cut from sheet")
            )
            problems.append(f"{title}: its stock is {stock_is}, but the parts are {parts_are}")
        else:
            if options.kerf_mm is not None:
                spec = replace(spec, kerf_mm=options.kerf_mm)
            leftovers = [
                item for item in inventory if item.stock in (title, stock) and item.is_sheet == all(sheet_rows)
            ]
            if isinstance(spec, SheetSpec):
                found = _plan_sheets(stock, material, spec, by_label, options, leftovers)
            else:
                found = _plan_bars(stock, material, spec, by_label, options, leftovers)
            if isinstance(found, str):
                problems.append(f"{title}: {found}")
            else:
                groups.append(found)
                in_spec = found.from_stock_count - sum(item.count for item in found.leftovers_used)
                if in_spec > 0:
                    notes.append(
                        f"{title}: {in_spec} of the stock on hand is `on_hand` in Project.stock, which a plan cannot "
                        "update: move it to the inventory file, or edit it there"
                    )
    parts = tuple(
        PartLine(
            labels[id(row)],
            row.part,
            row.piece.stock,
            row.piece.material,
            row.piece.length_mm,
            row.count,
            pieces[labels[id(row)]].width_mm,
            row.piece.start_miter,
            row.piece.end_miter,
            row.piece.outline,
        )
        for row in rows
    )
    return CutPlan(name, parts, tuple(groups), tuple(problems), tuple(notes), options)


#: how far a part's section may differ from the board's thickness and still be a strip of it (mm)
_THICKNESS_TOLERANCE = 0.05


def _strip(row: CutRow, spec: SheetSpec) -> CutPiece | str:
    """A part cut to length, as a strip ripped from a board: the same length, and for width the
    side of its section that is not the board's thickness (the larger one, if the thickness is not
    given). The grain runs along the strip. Or why it cannot be one."""
    small, middle = row.piece.section_mm
    if middle <= 0:
        return "its cross section is not known"
    thickness = spec.thickness_mm if spec.thickness_mm is not None else small
    if abs(small - thickness) <= _THICKNESS_TOLERANCE:
        width = middle
    elif abs(middle - thickness) <= _THICKNESS_TOLERANCE:
        width = small
    else:
        return f"its section {small:g} × {middle:g} has no side that is the board's thickness {thickness:g}"
    return replace(row.piece, width_mm=width, lengthwise=True)


def _spec_for(
    catalog: Mapping[str, StockSpec], stock: str, material: str, is_sheet: bool, options: PlanOptions
) -> StockSpec | None:
    """The catalog's spec of a group, or the default size given in the options."""
    spec = find_spec(catalog, stock, material)
    if spec is None and is_sheet and options.default_sheet_mm is not None:
        spec = SheetSpec((SheetSize(*options.default_sheet_mm),))
    if spec is None and not is_sheet and options.default_bar_mm is not None:
        spec = BarSpec((BarLength(options.default_bar_mm),))
    return spec


def _missing(title: str, is_sheet: bool) -> str:
    """The problem of a group with no spec, with a line to paste into ``Project.stock``."""
    if is_sheet:
        return (
            f"no stock defined for {title}: add it to Project.stock, e.g. "
            f'"{title}": SheetSpec((SheetSize(2440, 1220),)), or give --default-sheet'
        )
    return (
        f'no stock defined for {title}: add it to Project.stock, e.g. "{title}": BarSpec((BarLength(3000),)), '
        "or give --default-bar"
    )


# --- bars --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Entry:
    """A piece in a bar: its length (units of 0.01 mm), its ends as it lies there, and how it was turned."""

    label: int
    part: str
    length: int
    start: Miter
    end: Miter
    orientation: str = ""


def _plain_entries(labels_and_lengths: Sequence[tuple[int, int]], by_label: Mapping[int, CutRow]) -> list[_Entry]:
    """Pieces as modeled, longest first."""
    ordered = sorted(labels_and_lengths, key=lambda piece: (-piece[1], piece[0]))
    return [
        _Entry(label, by_label[label].part, length, by_label[label].piece.start_miter, by_label[label].piece.end_miter)
        for label, length in ordered
    ]


def _layout(entries: Sequence[_Entry], kerf: int, interlock: bool) -> tuple[list[int], list[bool], int]:
    """Where each piece starts (from the start of the bar), whether it shares its cut with the piece
    before (only if ``interlock`` and their faces are parallel), and where the last one ends."""
    starts: list[int] = []
    joined: list[bool] = []
    position = 0
    for index, entry in enumerate(entries):
        saving = units(joint_saving(entries[index - 1].end, entry.start)) if interlock and index else 0
        if index:
            position += kerf - saving
        starts.append(position)
        joined.append(saving > 0)
        position += entry.length
    return starts, joined, position


def _plan_bars(
    stock: str,
    material: str,
    spec: BarSpec,
    by_label: Mapping[int, CutRow],
    options: PlanOptions,
    leftovers: Sequence[Leftover] = (),
) -> GroupPlan | str:
    """The bars of one stock, or what is wrong with it. Bars on hand are filled first (they cost
    nothing); what does not fit them is packed into bars to buy."""
    pieces_of = [row.piece for row in by_label.values()]
    angles = [m.angle_deg for piece in pieces_of for m in (piece.start_miter, piece.end_miter)]
    kerf, trim = math.ceil(kerf_at(spec.kerf_mm, angles) * UNIT), units(spec.trim_mm)
    pieces = [(label, units(row.piece.length_mm)) for label, row in by_label.items() for _ in range(row.count)]
    longest_usable = max(units(size.length_mm) - 2 * trim for size in spec.lengths)
    too_long = sorted({label for label, length in pieces if length > longest_usable})
    if too_long:
        names = ", ".join(f"{by_label[label].part} ({by_label[label].piece.length_mm:g} mm)" for label in too_long)
        return f"{names} longer than the longest bar ({longest_usable / UNIT:g} mm usable)"
    on_hand: list[tuple[BarLength, Leftover | None]] = [
        (size, None) for size in spec.lengths for _ in range(size.on_hand)
    ]
    on_hand += [(BarLength(item.length_mm), item) for item in leftovers for _ in range(item.count)]
    on_hand.sort(key=lambda pair: pair[0].length_mm)
    filled, left_over = fill_on_hand(
        [length + kerf for _, length in pieces], [units(size.length_mm) - 2 * trim + kerf for size, _ in on_hand]
    )
    built = [
        _build_bar(size, _plain_entries([pieces[i] for i in indices], by_label), spec, kerf, trim, from_stock=True)
        for (size, _), indices in zip(on_hand, filled, strict=True)
        if indices
    ]
    used = _used([item for (_, item), indices in zip(on_hand, filled, strict=True) if indices and item is not None])
    rest = [pieces[i] for i in left_over]
    interlock = spec.interlock and any(piece.start_miter.mitered or piece.end_miter.mitered for piece in pieces_of)
    best: list[tuple[BarLength, list[_Entry]]] = []
    best_key: tuple[float, int, float] | None = None
    for candidate in sorted(spec.lengths, key=lambda size: size.length_mm):
        capacity = units(candidate.length_mm) - 2 * trim
        if not rest or capacity < max(length for _, length in rest):
            continue
        if interlock:
            chains = interlock_pack(
                [
                    (length, by_label[label].piece.start_miter, by_label[label].piece.end_miter)
                    for label, length in rest
                ],
                capacity,
                kerf,
                options.effort,
                options.seed,
            )
            groups = [_oriented(chain, rest, by_label) for chain in chains]
        else:
            bins = pack([length + kerf for _, length in rest], capacity + kerf, options.effort, options.seed)
            groups = [_plain_entries([rest[i] for i in indices], by_label) for indices in bins]
        bars = [(_smallest_holding(spec, entries, kerf, trim, interlock), entries) for entries in groups]
        key = _bar_cost_key(spec, bars)
        if best_key is None or key < best_key:
            best, best_key = bars, key
    built += [_build_bar(size, entries, spec, kerf, trim, interlock=interlock) for size, entries in best]
    return GroupPlan(stock, material, spec, _collapse_bars(built), used)


def _used(items: Sequence[Leftover]) -> tuple[Leftover, ...]:
    """The leftovers taken, one entry each, as inventory entries that add up."""
    return merge(replace(item, count=1) for item in items)


def _oriented(
    chain: Sequence[tuple[int, int]], rest: Sequence[tuple[int, int]], by_label: Mapping[int, CutRow]
) -> list[_Entry]:
    """The pieces of a chain from the interlocking packer, each turned as it says."""
    entries = []
    for index, turn in chain:
        label, length = rest[index]
        piece = by_label[label].piece
        name, start, end = orientations(piece.start_miter, piece.end_miter)[turn]
        entries.append(_Entry(label, by_label[label].part, length, start, end, name))
    return entries


def _smallest_holding(spec: BarSpec, entries: Sequence[_Entry], kerf: int, trim: int, interlock: bool) -> BarLength:
    """The cheapest bar (the shortest if there are no prices) that holds the pieces."""
    needed = _layout(entries, kerf, interlock)[2] + 2 * trim
    holding = [size for size in spec.lengths if units(size.length_mm) >= needed]
    return min(holding, key=lambda size: _bar_price(spec, size))


def _bar_price(spec: BarSpec, size: BarLength) -> float:
    """What a bar costs: its price, or its length if some bar has none (so the plan then goes by
    the length bought)."""
    if size.price is not None and all(other.price is not None for other in spec.lengths):
        return size.price
    return size.length_mm


def _bar_cost_key(spec: BarSpec, bars: Sequence[tuple[BarLength, list[_Entry]]]) -> tuple[float, int, float]:
    """Smaller is better: the cost, then the number of bars, then the length bought."""
    return sum(_bar_price(spec, size) for size, _ in bars), len(bars), sum(size.length_mm for size, _ in bars)


def _build_bar(
    size: BarLength,
    entries: Sequence[_Entry],
    spec: BarSpec,
    kerf: int,
    trim: int,
    from_stock: bool = False,
    interlock: bool = False,
) -> Bar:
    """A bar with its pieces in order: where each starts, and the cuts to make them."""
    usable = units(size.length_mm) - 2 * trim
    starts, joined, total = _layout(entries, kerf, interlock)
    placements: list[Placement] = []
    cuts: list[Cut] = []

    def cut(at: int, angle: float, shared: bool = False) -> None:
        cuts.append(Cut(len(cuts) + 1, (trim + at) / UNIT, angle, shared))

    for index, entry in enumerate(entries):
        last = index == len(entries) - 1
        placements.append(
            Placement(
                entry.label,
                entry.part,
                (trim + starts[index]) / UNIT,
                entry.length / UNIT,
                entry.start,
                entry.end,
                joined[index],
                entry.orientation,
            )
        )
        # a square end after a square end is one cut, made at the end of the piece before; a mitered
        # end needs a cut of its own at its own angle (at the long point), also at an end of the bar,
        # unless the next piece shares it
        if entry.start.mitered and not joined[index]:
            cut(starts[index], entry.start.angle_deg)
        end_at = starts[index] + entry.length
        if not last or total < usable or entry.end.mitered:
            cut(end_at, entry.end.angle_deg, not last and joined[index + 1])
    leftover = usable - total
    position = total + (min(kerf, leftover) if leftover > 0 else 0)
    offcut = max(0, usable - position)
    return Bar(
        size,
        trim / UNIT,
        kerf / UNIT,
        tuple(placements),
        tuple(cuts),
        offcut / UNIT,
        offcut / UNIT > spec.min_offcut_mm,
        from_stock,
    )


_BarKey = tuple[bool, float, tuple[tuple[int, str], ...]]


def _collapse_bars(bars: Sequence[Bar]) -> tuple[tuple[Bar | Sheet, int], ...]:
    """Identical bars (the same length, the same pieces in the same order and turned the same way) as
    one with a count."""
    counts: Counter[_BarKey] = Counter()
    first: dict[_BarKey, Bar] = {}
    for bar in bars:
        key = (bar.from_stock, bar.size.length_mm, tuple((p.label, p.orientation) for p in bar.placements))
        counts[key] += 1
        first.setdefault(key, bar)
    keys = sorted(counts, key=lambda key: (not key[0], -key[1], key[2]))  # from stock first
    return tuple((first[key], counts[key]) for key in keys)


# --- sheets ------------------------------------------------------------------------------------


def _plan_sheets(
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
            best_used = _used([item for item in taken if item is not None])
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
