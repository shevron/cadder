"""``cadder fem --quick``, and the official run's refusal after a failed quick run."""

import json

import pytest
from demo.project import PROJECT
from typer.testing import CliRunner

from beams import H, L, W
from cadder.cad import cube, export
from cadder.cli import make_app
from cadder.fem import quick, runner
from cadder.fem.evaluate import Status
from cadder.fem.quick import QUICK_DIR, failure, quick_refusal
from cadder.fem.result import FemResult
from cadder.fem.runner import RunOptions, _size_field, analyze, run_checks
from cadder.fem.summary import line
from cadder.testing.plugin import needs_solvers
from test_fem import beam_part


def stored_quick_run(out, part, error="", checks=None):
    """A stand-in for the quick run of ``part`` stored under ``out``."""
    folder = out / QUICK_DIR / part.name
    folder.mkdir(parents=True)
    result = FemResult(part.name, Status.INCONCLUSIVE, official=False, error=error, checks=checks or [])
    (folder / "result.json").write_text(json.dumps(result.to_dict()))
    (folder / "part.json").write_text(json.dumps(part.to_dict()))
    (folder / "part.stl").write_text("solid beam")
    return folder


def stub_analyze(monkeypatch):
    ran = []

    def fake(target, out_dir, options, log):
        ran.append(target.name)
        (out_dir / target.name).mkdir(parents=True, exist_ok=True)
        return FemResult(target.name, Status.PASS)

    monkeypatch.setattr(runner, "analyze", fake)
    return ran


def test_a_quick_run_has_coarser_elements_unless_sized():
    part = beam_part((0, 0, 1))
    normal = _size_field(part.fem, None, 20, RunOptions()).near
    assert _size_field(part.fem, None, 20, RunOptions(quick=True)).near == pytest.approx(
        normal * runner.QUICK_COARSENING
    )
    assert _size_field(part.fem, None, 20, RunOptions(quick=True, size=3)).near == 3


def test_what_makes_a_quick_run_fail():
    assert failure({"checks": [{"name": "volume", "ok": True}]}) == ""
    assert "volume" in failure({"checks": [{"name": "volume", "ok": False}]})
    assert "boom" in failure({"error": "boom", "checks": []})


def test_the_official_run_is_refused_after_a_failed_quick_run_of_the_same_inputs(tmp_path, monkeypatch):
    part = beam_part((0, 0, 1))
    stored_quick_run(tmp_path, part, error="the mesh is broken")
    monkeypatch.setattr(
        quick, "current_geometry_hash", lambda name, project: quick.file_hash(tmp_path / QUICK_DIR / name / "part.stl")
    )
    ran = stub_analyze(monkeypatch)
    options = RunOptions(project="p")
    with pytest.raises(SystemExit) as refused:
        run_checks({"beam": part}, ["beam"], tmp_path, None, options, lambda _: None)
    assert "--bypass-quick-run" in str(refused.value) and "the mesh is broken" in str(refused.value) and not ran
    run_checks(
        {"beam": part}, ["beam"], tmp_path, None, RunOptions(project="p", bypass_quick_run=True), lambda _: None
    )
    assert ran == ["beam"]


def test_the_official_run_is_not_affected_otherwise(tmp_path, monkeypatch):
    part = beam_part((0, 0, 1))
    ran = stub_analyze(monkeypatch)
    monkeypatch.setattr(
        quick, "current_geometry_hash", lambda name, project: quick.file_hash(tmp_path / QUICK_DIR / name / "part.stl")
    )
    options = RunOptions(project="p")
    run_checks({"beam": part}, ["beam"], tmp_path, None, options, lambda _: None)  # no stored quick run
    folder = stored_quick_run(tmp_path, part)  # one that passed
    run_checks({"beam": part}, ["beam"], tmp_path, None, options, lambda _: None)
    assert ran == ["beam", "beam"]
    stored_quick = json.loads((folder / "result.json").read_text())
    stored_quick["error"] = "broken"
    (folder / "result.json").write_text(json.dumps(stored_quick))
    assert quick_refusal(tmp_path, part, options.project)  # failed, same inputs: refused
    (folder / "part.json").write_text(json.dumps({**part.to_dict(), "description": "changed"}))
    assert quick_refusal(tmp_path, part, options.project) is None  # made from another spec
    (folder / "part.json").write_text(json.dumps(part.to_dict()))
    monkeypatch.setattr(quick, "current_geometry_hash", lambda name, project: "other")
    assert quick_refusal(tmp_path, part, options.project) is None  # made from other geometry
    assert quick_refusal(tmp_path, part, RunOptions().project) is None  # geometry unknown without a project


def test_a_quick_run_says_it_is_not_a_verdict():
    summary = FemResult("beam", Status.PASS, official=False).to_dict()
    assert summary["official"] is False
    text = line({"name": "beam", "stale": [], "official": False, "quick": True, **summary["summary"]})
    assert "QUICK RUN, NOT A VERDICT" in text


def test_quick_takes_no_options_that_contradict_it():
    runner_, app = CliRunner(), make_app(PROJECT)
    for flag in (["--viz"], ["--refine", "always"], ["--no-record"], ["--bypass-quick-run"]):
        result = runner_.invoke(app, ["fem", "anything", "--quick", *flag])
        assert result.exit_code == 2  # a usage error (the message is boxed and colored on CI, so not matched)


@needs_solvers
def test_a_quick_run_is_a_single_coarse_mesh_marked_not_official(tmp_path):
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = beam_part((0, 0, 1))
    normal = analyze(part, tmp_path / "official", RunOptions(refine="never"), lambda _: None, stl)
    fast = analyze(part, tmp_path / QUICK_DIR, RunOptions(quick=True, refine="always"), lambda _: None, stl)
    assert fast.official is False and normal.official is True
    assert json.loads((tmp_path / QUICK_DIR / "beam" / "result.json").read_text())["official"] is False
    assert fast.mesh["tets"] < normal.mesh["tets"] and "single mesh" in " ".join(fast.notes)
