"""Beams shared by the FEM tests: a beam along x, L long, W wide and H high, loaded by LOAD_N."""

from cadder.part import DisplacementLimit, FemSpec, Force, LoadCase, RigidBody, RigidTiltLimit, Support
from cadder.regions import Box

L, W, H = 100.0, 10.0, 5.0
LOAD_N = 1.0


def pinned_beam_spec(tilt_limit: bool = False) -> FemSpec:
    """The beam simply supported: each end face on a rigid block held at the face's middle, free
    to turn (a pin), the far one free along the beam; a small patch on the top edge stops the
    beam spinning about its axis. Loaded by LOAD_N down at mid-span; with ``tilt_limit`` the
    pin's turn is judged (``slope``)."""
    ends = [Box((x - 0.5, -1, -1), (x + 0.5, W + 1, H + 1), facing=(sign, 0, 0)) for x, sign in ((0, -1), (L, 1))]
    middle = Box((L / 2 - 2, -1, H - 0.5), (L / 2 + 2, W + 1, H + 0.5), facing=(0, 0, 1))
    return FemSpec(
        load_cases=(LoadCase("middle", "", (Force(middle, (0, 0, -LOAD_N)),), "test"),),
        supports=(
            Support("no_spin", Box((3, -1, H - 0.5), (6, W + 1, H + 0.5), facing=(0, 0, 1)), "", (False, True, False)),
        ),
        rigid_bodies=(
            RigidBody("pin", (ends[0],), (0, W / 2, H / 2), "", held=(True, True, True)),
            RigidBody("roller", (ends[1],), (L, W / 2, H / 2), "", held=(False, True, True)),
        ),
        displacement_limits=(
            DisplacementLimit("middle", Box((L / 2 - 0.5, -1, -1), (L / 2 + 0.5, W + 1, H + 1)), 5.0, (0, 0, 1)),
        ),
        rigid_limits=(RigidTiltLimit("slope", "pin", 5.0, (1, 0, 0)),) if tilt_limit else (),
    )
