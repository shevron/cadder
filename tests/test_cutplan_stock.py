"""Stock on hand, mixed sheet sizes and strip cutting."""

import json
import random
import re
from dataclasses import replace
from pathlib import Path

import pytest
from demo.project import PROJECT
from typer.testing import CliRunner

from cadder.cli import make_app
from cadder.cutlist import CutRow
from cadder.cutplan import (
    BarLength,
    BarSpec,
    CuttingRules,
    Layout,
    PlanOptions,
    SheetSize,
    SheetSpec,
    plan,
    plan_dict,
    plan_pages,
    plan_text,
)
from cadder.cutplan.bars import fill_on_hand
from cadder.cutplan.inventory import Leftover
from cadder.cutplan.model import Sheet
from cadder.cutplan.sheets import CutNode, CutRules, cut_tree, pack_sheets
from cadder.part import CutPiece

BARS = "Flat bar"
PLY = "Plywood 18 mm"


def _bars(*pieces: tuple[str, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(BARS, "", length), count) for name, length, count in pieces]


def _sheets(*pieces: tuple[str, float, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(PLY, "", length, width), count) for name, length, width, count in pieces]


# --- bars on hand -------------------------------------------------------------------------------


def test_pieces_go_into_the_tightest_bar_on_hand_and_the_rest_is_left():
    # 900 only fits the 1000 bar; 500 then goes to the 600 bar (tightest); 400 and 300 fit neither
    assert fill_on_hand([500, 400, 300, 900], [[1000, 600]], 1000)[0] == ([[3], [0]], [1, 2])
    assert fill_on_hand([2000], [[1000]], 1000) == [([[]], [0])]


def test_a_bar_on_hand_is_also_filled_exactly_and_by_priority():
    # 700 in the first bar leaves 300 unused; 600 + 400 fill it
    assert ([[1, 2], []], [0]) in fill_on_hand([700, 600, 400], [[1000], [500]], 3000)
    # 1200 is longer than any bar on sale, so it must have the only bar that holds it
    assert all(0 in bins[0] for bins, _ in fill_on_hand([1200, 700, 600], [[1300]], 1000))


def test_bars_on_hand_are_cut_first_and_only_the_rest_is_bought():
    spec = BarSpec((BarLength(3000, 12),), kerf_mm=3)
    found = plan(_bars(("a", 1200, 4)), {BARS: spec}, inventory=[Leftover(BARS, 3000)])
    group = found.groups[0]
    assert group.board_count == 2 and group.from_stock_count == 1
    assert [(line.length_mm, line.count) for line in found.stock_used()] == [(3000, 1)]
    assert [(line.length_mm, line.count) for line in found.purchase()] == [(3000, 1)] and found.total_cost == 12
    assert sum(len(bar.placements) * count for bar, count in group.boards) == 4
    stock_bar = next(bar for bar, _ in group.boards if bar.from_stock)
    assert len(stock_bar.placements) == 2  # 2 × 1200 and a kerf fit a 3 m bar, a third does not


def test_nothing_is_bought_when_the_bars_on_hand_are_enough():
    spec = BarSpec((BarLength(3000, 12),))
    found = plan(_bars(("a", 1200, 2)), {BARS: spec}, inventory=[Leftover(BARS, 3000)])
    assert found.purchase() == [] and found.total_cost == 0
    text = plan_text(found)
    assert "From stock on hand:" in text and "(1 from stock)" in text and "[stock]" in text
    assert plan_pages(found)  # the pdf says it too


def test_a_bar_on_hand_that_is_too_short_for_every_piece_is_left_alone():
    spec = BarSpec((BarLength(500, 5), BarLength(3000, 12)))
    found = plan(_bars(("a", 800, 2)), {BARS: spec}, inventory=[Leftover(BARS, 500, None, 2)])
    assert found.stock_used() == [] and [(line.length_mm, line.count) for line in found.purchase()] == [(3000, 1)]


# --- sheets on hand and of several sizes ------------------------------------------------------


def test_a_sheet_on_hand_is_used_before_one_is_bought():
    spec = SheetSpec((SheetSize(2440, 1220, price=60),))
    found = plan(_sheets(("big", 2400, 1200, 3)), {PLY: spec}, inventory=[Leftover(PLY, 2440, 1220)])
    assert found.groups[0].board_count == 3 and found.groups[0].from_stock_count == 1
    assert [line.count for line in found.purchase()] == [2] and found.total_cost == 120
    assert [line.count for line in found.stock_used()] == [1]
    data = json.loads(json.dumps(plan_dict(found)))
    assert data["stock_used"][0]["count"] == 1
    assert sorted(board["from_stock"] for board in data["groups"][0]["boards"]) == [False, True]


def test_pieces_that_fit_a_small_sheet_on_hand_go_there():
    spec = SheetSpec((SheetSize(2440, 1220, price=60), SheetSize(1220, 610, price=20)))
    found = plan(_sheets(("small", 500, 400, 2)), {PLY: spec}, inventory=[Leftover(PLY, 1220, 610)])
    assert found.purchase() == [] and found.stock_used()[0].length_mm == 1220


def test_the_last_pieces_are_cut_from_a_cheaper_smaller_sheet():
    spec = SheetSpec((SheetSize(2440, 1220, price=60), SheetSize(1220, 610, price=20)), kerf_mm=3)
    found = plan(_sheets(("big", 2400, 1200, 2), ("small", 500, 400, 2)), {PLY: spec})
    assert [(line.length_mm, line.count) for line in found.purchase()] == [(1220, 1), (2440, 2)]
    assert found.total_cost == 140  # not 3 full sheets: 180
    assert all(isinstance(board, Sheet) for board, _ in found.groups[0].boards)
    placed = sum(len(sheet.placements) * count for sheet, count in found.groups[0].boards if isinstance(sheet, Sheet))
    assert placed == 4


def test_without_prices_a_smaller_sheet_is_cheaper_by_its_area():
    spec = SheetSpec((SheetSize(2440, 1220), SheetSize(1220, 610)))
    found = plan(_sheets(("big", 2400, 1200, 1), ("small", 500, 400, 2)), {PLY: spec})
    assert sorted(line.length_mm for line in found.purchase()) == [1220, 2440]


# --- strips -----------------------------------------------------------------------------------


def _stage_patterns(nodes: list[CutNode]) -> list[str]:
    """For each cut, the axes of the cuts above it and its own, e.g. ``"yxy"``: rip, crosscut, rip."""
    patterns = {nodes[0].region: ""} if nodes else {}
    found = []
    for node in nodes:
        pattern = patterns[node.region] + node.axis
        found.append(pattern)
        x, y, width, height = node.region
        if node.axis == "y":
            children = [(x, y, width, node.at - y), (x, node.at, width, y + height - node.at)]
        else:
            children = [(x, y, node.at - x, height), (node.at, y, x + width - node.at, height)]
        for child in children:
            patterns[child] = pattern
    return found


@pytest.mark.parametrize("seed", range(4))
def test_strip_layouts_are_rips_then_crosscuts_then_trims(seed):
    generator = random.Random(seed)
    items = [(generator.randrange(200, 900) + 3, generator.randrange(80, 500) + 3, False) for _ in range(30)]
    region = (2443, 1223)
    for sheet in pack_sheets(items, region, effort=10, seed=seed, rules=CutRules("yxy")):
        patterns = _stage_patterns(cut_tree((0, 0, *region), sheet.boxes, rules=CutRules("yxy"))[0])
        assert all(re.fullmatch(r"y+x*y*", pattern) for pattern in patterns), patterns
    free = pack_sheets(items, region, effort=10, seed=seed)  # any order: not always so
    assert sorted(box.index for sheet in free for box in sheet.boxes) == list(range(30))


def test_strips_keep_every_piece_once_and_the_first_cut_a_rip():
    rows = _sheets(("a", 700, 300, 6), ("b", 500, 200, 9), ("c", 900, 450, 4))
    found = plan(
        rows,
        {PLY: SheetSpec((SheetSize(2440, 1220),), grain=True)},
        PlanOptions(cutting=CuttingRules(Layout.RIP_FIRST), effort=10),
    )
    sheets = [board for board, _ in found.groups[0].boards if isinstance(board, Sheet)]
    assert (
        sum(len(sheet.placements) * count for sheet, (_, count) in zip(sheets, found.groups[0].boards, strict=True))
        == 19
    )
    assert all(sheet.cuts[0].axis == "y" for sheet in sheets)


def test_cutplan_command_takes_a_layout(tmp_path: Path):
    result = CliRunner().invoke(make_app(PROJECT), ["cutplan", "stack", "--layout", "rip-first", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["schema"] == 2
    app = make_app(replace(PROJECT, stock=lambda: {}))
    assert (
        CliRunner()
        .invoke(
            app,
            [
                "cutplan",
                "stack",
                "--layout",
                "rip-first",
                "--default-bar",
                "3000",
                "--default-sheet",
                "2000x1000",
                "--out",
                str(tmp_path),
            ],
        )
        .exit_code
        == 0
    )
