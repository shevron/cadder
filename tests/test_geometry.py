"""Geometry helpers: teardrop holes between two points, and what importing the module loads."""

import math
import subprocess
import sys

import pytest

from cadder.geometry import teardrop_between
from cadder.testing import bounding_box, shell_count

DIA = 4.0
AXES = {"x": 0, "y": 1, "z": 2}


@pytest.mark.parametrize(
    ("axis", "tip"),
    [("x", (0, 1, 0)), ("x", (0, 0, -1)), ("y", (1, 0, 0)), ("y", (0, 0, 1)), ("z", (0, 1, 0)), ("z", (-1, 0, 0))],
)
def test_teardrop_runs_between_the_ends_with_its_tip_toward_tip(axis, tip):
    hole = teardrop_between(DIA, axis, 12, 2, (5, 6, 7), tip)
    low, high = bounding_box(hole)
    along = AXES[axis]
    assert (low[along], high[along]) == pytest.approx((2, 12))
    center = (5, 6, 7)
    for i in set(range(3)) - {along}:
        reach_up, reach_down = high[i] - center[i], center[i] - low[i]
        if tip[i] > 0:
            assert (reach_up, reach_down) == pytest.approx((DIA / 2 * math.sqrt(2), DIA / 2), abs=0.01)
        elif tip[i] < 0:
            assert (reach_down, reach_up) == pytest.approx((DIA / 2 * math.sqrt(2), DIA / 2), abs=0.01)
        else:
            assert (reach_up, reach_down) == pytest.approx((DIA / 2, DIA / 2), abs=0.01)
    assert shell_count(hole) == 1


def test_teardrop_tip_must_cross_the_axis():
    with pytest.raises(ValueError, match="across the x axis"):
        teardrop_between(DIA, "x", 0, 10, (0, 0, 0), (1, 0, 0))


def test_geometry_does_not_load_the_cpsk_solver() -> None:
    """Only parts built from a .cpsk sketch need the solver and its native extension."""
    code = "import sys, cadder.geometry; print('planegcs' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
