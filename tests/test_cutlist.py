"""Part kinds and the cut list: what each kind is listed in, cut pieces, the ``cutlist`` command."""

from dataclasses import replace
from pathlib import Path

import pytest
from demo.project import FLOOR, LEG, PLATE, PROJECT
from typer.testing import CliRunner

from cadder import cad
from cadder.assembly import Assembly, AssemblyBuilder, AssemblyModel
from cadder.bom import COLUMNS, bom, bom_csv, bom_text
from cadder.cad import BooleanError, cube, cylinder, translate
from cadder.cli import make_app
from cadder.cutlist import CutRow, cut_list, cut_list_csv, cut_list_text
from cadder.hardware import AngleBar
from cadder.layout import printed_parts
from cadder.part import CutPiece, Part, PartKind


def test_reference_geometry_is_shown_but_not_listed():
    model = PROJECT.assemblies()["stack"].model()
    assert FLOOR in [placed.part for placed in model.walk()]
    listed = [part for part, _ in model.bom()]
    assert FLOOR not in listed and LEG in listed and PLATE in listed
    assert [part.name for part, _ in printed_parts(model)] == ["block"]


def test_kinds_say_what_lists_a_part():
    assert [kind for kind in PartKind if kind.printed] == [PartKind.PRINTED]
    assert [kind for kind in PartKind if kind.cut] == [PartKind.CUT, PartKind.SHEET]
    assert [kind for kind in PartKind if not kind.listed] == [PartKind.REFERENCE]
    assert Part(name="p", description="", builder=lambda: cube(1)).kind is PartKind.PRINTED


def test_cut_and_sheet_parts_are_measured_on_their_output_geometry():
    bar = Part(name="bar", description="", builder=lambda: cube([10, 300, 20]), kind=PartKind.CUT)
    assert bar.cut_piece() == CutPiece("Section 20 × 10", "", 300)
    named = Part(name="b", description="", builder=lambda: cube([10, 300, 20]), kind=PartKind.CUT, stock="Oak 20×10")
    assert named.cut_piece().stock == "Oak 20×10"
    assert PLATE.cut_piece() == CutPiece("Sheet 2 mm", "steel", 40, 20)
    with pytest.raises(ValueError, match="not cut"):
        FLOOR.cut_piece()


def test_a_round_sheet_is_measured_on_its_exact_outline_not_its_tessellation():
    disc = Part(name="disc", description="", builder=lambda: cylinder(h=2, r=52), kind=PartKind.SHEET)
    piece = disc.cut_piece()
    assert piece.stock == "Sheet 2 mm"
    assert piece.length_mm == pytest.approx(104, abs=1e-9) and piece.width_mm == pytest.approx(104, abs=1e-9)


def test_a_sheet_part_knows_whether_its_longer_side_is_along_the_grain():
    def sheet(x: float, y: float) -> CutPiece:
        return Part(name="s", description="", builder=lambda: cube([x, y, 18]), kind=PartKind.SHEET).cut_piece()

    along, across, square = sheet(600, 400), sheet(400, 600), sheet(500, 500)
    assert (along.length_mm, along.width_mm, along.lengthwise) == (600, 400, True)
    assert (across.length_mm, across.width_mm, across.lengthwise) == (600, 400, False)
    assert square.lengthwise  # either way: it is not tied to the grain
    assert AngleBar(30, 30, 3, 100).cut_piece().lengthwise  # cut stock: the default


def test_cut_list_groups_the_assembly_s_cut_parts_by_stock():
    model = PROJECT.assemblies()["stack"].model()
    rows = cut_list(model)
    assert [(row.part, row.piece.size, row.count) for row in rows] == [
        ("plate", "40 × 20", 1),
        ("Square tube 20x20x2 S235 L40", "40", 1),
    ]
    text = cut_list_text(rows)
    assert LEG.bom_entry().ipn in text
    assert "Sheet 2 mm (steel): 1 piece, 0.0008 m² in all" in text
    assert "Square tube 20×20×2 (S235): 1 piece, 40 mm in all" in text
    assert cut_list_csv(rows).splitlines()[1] == f"plate,Sheet 2 mm,steel,40,20,1,{PLATE.bom_entry().ipn}"


def test_parts_of_one_stock_are_totaled_together_whether_or_not_they_name_its_material():
    rows = [
        CutRow("panel", CutPiece("Plywood 16 mm", "birch", 600, 400), 2),
        CutRow("shelf", CutPiece("Plywood 16 mm", "", 500, 300), 3),
        CutRow("tube", CutPiece("Tube", "S235", 500), 1),
        CutRow("tube_b", CutPiece("Tube", "6060", 500), 1),
        CutRow("tube_c", CutPiece("Tube", "", 500), 1),
    ]
    text = cut_list_text(rows)
    assert "Plywood 16 mm (birch): 5 pieces" in text and "Plywood 16 mm:" not in text
    assert (
        "Tube (S235): 1 piece" in text and "Tube (6060): 1 piece" in text and "Tube: 1 piece" in text
    )  # three materials


def test_cut_list_totals_the_length_of_each_stock():
    piece = AngleBar(30, 30, 3, 250)
    text = cut_list_text(cut_list(_model_of(piece, piece, AngleBar(30, 30, 3, 100))))
    assert "Angle 30×30×3: 3 pieces, 600 mm in all" in text
    assert text.index("L250") < text.index("L100")  # longest first


def _model_of(*parts: Part) -> AssemblyModel:
    """An assembly of ``parts`` side by side."""

    def define(asm: AssemblyBuilder) -> None:
        for index, part in enumerate(parts):
            asm.place(part, [[1, 0, 0, 0], [0, 1, 0, 100 * index], [0, 0, 1, 0], [0, 0, 0, 1]], name=f"p{index}")

    return Assembly(name="a", description="", define=define).model()


def test_cutlist_command_writes_csv_and_text(tmp_path: Path):
    result = CliRunner().invoke(make_app(PROJECT), ["cutlist", "stack", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in tmp_path.iterdir()) == ["stack.csv", "stack.txt"]
    assert "Square tube 20×20×2 (S235)" in result.output
    unknown = CliRunner().invoke(make_app(PROJECT), ["cutlist", "nope"])
    assert unknown.exit_code != 0


def test_bom_lists_each_part_once_with_its_count_and_leaves_out_reference_geometry():
    table = bom(PROJECT.assemblies()["stack"].model())
    names = [line.part.name for line in table.lines]
    assert {LEG.name, PLATE.name} <= set(names) and FLOOR.name not in names
    ipns = [line.info.ipn for line in table.lines]
    assert ipns == sorted(ipns)
    lines = bom_csv(table).splitlines()
    assert lines[0] == ",".join(COLUMNS)
    assert len(lines) == len(table.lines) + 1
    assert f"{table.total} in all" in bom_text(table)
    assert table.to_dict(lambda part: part.name)["lines"][0]["id"] == table.lines[0].part.name


def test_the_project_has_a_root_assembly_with_a_tree_of_sub_assemblies():
    tree = PROJECT.assembly_tree()
    assert tree.assembly is PROJECT.top_assembly() and tree.path == ""
    assert tree.children and all(child.path == child.name for child in tree.children)
    assert next(iter(tree.walk())) is tree
    with pytest.raises(LookupError, match="root_assembly"):
        replace(PROJECT, root_assembly=None).top_assembly()


def test_assembly_trees_list_each_assembly_once_in_the_tree_that_holds_it():
    # slide holds sled; stack is on its own
    assert [tree.assembly.name for tree in PROJECT.assembly_trees()] == ["slide", "stack"]
    # without a declared root, the trees come in registration order: sled is still held by slide
    trees = replace(PROJECT, root_assembly=None).assembly_trees()
    assert [tree.assembly.name for tree in trees] == ["stack", "slide"]
    assert [child.assembly.name for child in trees[1].children] == ["sled"]


def test_the_root_bom_counts_the_parts_of_every_sub_assembly():
    model = PROJECT.top_assembly().model()
    whole = bom(model)
    assert whole.total == len([p for p in model.walk() if p.part.kind.listed])
    sub = model.assembly_tree().children[0]
    inner = bom(model, sub.path)
    assert inner.path == sub.path and 0 < inner.total < whole.total
    with pytest.raises(KeyError):
        bom(model, "nope")


def test_bom_command_prints_and_writes_files_only_when_asked(tmp_path: Path):
    app = make_app(PROJECT)
    printed = CliRunner().invoke(app, ["bom", "--out", str(tmp_path)])
    assert printed.exit_code == 0, printed.output
    assert "in all" in printed.output and list(tmp_path.iterdir()) == []
    root = PROJECT.top_assembly().name
    written = CliRunner().invoke(app, ["bom", "--format", "csv", "--out", str(tmp_path)])
    assert written.exit_code == 0, written.output
    assert [p.name for p in tmp_path.iterdir()] == [f"{root}.csv"]
    both = CliRunner().invoke(
        app, ["bom", "stack", "--format", "csv", "--format", "txt", "--out", str(tmp_path / "x")]
    )
    assert sorted(p.name for p in (tmp_path / "x").iterdir()) == ["stack.csv", "stack.txt"], both.output
    assert CliRunner().invoke(app, ["bom", "nope"]).exit_code != 0


def _boolean_sheets() -> list[tuple[Part, tuple[float, float]]]:
    """Sheets that are boolean results, with their true outlines: a round plate with holes, and a
    plate with one corner rounded (a difference of a cube and a cylinder)."""
    holed = cylinder(h=2, r=52) - [translate(cylinder(h=6, r=4, center=True), [x, 0, 1]) for x in (-30, 0, 30)]
    corner = cube([104, 60, 2]) - translate(
        cube([10, 10, 6]) - translate(cylinder(h=6, r=10), [10, 10, 0]), [0, 0, -2]
    )
    return [
        (Part(name="p", description="", builder=lambda s=solid: s, kind=PartKind.SHEET), outline)
        for solid, outline in ((holed, (104, 104)), (corner, (104, 60)))
    ]


def test_a_sheet_that_is_a_boolean_result_is_measured_exactly_too():
    for part, (length, width) in _boolean_sheets():
        piece = part.cut_piece()
        assert piece.length_mm == pytest.approx(length, abs=1e-9) and piece.width_mm == pytest.approx(width, abs=1e-9)


def test_a_sheet_whose_exact_shape_cannot_be_built_is_measured_on_its_mesh(monkeypatch):
    real = cad.Solid.exact

    def refuse(self):
        if self._make is not None:  # a boolean result: OpenCASCADE cannot do it
            raise BooleanError("no")
        return real(self)

    monkeypatch.setattr(cad.Solid, "exact", refuse)
    for part, (length, width) in _boolean_sheets():
        piece = part.cut_piece()  # no error
        assert piece.length_mm == pytest.approx(length, abs=0.05) and piece.width_mm == pytest.approx(width, abs=0.05)
