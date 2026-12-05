"""PNG rendering: the CSG handed to the PythonSCAD app and failure detection (no app needed)."""

import re
import subprocess
import sys
from pathlib import Path

from demo.project import PROJECT
from pythonscad import color, cube, linear_extrude
from typer.testing import CliRunner

from cadder.cli import make_app
from cadder.geometry import load_sketch
from cadder.hardware.vslot import SKETCH_DIR
from cadder.render import csg_text, render_failed


def test_csg_of_an_assembly_holds_every_solid() -> None:
    text = csg_text([color(cube(1), "red"), color(cube(2), "blue")], Path.cwd())
    assert text.count("cube(") == 2
    assert not text.startswith("[")


def test_csg_sketch_imports_resolve_from_the_csg_folder(tmp_path: Path) -> None:
    profile = linear_extrude(load_sketch(SKETCH_DIR / "vslot_2020.svg"), height=10)
    text = csg_text(profile, tmp_path)
    files = re.findall(r'import\(file = "([^"]+)"', text)
    assert files
    assert all((tmp_path / f).resolve() == (SKETCH_DIR / "vslot_2020.svg").resolve() for f in files)


def test_cli_writes_a_part_or_assembly_as_csg(tmp_path: Path) -> None:
    runner = CliRunner()
    printed = runner.invoke(make_app(PROJECT), ["csg", "stack"])
    assert printed.exit_code == 0, printed.output
    assert printed.output.count("cube(") == 3  # the block, the plate and the floor (the leg is extruded)
    out = tmp_path / "block.csg"
    written = runner.invoke(make_app(PROJECT), ["csg", "block", "--out", str(out)])
    assert written.exit_code == 0, written.output
    assert "cube(" in out.read_text()
    assert runner.invoke(make_app(PROJECT), ["csg", "nope"]).exit_code != 0


def test_an_error_line_counts_as_a_failed_render(tmp_path: Path) -> None:
    image = tmp_path / "x.png"
    image.write_bytes(b"png")
    assert not render_failed(0, image, "WARNING: ...\nTotal rendering time: 0:00:00.1")
    assert render_failed(0, image, "ERROR: Can't open file 'x.svg', import() at line 1")
    assert render_failed(1, image, "")
    assert render_failed(0, tmp_path / "missing.png", "")


def test_geometry_does_not_load_the_cpsk_solver() -> None:
    """The solver's native extension can't load in the signed PythonSCAD app."""
    code = "import sys, cadder.geometry; print('planegcs' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
