"""Failed solves are in the result: what kind each was, on which mesh and load case. They change no status."""

import json
import shlex
from pathlib import Path

import pytest

from beams import LOAD_N, H, L, W
from cadder.cad import cube, export
from cadder.fem import runner as fem_runner
from cadder.fem import summary
from cadder.fem.ccx import CalculixError, DeckError, Failure, SolverTimeoutError, failure_kind, run_ccx
from cadder.fem.evaluate import Status
from cadder.fem.reasons import FAILURE_WORDS, Code
from cadder.fem.report import markdown
from cadder.fem.result import Criterion, FailedAttempt, FemResult
from cadder.fem.runner import RunOptions, analyze, run_checks
from cadder.testing.plugin import needs_solvers
from cadder.tools import find_ccx
from test_fem import _fake_ccx, beam_part, resting_beam_part

CRASH = FailedAttempt("fine", 228549, "half", Failure.CRASHED, "CalculiX failed on fine_half.inp: crashed", 900.0)
TIMEOUT = FailedAttempt("rough", 9000, "", Failure.OUT_OF_TIME, "CalculiX stopped", 60.0)


def result(*attempts: FailedAttempt, **changes: object) -> FemResult:
    criteria = [Criterion("strength", "half", 0.5, 1.0, "u", 0.5)]
    return FemResult("lid", criteria=criteria, failed_attempts=list(attempts), **changes)  # type: ignore[arg-type]


def line(data: dict[str, object]) -> str:
    return summary.line({"name": "lid", "stale": [], "official": True, **summary.stored(data)})


@pytest.mark.parametrize(
    ("returncode", "text", "kind"),
    [
        (-11, "", Failure.CRASHED),
        (-6, " *ERROR in e_c3d: nonpositive jacobian", Failure.CRASHED),
        (-9, "", Failure.KILLED),
        (-15, "", Failure.KILLED),
        (
            201,
            " *ERROR in e_c3d: nonpositive jacobian\n        determinant in element           1",
            Failure.BAD_ELEMENTS,
        ),
        (16, " *ERROR in u_calloc: error allocating memory", Failure.OUT_OF_MEMORY),
        (255, " ALLOCATE failure : bytes 8, line 1, file DV.c", Failure.OUT_OF_MEMORY),
        (201, " *ERROR: too many cutbacks", Failure.NOT_CONVERGED),
        (
            201,
            "*ERROR in allocation: at least one fatal\n       error message while reading the\n",
            Failure.REFUSED_DECK,
        ),
        (201, "something else", Failure.OTHER),
        (0, "", Failure.OTHER),
    ],
)
def test_the_kinds_of_failure_are_told_apart(returncode, text, kind):
    assert failure_kind(returncode, text) is kind


@pytest.mark.parametrize(
    ("body", "kind", "said"),
    [
        ("kill -SEGV $$", Failure.CRASHED, r"crashed \(SIGSEGV\)"),
        ("kill -KILL $$", Failure.KILLED, r"killed from outside \(SIGKILL\)"),
        ("echo ' *ERROR in e_c3d: nonpositive jacobian'; exit 201", Failure.BAD_ELEMENTS, "nonpositive jacobian"),
    ],
)
@pytest.mark.parametrize("limit_s", [None, 60])
def test_a_failed_run_says_how_it_ended(tmp_path, monkeypatch, body, kind, said, limit_s):
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, body)))
    (tmp_path / "case.inp").write_text("")
    with pytest.raises(CalculixError, match=f"CalculiX failed on case.inp: .*{said}") as caught:
        run_ccx(tmp_path / "case.inp", limit_s=limit_s)
    assert caught.value.kind is kind


def test_the_other_solver_errors_have_their_kind(tmp_path, monkeypatch):
    monkeypatch.setenv("CADDER_CCX", str(_fake_ccx(tmp_path, "echo '*ERROR reading *NSET: no'; exit 201")))
    (tmp_path / "case.inp").write_text("")
    with pytest.raises(DeckError) as caught:
        run_ccx(tmp_path / "case.inp")
    assert caught.value.kind is Failure.REFUSED_DECK
    assert SolverTimeoutError("case.inp", 1, 1, 1).on_pass(2).kind is Failure.OUT_OF_TIME


def test_failed_attempts_are_remarks_and_are_counted_in_the_line():
    found = result(CRASH, CRASH, TIMEOUT)
    assert found.status is Status.PASS
    assert [(r.code, r.status, r.value) for r in found.reasons] == [
        (Code.SOLVER_FAULT, None, 2),
        (Code.SOLVE_FAILED, None, 1),
    ]
    data = json.loads(json.dumps(found.to_dict()))
    assert data["failed_attempts"][0]["kind"] == "crashed" and data["failed_attempts"][0]["tets"] == 228549
    text = line(data)
    assert "3 failed attempts: 2 crashed (fine mesh, half), 1 out of time (rough mesh)" in text
    assert "why" not in text
    report = markdown(found)
    assert report.count("| fine, 228549 tets | half | crashed | 15m00s |") == 2
    assert "remark: solver_fault" in report


def test_a_result_without_failed_attempts_reads_as_before():
    data = result().to_dict()
    assert line(data) == "lid  PASS  fresh  |  strength (half) 50%  |  1/1 pass"
    assert data["reasons"] == [] and "Failed attempts" not in markdown(result())
    stored = data["summary"]
    assert isinstance(stored, dict)
    del data["failed_attempts"], stored["failed_attempts"]  # as stored by an older version
    assert line(data) == "lid  PASS  fresh  |  strength (half) 50%  |  1/1 pass"
    del data["summary"]
    assert line(data) == "lid  PASS  fresh  |  strength (half) 50%  |  1/1 pass"


def test_every_kind_has_its_words():
    assert FAILURE_WORDS.keys() == set(Failure)


def beam_stl(folder: Path) -> Path:
    stl = folder / "beam.stl"
    export(cube([L, W, H]), str(stl))
    return stl


def ccx_that_fails(folder: Path, mesh: str, times: int, how: str) -> Path:
    """CalculiX, but the first ``times`` runs on the ``mesh`` named end with the shell command ``how``."""
    count = shlex.quote(str(folder / "runs"))
    return _fake_ccx(
        folder,
        f"case $1 in {mesh}_*) echo x >> {count}; [ $(wc -l < {count}) -le {times} ] && {how};; esac\n"
        f'exec {shlex.quote(str(find_ccx()))} "$@"',
    )


OPTIONS = RunOptions(size=4.0, refine="always", graded=False, viz=False)


@needs_solvers
def test_a_crash_on_one_mesh_is_in_the_result_of_the_next(tmp_path, monkeypatch):
    stl, part = beam_stl(tmp_path), beam_part((0, 0, 1))
    sound = analyze(part, tmp_path / "sound", OPTIONS, lambda _: None, stl)
    assert sound.failed_attempts == []
    monkeypatch.setenv("CADDER_CCX", str(ccx_that_fails(tmp_path, "fine", 2, "kill -SEGV $$")))
    lines: list[str] = []
    found = analyze(part, tmp_path / "crashed", OPTIONS, lines.append, stl)
    case = part.fem.load_cases[0].name
    assert [(a.mesh, a.case, a.kind) for a in found.failed_attempts] == [("fine", case, Failure.CRASHED)] * 2
    assert all(a.tets > 0 and a.seconds > 0 for a in found.failed_attempts)
    assert sum("meshing again" in text for text in lines) == 2
    assert found.status is sound.status
    stored = json.loads((tmp_path / "crashed" / part.name / "result.json").read_text())
    assert stored["summary"]["failed_attempts"] == [{"kind": "crashed", "mesh": "fine", "case": case, "count": 2}]


@needs_solvers
def test_a_check_that_could_not_be_run_has_its_failed_attempts(tmp_path, monkeypatch):
    stl, part = beam_stl(tmp_path), beam_part((0, 0, 1))
    refuse = "{ echo '*ERROR reading *NSET: no'; exit 201; }"
    monkeypatch.setenv("CADDER_CCX", str(ccx_that_fails(tmp_path, "coarse", 1, refuse)))
    monkeypatch.setattr(
        fem_runner,
        "export_part_stl",
        lambda _name, path, _project: path.write_bytes(stl.read_bytes()),
    )
    printed: list[str] = []
    (found,) = run_checks(
        {part.name: part}, [part.name], tmp_path / "out", None, OPTIONS, printed.append, verbose=False
    )
    assert found.status is Status.INCONCLUSIVE
    assert [(a.mesh, a.kind) for a in found.failed_attempts] == [("coarse", Failure.REFUSED_DECK)]
    assert "1 failed attempt: 1 refused the deck (coarse mesh" in "\n".join(printed)
    assert "## Failed attempts" in (tmp_path / "out" / part.name / "report.md").read_text()


@needs_solvers
def test_a_failed_search_on_the_rough_mesh_is_in_the_result(tmp_path, monkeypatch):
    """The coarse mesh then searches from scratch, and the check goes on."""
    refuse = "{ echo '*ERROR reading *NSET: no'; exit 201; }"
    monkeypatch.setenv("CADDER_CCX", str(ccx_that_fails(tmp_path, "rough", 1, refuse)))
    found = analyze(resting_beam_part(-LOAD_N), tmp_path / "out", OPTIONS, lambda _: None, beam_stl(tmp_path))
    assert [(a.mesh, a.kind) for a in found.failed_attempts] == [("rough", Failure.REFUSED_DECK)]
    assert found.criteria and not found.error
