"""Stock on hand: filled by priority, as full as it can be, and never at the price of buying more."""

import random

import pytest

from cadder.cutlist import CutRow
from cadder.cutplan import (
    BarLength,
    BarSpec,
    CutPlan,
    CuttingRules,
    Layout,
    PlanOptions,
    SheetSize,
    SheetSpec,
    plan,
    plan_pages,
)
from cadder.cutplan.inventory import Leftover, inventory_toml, load_inventory
from cadder.part import CutPiece

BARS = "Flat bar"
PLY = "Plywood 20 mm"
BAR_SPEC = {BARS: BarSpec((BarLength(3000),))}
SHEET_SPEC = {PLY: SheetSpec((SheetSize(2400, 1200),))}


def _bars(*pieces: tuple[str, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(BARS, "", length), count) for name, length, count in pieces]


def _sheets(*pieces: tuple[str, float, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(PLY, "", length, width), count) for name, length, width, count in pieces]


def _on_hand(found: CutPlan) -> dict[float, list[str]]:
    """What is cut from each size of stock on hand, by its length."""
    return {
        board.size.length_mm: sorted(piece.part for piece in board.placements)
        for group in found.groups
        for board, _ in group.boards
        if board.from_stock
    }


def _bought(found: CutPlan) -> int:
    return sum(line.count for line in found.purchase())


def test_as_much_as_possible_is_cut_from_a_leftover_sheet():
    rows = _sheets(("small", 600, 400, 4), ("big", 1000, 500, 2))
    found = plan(rows, SHEET_SPEC, inventory=[Leftover(PLY, 900, 800)])
    assert _on_hand(found) == {900: ["small", "small"]} and _bought(found) == 1


@pytest.mark.parametrize("first", [1000, 1010])
def test_the_lowest_priority_is_used_first(first):
    stock = [Leftover(PLY, length, 500, 1, priority=1 if length == first else 2) for length in (1000, 1010)]
    found = plan(_sheets(("a", 700, 400, 1)), SHEET_SPEC, inventory=stock)
    assert _on_hand(found) == {first: ["a"]}
    bars = [Leftover(BARS, length, None, 1, priority=1 if length == first else 2) for length in (1000, 1010)]
    assert _on_hand(plan(_bars(("a", 700, 1)), BAR_SPEC, inventory=bars)) == {first: ["a"]}


def test_stock_without_a_priority_comes_after_the_stock_with_one():
    stock = [Leftover(BARS, 1000), Leftover(BARS, 2000, None, 1, priority=9)]
    assert _on_hand(plan(_bars(("a", 700, 1)), BAR_SPEC, inventory=stock)) == {2000: ["a"]}


def test_a_leftover_is_not_filled_at_the_price_of_buying_more():
    # 400 + 400 fill the 800 leftover, but leave three of 600, which need three boards of 1000; one of
    # 600 on the leftover leaves 600 + 400 twice
    bars = _bars(("a", 600, 3), ("b", 400, 2))
    found = plan(bars, {BARS: BarSpec((BarLength(1000),), kerf_mm=0)}, inventory=[Leftover(BARS, 800)])
    assert _bought(found) == 2 and _on_hand(found) == {800: ["a"]}
    sheets = _sheets(("a", 600, 300, 3), ("b", 400, 300, 2))
    spec = {PLY: SheetSpec((SheetSize(1000, 300),), kerf_mm=0, grain=True)}
    found = plan(sheets, spec, inventory=[Leftover(PLY, 800, 300)])
    assert _bought(found) == 2 and _on_hand(found) == {800: ["a"]}


def test_a_piece_that_only_the_leftover_holds_is_cut_from_it():
    sheets = plan(
        _sheets(("wide", 900, 700, 1), ("small", 400, 390, 4)),
        {PLY: SheetSpec((SheetSize(800, 600),))},
        inventory=[Leftover(PLY, 910, 810)],
    )
    assert sheets.problems == () and "wide" in _on_hand(sheets)[910]
    bars = plan(_bars(("long", 3500, 1), ("a", 1900, 2)), BAR_SPEC, inventory=[Leftover(BARS, 3900)])
    assert bars.problems == () and _on_hand(bars) == {3900: ["long"]}


def test_stock_on_hand_needs_no_spec_and_the_plan_says_what_it_assumes():
    found = plan(_sheets(("a", 400, 300, 2)), {}, inventory=[Leftover(PLY, 900, 800)])
    assert found.problems == () and found.uncut == () and _on_hand(found) == {900: ["a", "a"]}
    assert "a kerf of 3 mm is assumed and pieces may be turned" in found.notes[0]
    short = plan(_bars(("a", 400, 3)), {}, inventory=[Leftover(BARS, 1000)])
    assert _on_hand(short) == {1000: ["a", "a"]} and [line.count for line in short.uncut] == [1]
    assert "no stock defined" in short.problems[0]  # the rest can't be bought


def test_without_buying_what_is_not_on_hand_is_uncut():
    rows, options = _sheets(("a", 700, 700, 3)), PlanOptions(buy=False)
    found = plan(rows, SHEET_SPEC, options, inventory=[Leftover(PLY, 800, 800, 2)])
    assert found.problems == () and [(line.part, line.count) for line in found.uncut] == [("a", 1)]
    assert plan(rows, {}, options).uncut[0].count == 3 and plan(rows, {}, options).problems == ()
    assert any("Not cut" in page.to_svg() for page in plan_pages(found))


def test_a_leftover_of_no_named_material_is_used_once():
    rows = [CutRow(name, CutPiece("Tube", name, 700), 1) for name in ("S235", "6060")]
    found = plan(rows, {"Tube": BarSpec((BarLength(3000),))}, inventory=[Leftover("Tube", 1000)])
    assert sum(item.count for item in found.leftovers_used()) == 1 and _bought(found) == 1


def test_stock_of_the_other_kind_is_noted():
    found = plan(_bars(("a", 700, 1)), BAR_SPEC, inventory=[Leftover(BARS, 900, 800)])
    assert "given as sheets is not used" in found.notes[0]


def test_the_inventory_keeps_priorities_and_offcuts_have_none(tmp_path):
    path = tmp_path / "inventory.toml"
    items = [Leftover(BARS, 2000, None, 1, priority=2), Leftover(BARS, 2000, None, 1, priority=1)]
    path.write_text(inventory_toml(items))
    inventory = load_inventory(path)
    assert [item.priority for item in inventory] == [1, 2]
    after = plan(_bars(("a", 700, 1)), BAR_SPEC, inventory=inventory).inventory_after(inventory)
    assert [(item.length_mm, item.priority) for item in after] == [(2000, 2), (1297, None)]
    path.write_text('[[bar]]\nstock = "x"\nlength_mm = 5\npriority = "high"\n')
    with pytest.raises(ValueError, match="not a whole number"):
        load_inventory(path)


@pytest.mark.parametrize("layout", list(Layout))
@pytest.mark.parametrize("seed", range(3))
def test_every_piece_is_cut_once_and_the_amounts_add_up(seed, layout):
    generator = random.Random(seed)
    sizes = [(generator.randrange(200, 900, 10), generator.randrange(100, 500, 10)) for _ in range(6)]
    rows = _sheets(*((f"p{index}", *size, generator.randint(1, 3)) for index, size in enumerate(sizes)))
    stock = [Leftover(PLY, 900, 800, 2, priority=1), Leftover(PLY, 1200, 600), Leftover(PLY, 700, 900)]
    options = PlanOptions(cutting=CuttingRules(layout, 1000), effort=20)
    found = plan(rows, SHEET_SPEC, options, inventory=stock)
    assert found.uncut == () and found == plan(rows, SHEET_SPEC, options, inventory=stock)
    placed = [piece.part for board, count in found.groups[0].boards for piece in board.placements * count]
    assert sorted(placed) == sorted(row.part for row in rows for _ in range(row.count))
    assert all(board.kerf_amount >= -1e-6 for board, _ in found.groups[0].boards)
