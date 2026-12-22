"""One stock split by material, and strips ripped from a board."""

import json

from cadder.cad import cube
from cadder.cutlist import CutRow
from cadder.cutplan import BarLength, BarSpec, SheetSize, SheetSpec, plan, plan_dict, plan_pages, plan_text
from cadder.cutplan.model import Sheet
from cadder.part import CutPiece, Part, PartKind

BOARD = "Pine 20 × 95"
PLY = "Birch plywood 16 mm"


def _strip(name: str, length: float, width: float, count: int, material: str = "") -> CutRow:
    """A part cut to length from the board: its section is 20 thick and ``width`` wide."""
    piece = CutPiece(BOARD, material, length, section_mm=(min(20, width), max(20, width)))
    return CutRow(name, piece, count)


BOARDS = {BOARD: SheetSpec((SheetSize(4200, 95),), kerf_mm=3, grain=True, thickness_mm=20)}


# --- one stock, with and without a material -----------------------------------------------------


def test_parts_of_one_stock_are_one_stock_whether_or_not_they_name_its_material():
    rows = [
        CutRow("a", CutPiece(PLY, "birch_plywood", 600, 400), 2),
        CutRow("b", CutPiece(PLY, "", 500, 300), 3),
    ]
    found = plan(rows, {PLY: SheetSpec((SheetSize(2400, 1200),))})
    assert len(found.groups) == 1 and found.groups[0].title == f"{PLY} (birch_plywood)"
    assert [line.count for line in found.purchase()] == [1]
    assert (
        sum(len(sheet.placements) * count for sheet, count in found.groups[0].boards if isinstance(sheet, Sheet)) == 5
    )


def test_a_catalog_entry_with_the_material_or_without_serves_the_merged_stock():
    rows = [CutRow("a", CutPiece(PLY, "birch", 600, 400), 1), CutRow("b", CutPiece(PLY, "", 500, 300), 1)]
    for name in (PLY, f"{PLY} (birch)"):
        assert plan(rows, {name: SheetSpec((SheetSize(2400, 1200),))}).problems == ()


def test_materials_that_differ_are_different_stock_and_those_without_one_stay_apart_from_them():
    rows = [
        CutRow("a", CutPiece("Tube", "S235", 600), 1),
        CutRow("b", CutPiece("Tube", "6060", 600), 1),
        CutRow("c", CutPiece("Tube", "", 600), 1),
    ]
    found = plan(rows, {"Tube": BarSpec((BarLength(3000),))})
    assert sorted(group.title for group in found.groups) == ["Tube", "Tube (6060)", "Tube (S235)"]


# --- strips ripped from a board ---------------------------------------------------------------------


def test_strips_of_different_widths_share_a_board_and_are_ripped_before_they_are_cut_to_length():
    rows = [_strip("lip", 1252, 22, 2), _strip("batten", 1916, 45, 2)]
    found = plan(rows, BOARDS)
    assert found.problems == () and found.groups[0].board_count == 1  # one board: 22 + 45 + kerfs fit in 95
    assert "1 board," in plan_text(found) and found.groups[0].noun == "board"
    board = found.groups[0].boards[0][0]
    assert isinstance(board, Sheet) and (board.size.length_mm, board.size.width_mm) == (4200, 95)
    assert board.cuts[0].axis == "y" and board.cuts[0].number == 1  # the rip comes first
    assert {(p.part, p.length_mm, p.width_mm) for p in board.placements} == {("lip", 1252, 22), ("batten", 1916, 45)}
    assert all(not p.turned for p in board.placements)  # the grain runs along the strips
    assert [(line.length_mm, line.width_mm, line.count) for line in found.purchase()] == [(4200, 95, 1)]


def test_the_boards_needed_are_fewer_than_one_for_each_width():
    rows = [_strip("lip", 1252, 22, 2), _strip("lip_short", 200, 22, 2), _strip("batten", 1916, 45, 2)]
    ripped = plan(rows, BOARDS).groups[0].board_count
    plain = plan(
        [
            CutRow(
                row.part,
                CutPiece(f"{BOARD}, ripped to {row.piece.section_mm[1]:g}", "", row.piece.length_mm),
                row.count,
            )
            for row in rows
        ],
        {f"{BOARD}, ripped to 22": BarSpec((BarLength(4200),)), f"{BOARD}, ripped to 45": BarSpec((BarLength(4200),))},
    )
    assert ripped == 1 and sum(group.board_count for group in plain.groups) == 2


def test_a_part_the_whole_width_of_the_board_takes_the_board_and_a_wider_one_is_refused():
    whole = plan([_strip("rail", 1800, 95, 3)], BOARDS)
    assert whole.groups[0].board_count == 2  # two 1800 strips and a kerf fit a 4200 board, three do not
    assert all(
        p.width_mm == 95 for sheet, _ in whole.groups[0].boards if isinstance(sheet, Sheet) for p in sheet.placements
    )
    wide = plan([_strip("too_wide", 1000, 120, 1)], BOARDS)
    assert "larger than the largest sheet" in wide.problems[0]


def test_the_thickness_says_which_side_of_a_section_is_the_strip_width():
    odd = CutRow("odd", CutPiece(BOARD, "", 800, section_mm=(18, 22)), 1)  # neither side is the board's 20
    assert "has no side that is the board's thickness 20" in plan([odd], BOARDS).problems[0]
    narrow = CutRow("narrow", CutPiece(BOARD, "", 800, section_mm=(18, 20)), 1)  # 20 thick, 18 wide
    assert plan([narrow], BOARDS).groups[0].boards[0][0].placements[0].width_mm == 18
    on_edge = CutRow("edge", CutPiece(BOARD, "", 800, section_mm=(20, 45)), 1)
    assert plan([on_edge], BOARDS).groups[0].boards[0][0].placements[0].width_mm == 45
    unthick = {BOARD: SheetSpec((SheetSize(4200, 95),), grain=True)}  # no thickness: the smaller side is it
    assert plan([odd], unthick).groups[0].boards[0][0].placements[0].width_mm == 22
    unknown = CutRow("hardware", CutPiece(BOARD, "", 800), 1)
    assert "cross section is not known" in plan([unknown], BOARDS).problems[0]


def test_cut_parts_know_their_cross_section_and_equal_pieces_ignore_it():
    part = Part(name="p", description="", builder=lambda: cube([10, 300, 20]), kind=PartKind.CUT)
    assert part.cut_piece().section_mm == (10, 20)
    assert part.cut_piece() == CutPiece("Section 20 × 10", "", 300)


def test_the_plan_says_how_wide_each_strip_is():
    rows = [_strip("lip", 1252, 22, 2), _strip("batten", 1916, 45, 2)]
    found = plan(rows, BOARDS, name="bed")
    assert [(line.part, line.width_mm) for line in found.parts] == [("lip", 22), ("batten", 45)]
    assert "1:1252×22" in plan_text(found) and "1 × 4200 × 95 mm  Pine 20 × 95" in plan_text(found)
    data = json.loads(json.dumps(plan_dict(found)))
    assert data["groups"][0]["kind"] == "sheet" and data["parts"][0]["width_mm"] == 22


def test_a_long_narrow_board_is_drawn_across_the_page_with_its_width_stretched():
    rows = [_strip("lip", 1252, 22, 2), _strip("batten", 1916, 45, 2)]
    pages = plan_pages(plan(rows, BOARDS, name="bed"))
    svg = pages[-1].to_svg()
    assert "times too large" in svg and "Cuts, in order" in svg
    first_step = next(line for line in svg.splitlines() if ">1. Rip " in line)
    assert first_step  # the cut list is below the board, in full lines
