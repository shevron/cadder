"""Turning a part's loads and supports into nodal forces and constrained node sets."""

import dataclasses
import math
from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from cadder.fem.ccx import G_CM3_TO_T_MM3, Body, Radial, Results, RigidTie, Supports, spring_axes
from cadder.fem.mesh import Cover, Mesh, TriFace, cover_region, covered_nodes, covered_weights
from cadder.geometry import lever_couple
from cadder.part import Acceleration, Force, Load, LoadCase, Moment, RigidBody, RigidLoad, Support
from cadder.regions import Cylinder, Region
from cadder.types import Axes, Vec3

#: Share of a quadratic tetrahedron's (C3D10) uniform body load on each of its corner nodes and
#: each of its mid-edge nodes, as CalculiX applies it (consistent nodal loads).
CORNER_SHARE, EDGE_SHARE = -1 / 20, 1 / 5


class SpecError(ValueError):
    """The part's FEM spec doesn't fit its mesh (a region selects nothing, ...)."""


class CoarseMeshError(SpecError):
    """A region selects nothing of a mesh this coarse; a finer one may do."""


def _cover(mesh: Mesh, region: Region, what: str) -> list[Cover]:
    """The faces and sample points a region covers; an empty cover is a spec error."""
    covers = cover_region(mesh, region)
    if not covers:
        raise SpecError(f"{what}: the region selects no faces of the mesh")
    return covers


def force_on_region(mesh: Mesh, region: Region, vector: Vec3, what: str, bearing: bool = False) -> dict[int, Vec3]:
    """A total force spread over the covered area (consistent nodal forces)."""
    face_weight = None
    if bearing:
        length = math.sqrt(sum(c * c for c in vector))
        unit = (vector[0] / length, vector[1] / length, vector[2] / length)

        def face_weight(face: TriFace) -> float:
            """Cosine of the angle between the force and the direction into the surface."""
            return max(0.0, -sum(face.normal[i] * unit[i] for i in range(3)))

    weights = covered_weights(_cover(mesh, region, what), face_weight)
    total = sum(weights.values())
    if total <= 0:
        raise SpecError(f"{what}: no covered face takes the load")
    return {n: (vector[0] * w / total, vector[1] * w / total, vector[2] * w / total) for n, w in weights.items()}


def moment_on_region(mesh: Mesh, region: Region, vector: Vec3, what: str) -> dict[int, Vec3]:
    """A pure couple as forces proportional to the lever arm about the region's centroid."""
    weights = covered_weights(_cover(mesh, region, what))
    total = sum(weights.values())
    centroid = [sum(mesh.nodes[n][i] * w for n, w in weights.items()) / total for i in range(3)]
    mag = math.sqrt(sum(c * c for c in vector))
    axis = tuple(c / mag for c in vector)
    arms = {n: [mesh.nodes[n][i] - centroid[i] for i in range(3)] for n in weights}
    inertia = 0.0
    for n, rho in arms.items():
        along = sum(rho[i] * axis[i] for i in range(3))
        inertia += weights[n] * (sum(c * c for c in rho) - along * along)
    if inertia <= 0:
        raise SpecError(f"{what}: the region is too small to carry a couple")
    forces: dict[int, Vec3] = {}
    for n, rho in arms.items():
        cross_x = vector[1] * rho[2] - vector[2] * rho[1]
        cross_y = vector[2] * rho[0] - vector[0] * rho[2]
        cross_z = vector[0] * rho[1] - vector[1] * rho[0]
        scale_factor = weights[n] / inertia
        forces[n] = (cross_x * scale_factor, cross_y * scale_factor, cross_z * scale_factor)
    return forces


def rigid_ties(mesh: Mesh, bodies: Sequence[RigidBody]) -> list[RigidTie]:
    """The rigid ties of a part's rigid bodies, with reference and rotation nodes numbered after
    the mesh's."""
    first = max(mesh.nodes) + 1
    ties = []
    claimed: set[int] = set()
    for index, body in enumerate(bodies):
        nodes: set[int] = set()
        for seat in body.seats:
            nodes |= covered_nodes(_cover(mesh, seat, f"rigid body {body.name}"))
        if nodes & claimed:
            raise SpecError(f"rigid body {body.name}: its seats share nodes with another rigid body")
        claimed |= nodes
        reference, rotation = first + 2 * index, first + 2 * index + 1
        ties.append(RigidTie(body.name, frozenset(nodes), reference, rotation, body.reference, body.held))
    return ties


def case_loads(mesh: Mesh, case: LoadCase, ties: Sequence[RigidTie] = ()) -> tuple[dict[int, Vec3], Vec3 | None]:
    """Nodal forces (rigid loads on their ties' reference and rotation nodes) and the body
    acceleration (if any) of a load case."""
    forces: dict[int, Vec3] = {}
    acceleration: Vec3 | None = None
    for index, load in enumerate(case.loads):
        what = f"load case {case.name}, load {index + 1}"
        part = _one_load(mesh, load, what, {tie.name: tie for tie in ties})
        if isinstance(part, tuple):
            acceleration = part
            continue
        for n, f in part.items():
            old = forces.get(n, (0.0, 0.0, 0.0))
            forces[n] = (old[0] + f[0], old[1] + f[1], old[2] + f[2])
    return forces, acceleration


def _one_load(mesh: Mesh, load: Load, what: str, ties: dict[str, RigidTie]) -> dict[int, Vec3] | Vec3:
    """Nodal forces of one load, or the acceleration vector for a body load."""
    if isinstance(load, Force):
        return force_on_region(mesh, load.region, load.vector, what, load.bearing)
    if isinstance(load, Moment):
        return moment_on_region(mesh, load.region, load.vector, what)
    if isinstance(load, RigidLoad):
        return rigid_load(ties[load.body], load)
    assert isinstance(load, Acceleration)
    return load.vector


def rigid_load(tie: RigidTie, load: RigidLoad) -> dict[int, Vec3]:
    """A rigid load as a force on the tie's reference node and a couple on its rotation node
    (with the couple of moving the force there from where it acts)."""
    point = load.point or tie.point
    shift = lever_couple([point[i] - tie.point[i] for i in range(3)], load.force)
    couple = (load.moment[0] + shift[0], load.moment[1] + shift[1], load.moment[2] + shift[2])
    return {tie.reference_node: load.force, tie.rotation_node: couple}


def support_nodes(mesh: Mesh, supports: Sequence[Support]) -> list[Supports]:
    """The constrained node sets of a part's supports."""
    return [
        Supports(
            frozenset(covered_nodes(_cover(mesh, s.region, f"support {s.name}"))),
            s.constrain,
            s.name,
            s.pushes,
            s.preload,
            clearance=s.clearance_mm,
            stiffness=s.stiffness_n_mm3,
            radial=_radial(s),
        )
        for s in supports
    ]


def _radial(support: Support) -> Radial | None:
    """The cylinder of a radial support, or ``None``."""
    if support.radial is None:
        return None
    assert isinstance(support.region, Cylinder)
    return Radial(support.region.center, support.region.axis, 1.0 if support.radial == "outward" else -1.0)


def preload_forces(mesh: Mesh, supports: Sequence[Support]) -> dict[int, Vec3]:
    """Nodal forces of the screws' preloads on their head seats (empty if no support has one)."""
    forces: dict[int, Vec3] = {}
    for s in supports:
        if s.preload is None:
            continue
        for n, f in force_on_region(mesh, s.region, s.preload, f"preload of support {s.name}").items():
            old = forces.get(n, (0.0, 0.0, 0.0))
            forces[n] = (old[0] + f[0], old[1] + f[1], old[2] + f[2])
    return forces


def held_axes(supports: Sequence[Supports], ties: Sequence[RigidTie] = (), springs: bool = True) -> dict[int, Axes]:
    """The axes each held node is held along: a support's nodes along its constrained axes (with
    ``springs`` false, only those it holds rigidly, not through an elastic support's springs), a
    held rigid tie's reference node along its held ones."""
    held: dict[int, Axes] = {}

    def hold(node: int, axes: Axes) -> None:
        old = held.get(node, (False, False, False))
        held[node] = (old[0] or axes[0], old[1] or axes[1], old[2] or axes[2])

    for support in supports:
        free = () if springs else spring_axes(support)
        x, y, z = (support.constrain[i] and i not in free for i in range(3))
        for n in support.nodes:
            hold(n, (x, y, z))
    for tie in ties:
        hold(tie.reference_node, tie.held)
    return held


def with_held_loads(
    results: Results, supports: Sequence[Supports], ties: Sequence[RigidTie], loads: Mapping[int, Vec3]
) -> Results:
    """``results`` (under the nodal ``loads``, the body load's included) with the reactions of the
    nodes that a support or a rigid tie holds made whole, along the axes it holds them rigidly.
    CalculiX reports there the force the node takes from the elements, without the load that acts on
    the node itself, which its support carries too."""
    reaction = dict(results.reaction)
    for n, axes in held_axes(supports, ties, springs=False).items():
        if n in loads:
            x, y, z = (
                r - (f if held else 0.0)
                for r, f, held in zip(reaction.get(n, (0.0, 0.0, 0.0)), loads[n], axes, strict=True)
            )
            reaction[n] = (x, y, z)
    return dataclasses.replace(results, reaction=reaction)


def held_part(force: Vec3, axes: Axes) -> Vec3:
    """The components of ``force`` along the marked ``axes``."""
    x, y, z = (c if held else 0.0 for c, held in zip(force, axes, strict=True))
    return x, y, z


def support_forces(run: Results, supports: Sequence[Supports]) -> list[dict[int, Vec3]]:
    """The reactions in ``run`` on the nodes each of ``supports`` holds, along the axes it holds them.
    Along an axis that several supports hold a node, its reaction is the first one's."""
    credited: set[tuple[int, int]] = set()  # (node, axis)
    found = []
    for support in supports:
        forces: dict[int, Vec3] = {}
        for n in support.nodes:
            x, y, z = (support.constrain[i] and (n, i) not in credited for i in range(3))
            forces[n] = held_part(run.reaction.get(n, (0.0, 0.0, 0.0)), (x, y, z))
        credited |= {(n, i) for n in support.nodes for i in range(3) if support.constrain[i]}
        found.append(forces)
    return found


def net_force(forces: Mapping[int, Vec3], ties: Sequence[RigidTie] = ()) -> Vec3:
    """Sum of the nodal forces (the couples on rigid ties' rotation nodes are not forces)."""
    couples = {tie.rotation_node for tie in ties}
    total = [0.0, 0.0, 0.0]
    for n, f in forces.items():
        if n not in couples:
            total = [total[i] + f[i] for i in range(3)]
    return total[0], total[1], total[2]


def net_moment(
    mesh: Mesh, forces: Mapping[int, Vec3], about: NDArray[np.float64], ties: Sequence[RigidTie] = ()
) -> NDArray[np.float64]:
    """The moment of the nodal ``forces`` about a point; those on the rigid ``ties``' reference nodes
    act at the ties' points, those on their rotation nodes are couples."""
    references = {tie.reference_node: tie.point for tie in ties}
    couples = {tie.rotation_node for tie in ties}
    acting = [n for n in forces if n not in couples]
    points = np.array([references[n] if n in references else mesh.nodes[n] for n in acting]).reshape(-1, 3)
    vectors = np.array([forces[n] for n in acting]).reshape(-1, 3)
    total: NDArray[np.float64] = np.cross(points - about, vectors).sum(axis=0)
    return total + np.array([forces[n] for n in forces if n in couples]).reshape(-1, 3).sum(axis=0)


def body_forces(mesh: Mesh, bodies: Sequence[Body], acceleration: Vec3) -> dict[int, Vec3]:
    """The nodal forces of the inertia of ``bodies`` under ``acceleration`` (mm/s²), as CalculiX
    applies them: each element's force, its mass times the acceleration against it, shared
    among its nodes by :data:`CORNER_SHARE` and :data:`EDGE_SHARE`."""
    tets = np.array(mesh.tets, dtype=np.intp)
    if tets.shape[1] != 10:  # the shares are those of quadratic tetrahedra
        raise ValueError(f"body loads need 10-node tetrahedra, not {tets.shape[1]}-node ones")
    xyz = np.zeros((max(mesh.nodes) + 1, 3))
    xyz[list(mesh.nodes)] = list(mesh.nodes.values())
    p0, p1, p2, p3 = (xyz[tets[:, k]] for k in range(4))
    volume = np.abs(np.einsum("ij,ij->i", p1 - p0, np.cross(p2 - p0, p3 - p0))) / 6
    density = np.zeros(len(tets))
    for body in bodies:
        density[np.asarray(body.elements)] = body.material.density_g_cm3 * G_CM3_TO_T_MM3
    force = -(density * volume)[:, None] * np.asarray(acceleration)[None, :]
    nodal = np.zeros_like(xyz)
    for k in range(tets.shape[1]):
        np.add.at(nodal, tets[:, k], (CORNER_SHARE if k < 4 else EDGE_SHARE) * force)
    used = np.unique(tets)
    return {int(n): (float(f[0]), float(f[1]), float(f[2])) for n, f in zip(used, nodal[used], strict=True)}
