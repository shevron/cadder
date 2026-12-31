"""What importing cadder costs: heavy libraries load when something needs them, not before.

Checked in a subprocess by what is in ``sys.modules``, not by the clock.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("build123d")

HEAVY = ["build123d", "gmsh", "cadder.fem.mesh", "scipy", "ezdxf", "vtk", "trimesh", "lib3mf"]


def _loaded(code: str, tmp_path: Path) -> list[str]:
    """Which of :data:`HEAVY` are imported after ``code`` ran in a fresh interpreter."""
    script = f"import sys, json\n{code}\nprint(json.dumps([m for m in {HEAVY!r} if m in sys.modules]))\n"
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    )
    return json.loads(result.stdout.splitlines()[-1])


def test_the_command_line_and_the_facade_import_without_the_geometry_libraries(tmp_path: Path) -> None:
    assert _loaded("import cadder.cli", tmp_path) == []
    assert _loaded("import cadder.cad, cadder.step, cadder.render, cadder.part, cadder.illustrate", tmp_path) == []


def test_the_guide_prints_without_loading_geometry_or_fem(tmp_path: Path) -> None:
    code = (
        "import contextlib, cadder.cli\nsys.argv = ['cadder', 'help', 'fem']\n"
        "with contextlib.suppress(SystemExit):\n    cadder.cli.main()"
    )
    assert _loaded(code, tmp_path) == []


def test_build123d_loads_with_the_first_solid(tmp_path: Path) -> None:
    assert "build123d" in _loaded("import cadder.cad\ncadder.cad.cube(1)", tmp_path)


def test_mesh_based_work_after_the_first_solid_stays_off_vtk(tmp_path: Path) -> None:
    loaded = _loaded("import cadder.cad as c\n(c.cube(2) - c.cylinder(d=1, h=9, center=True)).mesh()", tmp_path)
    assert "vtk" not in loaded
