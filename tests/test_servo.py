"""The FT90M's horn model: a raised center on the shaft, seated on the spline."""

import pytest
from pythonscad import cube

from cadder.hardware import FT90M_SPEC, ServoFt90m, ServoHorn
from cadder.testing import bounding_box, touching, volume


def test_only_the_center_stands_proud_of_the_arm():
    proud = ServoHorn().solid() & cube([100, 100, 10]).translate([-50, -50, -10.01])
    low, high = bounding_box(proud)
    assert -low[2] == pytest.approx(FT90M_SPEC.horn_center_raise, abs=0.01)
    assert high[0] - low[0] == pytest.approx(FT90M_SPEC.horn_center_dia, abs=0.05)
    assert volume(proud) > 0


def test_fitted_horn_sits_on_the_spline_at_the_measured_height():
    length, _, height = FT90M_SPEC.body
    boss_top = height + FT90M_SPEC.top_height
    # turned over: the horn's +Z points toward the servo
    horn = (
        ServoHorn()
        .solid()
        .rotate([180, 0, 0])
        .translate(
            [length / 2 - FT90M_SPEC.shaft_offset, 0, boss_top + FT90M_SPEC.horn_gap + FT90M_SPEC.horn_thickness]
        )
    )
    assert bounding_box(horn)[1][2] - boss_top == pytest.approx(FT90M_SPEC.horn_height, abs=0.01)
    assert touching(horn, ServoFt90m().solid())
