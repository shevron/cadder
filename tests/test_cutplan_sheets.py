"""Sheet plans: the packer and its cut tree, then the plan, its accounting and its pages.

The properties hold for any plan, and are checked on seeded random inputs."""

import json
import random
from xml.etree import ElementTree

import pytest

from cadder.cutlist import CutRow
from cadder.cutplan import (
    BarLength,
    BarSpec,
    PlanOptions,
    SheetSize,
    SheetSpec,
    plan,
    plan_dict,
    plan_pages,
    plan_pdf,
    plan_text,
    sheet_steps,
    sheet_svg,
)
from cadder.cutplan.model import Sheet
from cadder.cutplan.sheets import Box, cut_tree, pack_sheets
from cadder.part import CutPiece

STOCK = "Plywood 18 mm"
SHEET = SheetSize(2440, 1220, price=60)


def _rows(*pieces: tuple[str, float, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(STOCK, "", length, width), count) for name, length, width, count in pieces]


def _sheets(found) -> list[tuple[Sheet, int]]:
    return [(board, count) for board, count in found.groups[0].boards if isinstance(board, Sheet)]


def _random_rows(seed: int, count: int) -> list[CutRow]:
    generator = random.Random(seed)
    return [
        CutRow(
            f"p{index}",
            CutPiece(STOCK, "", generator.randrange(300, 1100), generator.randrange(80, 290)),
            1 + index % 3,
        )
        for index in range(count)
    ]


# --- the packer ---------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(5))
def test_boxes_and_free_rectangles_tile_every_sheet_exactly(seed):
    generator = random.Random(seed)
    width, height = 2443, 1223
    items = [
        (generator.randrange(200, 900) + 3, generator.randrange(80, 500) + 3, generator.random() < 0.5)
        for _ in range(40)
    ]
    sheets = pack_sheets(items, (width, height), effort=20, seed=seed)
    assert sorted(box.index for sheet in sheets for box in sheet.boxes) == list(range(len(items)))
    for boxes in (sheet.boxes for sheet in sheets):
        cuts, free = cut_tree((0, 0, width, height), boxes)
        assert sum(b.width * b.height for b in boxes) + sum(w * h for _, _, w, h in free) == width * height
        for first in boxes:
            assert (
                first.x >= 0 and first.x + first.width <= width and first.y >= 0 and first.y + first.height <= height
            )
            item_width, item_height, may_turn = items[first.index]
            assert (first.width, first.height) == (
                (item_height, item_width) if first.turned else (item_width, item_height)
            )
            assert may_turn or not first.turned
        for index, first in enumerate(boxes):
            for second in boxes[index + 1 :]:
                assert (
                    first.x + first.width <= second.x
                    or second.x + second.width <= first.x
                    or first.y + first.height <= second.y
                    or second.y + second.height <= first.y
                )
        assert [cut.number for cut in cuts] == list(range(1, len(cuts) + 1))


def test_a_layout_that_cannot_be_cut_through_is_refused():
    pinwheel = [
        Box(0, 0, 0, 2, 1, False),
        Box(1, 2, 0, 1, 2, False),
        Box(2, 1, 2, 2, 1, False),
        Box(3, 0, 1, 1, 2, False),
    ]
    with pytest.raises(ValueError, match="cannot be separated"):
        cut_tree((0, 0, 3, 3), pinwheel)


def test_rips_come_before_crosscuts_and_cuts_are_numbered_from_the_whole_sheet_down():
    boxes = [Box(0, 0, 0, 6, 3, False), Box(1, 6, 0, 4, 3, False), Box(2, 0, 3, 10, 2, False)]
    cuts, free = cut_tree((0, 0, 10, 5), boxes)
    assert [(cut.number, cut.axis, cut.at) for cut in cuts] == [(1, "y", 3), (2, "x", 6)]
    assert free == []


def test_an_item_larger_than_the_sheet_is_refused_unless_it_may_turn():
    with pytest.raises(ValueError, match="larger"):
        pack_sheets([(150, 50, False)], (100, 200))
    assert len(pack_sheets([(150, 50, True)], (100, 200))) == 1
    assert pack_sheets([], (100, 100)) == []


# --- the plan -----------------------------------------------------------------------------------


@pytest.mark.parametrize("grain", [False, True])
@pytest.mark.parametrize("seed", range(3))
def test_every_piece_is_cut_once_inside_the_sheet_and_a_kerf_from_the_next(seed, grain):
    rows = _random_rows(seed, 18)
    spec = SheetSpec((SHEET,), kerf_mm=3, trim_mm=5, grain=grain)
    found = plan(rows, {STOCK: spec}, PlanOptions(effort=20, seed=seed))
    assert found.problems == ()
    placed: dict[str, int] = {}
    for sheet, count in _sheets(found):
        boxes = []
        for piece in sheet.placements:
            placed[piece.part] = placed.get(piece.part, 0) + count
            assert piece.x_mm >= 5 - 1e-9 and piece.y_mm >= 5 - 1e-9
            assert piece.x_mm + piece.length_mm <= 2440 - 5 + 1e-9 and piece.y_mm + piece.width_mm <= 1220 - 5 + 1e-9
            boxes.append((piece.x_mm, piece.y_mm, piece.x_mm + piece.length_mm + 3, piece.y_mm + piece.width_mm + 3))
        for index, first in enumerate(boxes):  # grown by a kerf, no two pieces overlap
            for second in boxes[index + 1 :]:
                assert (
                    first[2] <= second[0] + 1e-9
                    or second[2] <= first[0] + 1e-9
                    or first[3] <= second[1] + 1e-9
                    or second[3] <= first[1] + 1e-9
                )
    assert placed == {row.part: row.count for row in rows}


def test_grain_keeps_every_piece_along_the_sheet_and_without_it_pieces_may_turn():
    long_pieces = _rows(("slat", 900, 100, 30))  # 30 slats 900 × 100: only one orientation packs them well
    grained = plan(long_pieces, {STOCK: SheetSpec((SHEET,), grain=True)})
    assert all(not p.turned and p.length_mm == 900 for sheet, _ in _sheets(grained) for p in sheet.placements)
    across = [CutRow("slat", CutPiece(STOCK, "", 900, 100, lengthwise=False), 30)]
    cross = plan(across, {STOCK: SheetSpec((SHEET,), grain=True)})
    assert all(p.length_mm == 100 and p.width_mm == 900 for sheet, _ in _sheets(cross) for p in sheet.placements)
    fewer = [CutRow("slat", CutPiece(STOCK, "", 900, 100, lengthwise=False), 28)]  # on one sheet only if some turn
    free = plan(fewer, {STOCK: SheetSpec((SHEET,), grain=False)})
    assert free.groups[0].board_count == 1
    assert any(p.turned for sheet, _ in _sheets(free) for p in sheet.placements)


def test_the_kerf_decides_whether_four_quarters_fit_one_sheet():
    spec = SheetSpec((SheetSize(2400, 1200),), kerf_mm=3)
    assert plan(_rows(("q", 1198.5, 598.5, 4)), {STOCK: spec}).groups[0].board_count == 1
    assert plan(_rows(("q", 1199, 599, 4)), {STOCK: spec}).groups[0].board_count == 2
    exact = plan(_rows(("q", 1200, 600, 4)), {STOCK: SheetSpec((SheetSize(2400, 1200),), kerf_mm=0)})
    sheet = _sheets(exact)[0][0]
    assert exact.groups[0].board_count == 1 and len(sheet.cuts) == 3 and sheet.offcuts == ()
    assert sheet.cuts[0].axis == "y" and sheet.cuts[0].number == 1


def test_a_cut_is_marked_at_the_end_of_the_piece_before_it_measured_from_its_own_region():
    found = plan(_rows(("a", 1000, 1200, 2)), {STOCK: SheetSpec((SHEET,), kerf_mm=3)})
    sheet = _sheets(found)[0][0]
    # a rip across the 20 mm strip, a crosscut between the pieces, and one that ends the second
    assert [(cut.axis, cut.at_mm) for cut in sheet.cuts] == [("y", 1200), ("x", 1000), ("x", 2003)]
    crosscut = next(cut for cut in sheet.cuts if cut.axis == "x")
    assert crosscut.offset_mm == 1000 and crosscut.region[3] == pytest.approx(1200)  # in the 1200 wide strip
    assert sheet_steps(sheet)[0] == "1. Rip 2440 × 1220 at 1200 from the bottom edge"


def test_the_areas_of_a_sheet_add_up_and_the_sheets_bought_cannot_be_fewer_than_the_area_needs():
    rows = _random_rows(7, 25)
    spec = SheetSpec((SHEET,), kerf_mm=3, trim_mm=5, min_offcut_mm=100)
    found = plan(rows, {STOCK: spec}, PlanOptions(effort=20))
    for sheet, _ in _sheets(found):
        parts = sheet.pieces_amount + sheet.kerf_amount + sheet.kept_amount + sheet.waste_amount
        assert parts == pytest.approx(sheet.bought_amount) and sheet.kerf_amount >= -1e-6
    area = sum(row.piece.length_mm * (row.piece.width_mm or 0) * row.count for row in rows)
    assert found.groups[0].board_count * (2430 * 1210) >= area


def test_identical_sheets_are_one_layout_with_a_count():
    found = plan(_rows(("big", 2400, 1200, 3)), {STOCK: SheetSpec((SHEET,))})
    assert [(len(sheet.placements), count) for sheet, count in _sheets(found)] == [(1, 3)]
    assert found.purchase()[0].count == 3 and found.purchase()[0].width_mm == 1220 and found.total_cost == 180


def test_the_cheapest_sheets_are_bought():
    spec = SheetSpec((SheetSize(2440, 1220, price=60), SheetSize(1220, 610, price=20)))
    small = plan(_rows(("a", 500, 400, 2)), {STOCK: spec})
    assert [(line.length_mm, line.count) for line in small.purchase()] == [(1220, 1)]


def test_pieces_too_large_for_the_sheet_and_stock_without_a_spec_are_problems():
    spec = SheetSpec((SHEET,), trim_mm=10)
    found = plan(_rows(("huge", 2430, 600, 1), ("ok", 500, 400, 1)), {STOCK: spec})
    assert "huge (2430 × 600 mm) larger than the largest sheet (2420 × 1200 mm usable)" in found.problems[0]
    missing = plan(_rows(("a", 500, 400, 1)), {})
    assert "SheetSpec((SheetSize(2440, 1220)" in missing.problems[0]
    assert plan(_rows(("a", 500, 400, 1)), {}, PlanOptions(default_sheet_mm=(2440, 1220))).groups[0].board_count == 1


def test_the_same_inputs_give_the_same_plan_and_pdf():
    rows = _random_rows(3, 20)
    catalog = {STOCK: SheetSpec((SHEET,), grain=True)}
    assert plan(rows, catalog, PlanOptions(effort=10)) == plan(rows, catalog, PlanOptions(effort=10))
    assert plan_pdf(plan(rows, catalog, PlanOptions(effort=10))) == plan_pdf(
        plan(rows, catalog, PlanOptions(effort=10))
    )


# --- what the plan says -------------------------------------------------------------------------


def test_the_plan_as_data_holds_what_a_client_needs_to_redraw_the_sheet():
    rows = _random_rows(1, 10)
    found = plan(rows, {STOCK: SheetSpec((SHEET,), kerf_mm=3, trim_mm=5, grain=True)}, PlanOptions(effort=5), "demo")
    data = json.loads(json.dumps(plan_dict(found, lambda name: f"id-{name}")))
    group = data["groups"][0]
    assert group["kind"] == "sheet" and group["grain"] is True and data["purchase"][0]["width_mm"] == 1220
    rebuilt = [
        (piece["part"], piece["x_mm"], piece["y_mm"], piece["length_mm"], piece["width_mm"])
        for board in group["boards"]
        for piece in board["pieces"]
        for _ in range(board["count"])
    ]
    expected = [
        (f"id-{p.part}", p.x_mm, p.y_mm, p.length_mm, p.width_mm)
        for sheet, count in _sheets(found)
        for p in sheet.placements * count
    ]
    assert rebuilt == expected
    first = group["boards"][0]
    assert first["steps"][0].startswith("1. ") and len(first["steps"]) == len(first["cuts"])
    assert all(cut["start_mm"] < cut["end_mm"] for cut in first["cuts"])


def test_text_lists_the_sheets_pieces_cuts_and_what_is_kept():
    text = plan_text(plan(_rows(("a", 1000, 1200, 2)), {STOCK: SheetSpec((SHEET,))}, name="demo"))
    assert "1 × 2440 × 1220 mm  Plywood 18 mm, 60 each, 60 in all" in text
    assert "1:1000×1200 + 1:1000×1200" in text and "cuts; keep" in text


def test_the_pdf_has_a_page_for_each_layout_that_fills_one_and_one_more_when_the_cuts_do_not_fit():
    rows = _random_rows(2, 30)
    found = plan(rows, {STOCK: SheetSpec((SHEET,), grain=True, trim_mm=5)}, PlanOptions(effort=5))
    layouts = len(found.groups[0].boards)
    pages = plan_pages(found)
    assert len(pages) >= 1 + layouts and plan_pdf(found).startswith(b"%PDF")
    svg = sheet_svg(_sheets(found)[0][0])
    ElementTree.fromstring(svg)  # valid XML
    assert "keep" in svg or "<rect" in svg


def test_sheets_and_bars_of_one_assembly_are_planned_together():
    rows = [CutRow("rail", CutPiece("Tube", "", 800), 4), *_rows(("panel", 600, 400, 3))]
    catalog = {"Tube": BarSpec((BarLength(3000),)), STOCK: SheetSpec((SHEET,))}
    found = plan(rows, catalog)
    assert sorted(group.kind for group in found.groups) == ["bar", "sheet"] and found.problems == ()
