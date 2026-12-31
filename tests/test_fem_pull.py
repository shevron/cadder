"""How hard the supports pull on the part: reported for those that a real screw or base couldn't be, without effect
on the verdict."""

import dataclasses
import json
import math

import pytest

from beams import LOAD_N, H, L, W
from cadder.cad import cube, export
from cadder.fem import summary
from cadder.fem.ccx import Results, Supports
from cadder.fem.evaluate import worst
from cadder.fem.mesh import cover_region
from cadder.fem.pull import load_size, pull_on, support_pulls
from cadder.fem.report import markdown
from cadder.fem.result import FemResult, SupportPull
from cadder.fem.runner import RunOptions, analyze
from cadder.fem.solve import Solved
from cadder.part import Acceleration, Force, LoadCase, Moment, PrintedPart, RigidLoad, Support
from cadder.regions import Box
from cadder.testing.plugin import needs_solvers
from test_fem import _plate_mesh, beam_part, screwed_beam_part

PLATE = Box((-1, -1, -1), (11, 11, 1))
OPTIONS = RunOptions(size=2.5, refine="never", graded=False)


def checked(part: PrintedPart, tmp_path) -> FemResult:
    """The result of a beam ``part`` on one mesh."""
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    return analyze(part, tmp_path, OPTIONS, lambda _: None, stl)


def with_supports(part: PrintedPart, *supports: Support, load_z: float | None = None) -> PrintedPart:
    """``part`` held by ``supports``, and loaded on top by ``load_z`` if given."""
    assert part.fem is not None
    fem = dataclasses.replace(part.fem, supports=supports)
    if load_z is not None:
        top = Box((-1, -1, H - 0.5), (L + 1, W + 1, H + 0.5), facing=(0, 0, 1))
        fem = dataclasses.replace(fem, load_cases=(LoadCase("tip", "", (Force(top, (0, 0, load_z)),), "test"),))
    return dataclasses.replace(part, fem=fem)


@needs_solvers
@pytest.mark.parametrize("stiffness", [0.0, 1000.0], ids=["rigid", "elastic"])
def test_a_cantilevers_wall_pulls_with_what_bending_asks_and_the_verdict_ignores_it(tmp_path, stiffness):
    """The bending moment at the wall, P·L, is a linear pressure over its height: 1.5·P·L/H pulls on one half."""
    part = beam_part((0, 0, 1))
    assert part.fem is not None
    wall = dataclasses.replace(part.fem.supports[0], stiffness_n_mm3=stiffness)
    result = checked(with_supports(part, wall), tmp_path)
    pull = result.pulls["tip"]["wall"]
    assert pull.force_n == pytest.approx(1.5 * LOAD_N * L / H, rel=0.1)
    assert pull.load_share == pytest.approx(pull.force_n / LOAD_N, rel=1e-3)
    assert pull.area_share == pytest.approx(0.5, abs=0.15)
    data = result.to_dict()
    assert [row["support"] for row in data["summary"]["pulling_supports"]] == ["wall"]  # type: ignore[index]
    assert "support wall pulls" in markdown(result) and "a screw or a base can only push" in markdown(result)
    assert all(check.ok for check in result.checks)
    assert result.status is worst([c.status for c in result.criteria])
    assert result.status.value == "PASS"


@needs_solvers
def test_a_foot_pressed_on_its_base_pulls_next_to_nothing(tmp_path):
    foot = Support("foot", Box((-1, -1, -0.5), (L + 1, W + 1, 0.5), facing=(0, 0, -1)), "")
    result = checked(with_supports(beam_part((0, 0, 1)), foot, load_z=-LOAD_N), tmp_path)
    assert result.pulls["tip"]["foot"].load_share == pytest.approx(0, abs=0.05)
    assert result.to_dict()["summary"]["pulling_supports"] == []  # type: ignore[index]


@needs_solvers
def test_a_push_only_support_is_left_out_and_a_preloaded_seat_pushes(tmp_path):
    clamped = checked(screwed_beam_part(), tmp_path)
    assert clamped.pulls["tip"].keys() == {"wall", "screw"}
    assert clamped.reactions["tip"]["screw"][2] < 0
    assert clamped.pulls["tip"]["screw"].load_share == pytest.approx(0, abs=0.05)


def solved_plate(supports: list[Supports], reaction: dict[int, tuple[float, float, float]]) -> Solved:
    """The plate of :func:`_plate_mesh`, solved with these ``reaction``s under a case ``push``."""
    results = {"push": Results({}, {}, reaction)}
    return Solved(_plate_mesh(), results, {}, {"push": {}}, 1, [], {"push": supports}, [])


def test_a_face_is_judged_by_the_sum_on_its_nodes_along_what_the_support_holds():
    covers = cover_region(_plate_mesh(), PLATE)
    # face A (1, 2, 3, 5, 6, 7) is pushed as a whole though its corner 2 pulls; B (1, 3, 4, 7, 9, 8) is pulled
    forces = {n: (9.0, 0.0, f) for n, f in {1: 0.0, 2: 1.0, 3: 0.0, 5: -3, 6: -3, 7: 0.0, 4: 0.0, 8: 2, 9: 2}.items()}
    force, area_share = pull_on(covers, forces)
    assert (force, area_share) == (pytest.approx(4.0), pytest.approx(0.5))
    in_plane = {n: (x, y, 0.0) for n, (x, y, _) in forces.items()}  # friction
    assert pull_on(covers, in_plane) == (0, 0)


def test_a_pull_on_nodes_shared_with_a_push_only_support_is_not_hidden():
    base = Supports(frozenset(range(1, 10)), (False, False, True), "base", (0, 0, 1))
    glued = Supports(frozenset(range(1, 10)), (True, True, True), "glued")
    solved = solved_plate([base, glued], {n: (0.0, 0.0, 1.0) for n in range(1, 10)})
    part = with_supports(
        beam_part((0, 0, 1)), Support("base", PLATE, "", (False, False, True), (0, 0, 1)), Support("glued", PLATE, "")
    )
    assert part.fem is not None
    pulls = support_pulls(part.fem, LoadCase("push", "", (Force(PLATE, (0, 0, -3)),), "test"), solved)
    assert pulls == {"glued": SupportPull(9.0, 3.0, 1.0)}


def test_the_size_of_a_load_counts_forces_that_cancel_out_and_couples_only_without_a_force():
    solved = solved_plate([], {})
    solved.body_forces["push"] = {1: (0.0, 0.0, -3.0), 2: (0.0, 0.0, 1.0)}
    pair = (Force(PLATE, (3, 0, 4)), Force(PLATE, (-3, 0, -4)))
    couple = Moment(PLATE, (0, 0, 100))

    def size(*loads: Force | Moment | RigidLoad | Acceleration) -> float:
        return load_size(LoadCase("push", "", loads, "test"), solved)

    assert size(Acceleration((0, 0, 1))) == pytest.approx(2)
    assert size(*pair, couple) == pytest.approx(5 + 5 + 2)
    solved.body_forces["push"] = {}
    assert size(RigidLoad("motor", (0, 6, 8), (100, 0, 0))) == pytest.approx(10)
    half_diagonal = math.hypot(10, 10) / 2
    assert size(couple, RigidLoad("motor", moment=(0, 50, 0))) == pytest.approx(150 / half_diagonal)


def test_a_large_pull_is_written_out():
    row = {"support": "anchor", "case": "opened", "force_n": 13491.59, "load_share": 123.4}
    assert "pulls 13492 N on the part, 123 times the load" in summary.pull_text(row)


def pulling(**shares: float | None) -> dict[str, dict[str, SupportPull]]:
    """Two load cases, the second with twice the pulls."""
    return {
        case: {name: SupportPull(100 * k, None if s is None else s * k, 0.5) for name, s in shares.items()}
        for case, k in (("low", 1), ("high", 2))
    }


def test_the_summary_names_each_support_over_the_threshold_once_the_hardest_first():
    result = FemResult("bracket", worst([]), pulls=pulling(foot=0.3, wall=2.0, seat=0.2, odd=None))
    info = {"name": "bracket", "stale": [], "official": True, **result.to_dict()["summary"]}  # type: ignore[dict-item]
    rows = info["pulling_supports"]
    assert [(r["support"], r["case"], r["load_share"]) for r in rows] == [("wall", "high", 4.0), ("foot", "high", 0.6)]
    line = summary.line(info)
    assert "support wall pulls 200 N on the part, 4 times the load (high)" in line and "(and 1 more)" in line
    assert "foot pulls 200 N" in markdown(result)


def test_a_result_written_before_there_were_pulls_is_still_read():
    data = json.loads(json.dumps(FemResult("bracket", worst([])).to_dict()))
    del data["pulls"], data["summary"]["pulling_supports"]
    info = {"name": "bracket", "stale": [], "official": True, **summary.stored(data)}
    assert "pulls" not in summary.line(info)
    del data["summary"]
    assert summary.stored(data)["pulling_supports"] == []
