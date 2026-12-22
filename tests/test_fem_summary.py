"""The short form of a FEM result: summary, ``cadder fem-summary``, and what ``cadder fem`` prints."""

import inspect
import json
import sys
from pathlib import Path

import demo
import pytest
from demo.project import PROJECT
from typer.testing import CliRunner

from cadder.cli import make_app
from cadder.fem import summary
from cadder.fem.evaluate import Status
from cadder.fem.report import markdown, spec_hash, summaries
from cadder.fem.result import Check, Criterion, FemResult
from cadder.fem.runner import RunOptions, run_checks
from cadder.testing.plugin import needs_solvers
from test_fem import _result_folder, beam_part


def result(**changes) -> FemResult:
    criteria = [
        Criterion("strength", "tip", 0.42, 1.0, "u", 0.42, Status.PASS, mesh_change=0.04),
        Criterion("tip", "tip", 0.2, 5.0, "mm", 0.04, Status.PASS),
    ]
    base = {
        "part": "beam",
        "status": Status.PASS,
        "criteria": criteria,
        "checks": [Check("volume", True, "ok"), Check("convergence/tip", True, "x", 0.012)],
        "mesh": {"mesher": "gmsh"},
        "baseline": {
            "source": "the previous run",
            "finished": "",
            "status": "PASS",
            "utilization": {"strength (tip)": 0.4, "tip (tip)": 0.04},
        },
        "pictures": ["viz/tip_sheet.png"],
    }
    return FemResult(**{**base, **changes})


def test_a_summary_names_the_governing_criterion_and_what_changed():
    data = result().to_dict()
    assert data["summary"] == summary.summary_of(data)
    s = data["summary"]
    assert s["verdict"] == "PASS" and s["governing"]["name"] == "strength"
    assert (s["passing"], s["criteria"], s["convergence"], s["failed_checks"]) == (2, 2, 0.012, [])
    assert s["change"]["criterion"] == "strength (tip)" and s["change"]["delta"] == pytest.approx(0.02)
    assert s["mesh_change"] == {"criterion": "strength (tip)", "change": 0.04}
    assert s["sheet"] == "viz/tip_sheet.png"
    assert json.loads(json.dumps(data)) == data  # result.json round-trips


def test_a_passing_part_is_one_short_line_and_a_failing_one_says_why():
    info = {"name": "beam", "stale": [], "official": True, **result().to_dict()["summary"]}
    assert summary.line(info) == (
        "beam  PASS  fresh  |  strength (tip) 42%  |  2/2 pass  |  +2% strength (tip) since the previous run"
    )
    bad = result(
        status=Status.INCONCLUSIVE,
        checks=[Check("convergence/tip", False, "x", 0.2)],
        mesh={"mesher": "tetwild"},
    ).to_dict()["summary"]
    text = summary.line({"name": "beam", "stale": ["spec", "geometry"], "official": False, **bad})
    for part in ("INCONCLUSIVE", "STALE(spec+geometry)", "convergence 20.0%", "FAILED checks: convergence/tip"):
        assert part in text
    assert "mesher tetwild" in text and "not official" in text and "picture viz/tip_sheet.png" in text


def test_a_result_without_a_summary_gets_one_computed():
    data = result().to_dict()
    del data["summary"]
    assert summary.stored(data)["governing"]["name"] == "strength"


def test_the_report_starts_with_the_summary():
    text = markdown(result())
    assert text.index("- governing: strength (tip), 42%") < text.index("| Criterion |")


def test_summaries_say_what_is_stale_or_missing(tmp_path):
    part = beam_part((0, 0, 1))
    parts = {"beam": part}
    assert summaries(["beam"], parts, {}, tmp_path, "", False)[0]["no_result"]
    _result_folder(tmp_path / "beam", part)
    (tmp_path / "beam" / "result.json").write_text(json.dumps(result().to_dict()))
    (row,) = summaries(["beam"], parts, {}, tmp_path, "", False)
    assert row["stale"] == [] and row["verdict"] == "PASS" and row["official"]
    assert summaries(["beam"], parts, {}, tmp_path, "", False, stale_only=True) == []
    (tmp_path / "beam" / "part.json").write_text(json.dumps({**part.to_dict(), "description": "changed"}))
    assert summaries(["beam"], parts, {}, tmp_path, "", False, stale_only=True)[0]["stale"] == ["spec"]
    assert spec_hash(part)  # the hash the stored spec is compared with


def test_cli_prints_a_line_per_check_and_json(tmp_path):
    runner, app = CliRunner(), make_app(PROJECT)
    names = [n for n, p in PROJECT.material_parts().items() if p.unchecked_state() is None]
    out = runner.invoke(app, ["fem-summary", "--no-geometry", "--out", str(tmp_path)])
    assert out.exit_code == 0, out.output
    assert all("no result yet" in line for line in out.output.splitlines())
    assert len(out.output.splitlines()) >= len(names) >= 1
    data = json.loads(
        runner.invoke(app, ["fem-summary", names[0], "--json", "--no-geometry", "--out", str(tmp_path)]).output
    )
    assert data[0]["name"] == names[0] and data[0]["no_result"]
    assert runner.invoke(app, ["fem-summary", "nope"]).exit_code != 0
    assert runner.invoke(app, ["fem-summary", names[0], "--stale"]).exit_code != 0


def test_the_default_log_flushes_each_line_so_a_redirected_run_shows_its_progress(monkeypatch):
    class Out:
        def __init__(self) -> None:
            self.text, self.flushed = "", 0

        def write(self, text: str) -> int:
            self.text += text
            return len(text)

        def flush(self) -> None:
            self.flushed += 1

    out = Out()
    monkeypatch.setattr(sys, "stdout", out)
    inspect.signature(run_checks).parameters["log"].default("progress")
    assert out.text == "progress\n" and out.flushed >= 1


def test_options_default_to_an_official_run():
    assert RunOptions().reference is None


@needs_solvers
def test_a_run_prints_its_summary_and_keeps_the_solver_log_in_run_log(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path(demo.__file__).parents[1]))  # the parts are exported in a subprocess
    options = RunOptions(refine="never", project=PROJECT.spec)
    printed: list[str] = []
    args = (PROJECT.material_parts(), ["glued_stack"], tmp_path, None, options, printed.append)
    run_checks(*args, bonded=PROJECT.bonded_checks(), verbose=False)
    assert len(printed) == 2 and printed[0].startswith("glued_stack  PASS  fresh")
    assert printed[1].startswith("glued_stack: ended after ")
    log = (tmp_path / "glued_stack" / "run.log").read_text()
    assert "mesh:" in log and "mesh:" not in printed[0]
    data = json.loads((tmp_path / "glued_stack" / "result.json").read_text())
    assert data["summary"]["verdict"] == "PASS"
    printed.clear()
    run_checks(*args, bonded=PROJECT.bonded_checks(), verbose=True)
    assert any("mesh:" in p for p in printed) and printed[-2].startswith("glued_stack  PASS")
    (row,) = summaries(["glued_stack"], {}, PROJECT.bonded_checks(), tmp_path, PROJECT.spec, True)
    assert row["stale"] == [], row  # the geometry hash of a bonded result matches the current one
