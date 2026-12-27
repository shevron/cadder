"""Cut plans of bars: the plan, its accounting, text/CSV/JSON/PDF, and the ``cutplan`` command."""

import json
import subprocess
import sys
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
    PlanOptions,
    SheetSize,
    SheetSpec,
    plan,
    plan_csv,
    plan_dict,
    plan_pages,
    plan_pdf,
    plan_text,
    write_cut_plan,
)
from cadder.part import CutPiece

STOCK = "Flat bar 30×5"


def _rows(*pieces: tuple[str, float, int]) -> list[CutRow]:
    return [CutRow(name, CutPiece(STOCK, "", length), count) for name, length, count in pieces]


def _catalog(*lengths: BarLength, **spec: float) -> dict[str, BarSpec]:
    return {STOCK: BarSpec(lengths, **spec)}


def test_a_bar_used_up_exactly_has_no_last_cut_and_no_offcut():
    found = plan(_rows(("a", 498.5, 2)), _catalog(BarLength(1000), kerf_mm=3))
    bar = found.groups[0].boards[0][0]
    assert found.groups[0].board_count == 1 and bar.offcut_mm == 0
    assert [cut.at_mm for cut in bar.cuts] == [498.5]  # between the pieces only


def test_a_piece_that_needs_the_kerf_too_does_not_fit_beside_another():
    assert plan(_rows(("a", 499, 2)), _catalog(BarLength(1000), kerf_mm=3)).groups[0].board_count == 2


def test_the_length_of_every_bar_is_its_pieces_kerf_trim_and_offcut():
    rows = _rows(("a", 780, 4), ("b", 1180, 3), ("c", 410.37, 7))
    found = plan(rows, _catalog(BarLength(3000, 12), BarLength(6000, 20), kerf_mm=3, trim_mm=5))
    for group in found.groups:
        for bar, _ in group.boards:
            assert bar.size.length_mm == pytest.approx(
                2 * bar.trim_mm + bar.pieces_mm + bar.kerf_total_mm + bar.offcut_mm
            )
            assert bar.trim_mm == 5 and bar.placements[0].start_mm == 5
            assert bar.placements[-1].start_mm + bar.placements[-1].length_mm <= bar.size.length_mm - 5 + 1e-9


def test_every_piece_is_cut_exactly_as_often_as_the_cut_list_says():
    rows = _rows(("a", 780, 4), ("b", 1180, 3), ("c", 410.37, 7))
    found = plan(rows, _catalog(BarLength(3000), BarLength(6000)))
    placed: dict[str, int] = {}
    for bar, count in found.groups[0].boards:
        for placement in bar.placements:
            placed[placement.part] = placed.get(placement.part, 0) + count
    assert placed == {"a": 4, "b": 3, "c": 7}


def test_identical_bars_are_one_layout_with_a_count():
    found = plan(_rows(("a", 450, 6)), _catalog(BarLength(1000)))
    assert [(len(bar.placements), count) for bar, count in found.groups[0].boards] == [(2, 3)]
    assert found.purchase()[0].count == 3


def test_the_cheapest_bars_are_bought_not_the_fewest():
    rows = _rows(("a", 1200, 2))  # 2 × 1200 + kerf fits a 3000 bar: no need for a 6000 one
    found = plan(rows, _catalog(BarLength(3000, 12), BarLength(6000, 20)))
    assert [(line.length_mm, line.count) for line in found.purchase()] == [(3000, 1)]
    assert found.total_cost == 12


def test_a_stock_without_prices_goes_by_the_length_bought():
    found = plan(_rows(("a", 1200, 2)), _catalog(BarLength(3000), BarLength(6000)))
    assert [line.length_mm for line in found.purchase()] == [3000]
    assert found.total_cost is None


def test_a_stock_without_a_spec_is_a_problem_with_a_snippet_to_paste():
    found = plan(_rows(("a", 500, 1)), {})
    assert found.groups == () and len(found.problems) == 1
    assert f'"{STOCK}": BarSpec' in found.problems[0]
    assert plan(_rows(("a", 500, 1)), {}, PlanOptions(default_bar_mm=3000)).groups[0].board_count == 1


def test_a_piece_longer_than_every_bar_is_a_problem_naming_it():
    found = plan(_rows(("long", 3100, 1), ("ok", 500, 1)), _catalog(BarLength(3000)))
    assert "long (3100 mm)" in found.problems[0]
    assert [(line.part, line.count) for line in found.uncut] == [("long", 1)]
    assert [piece.part for piece in found.groups[0].boards[0][0].placements] == ["ok"]  # the rest is planned


def test_stock_of_the_wrong_kind_is_a_problem():
    sheet = [CutRow("p", CutPiece("Ply 18 mm", "", 600, 400), 2)]
    assert (
        "its stock is bars, but the parts are cut from sheet"
        in plan(sheet, {"Ply 18 mm": BarSpec((BarLength(3000),))}).problems[0]
    )
    wrong = plan(_rows(("a", 500, 1)), {STOCK: SheetSpec((SheetSize(2400, 1200),))})
    assert "its stock is a board, but a: its cross section is not known" in wrong.problems[0]
    mixed = [CutRow("a", CutPiece("X", "", 600, 400), 1), CutRow("b", CutPiece("X", "", 600), 1)]
    assert "some parts are cut to length and some from sheet" in plan(mixed, {}).problems[0]


def test_the_kerf_option_replaces_the_specs_kerf():
    rows = _rows(("a", 499, 2))
    assert plan(rows, _catalog(BarLength(1000), kerf_mm=3)).groups[0].board_count == 2
    assert plan(rows, _catalog(BarLength(1000), kerf_mm=3), PlanOptions(kerf_mm=1)).groups[0].board_count == 1


def test_the_same_inputs_give_the_same_plan_and_pdf():
    rows = _rows(("a", 780, 14), ("b", 1180, 13), ("c", 410.37, 17))
    catalog = _catalog(BarLength(3000, 12), BarLength(6000, 20))
    assert plan(rows, catalog) == plan(rows, catalog)
    assert plan_pdf(plan(rows, catalog)) == plan_pdf(plan(rows, catalog))


def test_the_plan_as_data_is_json_and_a_client_can_redraw_the_bars_from_it():
    found = plan(_rows(("a", 780, 4), ("b", 1180, 3)), _catalog(BarLength(3000, 12), kerf_mm=3), name="demo")
    data = json.loads(json.dumps(plan_dict(found, lambda name: f"id-{name}")))
    assert data["schema"] == 2 and data["name"] == "demo" and data["problems"] == []
    rebuilt = [
        (piece["part"], piece["start_mm"], piece["length_mm"])
        for board in data["groups"][0]["boards"]
        for piece in board["pieces"]
        for _ in range(board["count"])
    ]
    expected = [
        (f"id-{p.part}", p.start_mm, p.length_mm)
        for bar, count in found.groups[0].boards
        for p in bar.placements * count
    ]
    assert rebuilt == expected
    assert data["parts"][0]["part"] == "id-a" and data["parts"][0]["name"] == "a"


def test_text_and_csv_say_what_to_buy():
    found = plan(_rows(("a", 1200, 2)), _catalog(BarLength(3000, 12)), name="demo")
    text = plan_text(found)
    assert "Cut plan for demo" in text and "1 × 3000 mm  Flat bar 30×5, 12 each, 12 in all" in text
    assert plan_csv(found).splitlines() == [
        "stock,material,length_mm,width_mm,count,price,cost",
        "Flat bar 30×5,,3000,,1,12,12",
    ]


def test_the_pdf_has_a_summary_and_pages_of_bars_on_the_papers_size():
    found = plan(_rows(("a", 780, 40), ("b", 1180, 30)), _catalog(BarLength(3000, 12)), name="demo")
    pages = plan_pages(found, "letter")
    assert len(pages) >= 2 and all((page.width, page.height) == (279.4, 215.9) for page in pages)
    assert plan_pdf(found).startswith(b"%PDF")
    with pytest.raises(ValueError, match="paper"):
        plan_pdf(found, "legal")


def test_many_bars_take_several_pages_and_a_long_parts_list_continues_on_another():
    rows = [CutRow(f"part_{n}", CutPiece(STOCK, "", 500 + n * 37), 1) for n in range(60)]
    found = plan(rows, _catalog(BarLength(3000)))
    pages = plan_pages(found)
    assert len(pages) > 3  # the summary needs two, the bars more


def test_the_package_needs_neither_the_command_line_nor_a_file_system():
    code = "import sys, cadder.cutplan; sys.exit(any(m == 'typer' or m == 'cadder.cli' for m in sys.modules))"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_cutplan_command_writes_the_pdf_and_the_text_files(tmp_path: Path):
    result = CliRunner().invoke(make_app(PROJECT), ["cutplan", "stack", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in tmp_path.iterdir()) == ["stack.csv", "stack.json", "stack.pdf", "stack.txt"]
    assert (tmp_path / "stack.pdf").read_bytes().startswith(b"%PDF")
    assert "Square tube 20×20×2 (S235)" in result.output and "Sheet 2 mm (steel)" in result.output
    assert {g["stock"] for g in json.loads((tmp_path / "stack.json").read_text())["groups"]} == {
        "Sheet 2 mm",
        "Square tube 20×20×2",
    }


def test_cutplan_command_prints_json_only_when_asked(tmp_path: Path):
    result = CliRunner().invoke(make_app(PROJECT), ["cutplan", "stack", "--json", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert sorted(line["length_mm"] for line in json.loads(result.output)["purchase"]) == [2000, 3000]
    assert list(tmp_path.iterdir()) == []


def test_cutplan_command_fails_for_stock_it_cannot_plan_unless_given_a_default(tmp_path: Path):
    app = make_app(replace(PROJECT, stock=lambda: {}))
    failed = CliRunner().invoke(app, ["cutplan", "stack", "--out", str(tmp_path)])
    assert failed.exit_code == 1 and "no stock defined" in failed.output
    assert (
        CliRunner()
        .invoke(
            app, ["cutplan", "stack", "--out", str(tmp_path), "--default-bar", "3000", "--default-sheet", "2000x1000"]
        )
        .exit_code
        == 0
    )
    assert CliRunner().invoke(app, ["cutplan", "nope"]).exit_code != 0
    assert CliRunner().invoke(app, ["cutplan", "stack", "--paper", "legal"]).exit_code != 0


def test_write_cut_plan_writes_the_files_it_is_given(tmp_path: Path):
    found = plan(_rows(("a", 500, 1)), _catalog(BarLength(3000)))
    paths = write_cut_plan(found, tmp_path / "x", "t")
    assert [p.name for p in paths] == ["t.txt", "t.csv", "t.json"]
