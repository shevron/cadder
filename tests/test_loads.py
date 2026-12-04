"""Belt-drive loads: what a motor puts on its seat."""

import pytest

from cadder.loads import BeltLoads, G, MotorLoads, motor_loads
from cadder.part import Force, Moment
from cadder.regions import Box

MOTOR = MotorLoads(stall_torque=400.0, weight=0.3 * G, pulley_radius=6.0)
BELT = BeltLoads(preload_n=40.0, dynamic_n=MOTOR.jam_share)


def test_a_jam_adds_the_stall_torque_shared_by_two_runs():
    assert MOTOR.jam_share == pytest.approx(400 / 6 / 2)
    assert BELT.peak_n == pytest.approx(40 + MOTOR.jam_share)


def test_motor_loads_carry_pull_couple_weight_and_at_a_jam_the_stall_torque():
    region = Box((-1, 19, -1), (1, 21, 1))
    assert region.center == pytest.approx((0, 20, 0))
    rest = ((0.0, 0.0, 0.0), region.center, (1.0, 0.0, 0.0), (0.0, -1.0, 0.0))
    preload = motor_loads(region, MOTOR, BELT, False, *rest)
    jam = motor_loads(region, MOTOR, BELT, True, *rest)
    assert [type(load) for load in preload] == [Force, Moment, Force]
    assert len(jam) == 4
    pull = preload[0].vector[0]
    assert pull == pytest.approx(2 * BELT.preload_n)
    assert jam[0].vector[0] == pytest.approx(2 * BELT.peak_n)
    assert preload[1].vector[2] == pytest.approx(-20.0 * -pull)  # lever 20 mm × pull, about z
    assert preload[2].vector == pytest.approx((0, 0, -MOTOR.weight))
    assert jam[3].vector[1] == pytest.approx(-MOTOR.stall_torque)
    forces_only = motor_loads(region, MOTOR, BELT, True, *rest, couples=False)
    assert [type(load) for load in forces_only] == [Force, Force]
