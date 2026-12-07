"""Part kinds and the cut list: what each kind is listed in, cut pieces, the ``cutlist`` command."""

from dataclasses import replace
from pathlib import Path

import pytest
from demo.project import FLOOR, LEG, PLATE, PROJECT
from pythonscad import cube
from typer.testing import CliRunner

from cadder.assembly import Assembly, AssemblyBuilder, AssemblyModel
from cadder.bom import COLUMNS, bom, bom_csv, bom_text
from cadder.cli import make_app
from cadder.cutlist import cut_list, cut_list_csv, cut_list_text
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


def test_cut_list_groups_the_assembly_s_cut_parts_by_stock():
    model = PROJECT.assemblies()["stack"].model()
    rows = cut_list(model)
    assert [(row.part, row.piece.size, row.count) for row in rows] == [
        ("plate", "40 × 20", 1),
        ("Square tube 20x20x2 S235 L40", "40", 1),
    ]
    text = cut_list_text(rows)
    assert "Sheet 2 mm (steel): 1 piece, 0.0008 m² in all" in text
    assert "Square tube 20×20×2 (S235): 1 piece, 40 mm in all" in text
    assert cut_list_csv(rows).splitlines()[1] == "plate,Sheet 2 mm,steel,40,20,1"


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
