"""Contacts between the members of a check: where their faces meet, and the gaps between them.

A :class:`~cadder.assembly.bonded.Contact` becomes a :class:`~cadder.fem.ccx.ContactJoint`: each
mid-edge node of the finer mesh's face gets a gap to the point it faces on the other member. Only
mid-edge nodes, because an even pressure on a quadratic face acts on them alone: every gap in
contact then carries a force of the same sign, and contact can be judged per gap.
"""

import dataclasses
import math
from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from cadder.assembly.bonded import Contact
from cadder.fem import applied
from cadder.fem.ccx import (
    BOND_TOLERANCE_MM,
    BondTie,
    ContactJoint,
    Fastened,
    Gap,
    RigidTie,
    Supports,
    TiedNode,
    local_axes,
)
from cadder.fem.mesh import Mesh, TriFace, patch_edge_nodes, shape_functions, shape_gradients
from cadder.regions import Region
from cadder.types import Vec3

#: Two faces face each other when the cosine between their normals is below minus this.
FACING_COS = 0.95
#: A point this far outside a triangle (share of its height) still counts as on it.
EDGE_SHARE = 0.01
#: Two neighboring faces that turn more than this (radians) meet at a corner of the part; less, they
#: are facets of a round surface (or in one plane).
MAX_FACET_TURN = math.radians(40)
#: A tied node nearer to its face than this (mm) is taken to lie on it.
MIN_ARM_MM = 0.001
#: The wall beside a bond is what this share of the lines cast through the part there find it to be, or less:
#: the thinnest wall, but not a few lines that cross a corner.
THIN_SHARE = 0.1
#: A line cast through a wall comes out of a face within 45° of the one it went in.
OPPOSITE_COS = math.cos(math.radians(45))


def project(
    points: NDArray[np.float64],
    normals: NDArray[np.float64],
    corners: NDArray[np.float64],
    face_normals: NDArray[np.float64],
    tolerance: float = BOND_TOLERANCE_MM,
    chunk: int = 256,
) -> tuple[NDArray[np.intp], NDArray[np.float64]]:
    """For each of ``points`` of a surface (with its outward normal), the triangle (of ``corners``,
    triangles × 3 × 3, and ``face_normals``) it lies on, facing it, within ``tolerance`` (mm): its
    index (-1: none) and the point's barycentric coordinates in it."""
    found = np.full(len(points), -1, dtype=np.intp)
    coordinates = np.zeros((len(points), 3))
    if not len(points) or not len(corners):
        return found, coordinates
    origin, side_1, side_2 = corners[:, 0], corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    d11, d12, d22 = ((a * b).sum(axis=1) for a, b in ((side_1, side_1), (side_1, side_2), (side_2, side_2)))
    determinant = np.maximum(d11 * d22 - d12 * d12, 1e-300)
    for start in range(0, len(points), chunk):
        part = slice(start, start + chunk)
        offset = points[part, None, :] - origin[None]
        along_1, along_2 = (offset * side_1).sum(axis=2), (offset * side_2).sum(axis=2)
        second = (d22 * along_1 - d12 * along_2) / determinant
        third = (d11 * along_2 - d12 * along_1) / determinant
        bary = np.stack([1 - second - third, second, third], axis=2)
        near = (normals[part] @ face_normals.T < -FACING_COS) & (
            np.abs((offset * face_normals).sum(axis=2)) <= tolerance
        )
        inside = np.where(near, bary.min(axis=2), -np.inf)
        best = inside.argmax(axis=1)
        rows = np.arange(len(best))
        on = inside[rows, best] >= -EDGE_SHARE
        clipped = np.clip(bary[rows, best], 0, None)
        coordinates[part] = clipped / clipped.sum(axis=1, keepdims=True)
        found[part] = np.where(on, best, -1)
    return found, coordinates


def facing(faces: Sequence[TriFace], others: Sequence[TriFace], tolerance: float = BOND_TOLERANCE_MM) -> list[TriFace]:
    """The faces that lie on one of the ``others``, facing it: opposite outward normals, each in the
    other's plane (within ``tolerance``, mm) and near it."""
    if not faces or not others:
        return []
    centroids = np.array([f.centroid for f in others])
    normals = np.array([f.normal for f in others])
    reach = 2 * math.sqrt(2 * max(f.area for f in (*faces, *others)))  # about two element edges
    found = []
    for face in faces:
        normal, offset = np.array(face.normal), centroids - np.array(face.centroid)
        near = (
            (normals @ normal < -FACING_COS)
            # both planes: a wall a little off square to its neighbor crosses that one's plane somewhere
            & (np.abs(offset @ normal) <= tolerance)
            & (np.abs((offset * normals).sum(axis=1)) <= tolerance)
            & (np.linalg.norm(offset, axis=1) <= reach)
        )
        if near.any():
            found.append(face)
    return found


def facet_gap(mesh: Mesh, faces: Sequence[TriFace]) -> float:
    """How far the round surface that ``faces`` stand for bulges past them (mm): 0 for flat ones. The
    gap between two round faces that fit each other is at most this, where their facets don't line up."""
    at_edge: dict[frozenset[int], list[TriFace]] = {}
    for face in faces:
        a, b, c = face.nodes[:3]
        for edge in ((a, b), (b, c), (c, a)):
            at_edge.setdefault(frozenset(edge), []).append(face)
    gap = 0.0
    for ends, pair in at_edge.items():
        if len(pair) != 2:
            continue
        turn = math.acos(max(-1.0, min(1.0, float(np.dot(pair[0].normal, pair[1].normal)))))
        if turn <= MAX_FACET_TURN:  # else a corner of the part
            length = math.dist(*(mesh.nodes[n] for n in ends))
            chord = max(2 * f.area for f in pair) / length
            gap = max(gap, chord / 2 * math.tan(turn / 4))
    return gap


def flat_elements(mesh: Mesh, faces: Sequence[TriFace]) -> set[int]:
    """The elements (their places in ``mesh.tets``) that lie flat on a smooth patch of ``faces``: two of their faces
    are in it, so all their corners are too. Tied there, such an element is stretched across next to no thickness.
    A face listed twice (by bonds whose regions overlap) counts once."""
    around: dict[int, list[TriFace]] = {}
    for face in {face.nodes: face for face in faces}.values():
        for n in face.nodes[3:]:
            around.setdefault(n, []).append(face)
    smooth = {
        n
        for n, pair in around.items()
        if len(pair) == 2 and float(np.dot(pair[0].normal, pair[1].normal)) >= math.cos(MAX_FACET_TURN)
    }
    owners: dict[int, list[int]] = {}
    for index, tet in enumerate(mesh.tets):
        for n in tet[4:]:
            if n in smooth:
                owners.setdefault(n, []).append(index)
    return {found[0] for found in owners.values() if len(found) == 1}


def nodes_on(
    mesh: Mesh, faces: Sequence[TriFace], opposite: Sequence[TriFace], region: Region | None, tolerance: float
) -> frozenset[int]:
    """The nodes of ``faces`` inside ``region`` (``None``: anywhere) that lie on one of the ``opposite`` faces, within
    ``tolerance`` (mm): not those beyond its edge."""
    return frozenset(_faces_under(mesh, faces, opposite, region, tolerance))


def tied_nodes(
    mesh: Mesh, faces: Sequence[TriFace], opposite: Sequence[TriFace], region: Region, tolerance: float
) -> tuple[TiedNode, ...]:
    """The :func:`nodes_on` the ``opposite`` faces, each moving as if a stiff arm joined it to the face it lies on:
    with the point under it, and across the gap between them as the face turns. Without the arm (as CalculiX's
    ``*TIE`` does it) a joint that turns as a whole is strained by the turn times the gap, and passes on a false
    moment."""
    under = _faces_under(mesh, faces, opposite, region, tolerance)
    return tuple(_tied(mesh, node, opposite[index]) for node, index in under.items())


def _tied(mesh: Mesh, node: int, face: TriFace) -> TiedNode:
    """The ``node`` tied to the ``face`` it lies on."""
    corners, normal = np.array([mesh.nodes[n] for n in face.nodes[:3]]), np.array(face.normal)
    offset = np.array(mesh.nodes[node]) - corners[0]
    gap = float(offset @ normal)
    # not clipped to the face: a node just beyond its edge goes on as the face does
    second, third = np.linalg.lstsq((corners[1:] - corners[0]).T, offset - gap * normal)[0].tolist()
    bary = (1 - second - third, second, third)
    weights = np.multiply.outer(shape_functions(bary), np.eye(3))  # face's node, axis of the node, axis of the face's
    if abs(gap) > MIN_ARM_MM:  # the face's normal turns by minus the slope of the displacement along it
        weights -= gap * shape_gradients(bary, corners, normal)[:, :, None] * normal
    x, y, z = (
        tuple((n, i, float(w)) for n, row in zip(face.nodes, weights[:, axis], strict=True) for i, w in enumerate(row))
        for axis in range(3)
    )
    return TiedNode(node, (x, y, z))


def _faces_under(
    mesh: Mesh, faces: Sequence[TriFace], opposite: Sequence[TriFace], region: Region | None, tolerance: float
) -> dict[int, int]:
    """The :func:`nodes_on` the ``opposite`` faces, each with the place in ``opposite`` of the face it lies on."""
    normal: dict[int, NDArray[np.float64]] = {}
    for face in faces:
        for n in face.nodes:
            normal[n] = normal.get(n, np.zeros(3)) + np.array(face.normal) * face.area
    nodes = sorted(normal)
    points = np.array([mesh.nodes[n] for n in nodes]).reshape(-1, 3)
    normals = np.array([normal[n] for n in nodes]).reshape(-1, 3)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-300)
    corners = np.array([[mesh.nodes[n] for n in f.nodes[:3]] for f in opposite]).reshape(-1, 3, 3)
    on, _ = project(points, normals, corners, np.array([f.normal for f in opposite]).reshape(-1, 3), tolerance)
    inside = on >= 0
    if region is not None:
        inside &= region.contains_points(points)
    return {nodes[i]: int(on[i]) for i in np.flatnonzero(inside)}


def bond_outline(
    mesh: Mesh, sides: Sequence[tuple[Sequence[TriFace], Sequence[TriFace]]], tolerance: float
) -> frozenset[int]:
    """The nodes on the edge of the faces that two members share. ``sides`` are each member's bonded
    faces with the whole surface of the other one. The bonded faces of a mesh reach up to an element
    past that edge where it crosses them; such nodes are on no face of the other member and don't count."""
    found: frozenset[int] = frozenset()
    for faces, opposite in sides:
        edge = patch_edge_nodes(faces)
        points = np.array([mesh.nodes[n] for n in edge]).reshape(-1, 3)
        corners = np.array([[mesh.nodes[n] for n in f.nodes[:3]] for f in opposite]).reshape(-1, 3, 3)
        if not len(points) or not len(corners):
            continue
        near = (corners.max(axis=1) >= points.min(axis=0) - tolerance) & (
            corners.min(axis=1) <= points.max(axis=0) + tolerance
        )
        close = [opposite[i] for i in np.flatnonzero(near.all(axis=1)).tolist()]
        found |= edge & nodes_on(mesh, faces, close, None, tolerance)
    return found


def size_and_wall_beside(view: Mesh, patch: Sequence[TriFace]) -> tuple[float, float]:
    """The size of a member's elements on the edge of its bonded ``patch`` (the mean edge length of the surface faces
    that touch it) and the thickness of the wall there: from the middle of each of those faces, straight through the
    part (see :data:`THIN_SHARE`). A wall thicker than the elements are large counts as infinite."""
    outline = patch_edge_nodes(patch)
    index = [i for i, face in enumerate(view.faces) if not outline.isdisjoint(face.nodes)]
    if not index:
        return 0.0, math.inf
    corners, normals = view.face_corners, view.face_normals
    beside = corners[index]
    size = float(np.linalg.norm(beside - np.roll(beside, 1, axis=1), axis=2).mean())
    low, high = beside.min(axis=(0, 1)) - size, beside.max(axis=(0, 1)) + size
    close = np.flatnonzero(((corners.max(axis=1) >= low) & (corners.min(axis=1) <= high)).all(axis=1))
    through = sorted(
        _depth(middle, -normal, corners[close], normals[close], size)
        for middle, normal in zip(beside.mean(axis=1), normals[index], strict=True)
    )
    return size, through[int(THIN_SHARE * len(through))]


def _depth(
    start: NDArray[np.float64],
    along: NDArray[np.float64],
    corners: NDArray[np.float64],
    normals: NDArray[np.float64],
    reach: float,
) -> float:
    """How far from ``start`` the line ``along`` leaves the part, through a face about square to it (infinite: not
    within ``reach``)."""
    square = normals @ along
    exits = np.flatnonzero(square >= OPPOSITE_COS)
    away = ((corners[exits, 0] - start) * normals[exits]).sum(axis=1) / square[exits]
    within = (away > 0) & (away <= reach)
    exits, away = exits[within], away[within]
    offset = start + away[:, None] * along - corners[exits, 0]
    side_1, side_2 = corners[exits, 1] - corners[exits, 0], corners[exits, 2] - corners[exits, 0]
    second = (np.cross(offset, side_2) * normals[exits]).sum(axis=1)
    third = (np.cross(side_1, offset) * normals[exits]).sum(axis=1)
    whole = (np.cross(side_1, side_2) * normals[exits]).sum(axis=1)
    inside = np.minimum(np.minimum(second, third), whole - second - third) >= -EDGE_SHARE * whole
    return float(away[inside].min()) if inside.any() else math.inf


def _mid_edges(faces: Sequence[TriFace]) -> tuple[list[int], NDArray[np.float64], NDArray[np.float64]]:
    """The mid-edge nodes of ``faces``, the area each carries (a third of its faces') and the
    outward normal there."""
    area: dict[int, float] = {}
    normal: dict[int, NDArray[np.float64]] = {}
    for face in faces:
        for n in face.nodes[3:]:
            area[n] = area.get(n, 0.0) + face.area / 3
            normal[n] = normal.get(n, np.zeros(3)) + np.array(face.normal) * face.area
    nodes = sorted(area)
    normals = np.array([normal[n] for n in nodes]).reshape(-1, 3)
    return nodes, np.array([area[n] for n in nodes]), normals / np.linalg.norm(normals, axis=1, keepdims=True)


def contact_joint(
    contact: Contact,
    label: str,
    mesh: Mesh,
    faces: Sequence[TriFace],
    opposite: Sequence[TriFace],
    first_node: int,
) -> ContactJoint:
    """The joint of ``contact`` (called ``label`` in the report) between the ``faces`` of one
    member (the finer mesh, whose nodes get the gaps) and the ``opposite`` ones of the other; its
    extra nodes are numbered from ``first_node``. All its gaps start closed."""
    nodes, areas, normals = _mid_edges(faces)
    points = np.array([mesh.nodes[n] for n in nodes]).reshape(-1, 3)
    corners = np.array([[mesh.nodes[n] for n in f.nodes[:3]] for f in opposite]).reshape(-1, 3, 3)
    on, bary = project(points, normals, corners, np.array([f.normal for f in opposite]).reshape(-1, 3))
    gaps: list[Gap] = []
    for index in np.flatnonzero((on >= 0) & contact.region.contains_points(points)):
        x, y, z = (-float(c) for c in normals[index])  # the way the gap opens: off the other member
        along_1, along_2, away = local_axes((x, y, z))
        b0, b1, b2 = (float(c) for c in bary[index])
        weights = zip(opposite[on[index]].nodes, shape_functions((b0, b1, b2)), strict=True)
        gaps.append(
            Gap(
                nodes[index],
                first_node + len(gaps),
                (away, along_1, along_2),
                tuple((n, w) for n, w in weights if abs(w) > 1e-9),
                float(areas[index]),
            )
        )
    fastened = []
    for fastening in contact.fastenings:
        held = frozenset(g.node for g in gaps if fastening.region.contains(mesh.nodes[g.node]))
        fastened.append(Fastened(fastening.name, held, fastening.pull_n_mm, fastening.slip_n_mm))
    return ContactJoint(label, tuple(gaps), frozenset(g.node for g in gaps), contact.stiffness_n_mm3, tuple(fastened))


def usable_joints(
    joints: Sequence[ContactJoint], supports: Sequence[Supports], ties: Sequence[RigidTie], bonds: Sequence[BondTie]
) -> list[ContactJoint]:
    """``joints`` without the gaps at nodes that something else already moves or holds along a
    direction the gap's equations need (a rigid body, a bond, a support, another contact): CalculiX
    can't do both. An error if that, or the mesh, leaves a contact or a fastening no gap."""
    held = applied.held_axes(supports)
    taken = set().union(*(t.nodes for t in ties), *(b.nodes for b in bonds))
    usable = []
    for joint in joints:
        sliding = joint.slip_nodes
        gaps = []
        for gap in joint.gaps:
            fixed = held.get(gap.node, (False, False, False))
            needed = range(3) if gap.node in sliding else (gap.lead,)
            if gap.node not in taken and not any(fixed[axis] for axis in needed):
                gaps.append(gap)
        nodes = frozenset(g.node for g in gaps)
        taken |= nodes
        if not gaps:
            raise applied.SpecError(
                f"contact {joint.name}: no node of its faces lies on the other member and is free of supports, "
                "rigid bodies, bonds and other contacts"
            )
        fastened = tuple(dataclasses.replace(f, nodes=f.nodes & nodes) for f in joint.fastened)
        for f in fastened:
            if not f.nodes:
                raise applied.CoarseMeshError(
                    f"contact {joint.name}: fastening {f.name}'s region holds no mid-edge node of the contact: "
                    "make it larger, or the mesh finer"
                )
        usable.append(dataclasses.replace(joint, gaps=tuple(gaps), closed=nodes, fastened=fastened))
    return usable


def map_gaps(
    coarse: Mesh, found: Sequence[ContactJoint], fine: Mesh, joints: Sequence[ContactJoint]
) -> list[ContactJoint]:
    """The contact ``found`` on the ``coarse`` mesh carried over to the same ``joints`` on the
    ``fine`` one: each gap is closed if the nearest one of the coarse mesh was."""
    mapped = []
    for before, joint in zip(found, joints, strict=True):
        closed = np.array([g.node in before.closed for g in before.gaps])
        points = np.array([coarse.nodes[g.node] for g in before.gaps])
        nodes = [
            g.node for g in joint.gaps if closed[((points - np.array(fine.nodes[g.node])) ** 2).sum(axis=1).argmin()]
        ]
        mapped.append(dataclasses.replace(joint, closed=frozenset(nodes)))
    return mapped


def fastening_forces(joint: ContactJoint, reaction: Mapping[int, Vec3]) -> dict[str, tuple[float, float]]:
    """What each fastening carries, by name: the pull across the faces (N; the force that keeps them
    from parting, 0 where they press on each other) and the force along them."""
    gaps = {g.node: g for g in joint.gaps}
    found = {}
    for f in joint.fastened:
        total = np.zeros(3)
        across = 0.0
        for n in f.nodes:
            force = reaction.get(gaps[n].gap_node, (0.0, 0.0, 0.0))
            across -= force[0]
            total += force[1] * np.array(gaps[n].axes[1]) + force[2] * np.array(gaps[n].axes[2])
        found[f.name] = (max(across, 0.0), float(np.linalg.norm(total)))
    return found
