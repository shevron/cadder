"""The planner: the cut list's rows and the stock catalog in, a :class:`~cadder.cutplan.model.CutPlan` out.

:func:`plan` packs each group of stock (bars with :mod:`cadder.cutplan.plan_bars`, sheets with
:mod:`cadder.cutplan.plan_sheets`) into the sizes the catalog lists, and returns what to buy, the
pieces and cuts of every board, and what could not be planned (``problems``). It does no I/O: the
text, CSV, JSON and PDF are made from the plan by :mod:`cadder.cutplan.report` and
:mod:`cadder.cutplan.draw`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace

from cadder.cutlist import CutRow, stock_groups
from cadder.cutplan.inventory import Leftover, merge
from cadder.cutplan.model import Bar, CutPlan, GroupPlan, PartLine, PlanOptions, Sheet
from cadder.cutplan.on_hand import OnHand, one_by_one
from cadder.cutplan.plan_bars import plan_bars
from cadder.cutplan.plan_sheets import plan_sheets
from cadder.cutplan.spec import BarLength, BarSpec, SheetSize, SheetSpec, StockSpec, find_spec
from cadder.part import CutPiece


def plan(
    rows: Sequence[CutRow],
    catalog: Mapping[str, StockSpec],
    options: PlanOptions | None = None,
    name: str = "",
    inventory: Sequence[Leftover] = (),
    numbers: Sequence[int] | None = None,
    on_hand: Sequence[Leftover] = (),
) -> CutPlan:
    """The cut plan of ``rows`` (:func:`cadder.cutlist.cut_list`) from the stock in ``catalog``
    (``Project.stock()``) and the ``inventory`` of leftovers (:func:`cadder.cutplan.inventory.load_inventory`),
    which is cut first, by priority. So is the stock ``on_hand``, given for this plan only: it is not
    taken from the inventory. ``numbers`` label the rows' pieces (``None``: 1, 2, ...)."""
    options = options or PlanOptions()
    numbers = range(1, len(rows) + 1) if numbers is None else numbers
    labels = {id(row): number for number, row in zip(numbers, rows, strict=True)}
    pieces = {labels[id(row)]: row.piece for row in rows}  # as planned: a strip ripped from a board has a width
    problems: list[str] = []
    notes: list[str] = []
    groups: list[GroupPlan] = []
    workshop = [*one_by_one(on_hand, listed=False), *one_by_one(inventory, listed=True)]
    for (stock, material), members in stock_groups(rows).items():
        title = stock + (f" ({material})" if material else "")
        by_label = {labels[id(row)]: row for row in members}
        sheet_rows = [row.piece.width_mm is not None for row in members]
        if any(sheet_rows) and not all(sheet_rows):
            problems.append(f"{title}: some parts are cut to length and some from sheet")
            continue
        spec = _spec_for(catalog, stock, material, all(sheet_rows), options)
        ready = [item for item in workshop if item.stock.stock in (title, stock)]
        known = spec is not None
        if spec is None:
            spec = _assumed_spec(ready, all(sheet_rows))
            if spec is None:
                if ready:
                    notes.append(_wrong_kind(title, all(sheet_rows)))
                if options.buy:
                    problems.append(_missing(title, all(sheet_rows)))
                continue
            notes.append(f"{title}: Project.stock doesn't list it, so {_assumptions(spec, options)}")
        if isinstance(spec, SheetSpec) and not any(sheet_rows):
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
        elif isinstance(spec, BarSpec) and any(sheet_rows):
            problems.append(f"{title}: its stock is bars, but the parts are cut from sheet")
            continue
        if options.kerf_mm is not None:
            spec = replace(spec, kerf_mm=options.kerf_mm)
        is_sheet = isinstance(spec, SheetSpec)
        fitting = [item for item in ready if item.stock.is_sheet == is_sheet]
        if len(fitting) < len(ready):
            notes.append(_wrong_kind(title, is_sheet))
        found = (
            plan_sheets(spec, spec.sizes if known and options.buy else (), by_label, options, fitting)
            if isinstance(spec, SheetSpec)
            else plan_bars(spec, spec.lengths if known and options.buy else (), by_label, options, fitting)
        )
        for item in found.used:
            workshop.remove(item)
        if found.boards:
            used = merge(item.stock for item in found.used if item.listed)
            groups.append(GroupPlan(stock, material, spec, found.boards, used))
        if long := _long_cuts(found.boards, options.cutting.max_cut_mm):
            notes.append(f"{title}: {long}")
        if found.problem:
            problems.append(f"{title}: {found.problem}")
        elif not known and options.buy and _count(found.boards) < sum(row.count for row in members):
            problems.append(_missing(title, is_sheet))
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


def _assumed_spec(on_hand: Sequence[OnHand], is_sheet: bool) -> StockSpec | None:
    """A spec for stock on hand that the catalog doesn't list, with the default kerf (``None``: there is none)."""
    sizes = [item.stock for item in on_hand if item.stock.is_sheet == is_sheet]
    if not sizes:
        return None
    if is_sheet:
        return SheetSpec(tuple(SheetSize(size.length_mm, size.width_mm or 0) for size in sizes))
    return BarSpec(tuple(BarLength(size.length_mm) for size in sizes))


def _wrong_kind(title: str, is_sheet: bool) -> str:
    """The note about stock on hand of the other kind than the parts are cut from."""
    given, needed = ("bars", "sheets") if is_sheet else ("sheets", "bars")
    return f"{title}: the stock on hand given as {given} is not used, as the parts are cut from {needed}"


def _assumptions(spec: StockSpec, options: PlanOptions) -> str:
    kerf = spec.kerf_mm if options.kerf_mm is None else options.kerf_mm
    turned = " and pieces may be turned across the grain" if isinstance(spec, SheetSpec) else ""
    return f"a kerf of {kerf:g} mm is assumed{turned}"


def _long_cuts(boards: Sequence[tuple[Bar | Sheet, int]], limit: float | None) -> str:
    """The note about cuts that are longer than the saw can make (``""``: there are none)."""
    lengths = [
        cut.length_mm
        for board, count in boards
        if isinstance(board, Sheet)
        for cut in board.cuts * count
        if cut.too_long
    ]
    if not lengths:
        return ""
    cuts = "1 cut is" if len(lengths) == 1 else f"{len(lengths)} cuts are"
    return f"{cuts} longer than max_cut_mm ({limit:g} mm): the longest is {max(lengths):g} mm"


def _count(boards: Sequence[tuple[Bar | Sheet, int]]) -> int:
    """How many pieces are on the boards."""
    return sum(count * len(board.placements) for board, count in boards)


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
