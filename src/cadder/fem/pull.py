"""How hard the supports pull on the part: a plain support holds a face as if glued, which a screw or a base can't."""

import math
from collections import Counter
from collections.abc import Mapping

import numpy as np

from cadder.fem import applied
from cadder.fem.mesh import Cover, Mesh, cover_region
from cadder.fem.result import SupportPull
from cadder.fem.solve import PULL_TOL, Solved
from cadder.joints import Glued
from cadder.part import FemSpec, Force, LoadCase, Moment, RigidLoad
from cadder.types import Vec3


def support_pulls(spec: FemSpec, case: LoadCase, solved: Solved) -> dict[str, SupportPull]:
    """The pull of each support that isn't push-only in a ``case`` of ``spec``, by name.

    The reactions at a node that several supports hold count for the first of those that can pull, never for a
    push-only one: that would hide a pull. That of a :class:`~cadder.joints.Glued` joint is marked as one that may
    be."""
    glued = {f"{joint.label}/face" for joint in spec.joints if isinstance(joint, Glued)}
    regions = {support.name: support.region for support in spec.supports}
    fixed = [support for support in solved.supports[case.name] if not support.push_only]
    load = load_size(case, solved)
    found = {}
    for support, forces in zip(fixed, applied.support_forces(solved.results[case.name], fixed), strict=True):
        force, area_share = pull_on(cover_region(solved.mesh, regions[support.name]), forces)
        found[support.name] = SupportPull(
            round(force, 3), round(force / load, 3) if load else None, round(area_share, 3), support.name in glued
        )
    return found


def pull_on(covers: list[Cover], forces: Mapping[int, Vec3]) -> tuple[float, float]:
    """The force that pulls on the faces a support covers, given the ``forces`` it puts on the nodes it holds, and
    the share of the covered area where it does.

    Judged per face, as contact is (see :func:`~cadder.fem.solve.update_contact`): a node's force is shared among its
    faces, and a face is pulled if their sum on it points out of the part."""
    held = [(cover, [n for n in cover.face.nodes if n in forces]) for cover in covers]
    held = [(cover, nodes) for cover, nodes in held if nodes]
    shares = Counter(n for _, nodes in held for n in nodes)
    outward = [sum(math.sumprod(forces[n], cover.face.normal) / shares[n] for n in nodes) for cover, nodes in held]
    areas = [sum(area for _, area in cover.samples) for cover, _ in held]
    least = PULL_TOL * max(map(abs, outward), default=0.0)
    pulled = [(force, area) for force, area in zip(outward, areas, strict=True) if force > least]
    return sum(force for force, _ in pulled), sum(area for _, area in pulled) / (sum(areas) or 1.0)


def load_size(case: LoadCase, solved: Solved) -> float:
    """The size (N) of a case's load, to compare forces with: the sum of its forces' magnitudes, so forces that
    cancel out count too, with a body load's as its resultant. Couples count only where there is no force: as the
    forces that would make them half the mesh's diagonal away. A screw's preload is not in it."""
    forces = float(np.linalg.norm(applied.net_force(solved.body_forces[case.name])))
    couples = 0.0
    for load in case.loads:
        match load:
            case RigidLoad(force=force, moment=moment):
                forces += math.hypot(*force)
                couples += math.hypot(*moment)
            case Force(vector=vector):
                forces += math.hypot(*vector)
            case Moment(vector=vector):
                couples += math.hypot(*vector)
    return forces or couples / _half_diagonal(solved.mesh)


def _half_diagonal(mesh: Mesh) -> float:
    """Half the diagonal of the box round a mesh."""
    points = np.array(list(mesh.nodes.values()))
    return float(np.linalg.norm(points.max(axis=0) - points.min(axis=0))) / 2
