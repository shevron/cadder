"""The order of the cuts: every cut divides a piece that is there, and middle-out halves the stock first."""

import functools
import json
import random

import pytest

from cadder.cutlist import CutRow
from cadder.cutplan import (
    BarLength,
    BarSpec,
    CutPlan,
    CuttingRules,
    Layout,
    Order,
    PlanOptions,
    SheetSize,
    SheetSpec,
    bar_steps,
    plan,
    plan_dict,
    plan_pages,
)
from cadder.cutplan.inventory import Leftover
from cadder.cutplan.model import Bar, Sheet, SheetCut
from cadder.cutplan.sheets import Box, CutRules, cut_tree, pack_sheets
from cadder.miters import Miter
from cadder.part import CutPiece

PLY, BARS = "Plywood 20 mm", "Flat bar"
SHEETS = {PLY: SheetSpec((SheetSize(2400, 1200),), trim_mm=5)}
LONG_BARS = {BARS: BarSpec((BarLength(6000),), trim_mm=5)}
MIDDLE_OUT = PlanOptions(cutting=CuttingRules(order=Order.MIDDLE_OUT), effort=20)

Pieces = list[tuple[float, ...]]


def _sheet_rows(seed: int) -> list[CutRow]:
    generator = random.Random(seed)
    return [
        CutRow(
            f"p{index}",
            CutPiece(PLY, "", generator.randrange(250, 1100, 10), generator.randrange(100, 600, 10)),
            generator.randint(1, 4),
        )
        for index in range(6)
    ]


def _bar_rows(*pieces: tuple[float, int]) -> list[CutRow]:
    return [CutRow(f"b{length:g}", CutPiece(BARS, "", length), count) for length, count in pieces]


def _boards(found: CutPlan) -> list[Bar | Sheet]:
    assert found.problems == ()
    return [board for group in found.groups for board, _ in group.boards]


def _rounded(piece: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(round(value, 2) for value in piece)


def _take(pieces: Pieces, wanted: tuple[float, ...]) -> None:
    """Take the piece a cut divides from the ones on the bench: it must be there."""
    assert _rounded(wanted) in pieces, f"{wanted} is not one of {pieces}"
    pieces.remove(_rounded(wanted))


def _cut_up(sheet: Sheet) -> Pieces:
    """What is left on the bench after every cut of a sheet, made in their order: (x, y, length, width)."""
    trim, kerf = sheet.trim_mm, sheet.kerf_mm
    pieces = [_rounded((trim, trim, sheet.size.length_mm - 2 * trim, sheet.size.width_mm - 2 * trim))]
    for number, cut in enumerate(sheet.cuts, 1):
        assert cut.number == number
        _take(pieces, cut.region)
        x, y, length, width = cut.region
        if cut.axis == "x":
            parts = [(x, y, cut.offset_mm, width), (cut.at_mm + kerf, y, length - cut.offset_mm - kerf, width)]
        else:
            parts = [(x, y, length, cut.offset_mm), (x, cut.at_mm + kerf, length, width - cut.offset_mm - kerf)]
        pieces += [_rounded(part) for part in parts if min(part[2:]) > 0]
    return pieces


@pytest.mark.parametrize("order", list(Order))
@pytest.mark.parametrize("layout", list(Layout))
@pytest.mark.parametrize("seed", range(3))
def test_the_cuts_of_a_sheet_in_their_order_leave_its_pieces_and_offcuts(seed, layout, order):
    options = PlanOptions(cutting=CuttingRules(layout, 1400, order), effort=10)
    for sheet in _boards(plan(_sheet_rows(seed), SHEETS, options, inventory=[Leftover(PLY, 900, 800)])):
        assert isinstance(sheet, Sheet)
        left = _cut_up(sheet)
        expected = [_rounded((p.x_mm, p.y_mm, p.length_mm, p.width_mm)) for p in sheet.placements]
        expected += [_rounded((o.x_mm, o.y_mm, o.length_mm, o.width_mm)) for o in sheet.offcuts]
        assert sorted(left) == sorted(expected)


@pytest.mark.parametrize("order", list(Order))
def test_the_cuts_of_a_bar_in_their_order_leave_its_pieces(order):
    rows = _bar_rows((700, 5), (1130, 3), (410.5, 4), (260, 6))
    options = PlanOptions(cutting=CuttingRules(order=order))
    for bar in _boards(plan(rows, LONG_BARS, options)):
        assert isinstance(bar, Bar)
        pieces = [_rounded((bar.trim_mm, bar.size.length_mm - 2 * bar.trim_mm))]
        for number, cut in enumerate(bar.cuts, 1):
            assert cut.number == number and cut.offset_mm > 0
            _take(pieces, (cut.piece_start_mm, cut.piece_length_mm))
            end = cut.piece_start_mm + cut.piece_length_mm
            parts = [(cut.piece_start_mm, cut.offset_mm), (cut.at_mm + bar.kerf_mm, end - cut.at_mm - bar.kerf_mm)]
            pieces += [_rounded(part) for part in parts if part[1] > 0]
        assert {_rounded((p.start_mm, p.length_mm)) for p in bar.placements} <= set(pieces)
        assert len(pieces) - len(bar.placements) == (1 if bar.offcut_mm else 0)


def _inside(inner: SheetCut, outer: tuple[float, float, float, float]) -> bool:
    x, y, length, width = inner.region
    left, bottom, outer_length, outer_width = outer
    return (
        x >= left - 0.01
        and y >= bottom - 0.01
        and x + length <= left + outer_length + 0.01
        and y + width <= bottom + outer_width + 0.01
    )


@pytest.mark.parametrize("order", list(Order))
@pytest.mark.parametrize("layout", list(Layout))
@pytest.mark.parametrize("seed", range(3))
def test_a_piece_is_cut_up_before_the_next_cut_outside_it(seed, layout, order):
    options = PlanOptions(cutting=CuttingRules(layout, 1400, order), effort=10)
    for sheet in _boards(plan(_sheet_rows(seed), SHEETS, options)):
        assert isinstance(sheet, Sheet)
        for index, cut in enumerate(sheet.cuts):
            inside = [other.number for other in sheet.cuts[index:] if _inside(other, cut.region)]
            assert inside == list(range(cut.number, cut.number + len(inside)))


def test_the_piece_cut_off_is_cut_up_before_more_is_cut_off_the_sheet():
    catalog = {PLY: SheetSpec((SheetSize(2350, 375),))}
    rows = [CutRow("long", CutPiece(PLY, "", 760, 175), 4), CutRow("short", CutPiece(PLY, "", 375, 175), 4)]
    sheets = _boards(plan(rows, catalog, PlanOptions(cutting=CuttingRules(max_cut_mm=1400))))
    assert len(sheets) == 1 and isinstance(sheets[0], Sheet)
    first, second = sheets[0].cuts[:2]
    assert second.region[:2] == first.region[:2]  # the second cut is on the piece the first one cut off
    assert second.region[2] == pytest.approx(first.offset_mm)


@pytest.mark.parametrize("from_stock", [False, True])
def test_repeated_pieces_lie_alike_and_take_the_fewest_cuts(from_stock):
    catalog = {PLY: SheetSpec((SheetSize(2350, 375),))}
    rows = [CutRow("long", CutPiece(PLY, "", 760, 175), 4), CutRow("short", CutPiece(PLY, "", 375, 175), 4)]
    options = PlanOptions(cutting=CuttingRules(max_cut_mm=1400))
    hand = [Leftover(PLY, 2350, 375)] if from_stock else []
    sheet = _boards(plan(rows, catalog, options, inventory=hand))[0]
    assert isinstance(sheet, Sheet) and sheet.from_stock == from_stock
    assert len(sheet.cuts) == 10 and not any(cut.too_long for cut in sheet.cuts)
    # two blocks alike, each with its long pieces at one end of both rows, not staggered
    lengths = {
        p.length_mm: sorted(q.x_mm for q in sheet.placements if q.length_mm == p.length_mm) for p in sheet.placements
    }
    for places in lengths.values():
        assert places[0] == places[1] and places[2] == places[3] == pytest.approx(places[0] + 1138 + 3)


@functools.cache
def _fewest_cuts(region: tuple[int, int, int, int], boxes: tuple[Box, ...], longest: int) -> tuple[int, int]:
    """(cuts too long, cuts) of the best way to cut a region up, trying every one."""
    if not boxes or (len(boxes) == 1 and boxes[0].rect == region):
        return 0, 0
    x, y, width, height = region
    found = []
    for at in range(x + 1, x + width):
        if not any(box.x < at < box.x + box.width for box in boxes):
            low = _fewest_cuts((x, y, at - x, height), tuple(b for b in boxes if b.x < at), longest)
            high = _fewest_cuts((at, y, x + width - at, height), tuple(b for b in boxes if b.x >= at), longest)
            found.append(((height > longest) + low[0] + high[0], 1 + low[1] + high[1]))
    for at in range(y + 1, y + height):
        if not any(box.y < at < box.y + box.height for box in boxes):
            low = _fewest_cuts((x, y, width, at - y), tuple(b for b in boxes if b.y < at), longest)
            high = _fewest_cuts((x, at, width, y + height - at), tuple(b for b in boxes if b.y >= at), longest)
            found.append(((width > longest) + low[0] + high[0], 1 + low[1] + high[1]))
    return min(found)


@pytest.mark.parametrize("seed", range(3))
def test_a_sheet_is_cut_with_as_few_cuts_as_any_order_takes(seed):
    generator = random.Random(seed)
    for _ in range(100):
        width, height = generator.randrange(6, 14), generator.randrange(6, 14)
        items = [
            (generator.randrange(1, width // 2 + 2), generator.randrange(1, height // 2 + 2), False)
            for _ in range(generator.randrange(2, 8))
        ]
        rules = CutRules(longest=generator.choice([None, width // 2, width - 2]))
        for sheet in pack_sheets(items, (width, height), effort=2, seed=seed):
            region = (0, 0, width, height)
            cuts, _ = cut_tree(region, sheet.boxes, rules)
            longest = rules.longest or max(width, height)
            assert (rules.long_cuts(cuts), len(cuts)) == _fewest_cuts(region, tuple(sheet.boxes), longest)


def test_pieces_of_one_width_are_trimmed_by_one_cut():
    catalog = {PLY: SheetSpec((SheetSize(824, 375),), grain=True)}
    rows = [CutRow("a", CutPiece(PLY, "", 375, 175), 4)]
    sheet = _boards(plan(rows, catalog))[0]
    assert isinstance(sheet, Sheet)
    assert len(sheet.cuts) == 5  # one trim to width for all, two crosscuts, and a rip of each pair


def test_middle_out_halves_a_sheet_first():
    rows = [CutRow("a", CutPiece(PLY, "", 590, 290), 16)]
    catalog = {PLY: SheetSpec((SheetSize(2400, 1200),))}
    sheet = _boards(plan(rows, catalog, MIDDLE_OUT))[0]
    assert isinstance(sheet, Sheet)
    first = sheet.cuts[0]
    assert first.axis == "x" and first.at_mm == pytest.approx(1200, abs=30)  # the shorter way to halve it
    assert sheet.cuts[1].region[2] < 1300 and sheet.cuts[2].region[2] < 1300  # then each half


def test_middle_out_handles_less_material_with_the_same_boards():
    def handled(options: PlanOptions) -> tuple[int, float]:
        sheets = [
            sheet
            for seed in range(5)
            for sheet in _boards(plan(_sheet_rows(seed), SHEETS, options))
            if isinstance(sheet, Sheet)
        ]
        return len(sheets), sum(cut.region[2] * cut.region[3] for sheet in sheets for cut in sheet.cuts)

    (edge_sheets, edge), (sheets, middle_out) = handled(PlanOptions(effort=20)), handled(MIDDLE_OUT)
    assert sheets <= edge_sheets and middle_out < 0.95 * edge


def test_middle_out_cuts_a_bar_near_its_middle_first_and_says_where_to_measure():
    found = plan(_bar_rows((740, 8)), LONG_BARS, MIDDLE_OUT)
    bar = _boards(found)[0]
    assert isinstance(bar, Bar)
    assert bar.cuts[0].at_mm == pytest.approx(3000, abs=50) and not bar.from_the_left
    assert bar_steps(bar)[0].startswith("1. Cut 5990 at ")
    data = json.loads(json.dumps(plan_dict(found)))["groups"][0]["boards"][0]
    assert data["steps"] == bar_steps(bar) and data["cuts"][1]["piece_length_mm"] < 3000
    text = "".join(page.to_svg() for page in plan_pages(found))
    assert "Cut in this order" in text and "of the 5990" in text
    edge = "".join(page.to_svg() for page in plan_pages(plan(_bar_rows((740, 8)), LONG_BARS)))
    assert "from the left end, on the waste side" in edge and "Cut in this order" not in edge


def test_mitered_and_shared_cuts_are_the_same_in_either_order():
    ends = (Miter(45, 1, 0, 30), Miter(45, -1, 0, 30))
    rows = [CutRow("rail", CutPiece(BARS, "", 700, None, True, *ends), 7)]
    catalog = {BARS: BarSpec((BarLength(6000),), interlock=True)}
    edge, middle_out = (_boards(plan(rows, catalog, options)) for options in (PlanOptions(effort=20), MIDDLE_OUT))
    for left, right in zip(edge, middle_out, strict=True):
        assert isinstance(left, Bar) and isinstance(right, Bar)
        assert any(cut.shared for cut in left.cuts) and left.placements == right.placements
        assert {(c.at_mm, c.angle_deg, c.shared) for c in left.cuts} == {
            (c.at_mm, c.angle_deg, c.shared) for c in right.cuts
        }
        assert all(cut.offset_mm >= 0 for cut in right.cuts)
        assert all(cut.at_mm <= cut.piece_start_mm + cut.piece_length_mm + 1e-9 for cut in right.cuts)
