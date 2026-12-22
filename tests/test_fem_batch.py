"""``cadder fem --stale`` and ``--changed-since``: choosing the checks, and running them all at once."""

import dataclasses
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from demo.project import PROJECT
from typer.testing import CliRunner

from cadder import cli
from cadder.cli import make_app
from cadder.diff.compare import PartChange, Status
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
    def changes(*names):
        def fake(_project, _a, _b, _out):
            parts = [PartChange(n, Status.CHANGED) for n in names] + [PartChange("tag", Status.UNCHANGED)]
            return SimpleNamespace(parts=parts)

        return fake

    monkeypatch.setattr(batch, "run_diff", changes("plate"))
    assert batch.changed_names(project, "HEAD") == ["glued_stack"]  # a member of the bonded check
    monkeypatch.setattr(batch, "run_diff", changes("block", "floor"))
    assert batch.changed_names(project, "HEAD") == ["block", "glued_stack"]
    monkeypatch.setattr(batch, "run_diff", changes())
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


def test_a_batch_takes_no_names_but_combines_with_out_and_no_record(project, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(cli, "run_fem_batch", lambda *args, **kwargs: calls.append((args, kwargs)) or True)
    runner, app = CliRunner(), make_app(dataclasses.replace(PROJECT, root=tmp_path))
    assert runner.invoke(app, ["fem", "block", "--stale"]).exit_code != 0
    result = runner.invoke(app, ["fem", "--stale", "--no-record", "--out", str(tmp_path / "scratch")])
    assert result.exit_code == 0, result.output
    ((args, kwargs),) = calls
    assert args[3] == tmp_path / "scratch" and kwargs == {"record": False}


def test_a_batch_with_out_runs_each_check_with_it_and_summarizes_that_folder(project, monkeypatch, tmp_path, capsys):
    argv = ["cadder", "fem", "--stale", "--no-record", "--out", str(tmp_path / "scratch")]
    seen = []
    real = batch.child_command

    def fake(_argv, name):
        seen.append(name)
        # a check run with --out writes scratch/NAME/result.json and records nothing
        folder = tmp_path / "scratch" / name
        folder.mkdir(parents=True)
        (folder / "result.json").write_text('{"verdict": "PASS", "governing": "x", "spec": ""}')
        assert real(argv, name)[-3:] == ["--no-record", "--out", str(tmp_path / "scratch")]
        return [sys.executable, "-c", "pass"]

    monkeypatch.setattr(batch, "child_command", fake)
    monkeypatch.setattr(batch, "stale_names", lambda _project: ["block"])
    monkeypatch.setattr(sys, "argv", argv)
    assert cli.run_fem_batch(project, True, None, tmp_path / "scratch", record=False)
    assert seen == ["block"] and not project.verdicts.exists()
    assert "block" in capsys.readouterr().out


def test_a_check_killed_by_a_signal_is_reported_with_the_signal_and_the_memory_hint(
    project, monkeypatch, tmp_path, capsys
):
    argv = ["cadder", "fem", "--stale"]
    commands = {
        "block": [sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"],
        "glued_stack": [sys.executable, "-c", "pass"],
    }
    monkeypatch.setattr(batch, "child_command", lambda _argv, name: commands[name])
    monkeypatch.setattr(batch, "stale_names", lambda _project: list(commands))
    monkeypatch.setattr(sys, "argv", argv)
    assert not cli.run_fem_batch(project, True, None, tmp_path / "scratch", record=False)
    output = capsys.readouterr().out
    assert "block: KILLED by SIGKILL after" in output
    assert "ran out of memory" in output and "glued_stack: finished after" in output


def test_the_end_line_names_the_signal_and_the_pool_lease():
    assert batch.killed_by(-9) == batch.killed_by(137) and batch.killed_by(1) is None and batch.killed_by(0) is None
    assert "KILLED by SIGSEGV" in batch.end_line("a", -11, 3.0, None)
    assert "leased it 24 GB" in batch.end_line("a", -9, 3700.0, 24.0) and "1h01m" in batch.end_line("a", -9, 3700, 1)
    assert batch.end_line("a", 1, 5.0, None) == "a: failed (exit 1) after 5s"


def test_progress_is_said_while_the_checks_run_and_their_logs_fill_as_written(tmp_path, monkeypatch):
    # the child prints, then waits until the log shows it: with buffered output it would only end by its timeout
    child = (
        "import sys, time; from pathlib import Path\n"
        "print('first line')\n"
        "end = time.monotonic() + 15\n"
        "while not Path(sys.argv[1]).exists() and time.monotonic() < end: time.sleep(0.05)\n"
        "sys.exit(0 if Path(sys.argv[1]).exists() else 3)\n"
    )
    go = tmp_path / "go"
    monkeypatch.setattr(batch, "child_command", lambda _argv, name: [sys.executable, "-c", child, str(go)])
    monkeypatch.setattr(batch, "POLL_S", 0.01)
    said: list[str] = []

    def say(line: str) -> None:
        said.append(line)
        if line.startswith("a: started"):
            threading.Thread(target=release, daemon=True).start()

    def release() -> None:  # someone watching the log as it grows
        for _ in range(200):
            if "first line" in (tmp_path / "a.log").read_text():
                go.write_text("x")
                return
            time.sleep(0.05)

    assert batch.run_all(["a"], ["cadder", "fem"], tmp_path, say) == {"a": 0}
    assert said[0].startswith("a: started") and said[-1].startswith("a: finished after")
