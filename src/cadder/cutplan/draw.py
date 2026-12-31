"""The cut plan as drawings: a PDF to print and take to the saw.

Pages are landscape sheets of the chosen paper: first what to buy and the parts' numbers, then the
bars and sheets of each stock, each drawn to scale with its pieces numbered, its cuts numbered and
the positions to cut at (and for a sheet, the cuts in the order to make them). A layout goes below
the one before it if the page has room for all of it. Everything is drawn from the plan
alone (:class:`~cadder.cutplan.model.CutPlan`).
"""

import math
import textwrap
from collections.abc import Callable, Mapping, Sequence

from cadder.cutplan.model import Bar, CutPlan, GroupPlan, Sheet
from cadder.cutplan.report import kerf_text, leftover_text, mm, shares, sheet_steps, uncut_text
from cadder.drawing import SvgDrawing, pdf_bytes, stroke
from cadder.miters import Miter, describe
from cadder.outlines import Outline

#: landscape paper sizes (width, height) in mm
PAPERS: dict[str, tuple[float, float]] = {"a4": (297, 210), "a3": (420, 297), "letter": (279.4, 215.9)}

_MARGIN = 14.0
_FOOTER = 10.0  # the space kept at the bottom for the page number
#: pale fills for the parts, by number
_COLORS = ("#cfe3f5", "#f5dcc4", "#d3ecd0", "#f2d0d8", "#e3dcf2", "#f4eec0", "#c9eceb", "#e6d9cf")
_CUT_COLOR = "#c0392b"
#: a sheet this much longer than wide is drawn as a long board (see ``_add_sheets``)
_LONG_BOARD = 6.0
#: how tall a long board is drawn at least (mm)
_BOARD_HEIGHT = 28.0
#: the space between two layouts on a page (mm)
_LAYOUT_GAP = 8.0
#: from the top of a sheet's layout to its drawing, and of a group of bars to its first bar (mm)
_SHEET_HEADING = 20.0
_BARS_HEADING = 22.0
_LINE_PITCH = 3.6  # of the small text
_TITLE = 6.0
_TEXT = 3.2
_SMALL = 2.5


def plan_pdf(plan: CutPlan, paper: str = "a4") -> bytes:
    """The plan as a PDF: its pages are :func:`plan_pages`."""
    return pdf_bytes(plan_pages(plan, paper))


def plan_pages(plan: CutPlan, paper: str = "a4") -> list[SvgDrawing]:
    """The pages: what to buy and the parts, then the bars or sheets of each group."""
    if paper not in PAPERS:
        raise ValueError(f"paper {paper!r}: one of {', '.join(PAPERS)}")
    width, height = PAPERS[paper]
    pages = _summary_pages(plan, width, height)
    shapes = {line.label: line.outline for line in plan.parts if line.outline is not None}
    layouts = _LayoutPages(width, height)
    for group in plan.groups:
        if group.kind == "bar":
            _add_bars(layouts, group)
        else:
            _add_sheets(layouts, group, shapes)
    pages += [page.drawing for page in layouts.pages]
    for number, page in enumerate(pages, 1):
        page.text(_MARGIN, 5, f"{plan.name or 'cut plan'} · cut plan · page {number} of {len(pages)}", size=_SMALL)
    return pages


def _lowest(page_height: float) -> float:
    """How far down a page of this height its content may reach."""
    return page_height - _MARGIN - _FOOTER + 6


class _Page:
    """A page that is written to from the top: ``top`` is the distance down from its upper edge."""

    def __init__(self, width: float, height: float) -> None:
        self.drawing = SvgDrawing(width, height)
        self.width, self.height = width, height

    def text(self, x: float, top: float, text: str, size: float = _TEXT, anchor: str = "start") -> None:
        self.drawing.text(x, self.height - top, text, anchor=anchor, size=size)

    def rect(self, x0: float, top0: float, x1: float, top1: float, style: str) -> None:
        self.drawing.rect(x0, self.height - top1, x1, self.height - top0, style)

    def line(self, x0: float, top0: float, x1: float, top1: float, color: str = "#999", width: float = 0.2) -> None:
        self.drawing.line(x0, self.height - top0, x1, self.height - top1, color, width)

    @property
    def bottom(self) -> float:
        """The lowest ``top`` content may reach."""
        return _lowest(self.height)


class _LayoutPages:
    """The pages of the layouts, filled from the top: ``top`` is where the last page is free from."""

    def __init__(self, width: float, height: float) -> None:
        self.width, self.height = width, height
        self.pages: list[_Page] = []
        self.top = _MARGIN

    def new_page(self) -> _Page:
        """An empty page, which is the last one from now on."""
        self.pages.append(_Page(self.width, self.height))
        self.top = _MARGIN
        return self.pages[-1]

    def start(self, height: float) -> _Page:
        """The page for a layout ``height`` tall, which starts at ``top``: the last page, below a line, if
        all of the layout fits there, else a new one."""
        if not self.pages or self.top + _LAYOUT_GAP + height > self.pages[-1].bottom:
            return self.new_page()
        page = self.pages[-1]
        page.line(_MARGIN, self.top + _LAYOUT_GAP / 2, self.width - _MARGIN, self.top + _LAYOUT_GAP / 2)
        self.top += _LAYOUT_GAP
        return page


def _summary_pages(plan: CutPlan, width: float, height: float) -> list[SvgDrawing]:
    """What to buy, the share of each stock that is used, what is wrong, and the parts' numbers."""
    pages: list[_Page] = []

    def new_page() -> tuple[_Page, float]:
        sheet = _Page(width, height)
        pages.append(sheet)
        return sheet, _MARGIN + _TITLE

    sheet, top = new_page()
    sheet.text(_MARGIN, top, f"Cut plan{f' for {plan.name}' if plan.name else ''}", _TITLE)
    top += 10
    if plan.purchase():
        sheet.text(_MARGIN, top, "Buy", 4.5)
        top += 6
        columns = [("Stock", 0, "start"), ("Size (mm)", 125, "end"), ("Count", 150, "end"), ("Price", 175, "end")]
        columns += [("Total", 200, "end")]
        rows = [
            (
                line.stock + (f" ({line.material})" if line.material else ""),
                line.size,
                str(line.count),
                "" if line.price is None else mm(line.price),
                "" if line.cost is None else mm(line.cost),
            )
            for line in plan.purchase()
        ]
        if plan.total_cost is not None:
            rows.append(("Total", "", "", "", mm(plan.total_cost)))
        sheet, top = _table(sheet, top, columns, rows, new_page)
        top += 6
        sheet.text(_MARGIN, top, "How much of it is used", 4.5)
        top += 6
        for group in plan.groups:
            sheet.text(_MARGIN, top, f"{group.title}: {shares(group)}; kerf {kerf_text(group)}")
            top += 5
        top += 4
    if plan.stock_used():
        sheet.text(_MARGIN, top, "Cut from stock on hand", 4.5)
        top += 6
        for line in plan.stock_used():
            title = line.stock + (f" ({line.material})" if line.material else "")
            sheet.text(_MARGIN, top, f"{line.count} × {line.size} mm  {title}")
            top += 5
        top += 4
    if plan.leftovers_kept():
        sheet.text(_MARGIN, top, "Offcuts worth keeping", 4.5)
        top += 6
        for kept in plan.leftovers_kept():
            sheet.text(_MARGIN, top, leftover_text(kept))
            top += 5
        top += 4
    for heading, items in (
        ("Not cut", [uncut_text(line) for line in plan.uncut]),
        ("Problems", plan.problems),
        ("Notes", plan.notes),
    ):
        if items:
            sheet.text(_MARGIN, top, heading, 4.5)
            top += 6
            for item in items:
                sheet.text(_MARGIN, top, item)
                top += 5
            top += 4
    if plan.parts:
        if top + 30 > sheet.bottom:
            sheet, top = new_page()
        sheet.text(_MARGIN, top, "Parts (the numbers on the drawings)", 4.5)
        top += 6
        columns = [("No", 0, "start"), ("Part", 14, "start"), ("Size (mm)", 125, "end"), ("Count", 150, "end")]
        columns += [("Stock", 160, "start")]
        rows = [
            (
                str(line.label),
                line.part,
                mm(line.length_mm)
                + ("" if line.width_mm is None else f" × {mm(line.width_mm)}")
                + (f"  miter {angles}" if (angles := describe(line.start_miter, line.end_miter)) else ""),
                str(line.count),
                line.stock + (f" ({line.material})" if line.material else ""),
            )
            for line in plan.parts
        ]
        sheet, top = _table(sheet, top, columns, rows, new_page)
    return [page.drawing for page in pages]


def _table(
    sheet: _Page,
    top: float,
    columns: Sequence[tuple[str, float, str]],
    rows: Sequence[Sequence[str]],
    new_page: Callable[[], tuple[_Page, float]],
) -> tuple[_Page, float]:
    """A table from ``top``: columns are ``(header, x from the left margin, anchor)``; it goes on
    a new page (``new_page()``) when the page is full."""
    pitch = 4.8

    def header(page: _Page, at: float) -> float:
        for title, offset, anchor in columns:
            page.text(_MARGIN + offset, at, title, _SMALL, anchor)
        page.line(_MARGIN, at + 1.5, page.width - _MARGIN, at + 1.5)
        return at + pitch + 1

    top = header(sheet, top)
    for row in rows:
        if top > sheet.bottom:
            sheet, top = new_page()
            top = header(sheet, top)
        for (_, offset, anchor), value in zip(columns, row, strict=True):
            sheet.text(_MARGIN + offset, top, value, _TEXT, anchor)
        top += pitch
    return sheet, top


def _color(label: int) -> str:
    return _COLORS[(label - 1) % len(_COLORS)]


def _add_bars(pages: _LayoutPages, group: GroupPlan) -> None:
    """The group's bars, all to one scale (the longest bar fills the page's width), as many per
    page as fit."""
    longest = max(board.size.length_mm for board, _ in group.boards)
    scale = (pages.width - 2 * _MARGIN) / longest
    page: _Page | None = None
    for board, count in group.boards:
        assert isinstance(board, Bar)
        cuts_text = _cuts_text(board)
        text_offset = 8 + 5 + 14 + 5  # heading, cut numbers, strip, spacing
        block = text_offset + _LINE_PITCH * len(cuts_text) + 6
        if page is None or pages.top + block > page.bottom:
            page = pages.start(_BARS_HEADING + block) if page is None else pages.new_page()
            _bars_heading(page, pages.top, group, scale)
            pages.top += _BARS_HEADING
        draw_bar(page.drawing, _MARGIN, page.height - pages.top, board, count, scale)
        for index, line in enumerate(cuts_text):
            page.text(_MARGIN, pages.top + text_offset + _LINE_PITCH * index, line, _SMALL)
        pages.top += block


def _bars_heading(page: _Page, top: float, group: GroupPlan, scale: float) -> None:
    page.text(_MARGIN, top + _TITLE, group.title, _TITLE)
    trim = f" · square off {mm(group.spec.trim_mm)} mm from both ends first" if group.spec.trim_mm else ""
    page.text(_MARGIN, top + _TITLE + 6, f"kerf {kerf_text(group)} · scale 1 : {1 / scale:.0f}{trim}", _SMALL)


def _cuts_text(bar: Bar) -> list[str]:
    """Where to cut, from the left end, as lines of text: ``"1: 780   2: 1563 ..."``; if they are not made
    from the left, each from the end of the piece it divides: ``"2: 780 of the 1497"``."""
    if not bar.cuts:
        return ["No cut: the piece is the whole bar"]
    words = []
    for cut in bar.cuts:
        notes = [*([f"{cut.angle_deg:g}°"] if cut.angle_deg else []), *(["shared"] if cut.shared else [])]
        at = mm(cut.at_mm) if bar.from_the_left else f"{mm(cut.offset_mm)} of the {mm(cut.piece_length_mm)}"
        words.append(f"{cut.number}: {at}" + (f" ({', '.join(notes)})" if notes else ""))
    lines = ["Cut at (mm from the left end, on the waste side of the mark): "]
    if not bar.from_the_left:
        lines = ["Cut in this order (mm from the left end of the piece named, on the waste side of the mark): "]
    if any(cut.shared for cut in bar.cuts):
        lines = [
            "A shared cut ends a piece and starts the next (parallel faces): mark the long point of the first.",
            *lines,
        ]
    if any(cut.angle_deg for cut in bar.cuts):
        lines = ["A cut with an angle: mark its long point at the position and set the saw to the angle.", *lines]
    for word in words:
        if len(lines[-1]) + len(word) > 130:
            lines.append("")
        lines[-1] += word + "   "
    return lines


def draw_bar(drawing: SvgDrawing, left: float, top_y: float, bar: Bar, count: int, scale: float) -> None:
    """One bar with its upper-left corner of the heading at (``left``, ``top_y``) in the
    drawing's own coordinates (y up): a heading, the numbered cuts, the strip with its pieces
    (number and length) and the offcut. ``scale`` is sheet mm per bar mm."""
    height = 14.0
    strip_top = top_y - 8 - 5
    strip_bottom = strip_top - height
    heading = f"{count} × {mm(bar.size.length_mm)} mm" + ("  (from stock)" if bar.from_stock else "")
    heading += f"   offcut {mm(bar.offcut_mm)}" if bar.offcut_mm else ""
    drawing.text(left, top_y - 4, heading, size=_TEXT + 0.6)
    outline = stroke("#333", 0.3, fill="#f4f4f4")
    drawing.rect(left, strip_bottom, left + scale * bar.size.length_mm, strip_top, outline)
    for placement in bar.placements:
        x0 = left + scale * placement.start_mm
        x1 = x0 + scale * placement.length_mm
        fill = stroke("#333", 0.25, fill=_color(placement.label))
        if placement.start_miter.mitered or placement.end_miter.mitered:
            _mitered_piece(drawing, x0, x1, strip_bottom, strip_top, placement.start_miter, placement.end_miter, fill)
        else:
            drawing.rect(x0, strip_bottom, x1, strip_top, fill)
        middle = (x0 + x1) / 2
        drawing.text(middle, strip_top - 6, str(placement.label), anchor="middle", size=4)
        if x1 - x0 >= 11:
            drawing.text(middle, strip_bottom + 2.5, mm(placement.length_mm), anchor="middle", size=_SMALL)
        angles = describe(placement.start_miter, placement.end_miter)
        if angles and x1 - x0 >= 18:
            drawing.text(middle, strip_bottom + 5.5, angles, anchor="middle", size=_SMALL)
    previous = -1e9
    for cut in sorted(bar.cuts, key=lambda each: each.at_mm):
        x = left + scale * cut.at_mm
        drawing.line(x, strip_bottom - 1, x, strip_top + 2, _CUT_COLOR, 0.3)
        if x - previous >= 5:  # numbers that would overlap are left to the list below
            drawing.text(x, strip_top + 3, str(cut.number), anchor="middle", size=_SMALL)
            previous = x
    if bar.offcut_mm * scale >= 14:
        drawing.text(
            left + scale * (bar.size.length_mm - bar.trim_mm - bar.offcut_mm / 2),
            strip_bottom + 2.5,
            "keep" if bar.reusable else "waste",
            anchor="middle",
            size=_SMALL,
        )


def _shaped_piece(
    drawing: SvgDrawing,
    x0: float,
    y0: float,
    scale: float,
    vertical: float,
    rings: Sequence[Sequence[tuple[float, float]]],
    fill: str,
) -> None:
    """A piece in its true shape: ``rings`` (filled even-odd, from the lower left corner of its box at
    (``x0``, ``y0``) in the drawing's coordinates, ``scale`` sheet mm per mm)."""
    path = " ".join(
        "M" + " L".join(f"{drawing.x(x0 + scale * x):g},{drawing.y(y0 + vertical * y):g}" for x, y in ring) + " Z"
        for ring in rings
    )
    drawing.raw(f'<path d="{path}" fill="{fill}" fill-rule="evenodd" stroke="#333" stroke-width="0.25"/>')


def _mitered_piece(
    drawing: SvgDrawing, x0: float, x1: float, bottom: float, top: float, start: Miter, end: Miter, style: str
) -> None:
    """A piece with slanted ends, drawn schematically (the slant is not to scale): the long point of
    an end is on the side its miter leans away from."""

    def setback(miter: Miter) -> float:
        return min((top - bottom) * math.tan(math.radians(miter.angle_deg)), 0.3 * (x1 - x0)) if miter.mitered else 0

    lower_left = x0 + (setback(start) if start.side < 0 else 0)
    upper_left = x0 + (setback(start) if start.side > 0 else 0)
    upper_right = x1 - (setback(end) if end.side > 0 else 0)
    lower_right = x1 - (setback(end) if end.side < 0 else 0)
    corners = [(lower_left, bottom), (upper_left, top), (upper_right, top), (lower_right, bottom)]
    points = " ".join(f"{drawing.x(x):g},{drawing.y(y):g}" for x, y in corners)
    drawing.raw(f'<polygon points="{points}" {style}/>')


def bar_svg(bar: Bar, count: int = 1, width_mm: float = 270) -> str:
    """One bar as an SVG of its own, ``width_mm`` wide (for a page that shows a single bar)."""
    scale = (width_mm - 2 * _MARGIN) / bar.size.length_mm
    drawing = SvgDrawing(width_mm, 36)
    draw_bar(drawing, _MARGIN, 34, bar, count, scale)
    return drawing.to_svg()


# --- sheets ------------------------------------------------------------------------------------


def _add_sheets(pages: _LayoutPages, group: GroupPlan, shapes: Mapping[int, Outline]) -> None:
    """The group's sheet layouts, all to one scale: the sheet on the left, the cuts in the order to
    make them on the right (on further pages if a whole page does not hold them)."""
    sheets = [(board, count) for board, count in group.boards if isinstance(board, Sheet)]
    longest = max(board.size.length_mm for board, _ in sheets)
    tallest = max(board.size.width_mm for board, _ in sheets)
    drawing_width = (pages.width - 2 * _MARGIN) * 0.64
    drawing_height = _lowest(pages.height) - _MARGIN - _SHEET_HEADING
    for number, (board, count) in enumerate(sheets, 1):
        note = _sheet_note(board, count)
        # a long narrow board (a plank ripped into strips) takes the page's width, its width stretched to be
        # legible, and the cuts go below it; a sheet takes the left of the page and the cuts the right
        if board.size.length_mm / board.size.width_mm > _LONG_BOARD:
            scale = (pages.width - 2 * _MARGIN) / board.size.length_mm
            stretch = max(scale, _BOARD_HEIGHT / board.size.width_mm)
            drawn_height = stretch * board.size.width_mm
            note += f" · its width is drawn {stretch / scale:.1f} times too large"
            column, text_offset, columns = _MARGIN, _SHEET_HEADING + drawn_height + 9, 150
        else:
            scale = stretch = min(drawing_width / longest, drawing_height / tallest)
            drawn_height = scale * board.size.width_mm
            column, text_offset, columns = _MARGIN + drawing_width + 8, _SHEET_HEADING, 64
        lines = _sheet_text(board, shapes, columns)
        text_height = 6 + _LINE_PITCH * (len(lines) - 1)
        page = pages.start(max(_SHEET_HEADING + drawn_height, text_offset + text_height))
        top, text_top = pages.top, pages.top + text_offset
        page.text(_MARGIN, top + _TITLE, f"{group.title}: layout {number} of {len(sheets)}", _TITLE)
        page.text(_MARGIN, top + _TITLE + 6, note, _SMALL)
        bottom = page.height - top - _SHEET_HEADING - drawn_height
        draw_sheet(page.drawing, _MARGIN, bottom, board, scale, shapes, stretch)
        page.text(column, text_top, "Cuts, in order", _TEXT + 0.6)
        rest = _write_lines(page, column, text_top + 6, lines)
        pages.top = max(top + _SHEET_HEADING + drawn_height, text_top + text_height)
        while rest:
            page = pages.new_page()
            page.text(_MARGIN, _MARGIN + _TITLE, f"{group.title}: layout {number}, cuts (continued)", _TITLE)
            text_top = _MARGIN + _TITLE + 10
            pages.top = text_top + _LINE_PITCH * (len(rest) - 1)
            rest = _write_lines(page, _MARGIN, text_top, rest)


def _write_lines(page: _Page, x: float, top: float, lines: Sequence[str]) -> Sequence[str]:
    """Write small text from ``top`` down to the end of the page; returns the lines it has no room for."""
    room = int((page.bottom - top) / _LINE_PITCH) + 1
    for index, line in enumerate(lines[:room]):
        page.text(x, top + _LINE_PITCH * index, line, _SMALL)
    return lines[room:]


def _sheet_note(sheet: Sheet, count: int) -> str:
    size = f"{mm(sheet.size.length_mm)} × {mm(sheet.size.width_mm)}"
    grain = " · grain along the long side" if sheet.grain else ""
    origin = " · from stock on hand" if sheet.from_stock else ""
    return f"{count} × {size} mm · kerf {mm(sheet.kerf_mm)} mm{grain}{origin}"


def _sheet_text(sheet: Sheet, shapes: Mapping[int, Outline], columns: int) -> list[str]:
    """How to read the drawing and the cuts in the order to make them, wrapped to ``columns`` characters."""
    lines = [
        "Rip: along the sheet's long side. Crosscut: across it.",
        "Each cut divides the piece named; measure from its edge.",
    ]
    if any(cut.too_long for cut in sheet.cuts):
        lines.append("A thick line is a cut that is longer than the saw can make.")
    if sheet.trim_mm:
        lines.append(f"First square off {mm(sheet.trim_mm)} mm from every edge (dashed line).")
    if any(piece.label in shapes for piece in sheet.placements):
        lines += [
            "Shaped pieces are drawn in their true shape; the cuts are for the box around each,",
            "so cut the shape out of it afterwards.",
        ]
    lines.append("")
    for step in sheet_steps(sheet):
        lines += textwrap.wrap(step, columns, subsequent_indent="    ")
    return lines


def draw_sheet(
    drawing: SvgDrawing,
    left: float,
    bottom: float,
    sheet: Sheet,
    scale: float,
    shapes: Mapping[int, Outline] | None = None,
    y_scale: float | None = None,
) -> None:
    """One sheet with its lower left corner at (``left``, ``bottom``) in the drawing's own
    coordinates (y up): the outline, the pieces (number, size and, with grain, an arrow along it),
    the offcuts and the numbered cuts. ``scale`` is sheet mm per sheet mm, along the sheet's length
    and, unless ``y_scale`` stretches it (for a long narrow board), across it. A piece with a shape
    in ``shapes`` (by its number) is drawn in that shape inside its box."""
    vertical = scale if y_scale is None else y_scale

    def at_x(x_mm: float) -> float:
        return left + scale * x_mm

    def at_y(y_mm: float) -> float:
        return bottom + vertical * y_mm

    drawing.rect(
        left, bottom, at_x(sheet.size.length_mm), at_y(sheet.size.width_mm), stroke("#333", 0.4, fill="#fafafa")
    )
    if sheet.trim_mm:
        trim = sheet.trim_mm
        drawing.rect(
            at_x(trim),
            at_y(trim),
            at_x(sheet.size.length_mm - trim),
            at_y(sheet.size.width_mm - trim),
            stroke("#aaa", 0.15, "2 1"),
        )
    for offcut in sheet.offcuts:
        style = stroke("#888", 0.15, "1.5 1", "#ececec")
        x0, y0 = at_x(offcut.x_mm), at_y(offcut.y_mm)
        x1, y1 = at_x(offcut.x_mm + offcut.length_mm), at_y(offcut.y_mm + offcut.width_mm)
        drawing.rect(x0, y0, x1, y1, style)
        if offcut.reusable and x1 - x0 >= 24 and y1 - y0 >= 6:
            drawing.text(
                (x0 + x1) / 2,
                (y0 + y1) / 2 - 1,
                f"keep {mm(offcut.length_mm)} × {mm(offcut.width_mm)}",
                anchor="middle",
                size=_SMALL,
            )
    for piece in sheet.placements:
        x0, y0 = at_x(piece.x_mm), at_y(piece.y_mm)
        x1, y1 = at_x(piece.x_mm + piece.length_mm), at_y(piece.y_mm + piece.width_mm)
        shape = (shapes or {}).get(piece.label)
        if shape is None:
            drawing.rect(x0, y0, x1, y1, stroke("#333", 0.25, fill=_color(piece.label)))
        else:
            drawing.rect(x0, y0, x1, y1, stroke("#aaa", 0.15, "1.5 1"))  # the box it is cut from
            _shaped_piece(drawing, x0, y0, scale, vertical, shape.placed(piece.rotated), _color(piece.label))
        smaller = min(x1 - x0, y1 - y0)
        middle_x, middle_y = (x0 + x1) / 2, (y0 + y1) / 2
        if smaller >= 4:
            drawing.text(middle_x, middle_y - 1, str(piece.label), anchor="middle", size=min(5.0, smaller * 0.45))
        if x1 - x0 >= 22 and y1 - y0 >= 10:
            drawing.text(
                middle_x, y0 + 2, f"{mm(piece.length_mm)} × {mm(piece.width_mm)}", anchor="middle", size=_SMALL
            )
        if sheet.grain and x1 - x0 >= 16 and y1 - y0 >= 8:
            arrow_y = y1 - 2.5
            drawing.line(middle_x - 5, arrow_y, middle_x + 5, arrow_y, "#777", 0.2)
            drawing.line(middle_x + 5, arrow_y, middle_x + 3.5, arrow_y + 0.9, "#777", 0.2)
            drawing.line(middle_x + 5, arrow_y, middle_x + 3.5, arrow_y - 0.9, "#777", 0.2)
    for cut in sheet.cuts:
        thickness = 0.8 if cut.too_long else 0.3
        if cut.axis == "x":
            drawing.line(at_x(cut.at_mm), at_y(cut.start_mm), at_x(cut.at_mm), at_y(cut.end_mm), _CUT_COLOR, thickness)
            drawing.text(at_x(cut.at_mm) + 0.8, at_y(cut.end_mm) - 2.8, str(cut.number), size=_SMALL)
        else:
            drawing.line(at_x(cut.start_mm), at_y(cut.at_mm), at_x(cut.end_mm), at_y(cut.at_mm), _CUT_COLOR, thickness)
            drawing.text(at_x(cut.start_mm) + 0.8, at_y(cut.at_mm) + 0.8, str(cut.number), size=_SMALL)


def sheet_svg(sheet: Sheet, width_mm: float = 270, shapes: Mapping[int, Outline] | None = None) -> str:
    """One sheet as an SVG of its own, ``width_mm`` wide (shaped pieces by their number in ``shapes``)."""
    scale = (width_mm - 2 * _MARGIN) / sheet.size.length_mm
    drawing = SvgDrawing(width_mm, sheet.size.width_mm * scale + 2 * _MARGIN)
    draw_sheet(drawing, _MARGIN, _MARGIN, sheet, scale, shapes)
    return drawing.to_svg()
