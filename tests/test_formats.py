"""The table of export formats and ``cadder export``."""

from dataclasses import replace

import pytest
from typer.testing import CliRunner

from cadder.cad._occt_step import read_step
from cadder.cli import make_app
from cadder.formats import PART_FORMATS, UnknownFormatError, export_files, menu, part_file
from cadder.part import PartKind
from cadder.project import Project, load_project
from cadder.step import export_steps

PROJECT = load_project("demo.project:PROJECT")


def _export(tmp_path, *args):
    result = CliRunner().invoke(make_app(PROJECT), ["export", *args, "--out", str(tmp_path / "out")])
    written = {p.name for p in (tmp_path / "out").iterdir()} if (tmp_path / "out").exists() else set()
    return result, written


def test_a_mesh_is_offered_for_printed_parts_only():
    parts = PROJECT.parts().values()
    assert {part.kind for part in parts} >= {PartKind.PRINTED, PartKind.SHEET, PartKind.PURCHASED, PartKind.REFERENCE}
    for part in parts:
        assert ("stl" in [f["key"] for f in menu(PART_FORMATS, part)]) == part.kind.printed


def test_without_names_each_gets_the_formats_that_fit_it(tmp_path):
    result, written = _export(tmp_path, "--format", "stl,step,bom")
    assert result.exit_code == 0, result.output
    assert {"block.stl", "block.step", "plate.step", "stack.step", "stack-bom.csv"} <= written
    assert "plate.stl" not in written  # cut from sheet
    assert not {"floor.step", "rail.step"} & written  # not made by the project


def test_the_two_step_files_can_be_written_together(tmp_path):
    result, written = _export(tmp_path, "stack", "--format", "step,step-no-reference")
    assert result.exit_code == 0, result.output
    assert written == {"stack.step", "stack-no-reference.step"}
    stack = read_step(tmp_path / "out" / "stack.step")
    parts = read_step(tmp_path / "out" / "stack-no-reference.step")
    assert {c.name for c in stack.children} - {c.name for c in parts.children} == {"floor"}


def test_the_filtered_assembly_does_not_overwrite_a_part_of_that_name(tmp_path):
    name = "stack-no-reference"
    parts = PROJECT.parts()
    block = replace(parts["block"], name=name)
    project = Project(
        name="demo",
        spec=PROJECT.spec,
        root=tmp_path,
        parts=lambda: {**parts, name: block},
        assemblies=lambda: {"stack": PROJECT.assemblies()["stack"]},
    )
    export_steps(project, [name, "stack"], include_reference=False)
    export_files(project, ["step", "step-no-reference"])
    for folder in ("step", "export"):
        assert not read_step(tmp_path / folder / f"{name}.step").children
        assert len(read_step(tmp_path / folder / f"{name}-assembly.step").children) == 3


def test_a_named_part_is_written_as_a_mesh_whatever_its_kind(tmp_path):
    result, written = _export(tmp_path, "plate", "floor", "--format", "stl")
    assert result.exit_code == 0, result.output
    assert written == {"plate.stl", "floor.stl"}


def test_a_name_that_is_a_part_and_an_assembly_is_exported_as_both(tmp_path):
    result, written = _export(tmp_path, "sled", "--format", "STL, step")
    assert result.exit_code == 0, result.output
    assert written == {"sled.stl", "sled.step", "sled_assembly.step"}
    assert read_step(tmp_path / "out" / "sled_assembly.step").children
    assert not read_step(tmp_path / "out" / "sled.step").children


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (
            ["block", "stack", "--format", "step,stl"],
            "stack: an assembly can't be exported as 'stl', only as step, step-no-reference, bom",
        ),
        (["block", "--format", "bom"], "block: a part can't be exported as 'bom', only as stl, step"),
        (["block", "--format", "stl,dwg"], "no format 'dwg' (there are: stl, step, step-no-reference, bom)"),
        (["block"], "no format given (there are: stl, step, step-no-reference, bom)"),
        (["nope", "--format", "stl"], "Unknown name(s): nope"),
    ],
)
def test_a_wrong_format_or_name_says_why_and_writes_nothing(tmp_path, args, message):
    result, written = _export(tmp_path, *args)
    assert result.exit_code == 1
    assert message in result.output + str(result.exception)
    assert not written


def test_the_file_is_the_one_the_studio_downloads(tmp_path):
    (path,) = export_files(PROJECT, ["stl"], ["block"], tmp_path, log=lambda _: None)
    assert path.read_bytes() == part_file(PROJECT.parts()["block"], "stl").data
    with pytest.raises(UnknownFormatError, match="a part can't be exported as 'bom'"):
        part_file(PROJECT.parts()["block"], "bom")
