"""Drilling templates for a flat board (a baseboard, a panel): its holes, the cutters that drill
them in the model, a 1:1 template, A4 dimension sheets and a hole table.

The 1:1 template (SVG at the board's size, or a PDF centered on a large sheet) is for a print
shop; the A4 dimension sheets are for marking the holes by hand with a tape and square.
Coordinates: origin at the front-left corner of the board's top face, seen from above; x
across, y front to back; the board's material lies below z = 0.

A project lists its holes from its parameters (the numbers its assembly model uses), so the
drawing cannot drift from the CAD.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pythonscad import cylinder

from cadder.drawing import SvgDrawing, markdown_table, stroke, write_pdf
from cadder.geometry import FN_HOLE

if TYPE_CHECKING:
    from pythonscad import Solid

Face = Literal["top", "underside"]
SIDE_TOP: Face = "top"
SIDE_UNDER: Face = "underside"

PAPER_A0 = (841.0, 1189.0)
PAPER_A4 = (210.0, 297.0)
_TOP_COLOR, _UNDER_COLOR = "#c00", "#06c"


@dataclass(frozen=True)
class Hole:
    """One hole in a board."""

    group: str  #: what the hole is for; holes of a group share a note in the hole table
    x: float
    y: float
    dia: float  #: drill diameter
    side: Face = SIDE_TOP  #: the face the hole is drilled from
    countersink_dia: float | None = None  #: 90° countersink diameter at the face
    depth: float | None = None  #: blind depth (None = through)
    note: str = ""

    def full_note(self) -> str:
        """The note with the countersink and depth."""
        note = self.note
        if self.countersink_dia:
            note += f"; countersink Ø{self.countersink_dia:g}"
        if self.depth:
            note += f"; {self.depth:g} deep"
        return note


@dataclass(frozen=True)
class DrilledBoard:
    """A board, its holes and the settings of its drilling templates (:class:`DrillingSheets`
    draws them)."""

    name: str  #: as the sheets name it: "Baseboard"
    size: tuple[float, float, float]  #: x × y × thickness
    holes: tuple[Hole, ...]  #: in the order of the drilling procedure (their numbers)
    #: how the files are made, and from what ("`params.py`"), for their notes; ``cadder
    #: drilling`` fills in the command (``"`cadder drilling baseboard`"``) when it is empty
    command: str = ""
    source: str = ""
    #: holes drilled from the top that the underside sheet shows in gray, to orient the board
    landmarks: tuple[Hole, ...] = ()
    landmark_note: str = "Gray: holes drilled from the top, to check which way round the board is."
    sheet_ratio: float = 5  #: the A4 dimension sheets are drawn at 1 : ``sheet_ratio``
    sheet_origin: tuple[float, float] = (35.0, 62.0)  #: the board's front-left corner on them
    #: draws what sits on the board (in board coordinates) under the holes of the 1:1 template
    outlines: Callable[[SvgDrawing], None] | None = None

    @property
    def file_stem(self) -> str:
        """The start of the files' names: ``baseboard``."""
        return self.name.lower().replace(" ", "-")

    def cutter(self, hole: Hole) -> Solid:
        """The material ``hole`` removes from the board (top face at z = 0)."""
        thickness = self.size[2]
        if hole.side == SIDE_UNDER:
            if hole.depth is None:
                return cylinder(d=hole.dia, h=thickness + 2, fn=FN_HOLE).translate([hole.x, hole.y, -thickness - 1])
            return cylinder(d=hole.dia, h=hole.depth + 1, fn=FN_HOLE).translate([hole.x, hole.y, -thickness - 1])
        cutter = cylinder(d=hole.dia, h=thickness + 2, fn=FN_HOLE).translate([hole.x, hole.y, -thickness - 1])
        if hole.countersink_dia:
            depth = (hole.countersink_dia - hole.dia) / 2
            cutter = cutter | cylinder(d1=hole.dia, d2=hole.countersink_dia, h=depth, fn=FN_HOLE).translate(
                [hole.x, hole.y, -depth]
            )
        return cutter

    def hole_table(self) -> str:
        """Markdown table of the holes, numbered as in the drawings."""
        rows = [
            (i, hole.group, f"{hole.x:g}", f"{hole.y:g}", f"{hole.dia:g}", hole.side, hole.full_note())
            for i, hole in enumerate(self.holes, 1)
        ]
        return markdown_table(("#", "Group", "x", "y", "Ø", "Face", "Notes"), rows)


class DrillingSheets:
    """Draws a :class:`DrilledBoard`'s drilling templates and writes them to files."""

    def __init__(self, board: DrilledBoard) -> None:
        self.board = board

    def template(
        self, paper: tuple[float, float] | None = None, outlines: Callable[[SvgDrawing], None] | None = None
    ) -> SvgDrawing:
        """The layout at 1 : 1, on a sheet the size of the board or centered on ``paper``.
        ``outlines`` draws what sits on the board under the holes (default: the board's own)."""
        board = self.board
        board_x, board_y, board_thickness = board.size
        width, height = paper or (board_x, board_y)
        drawing = SvgDrawing(width, height, origin=((width - board_x) / 2, (height - board_y) / 2))
        drawing.rect(0, 0, board_x, board_y, stroke("#000", 0.8, fill="#fff"))
        outlines = outlines or board.outlines
        if outlines is not None:
            outlines(drawing)
        for i, hole in enumerate(board.holes, 1):
            color = _TOP_COLOR if hole.side == SIDE_TOP else _UNDER_COLOR
            if hole.countersink_dia:
                drawing.circle(hole.x, hole.y, hole.countersink_dia / 2, stroke(color, 0.3))
            drawing.circle(hole.x, hole.y, hole.dia / 2, stroke(color, 0.5))
            drawing.crosshair(hole.x, hole.y, 6, color, 0.3)
            drawing.text(hole.x + 5, hole.y + 5, str(i), size=6)
        drawing.scale_bar(20, 20, 100)
        drawing.text(20, 27, "100 mm: print at 100 % and check this bar", size=6)
        footer = (
            f"{board.name} {board_x:g} × {board_y:g} × {board_thickness:g}, top face, front-left corner = origin. "
            "Red: drill from the top. Blue: drill from the underside."
        )
        drawing.text(8, board_y - 8, footer + (f" Generated by {board.command}." if board.command else ""), size=5)
        return drawing

    def dimension_sheets(self) -> list[SvgDrawing]:
        """The A4 pages: top-face holes, underside holes, hole table."""
        return [self._top_sheet(), self._underside_sheet(), self._table_sheet()]

    def write(self, out_dir: Path, outlines: Callable[[SvgDrawing], None] | None = None) -> list[Path]:
        """Write the 1:1 template (SVG, and a PDF on A0), the A4 dimension sheets and the hole
        table into ``out_dir``; returns their paths. ``outlines`` as in :meth:`template`."""
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = self.board.file_stem
        svg = out_dir / f"{stem}-layout.svg"
        svg.write_text(self.template(outlines=outlines).to_svg())
        template = out_dir / f"{stem}-layout-a0.pdf"
        write_pdf(template, [self.template(PAPER_A0, outlines)])
        sheets = out_dir / f"{stem}-dimensions-a4.pdf"
        write_pdf(sheets, self.dimension_sheets())
        table = out_dir / f"{stem}-holes.md"
        generated = f"Generated by {self.board.command}" if self.board.command else "Generated"
        if self.board.source:
            generated += f" from {self.board.source}"
        table.write_text(
            f"# {self.board.name} holes (generated)\n\n"
            f"{generated}; do not edit. "
            "Coordinates in mm from the front-left corner of the top face (x across, y front to "
            f"back). Drawing: [`{svg.name}`]({svg.name}).\n\n" + self.board.hole_table() + "\n"
        )
        return [svg, template, sheets, table]

    def _a4_sheet(self, title: str, *notes: str) -> SvgDrawing:
        """An empty A4 sheet that maps board coordinates at 1 : ``sheet_ratio``, with its texts."""
        sheet = SvgDrawing(*PAPER_A4, origin=self.board.sheet_origin, scale=1 / self.board.sheet_ratio)
        page = SvgDrawing(*PAPER_A4)
        page.text(12, PAPER_A4[1] - 14, title, size=5)
        for i, note in enumerate(notes):
            page.text(12, PAPER_A4[1] - 21 - 4.5 * i, note, size=3.2)
        sheet.elements += page.elements
        return sheet

    def _mark_holes(self, sheet: SvgDrawing, numbered: list[tuple[int, Hole]], color: str) -> None:
        """Holes with guide lines to the dimensioned edges and their numbers."""
        board_x, board_y, _ = self.board.size
        for x in {hole.x for _, hole in numbered}:
            sheet.line(x, 0, x, board_y, "#ccc", 0.1)
        for y in {hole.y for _, hole in numbered}:
            sheet.line(0, y, board_x, y, "#ccc", 0.1)
        for number, hole in numbered:
            sheet.circle(hole.x, hole.y, hole.dia / 2, stroke(color, 0.25))
            sheet.crosshair(hole.x, hole.y, 1.4, color, 0.15)
            near_right_edge = hole.x > board_x - 20
            label_x, anchor = (hole.x - 4, "end") if near_right_edge else (hole.x + 4, "start")
            sheet.text(label_x, hole.y + 8, str(number), anchor=anchor, size=2.2)

    def _dimension_holes(self, sheet: SvgDrawing, holes: Sequence[Hole]) -> None:
        """From-the-corner dimensions below and left of the board, spacings above and right."""
        board_x, board_y, _ = self.board.size
        xs, ys = [hole.x for hole in holes], [hole.y for hole in holes]
        sheet.ordinate_dimensions(xs, "x", 0, -1)
        sheet.ordinate_dimensions(ys, "y", 0, -1)
        sheet.chain_dimensions([0, *xs, board_x], "x", board_y, 1)
        sheet.chain_dimensions([0, *ys, board_y], "y", board_x, 1)

    def _top_sheet(self) -> SvgDrawing:
        board_x, board_y, _ = self.board.size
        numbered = [(i, hole) for i, hole in enumerate(self.board.holes, 1) if hole.side == SIDE_TOP]
        sheet = self._a4_sheet(
            f"{self.board.name} {board_x:g} × {board_y:g}: holes drilled from the TOP",
            f"Scale 1 : {self.board.sheet_ratio:g}, dimensions in mm: use the numbers, do not measure the paper.",
            "Below and left: distance from the front-left corner. Above and right: spacing between neighbors.",
            "Hole numbers, diameters and notes: see the hole table (last page).",
        )
        sheet.rect(0, 0, board_x, board_y, stroke("#000", 0.5))
        self._mark_holes(sheet, numbered, _TOP_COLOR)
        self._dimension_holes(sheet, [hole for _, hole in numbered])
        sheet.text(board_x / 2, 8, "FRONT edge", anchor="middle", size=3)
        sheet.text(28, board_y / 2, "LEFT edge", anchor="middle", size=3, angle=90)
        return sheet

    def _underside_sheet(self) -> SvgDrawing:
        """The underside holes as seen with the board flipped over sideways (x mirrored)."""
        board = self.board
        board_x, board_y, _ = board.size
        numbered = [
            (i, replace(hole, x=board_x - hole.x)) for i, hole in enumerate(board.holes, 1) if hole.side == SIDE_UNDER
        ]
        sheet = self._a4_sheet(
            f"{board.name}: holes drilled from the UNDERSIDE",
            "Board flipped over sideways, underside up: the RIGHT edge (seen from the top) is now on your left.",
            f"Scale 1 : {board.sheet_ratio:g}, dimensions in mm from that corner. Blind holes: do not break through.",
            *((board.landmark_note,) if board.landmarks else ()),
        )
        sheet.rect(0, 0, board_x, board_y, stroke("#000", 0.5))
        for hole in board.landmarks:
            sheet.circle(board_x - hole.x, hole.y, hole.dia / 2, stroke("#888", 0.25))
        self._mark_holes(sheet, numbered, _UNDER_COLOR)
        self._dimension_holes(sheet, [hole for _, hole in numbered])
        sheet.text(board_x / 2, 8, "FRONT edge", anchor="middle", size=3)
        sheet.text(board_x / 2, board_y / 2, "the RIGHT edge is the left one here", anchor="middle", size=3)
        return sheet

    def _table_sheet(self) -> SvgDrawing:
        sheet = SvgDrawing(*PAPER_A4)
        top = PAPER_A4[1] - 14
        sheet.text(12, top, f"{self.board.name} hole table", size=5)
        sheet.text(
            12, top - 7, "x, y in mm from the front-left corner of the TOP face (also for underside holes).", size=3.2
        )
        columns = (12, 22, 92, 112, 132, 147)
        row_y = top - 16
        for column, header in zip(columns, ("#", "Group", "x", "y", "Ø", "Face"), strict=True):
            sheet.text(column, row_y, header, size=3.4)
        for i, hole in enumerate(self.board.holes, 1):
            row_y -= 5
            cells = (str(i), hole.group, f"{hole.x:g}", f"{hole.y:g}", f"{hole.dia:g}", hole.side)
            sheet.line(12, row_y + 3.8, PAPER_A4[0] - 12, row_y + 3.8, "#ccc", 0.1)
            for column, cell in zip(columns, cells, strict=True):
                sheet.text(column, row_y, cell, size=3.2)
        row_y -= 10
        for note in dict.fromkeys(f"{hole.group.split(',')[0]}: {hole.full_note()}" for hole in self.board.holes):
            sheet.text(12, row_y, note, size=3.2)
            row_y -= 5
        return sheet
