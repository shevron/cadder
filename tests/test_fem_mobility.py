"""A spec whose supports leave the part free to move (a mechanism) is reported before meshing."""

import dataclasses
import tracemalloc

import numpy as np
import pytest
from demo.project import LIBRARY

from beams import H, L, W, pinned_beam_spec
from cadder.cad import cube, export
from cadder.fem.applied import SpecError
from cadder.fem.mobility import Hold, free_motions, null_motions
from cadder.fem.runner import RunOptions, analyze
from cadder.part import FemSpec, PrintedPart, Support
from cadder.regions import Box


def beam(spec: FemSpec) -> PrintedPart:
    """The test beam (L x W x H) with ``spec``."""
    profile = LIBRARY.profile()
    return PrintedPart(
        name="beam",
        description="test beam",
        builder=lambda: cube([L, W, H]),
        build_direction=(0, 0, 1),
        profile=profile,
        material=LIBRARY.material(profile.material),
        fem=spec,
    )


def fails_with(tmp_path, spec: FemSpec) -> str:
    """The error the check of the beam with ``spec`` stops with, after checking that it stopped
    before meshing."""
    stl = tmp_path / "beam.stl"
    export(cube([L, W, H]), str(stl))
    with pytest.raises(SpecError) as error:
        analyze(beam(spec), tmp_path, RunOptions(size=4.0, refine="never", graded=False), lambda _: None, stl)
    assert not list((tmp_path / "beam").glob("*.msh"))
    return str(error.value)


def test_a_pin_and_a_roller_without_a_spin_stop_leave_the_beam_free_to_turn_about_their_axis(tmp_path):
    spec = dataclasses.replace(pinned_beam_spec(), supports=())
    message = fails_with(tmp_path, spec)
    expected = "it can turn about the axis along (1, 0, 0) through pin and roller"
    assert message == f"beam: its supports leave it free to move: {expected}"


def test_supports_that_all_hold_one_axis_leave_the_beam_free_to_slide_and_turn_across_it(tmp_path):
    ends = tuple(
        Support(name, Box((x - 0.5, -1, -1), (x + 0.5, W + 1, H + 1), facing=(sign, 0, 0)), "", (False, False, True))
        for name, x, sign in (("left", 0, -1), ("right", L, 1))
    )
    spec = dataclasses.replace(pinned_beam_spec(), supports=ends, rigid_bodies=(), rigid_limits=())
    message = fails_with(tmp_path, spec)
    assert message.endswith("it can slide in any direction across (0, 0, 1); turn about (0, 0, 1)")


def test_a_preloaded_seat_must_not_be_all_that_holds_the_part_along_its_screw(tmp_path):
    """Under the preload alone the seat is free along the screw: something else must hold the part there."""
    wall = Support("wall", Box((-0.5, -1, -1), (0.5, W + 1, H + 1), facing=(-1, 0, 0)), "", (True, True, False))
    seat = Support("seat", Box((-1, -1, H - 0.5), (10, W + 1, H + 0.5), facing=(0, 0, 1)), "", preload=(0, 0, -100))
    spec = dataclasses.replace(pinned_beam_spec(), supports=(wall, seat), rigid_bodies=(), rigid_limits=())
    message = fails_with(tmp_path, spec)
    assert "under the screws' preload alone" in message
    assert message.endswith("it can slide along (0, 0, 1)")


def hold(name: str, points: list[tuple[float, float, float]], direction: tuple[float, float, float]) -> Hold:
    """Points held along one direction."""
    return Hold(name, np.array(points, dtype=float), np.array([direction] * len(points), dtype=float))


def ball(name: str, point: tuple[float, float, float]) -> list[Hold]:
    """A point held along every axis (a ball joint)."""
    return [hold(name, [point], direction) for direction in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]


def test_a_ball_joint_leaves_the_part_free_to_turn_about_it():
    assert free_motions(ball("joint", (10, 20, 30))) == ["turn about any axis through joint"]


def test_two_ball_joints_leave_the_turn_about_the_line_through_them_and_a_third_stops_it():
    two = ball("a", (0, 0, 0)) + ball("b", (0, 50, 0))
    assert free_motions(two) == ["turn about the axis along (0, 1, 0) through a and b"]
    assert free_motions([*two, hold("c", [(10, 0, 0)], (0, 0, 1))]) == []


def test_a_turn_about_an_axis_away_from_every_hold_names_a_point_on_it():
    """Three points held along z and one along x leave the part free to turn about z, through the
    point where the x hold doesn't move: on the line along x through it."""
    base = hold("base", [(0, 0, 0), (40, 0, 0), (0, 40, 0)], (0, 0, 1))
    side = hold("side", [(0, 10, 0)], (1, 0, 0))
    motions = free_motions([base, side])
    assert motions[0] == "slide along (0, 1, 0)"
    assert motions[1].startswith("turn about the axis along (0, 0, 1) through (")
    point = [float(c) for c in motions[1].split("through (")[1].rstrip(")").split(",")]
    assert point[1] == pytest.approx(10) and point[2] == pytest.approx(0)


def test_a_support_of_many_nodes_is_checked_without_a_square_matrix_of_its_rows():
    """The null space of a tall constraint matrix (3 rows per held node, 6 columns) needs only
    its 6 x 6 right factor: a full SVD would build a rows x rows one (here 2.4 GB)."""
    rng = np.random.default_rng(0)
    count = 10_000
    points = rng.uniform(0, 50, (count, 3))
    points[:, 2] = 0  # a flat pad: it holds z, and a turn about it only in x and y
    pad_hold = Hold("pad", points, np.tile([0.0, 0.0, 1.0], (count, 1)))
    tracemalloc.start()
    try:
        free, _, _ = null_motions([pad_hold])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert free.shape == (6, 3)  # slides in x and y, turns about z
    assert peak < 100e6
