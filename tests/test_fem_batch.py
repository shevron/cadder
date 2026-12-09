"""``cadder fem --stale`` and ``--changed-since``: choosing the checks, and running them all at once."""

import dataclasses
import sys
from types import SimpleNamespace

import pytest
from demo.project import PROJECT
from typer.testing import CliRunner

from cadder import cli
from cadder.cli import make_app
from cadder.fem import batch, verdicts

#: A stand-in for ``cadder fem NAME``: records a verdict many times, the way concurrent runs do.
RECORD = """
import sys
from pathlib import Path
from cadder.fem import verdicts
for i in range(30):
    verdicts.record(Path(sys.argv[1]), sys.argv[2], {"verdict": "PASS", "n": str(i)})
sys.exit(int(sys.argv[3]))
"""


@pytest.fixture
def project(tmp_path):
    return dataclasses.replace(PROJECT, root=tmp_path)


def test_a_child_runs_fem_on_one_name_with_the_other_options_but_not_the_selectors():
    argv = [
        "/x/cadder/__main__.py",
        "--project",
        "a:P",
        "fem",
        "--stale",
        "--changed-since",
        "HEAD~2",
        "--viz",
        "--size=3",
    ]
    assert batch.child_command(argv, "block") == [
        sys.executable, "-m", "cadder", "--project", "a:P", "fem", "block", "--viz", "--size=3",
    ]  # fmt: skip
    argv = ["tool.py", "fem", "--changed-since=HEAD", "--stale"]
    assert batch.child_command(argv, "b") == [sys.executable, "tool.py", "fem", "b"]
    with pytest.raises(RuntimeError, match="command line"):
        batch.child_command(["pytest"], "b")


def test_stale_means_no_result_or_an_out_of_date_one(project):
    assert set(batch.stale_names(project, check_geometry=False)) == {"block", "glued_stack"}


def test_changed_since_names_the_checkable_parts_and_bonded_checks_that_changed(project, monkeypatch):
    from cadder.diff import run as diff_run
    from cadder.diff.compare import PartChange, Status

    def changes(*names):
        def fake(_project, _a, _b, _out):
            parts = [PartChange(n, Status.CHANGED) for n in names] + [PartChange("tag", Status.UNCHANGED)]
            return SimpleNamespace(parts=parts)

        return fake

    monkeypatch.setattr(diff_run, "run_diff", changes("plate"))
    assert batch.changed_names(project, "HEAD") == ["glued_stack"]  # a member of the bonded check
    monkeypatch.setattr(diff_run, "run_diff", changes("block", "floor"))
    assert batch.changed_names(project, "HEAD") == ["block", "glued_stack"]
    monkeypatch.setattr(diff_run, "run_diff", changes())
    assert batch.changed_names(project, "HEAD") == []


def stand_in_runs(monkeypatch, project, codes):
    monkeypatch.setattr(
        batch,
        "child_command",
        lambda _argv, name: [sys.executable, "-c", RECORD, str(project.verdicts), name, str(codes.get(name, 0))],
    )


def test_every_stale_check_runs_at_once_and_all_verdicts_are_recorded(project, monkeypatch, capsys):
    stand_in_runs(monkeypatch, project, {})
    monkeypatch.setattr(batch, "stale_names", lambda _project: ["block", "glued_stack"])
    monkeypatch.setattr(sys, "argv", ["cadder", "fem", "--stale"])
    assert cli.run_fem_batch(project, True, None)
    assert set(verdicts.read(project.verdicts)) == {"block", "glued_stack"}
    assert verdicts.read(project.verdicts)["block"]["n"] == "29"
    out = capsys.readouterr().out
    assert "checking 2 in parallel" in out and "block" in out


def test_a_failing_run_fails_the_batch_and_says_where_its_output_is(project, monkeypatch, capsys):
    stand_in_runs(monkeypatch, project, {"block": 1})
    monkeypatch.setattr(batch, "stale_names", lambda _project: ["block", "glued_stack"])
    monkeypatch.setattr(sys, "argv", ["cadder", "fem", "--stale"])
    assert not cli.run_fem_batch(project, True, None)
    assert "solver output of each check" in capsys.readouterr().out


def test_nothing_stale_runs_nothing(project, monkeypatch, capsys):
    monkeypatch.setattr(batch, "stale_names", lambda _project: [])
    assert cli.run_fem_batch(project, True, None)
    assert "nothing to check" in capsys.readouterr().out


def test_the_options_of_a_batch_are_checked():
    runner, app = CliRunner(), make_app(PROJECT)
    assert runner.invoke(app, ["fem"]).exit_code != 0
    assert runner.invoke(app, ["fem", "block", "--stale"]).exit_code != 0
    assert runner.invoke(app, ["fem", "--stale", "--no-record"]).exit_code != 0
