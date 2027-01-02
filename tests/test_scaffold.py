"""``cadder init`` writes a working project: its checks, commands and own tests pass."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from cadder.scaffold import create_project
from cadder.testing.plugin import needs_solvers

ROOT = Path(__file__).resolve().parents[1]


def _env(project: Path) -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(project / "src")}


def test_init_writes_a_project_that_passes_its_own_tests(tmp_path: Path) -> None:
    project = tmp_path / "widget"
    written = create_project(project, "widget", cadder_path=ROOT)
    names = {path.relative_to(project).as_posix() for path in written}
    assert {"pyproject.toml", ".gitignore", ".claude/settings.json", "src/widget/project.py"} <= names
    assert not any("__PACKAGE__" in path.read_text() or path.name.endswith(".tmpl") for path in written)
    assert "AGENTS.md" in names and "CLAUDE.md" not in names  # with a CLAUDE.md, Claude Code skips AGENTS.md
    assert "src/widget/__main__.py" not in names  # `cadder` is the project's command line

    config = tomllib.loads((project / "pyproject.toml").read_text())
    assert config["tool"]["cadder"]["project"] == "widget.project:PROJECT"
    assert config["tool"]["uv"]["sources"]["cadder"]["editable"] is True

    part = subprocess.run(
        [sys.executable, "-m", "cadder", "part", "bracket", "--json"],
        cwd=project,
        env=_env(project),
        capture_output=True,
        text=True,
    )
    assert part.returncode == 0, part.stderr
    notes = json.loads(part.stdout)["notes"]
    assert {"fem", "design"} <= notes.keys()  # what the plugin's sub-agents read
    assert all((project / path).is_file() for path in notes.values())

    check = subprocess.run(
        [sys.executable, "-m", "cadder", "check"], cwd=project, env=_env(project), capture_output=True, text=True
    )
    assert check.returncode == 0, check.stderr
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
        cwd=project,
        env=_env(project),
        capture_output=True,
        text=True,
    )
    assert tests.returncode == 0, tests.stdout + tests.stderr
    assert "cadder::" in tests.stdout, "cadder's generated tests did not run"
    types = subprocess.run(
        [sys.executable, "-m", "mypy", "--no-incremental", "--cache-dir", os.devnull],
        cwd=project,
        capture_output=True,
        text=True,
    )
    assert types.returncode == 0, types.stdout  # cadder.cad's types come from cadder itself
    lint = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--no-cache", "."], cwd=project, capture_output=True, text=True
    )
    assert lint.returncode == 0, lint.stdout
    deps = subprocess.run(
        [sys.executable, "-m", "deptry", "--no-ansi", "."], cwd=project, capture_output=True, text=True
    )
    assert deps.returncode == 0, deps.stdout + deps.stderr  # the template declares what it imports


@needs_solvers
def test_the_example_bracket_rests_on_its_base_and_is_not_glued_to_it(tmp_path: Path) -> None:
    project = tmp_path / "widget"
    create_project(project, "widget", cadder_path=ROOT)
    check = subprocess.run(
        [sys.executable, "-m", "cadder", "fem", "bracket", "--quick"],
        cwd=project,
        env=_env(project),
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr
    result = json.loads((project / "fem" / "results" / "_quick" / "bracket" / "result.json").read_text())
    assert result["reactions"]["push"]["foot/screw head"][2] < 0  # the head presses the foot down
    assert result["summary"]["pulling_supports"] == []


def test_init_without_a_checkout_uses_github(tmp_path: Path) -> None:
    create_project(tmp_path / "p", "p")
    config = tomllib.loads((tmp_path / "p" / "pyproject.toml").read_text())
    assert "github.com" in config["tool"]["uv"]["sources"]["cadder"]["git"]


def test_init_refuses_bad_names_and_full_folders(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="package name"):
        create_project(tmp_path / "x", "not-a-name")
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "file").write_text("")
    with pytest.raises(FileExistsError):
        create_project(tmp_path / "full", "full")
