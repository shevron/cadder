"""Offcut feedback: the inventory of leftovers, cut before anything is bought, and rewritten after a plan."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from demo.project import PROJECT
from typer.testing import CliRunner

from cadder.cli import make_app
from cadder.cutlist import CutRow
from cadder.cutplan import BarLength, BarSpec, SheetSize, SheetSpec, plan, plan_dict, plan_pages, plan_text
from cadder.cutplan.inventory import Leftover, inventory_toml, load_inventory, merge, subtract
from cadder.part import CutPiece

BARS = "Flat bar"
PLY = "Plywood 18 mm"


def _bars(*pieces: tuple[str, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(BARS, "", length), count) for name, length, count in pieces]


def _sheets(*pieces: tuple[str, float, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(PLY, "", length, width), count) for name, length, width, count in pieces]


BAR_SPEC = {BARS: BarSpec((BarLength(3000, 12),), kerf_mm=3, min_offcut_mm=300)}
SHEET_SPEC = {PLY: SheetSpec((SheetSize(2440, 1220, price=64),), kerf_mm=3, min_offcut_mm=150)}


# --- the inventory ------------------------------------------------------------------------------


def test_leftovers_of_a_kind_add_up_and_what_is_used_comes_off():
    first = Leftover(BARS, 1000, None, 2)
    items = merge([first, Leftover(BARS, 1000.001, None, 1), Leftover(PLY, 900, 400, 1)])
    assert [(item.stock, item.length_mm, item.width_mm, item.count) for item in items] == [
        (BARS, 1000, None, 3),
        (PLY, 900, 400, 1),
    ]
    assert subtract(items, [Leftover(BARS, 1000, None, 2)]) == (
        Leftover(BARS, 1000, None, 1),
        Leftover(PLY, 900, 400, 1),
    )
    assert subtract(items, [Leftover(BARS, 1000, None, 9)]) == (Leftover(PLY, 900, 400, 1),)  # never below none


def test_a_leftover_must_have_a_size_and_a_count():
    for make in (
        lambda: Leftover("", 10),
        lambda: Leftover(BARS, 0),
        lambda: Leftover(PLY, 5, -1),
        lambda: Leftover(BARS, 5, None, 0),
    ):
        with pytest.raises(ValueError):
            make()


def test_an_inventory_file_round_trips_and_a_missing_one_is_empty(tmp_path: Path):
    items = merge([Leftover("Square tube 20×20×2 (S235)", 1487.25, None, 2), Leftover(PLY + " (birch)", 1924, 700, 3)])
    path = tmp_path / "inventory.toml"
    path.write_text(inventory_toml(items))
    assert load_inventory(path) == items
    assert load_inventory(tmp_path / "none.toml") == ()
    assert inventory_toml(()).startswith("#") and load_inventory(_write(tmp_path, inventory_toml(()))) == ()


def _write(folder: Path, text: str) -> Path:
    path = folder / "x.toml"
    path.write_text(text)
    return path


def test_a_file_that_is_not_an_inventory_says_what_is_wrong(tmp_path: Path):
    with pytest.raises(ValueError, match="unknown table"):
        load_inventory(_write(tmp_path, '[[boards]]\nstock = "x"\n'))
    with pytest.raises(ValueError, match="needs width_mm"):
        load_inventory(_write(tmp_path, '[[sheet]]\nstock = "x"\nlength_mm = 5\n'))
    with pytest.raises(ValueError, match="larger than 0"):
        load_inventory(_write(tmp_path, '[[bar]]\nstock = "x"\nlength_mm = -5\n'))


# --- in the plan --------------------------------------------------------------------------------


def test_leftover_bars_are_cut_before_any_is_bought_and_are_reported_as_used():
    inventory = [Leftover(BARS, 1000, None, 1)]
    found = plan(_bars(("a", 400, 2)), BAR_SPEC, inventory=inventory)
    assert found.purchase() == [] and found.total_cost == 0
    assert found.leftovers_used() == (Leftover(BARS, 1000, None, 1),)
    assert [(line.length_mm, line.count) for line in found.stock_used()] == [(1000, 1)]
    bar = found.groups[0].boards[0][0]
    assert bar.from_stock and len(bar.placements) == 2


def test_a_leftover_too_short_for_every_piece_is_left_in_the_inventory():
    found = plan(_bars(("a", 800, 1)), BAR_SPEC, inventory=[Leftover(BARS, 500, None, 3)])
    assert found.leftovers_used() == () and [line.count for line in found.purchase()] == [1]
    assert found.inventory_after([Leftover(BARS, 500, None, 3)]) == merge(
        [Leftover(BARS, 500, None, 3), Leftover(BARS, 2197, None, 1)]  # and the offcut of the bar bought is kept
    )


def test_the_inventory_after_a_plan_is_what_was_there_less_what_was_used_plus_the_offcuts_kept():
    inventory = [Leftover(BARS, 1000, None, 2)]
    found = plan(_bars(("a", 400, 2)), BAR_SPEC, inventory=inventory)
    # one leftover bar took both pieces and leaves 1000 - 2 × 400 - 2 × 3 = 194: too short to keep
    assert found.leftovers_kept() == ()
    assert found.inventory_after(inventory) == (Leftover(BARS, 1000, None, 1),)
    longer = plan(_bars(("a", 400, 1)), BAR_SPEC, inventory=inventory)
    assert longer.leftovers_kept() == (Leftover(BARS, 597, None, 1),)
    assert longer.inventory_after(inventory) == (Leftover(BARS, 1000, None, 1), Leftover(BARS, 597, None, 1))


def test_inventory_is_matched_by_the_name_with_or_without_the_material():
    rows = [CutRow("a", CutPiece("Square tube", "S235", 400), 1)]
    spec = {"Square tube": BarSpec((BarLength(3000, 12),))}
    for name in ("Square tube (S235)", "Square tube"):
        assert plan(rows, spec, inventory=[Leftover(name, 1000)]).purchase() == []
    assert plan(rows, spec, inventory=[Leftover("Square tube (6060)", 1000)]).purchase() != []
    assert plan(rows, spec, inventory=[Leftover("Square tube", 1000, 300)]).purchase() != []  # a sheet is not a bar


def test_a_leftover_sheet_wider_than_it_is_long_is_used_and_its_remainder_kept():
    inventory = [Leftover(PLY, 600, 1000, 1)]  # the grain runs along the shorter side
    found = plan(_sheets(("p", 500, 400, 2)), SHEET_SPEC, inventory=inventory)
    assert found.purchase() == [] and found.leftovers_used() == (Leftover(PLY, 600, 1000, 1),)
    sheet = found.groups[0].boards[0][0]
    assert sheet.from_stock and (sheet.size.length_mm, sheet.size.width_mm) == (600, 1000)
    kept = found.leftovers_kept()
    assert kept and all(item.stock == PLY and item.width_mm is not None for item in kept)


def test_a_plan_feeds_the_next_one():
    first = plan(_sheets(("big", 2400, 1200, 1)), SHEET_SPEC)
    assert first.leftovers_kept() == ()  # a 2400 × 1200 piece leaves only slivers
    cut = plan(_sheets(("p", 1000, 600, 1)), SHEET_SPEC)
    inventory = cut.inventory_after([])
    assert inventory  # offcuts worth keeping
    second = plan(_sheets(("q", 900, 500, 1)), SHEET_SPEC, inventory=inventory)
    assert second.purchase() == [] and second.leftovers_used()  # cut from the offcut: nothing bought
    assert plan(_sheets(("q", 900, 500, 1)), SHEET_SPEC).purchase() != []


def test_stock_on_hand_in_the_spec_is_noted_because_a_plan_cannot_update_the_code():
    spec = {BARS: BarSpec((BarLength(3000, 12, on_hand=1),))}
    found = plan(_bars(("a", 400, 1)), spec)
    assert any("`on_hand` in Project.stock" in note for note in found.notes)
    assert not plan(_bars(("a", 400, 1)), BAR_SPEC, inventory=[Leftover(BARS, 1000)]).notes


def test_text_data_and_pages_name_the_offcuts_to_keep_and_the_leftovers_used():
    inventory = [Leftover(BARS, 1000, None, 1)]
    found = plan(_bars(("a", 400, 1)), BAR_SPEC, name="job", inventory=inventory)
    text = plan_text(found)
    assert "Offcuts worth keeping:" in text and "1 × 597 mm  Flat bar" in text and "From stock on hand:" in text
    data = json.loads(json.dumps(plan_dict(found)))
    assert data["leftovers_used"] == [{"stock": BARS, "length_mm": 1000, "width_mm": None, "count": 1}]
    assert data["leftovers_kept"][0]["length_mm"] == 597
    assert any("Offcuts worth keeping" in page.to_svg() for page in plan_pages(found))


# --- the command --------------------------------------------------------------------------------


def _project(inventory: Path):
    return replace(PROJECT, inventory=str(inventory))  # root / an absolute path is that path


def test_cutplan_uses_the_inventory_and_writes_what_it_will_be_after(tmp_path: Path):
    inventory = tmp_path / "inventory.toml"
    inventory.write_text(inventory_toml([Leftover("Square tube 20×20×2 (S235)", 1000, None, 1)]))
    result = CliRunner().invoke(make_app(_project(inventory)), ["cutplan", "stack", "--out", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    assert "From stock on hand:" in result.output and "Square tube 20×20×2 (S235)" in result.output
    after = load_inventory(tmp_path / "out" / "stack.inventory.toml")
    tubes = [item for item in after if item.stock == "Square tube 20×20×2 (S235)"]
    assert [(item.length_mm, item.count) for item in tubes] == [(957, 1)]  # the leg is 40: 1000 - 40 - kerf
    assert load_inventory(inventory)[0].length_mm == 1000  # planning does not touch the file


def test_cutplan_rewrites_the_inventory_only_when_asked(tmp_path: Path):
    inventory = tmp_path / "inventory.toml"
    inventory.write_text(inventory_toml([Leftover("Square tube 20×20×2 (S235)", 1000, None, 1)]))
    app = make_app(_project(inventory))
    result = CliRunner().invoke(app, ["cutplan", "stack", "--out", str(tmp_path / "out"), "--update-inventory"])
    assert result.exit_code == 0 and "updated" in result.output, result.output
    tubes = [item for item in load_inventory(inventory) if item.stock.startswith("Square tube")]
    assert [item.length_mm for item in tubes] == [957]
    again = CliRunner().invoke(app, ["cutplan", "stack", "--out", str(tmp_path / "out"), "--update-inventory"])
    assert again.exit_code == 0  # now the offcut is the leftover that is cut


def test_cutplan_will_not_update_what_it_cannot_plan_or_without_a_file(tmp_path: Path):
    inventory = tmp_path / "inventory.toml"
    app = make_app(replace(_project(inventory), stock=lambda: {}))
    failed = CliRunner().invoke(app, ["cutplan", "stack", "--out", str(tmp_path / "out"), "--update-inventory"])
    assert failed.exit_code == 1 and "inventory not updated" in failed.output and not inventory.exists()
    plain = CliRunner().invoke(make_app(PROJECT), ["cutplan", "stack", "--update-inventory", "--out", str(tmp_path)])
    assert plain.exit_code != 0
    asked = CliRunner().invoke(make_app(_project(inventory)), ["cutplan", "stack", "--json", "--update-inventory"])
    assert asked.exit_code != 0
    inventory.write_text("[[boards]]\n")
    bad = CliRunner().invoke(make_app(_project(inventory)), ["cutplan", "stack", "--out", str(tmp_path)])
    said = " ".join(bad.output.replace("│", " ").split())  # the box wraps the message by the path's length
    assert bad.exit_code != 0 and "unknown table" in said
