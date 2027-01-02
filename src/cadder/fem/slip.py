"""Whether a screwed joint slips: the force across its screws against what friction holds."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from cadder.fem import applied
from cadder.fem.ccx import Results, Supports
from cadder.fem.joints import Clamp
from cadder.types import Vec3

#: The least share of its preload that a screw is taken to hold with, so that a use of it can be given when the load
#: lifts the face off its base.
LEAST_HELD = 1e-3


@dataclass(frozen=True)
class Slip:
    """How a screwed joint is loaded along its face in one load case."""

    demand_n: float  #: the force along the face at the screw that carries most
    held_n: float  #: the force along the face that friction holds at each screw
    force_n: float  #: of the whole joint
    moment_n_mm: float  #: of the whole joint, about the middle of its screws
    press_n: float  #: with what the base and the face press on each other


def slip_of(
    clamp: Clamp,
    preload_n: float,
    friction: float,
    nodes: Mapping[int, Vec3],
    supports: Sequence[Supports],
    run: Results,
) -> Slip:
    """The slip of a joint (``clamp``) in the ``run`` that its ``supports`` (all the spec's) hold.

    The joint's force and moment along the face come from the reactions, and are shared among the screws as in a bolt
    group: the force evenly, the moment by the distance from their middle and by the friction round each. So forces
    with which rigid supports only strain the part between them don't count. Friction holds ``friction`` times the
    preload, or times what presses the face on its base where the load has lifted some of that off."""
    forces = dict(zip([s.name for s in supports], applied.support_forces(run, supports), strict=True))
    normal = np.array(clamp.normal)
    across = [(nodes[n], f) for name in clamp.across for n, f in forces[name].items()]
    points = np.array([p for p, _ in across]).reshape(-1, 3)
    vectors = np.array([f for _, f in across]).reshape(-1, 3)
    vectors = vectors - np.outer(vectors @ normal, normal)
    screws = np.array(clamp.screws)
    middle = screws.mean(axis=0)
    force = vectors.sum(axis=0)
    moment = float(np.cross(points - middle, vectors).sum(axis=0) @ normal)
    arms, radii = screws - middle, np.array(clamp.radii)
    stiffness = float((arms**2).sum() + (radii**2).sum())
    shares = force / len(screws) + np.cross(moment * normal, arms) / stiffness
    demand = float((np.linalg.norm(shares, axis=1) + abs(moment) * radii / stiffness).max())
    press = -sum(math.sumprod(f, clamp.normal) for f in forces[clamp.base].values())
    held = friction * max(min(preload_n, press / len(screws)), LEAST_HELD * preload_n)
    return Slip(demand, held, float(np.linalg.norm(force)), moment, press)
