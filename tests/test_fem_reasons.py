"""Why a FEM result has its status: every status but PASS has a reason, and old results still say what they can."""

import dataclasses
import json

import pytest

from beams import H, L, W
from cadder.assembly import AssemblyCheck, AssemblyLimit, AssemblyTerm
from cadder.cad import cube, export
from cadder.fem import assembly, summary
from cadder.fem.evaluate import Status
from cadder.fem.reasons import KINDS, Code, RawPeak, Reason, of_check, of_criterion, rebuilt, status_of, used
from cadder.fem.report import markdown
from cadder.fem.result import Check, Criterion, FemResult, SupportPull
from cadder.fem.runner import RunOptions, analyze
from cadder.testing.plugin import needs_solvers
from test_fem import beam_part

PEAK = RawPeak(1.66, (1.0, 2.0, 3.0), "support screw")


def criterion(utilization: float, raw_peak: RawPeak | None = None, name: str = "strength/tip") -> Criterion:
    """A strength criterion of the case ``tip``."""
    reasons = of_criterion(name, "tip", utilization, utilization, 1.0, "u", (4.0, 5.0, 6.0), "load tip #1", raw_peak)
    return Criterion(name, "tip", utilization, 1.0, "u", utilization, reasons)


def result(*criteria: Criterion, **changes: object) -> FemResult:
    return FemResult("bracket", criteria=list(criteria), **changes)  # type: ignore[arg-type]


def info(data: dict[str, object]) -> dict[str, object]:
    """What :func:`summary.line` takes, from a result's data."""
    return {"name": "bracket", "stale": [], "official": True, **summary.stored(data)}


@pytest.mark.parametrize(
    ("utilization", "raw_peak", "status", "codes"),
    [
        (0.5, None, Status.PASS, []),
        (0.85, None, Status.PASS, []),
        (0.5, RawPeak(1.0), Status.PASS, []),
        (0.86, None, Status.MARGINAL, [Code.NEAR_LIMIT]),
        (1.0, None, Status.MARGINAL, [Code.NEAR_LIMIT]),
        (0.59, PEAK, Status.MARGINAL, [Code.RAW_PEAK]),
        (0.9, PEAK, Status.MARGINAL, [Code.NEAR_LIMIT, Code.RAW_PEAK]),
        (1.0001, PEAK, Status.FAIL, [Code.OVER_LIMIT]),
    ],
)
def test_a_criterions_status_follows_from_its_reasons(utilization, raw_peak, status, codes):
    row = criterion(utilization, raw_peak)
    assert row.status is status
    assert [reason.code for reason in row.reasons] == codes


SANITY_CHECKS = {
    "convergence/tip": Code.NOT_CONVERGED,
    "equilibrium/tip": Code.UNBALANCED,
    "moment_equilibrium/tip": Code.UNBALANCED,
    "volume": Code.VOLUME_DIFFERS,
    "mesh beside bond a-b/fine": Code.COARSE_BESIDE_WELD,
    "fine mesh solved": Code.FINE_MESH_NOT_SOLVED,
    "a check added later": Code.SANITY_CHECK,
}


@pytest.mark.parametrize(("name", "code"), SANITY_CHECKS.items())
def test_a_failed_sanity_check_makes_even_a_failure_inconclusive_and_says_why(name, code):
    found = result(criterion(1.2), checks=[Check(name, False, "what was measured", value=0.2, limit=0.05)])
    assert found.status is Status.INCONCLUSIVE
    (reason,) = [r for r in found.reasons if r.status is Status.INCONCLUSIVE]
    assert (reason.code, reason.criterion, reason.value, reason.limit) == (code, name, 0.2, 0.05)
    assert "what was measured" in reason.why
    assert result(criterion(0.5), checks=[Check(name, True, "")]).status is Status.PASS


def test_a_check_that_could_not_be_run_gives_its_error():
    found = result(error="the part can turn about x")
    assert found.status is Status.INCONCLUSIVE
    assert "the part can turn about x" in summary.line(info(found.to_dict()))


def test_a_raw_peak_says_where_it_is_and_never_that_it_is_harmless():
    (reason,) = criterion(0.59, PEAK).reasons
    assert (reason.at, reason.near, reason.value, reason.limit) == (PEAK.at, PEAK.near, 1.66, 1.0)
    for part in ("166%", "(1, 2, 3)", "support screw", "not judged", "59%"):
        assert part in reason.why
    assert "bearing pressure" in reason.settle
    assert not any(word in reason.why + reason.settle for word in ("harmless", "artifact", "safety factor"))


@pytest.mark.parametrize(("peak", "percent"), [(1.1149, "112%"), (1.0003, "100.03%")])
def test_the_line_and_the_reason_give_a_raw_peak_the_same_percentage(peak, percent):
    found = result(criterion(0.5, RawPeak(peak)))
    assert f"raw_peak, {percent} of the limit" in summary.line(info(found.to_dict()))
    assert f"is {percent} of the limit" in found.reasons[0].why


def test_a_percentage_is_never_rounded_onto_the_edge_of_a_band():
    assert [used(u) for u in (0.592, 0.852, 1.004, 1.66)] == ["59%", "85.2%", "100.4%", "166%"]


def test_every_code_has_its_texts():
    assert KINDS.keys() == set(Code)


def test_a_support_that_pulls_is_a_remark_on_a_pass():
    found = result(criterion(0.5), pulls={"tip": {"foot": SupportPull(416, 6.9, 0.48)}})
    assert found.status is Status.PASS
    (reason,) = found.to_dict()["reasons"]  # type: ignore[misc]
    assert (reason["code"], reason["status"]) == ("support_pulls", None)
    text = summary.line(info(found.to_dict()))
    assert "why" not in text and text.count("support foot pulls") == 1
    assert "remark: support_pulls" in markdown(found) and "why PASS" not in markdown(found)


def test_the_line_gives_the_causes_of_the_verdict_and_the_rest_of_the_text_all_of_them():
    rows = [criterion(1.2), criterion(0.5, PEAK, "strength/arm"), criterion(0.6, RawPeak(1.2), "strength/leg")]
    data = result(*rows).to_dict()
    assert "why: over_limit  |" in summary.line(info(data)) + "  |"
    from_peaks = summary.line(info(result(*rows[1:]).to_dict()))
    assert "why: raw_peak, 166% of the limit beside support screw, where strength is not judged" in from_peaks
    assert "(strength/arm (tip)) (+1 more)" in from_peaks  # not the governing criterion
    groups = data["summary"]["reasons"]  # type: ignore[index]
    assert [group["code"] for group in groups] == ["over_limit", "raw_peak"]
    assert groups[1]["others"] == ["strength/leg (tip)"]
    assert len(data["reasons"]) == 3  # type: ignore[arg-type]
    for text in (markdown(result(*rows)), summary.block(info(data), data["criteria"], assembly.Path("x"))):  # type: ignore[arg-type]
        assert "why FAIL: over_limit." in text and "why MARGINAL: raw_peak." in text
        assert "Also 1 more: strength/leg (tip)." in text and "cadder help fem raw peaks" in text
    assert json.loads(json.dumps(data)) == data


def old(status: str, criteria: list[dict[str, object]], **changes: object) -> dict[str, object]:
    """A result as it was stored before there were reasons."""
    return {"part": "bracket", "status": status, "criteria": criteria, "checks": [], **changes}


def old_row(status: str, utilization: float, detail: str = "") -> dict[str, object]:
    row = {"name": "strength/tip", "case": "tip", "value": utilization, "limit": 1.0, "unit": "u"}
    return {**row, "utilization": utilization, "status": status, "detail": detail}


OLD_PEAK = (
    "axial governs at (1.0, -2.5, 3.0), failure index 0.2 × SF 3; there: x; 7.0 mm from the edge of support foot"
    "; raw peak 1.66 exceeds the limit next to a load or support edge; peak stress changed +4% from the first mesh"
)


def test_an_old_result_gives_the_reasons_that_it_does_say():
    data = old("MARGINAL", [old_row("MARGINAL", 0.592, OLD_PEAK), old_row("PASS", 0.1)])
    (reason,) = rebuilt(data)
    assert (reason.code, reason.value, reason.at) == (Code.RAW_PEAK, 1.66, None)
    assert "doesn't say where" in reason.why  # the point in its detail is the judged stress's
    assert "raw_peak, 166% of the limit, where" in summary.line(info(data))
    (reason,) = rebuilt(old("FAIL", [old_row("FAIL", 1.0, OLD_PEAK.partition("; raw")[0])]))  # rounded from 1.0003
    assert (reason.code, reason.at, reason.near) == (Code.OVER_LIMIT, (1.0, -2.5, 3.0), "support foot")
    failed = {"name": "convergence/tip", "ok": False, "detail": "x", "change": 0.2}
    (reason,) = rebuilt(old("INCONCLUSIVE", [], checks=[failed]))
    assert (reason.code, reason.case, reason.value) == (Code.NOT_CONVERGED, "tip", 0.2)
    assert rebuilt(old("PASS", [old_row("PASS", 0.1)])) == []


def test_an_old_result_that_does_not_say_why_says_so():
    for data in (old("MARGINAL", [old_row("MARGINAL", 0.5)]), old("INCONCLUSIVE", []), old("FAIL", [])):
        (reason,) = rebuilt(data)
        assert reason.code is Code.UNKNOWN and reason.status == data["status"]
        assert "didn't say why" in summary.line(info(data))


def test_a_result_without_a_status_has_nothing_to_explain():
    assert rebuilt({"part": "bracket"}) == []


def test_a_summary_stored_without_reasons_gets_them():
    data = result(criterion(1.2)).to_dict()
    kept = data["summary"]
    del data["reasons"], data["summary"]["reasons"]  # type: ignore[attr-defined]
    assert summary.stored(data) == {**kept, "reasons": summary.grouped([r.to_dict() for r in rebuilt(data)])}  # type: ignore[dict-item]


def stack(tmp_path, limit_mm: float, criterion_name: str = "tip", verdict: str = "PASS", checked: bool = True):
    """The assembly check of a beam that sags by 0.2 mm and has 0.1 mm of play."""
    terms = (AssemblyTerm("sag", "beam", criterion_name), AssemblyTerm("play", rigid_mm=0.1))
    check = AssemblyCheck("stack", "", ("beam",), (AssemblyLimit("sag", limit_mm, terms),))
    if checked:
        (tmp_path / "beam").mkdir()
        row = {"name": "tip", "case": "push", "value": 0.2}
        (tmp_path / "beam" / "result.json").write_text(json.dumps({"criteria": [row]}))
    recorded = tmp_path / "verdicts.toml"
    recorded.write_text(f'[beam]\nverdict = "{verdict}"\n')
    return check, assembly.check_assembly(check, {"beam": beam_part((0, 0, 1))}, tmp_path, recorded)


@pytest.mark.parametrize(
    ("changes", "status", "codes"),
    [
        ({"limit_mm": 1}, Status.PASS, []),
        ({"limit_mm": 0.32}, Status.MARGINAL, [Code.NEAR_LIMIT]),
        ({"limit_mm": 0.2}, Status.FAIL, [Code.OVER_LIMIT]),
        ({"limit_mm": 1, "verdict": "INCONCLUSIVE"}, Status.INCONCLUSIVE, [Code.MEMBER_INCONCLUSIVE]),
        ({"limit_mm": 1, "criterion_name": "other"}, Status.INCONCLUSIVE, [Code.TERM_MISSING]),
        ({"limit_mm": 1, "checked": False}, Status.INCONCLUSIVE, [Code.MEMBER_NOT_CHECKED]),
    ],
)
def test_an_assembly_check_says_why_too(tmp_path, changes, status, codes):
    check, found = stack(tmp_path, **changes)
    assert found.status is status
    assert [reason.code for reason in found.reasons] == codes
    assert [reason["code"] for reason in found.to_dict()["reasons"]] == codes
    assert all(f"why {status}: {code}." in assembly.markdown(check, found) for code in codes)


def test_an_assembly_check_without_limits_judges_nothing(tmp_path):
    check, _ = stack(tmp_path, 1)
    found = assembly.check_assembly(
        dataclasses.replace(check, limits=()), {"beam": beam_part((0, 0, 1))}, tmp_path, tmp_path / "verdicts.toml"
    )
    assert found.status is Status.INCONCLUSIVE
    assert [reason.code for reason in found.reasons] == [Code.NOTHING_JUDGED]


@needs_solvers
def test_a_beam_whose_stress_peaks_at_its_wall_is_marginal_and_says_where(tmp_path):
    """The re-entrant edge of the wall has a higher stress than the strip next to it: a safety factor between the
    two leaves only the raw peak over the limit."""
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    part = beam_part((0, 0, 1))
    assert part.fem is not None

    def checked(safety_factor: float) -> FemResult:
        fem = dataclasses.replace(part.fem, safety_factor=safety_factor)
        options = RunOptions(size=2.5, refine="always", graded=False)
        return analyze(dataclasses.replace(part, fem=fem), tmp_path / "out", options, lambda _: None, stl)

    first = checked(1.0)
    assert not [c.name for c in first.checks if of_check(c.name, "").code is Code.SANITY_CHECK]  # each has its text
    strength = next(c for c in first.criteria if c.name == "strength/tip")
    found = checked(0.84 / strength.value)
    assert found.status is Status.MARGINAL is status_of(found.reasons)
    (reason,) = [r for r in found.reasons if r.status]
    assert reason.code is Code.RAW_PEAK and reason.near == "support wall"
    assert reason.at is not None and reason.at[0] == pytest.approx(0, abs=4)
    assert reason.value is not None and reason.value > 1
    stored = json.loads((tmp_path / "out" / "beam" / "result.json").read_text())
    assert [Reason.to_dict(r) for r in found.reasons] == stored["reasons"]
