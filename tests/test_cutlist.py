"""Part kinds and the cut list: what each kind is listed in, cut pieces, the ``cutlist`` command."""

from pathlib import Path

import pytest
from demo.project import FLOOR, LEG, PLATE, PROJECT
from pythonscad import cube
from typer.testing import CliRunner

from cadder.assembly import Assembly, AssemblyBuilder, AssemblyModel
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
        ("Square tube 20×20×2 S235, 40 long", "40", 1),
    ]
    text = cut_list_text(rows)
    assert "Sheet 2 mm (steel): 1 piece, 0.0008 m² in all" in text
    assert "Square tube 20×20×2 (S235): 1 piece, 40 mm in all" in text
    assert cut_list_csv(rows).splitlines()[1] == "plate,Sheet 2 mm,steel,40,20,1"


def test_cut_list_totals_the_length_of_each_stock():
    piece = AngleBar(30, 30, 3, 250)
    text = cut_list_text(cut_list(_model_of(piece, piece, AngleBar(30, 30, 3, 100))))
    assert "Angle 30×30×3: 3 pieces, 600 mm in all" in text
    assert text.index("250 long") < text.index("100 long")  # longest first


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
