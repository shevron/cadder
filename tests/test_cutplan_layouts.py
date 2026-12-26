"""How sheets are cut: crosscuts first, and the longest cut the saw can make."""

import json
import random
from dataclasses import replace
from pathlib import Path

import pytest
from demo.project import PLATE, PROJECT
from typer.testing import CliRunner

from cadder.cli import make_app
from cadder.cutlist import CutRow
from cadder.cutplan import (
    CutPlan,
    CutRequest,
    CuttingRules,
    Layout,
    Order,
    PlanOptions,
    RequestError,
    SheetSize,
    SheetSpec,
    plan,
    plan_dict,
    plan_pages,
    plan_request,
    plan_text,
)
from cadder.cutplan.inventory import Leftover
from cadder.cutplan.model import Sheet, SheetCut
from cadder.part import CutPiece

PLY = "Plywood 20 mm"
CATALOG = {PLY: SheetSpec((SheetSize(2400, 1200),))}


def _rows(*pieces: tuple[str, float, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(PLY, "", length, width), count) for name, length, width, count in pieces]


def _random_rows(seed: int, longest: int = 1150) -> list[CutRow]:
    generator = random.Random(seed)
    sizes = [(generator.randrange(250, longest, 10), generator.randrange(100, 600, 10)) for _ in range(6)]
    return _rows(*((f"p{index}", *size, generator.randint(1, 4)) for index, size in enumerate(sizes)))


def _options(layout: Layout = Layout.FREE, max_cut: float | None = None) -> PlanOptions:
    return PlanOptions(cutting=CuttingRules(layout, max_cut), effort=20)


def _sheets(found: CutPlan) -> list[Sheet]:
    return [board for group in found.groups for board, _ in group.boards if isinstance(board, Sheet)]


def _cuts(found: CutPlan) -> list[SheetCut]:
    return [cut for sheet in _sheets(found) for cut in sheet.cuts]


@pytest.mark.parametrize("seed", range(4))
def test_crosscut_first_never_cuts_longer_than_the_sheet_is_wide(seed):
    found = plan(_random_rows(seed), CATALOG, _options(Layout.CROSSCUT_FIRST))
    assert found.uncut == () and found.problems == ()
    assert max(cut.length_mm for cut in _cuts(found)) <= 1200
    for sheet in _sheets(found):
        whole = [cut for cut in sheet.cuts if cut.region[3] == 1200]  # the sheet's full width
        assert whole and whole[0].number == 1 and whole[0].axis == "x"


@pytest.mark.parametrize("seed", range(4))
def test_no_cut_is_longer_than_the_saw_can_make_when_no_piece_needs_one(seed):
    rows = _random_rows(seed)
    assert any(cut.length_mm > 1400 for cut in _cuts(plan(rows, CATALOG, _options())))
    found = plan(rows, CATALOG, _options(max_cut=1400))
    assert max(cut.length_mm for cut in _cuts(found)) <= 1400 and found.notes == () and found.uncut == ()


def test_the_limit_holds_for_sheets_on_hand():
    stock = [Leftover(PLY, 2000, 600, 1, priority=1), Leftover(PLY, 700, 2100, 1, priority=2)]
    found = plan(_random_rows(1, 600), CATALOG, _options(max_cut=1400), inventory=stock)
    assert found.leftovers_used() and all(cut.length_mm <= 1400 for cut in _cuts(found))


def test_a_long_piece_is_cut_anyway_and_every_output_says_which_cut_is_too_long():
    found = plan(_rows(("long", 2000, 300, 1), ("a", 500, 400, 3)), CATALOG, _options(max_cut=1400), name="job")
    long = [cut for cut in _cuts(found) if cut.too_long]
    assert found.uncut == () and found.problems == () and len(long) == 1
    assert "1 cut is longer than max_cut_mm (1400 mm)" in found.notes[0]
    assert "1 too long" in plan_text(found)
    data = json.loads(json.dumps(plan_dict(found)))["groups"][0]["boards"][0]
    assert [cut["number"] for cut in data["cuts"] if cut["too_long"]] == [long[0].number]
    assert "too long: a cut of" in data["steps"][long[0].number - 1]
    assert any("longer than the saw can make" in page.to_svg() for page in plan_pages(found))


def test_a_long_piece_is_cut_from_the_stock_on_hand_too_when_nothing_is_bought():
    options = replace(_options(max_cut=1400), buy=False)
    found = plan(_rows(("long", 2000, 300, 1), ("a", 500, 400, 1)), {}, options, inventory=[Leftover(PLY, 2100, 500)])
    assert [line.part for line in found.uncut] == ["a"]


def test_the_grain_is_kept_with_crosscuts_first():
    catalog = {PLY: SheetSpec((SheetSize(2400, 1200),), grain=True)}
    found = plan(_random_rows(2), catalog, _options(Layout.CROSSCUT_FIRST))
    assert not any(piece.turned for sheet in _sheets(found) for piece in sheet.placements)


# --- the project's rules, and what a request says ----------------------------------------------


def test_a_request_overrides_the_projects_cutting_one_rule_at_a_time():
    project = replace(PROJECT, cutting=CuttingRules(Layout.CROSSCUT_FIRST, 1400))

    def asked(rules: CuttingRules) -> CuttingRules:
        found = plan_request(project, CutRequest(assembly="stack", cutting=rules))
        assert found.request is not None
        return found.request.cutting

    assert asked(CuttingRules()) == CuttingRules(Layout.CROSSCUT_FIRST, 1400, Order.EDGE)
    assert asked(CuttingRules(Layout.FREE)) == CuttingRules(Layout.FREE, 1400, Order.EDGE)
    assert asked(CuttingRules(max_cut_mm=0)) == CuttingRules(Layout.CROSSCUT_FIRST, 0, Order.EDGE)  # no limit
    with pytest.raises(RequestError, match="can't be negative"):
        CuttingRules(max_cut_mm=-1)


def test_the_command_takes_the_rules_and_adds_them_to_a_requests_own(tmp_path: Path):
    app = make_app(PROJECT)
    data = json.dumps({"assembly": "stack", "parts": [{"part": PLATE.name}], "cutting": {"max_cut_mm": 1100}})
    arguments = ["cutplan", "--request", "-", "--layout", "crosscut-first", "--order", "middle-out", "--json"]
    result = CliRunner().invoke(app, arguments, input=data)
    assert result.exit_code == 0, result.output
    found = json.loads(result.output)
    assert found["request"]["cutting"] == {"layout": "crosscut-first", "max_cut_mm": 1100, "order": "middle-out"}
    assert max(cut["length_mm"] for cut in found["groups"][0]["boards"][0]["cuts"]) <= 1000
    wrong = CliRunner().invoke(app, ["cutplan", "stack", "--layout", "crosscut", "--out", str(tmp_path)])
    assert wrong.exit_code == 2 and "crosscut-first" in wrong.output
    assert CliRunner().invoke(app, ["cutplan", "stack", "--order", "middle"]).exit_code == 2
