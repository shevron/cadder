"""Judging results: failure index of the material, displacement limits and verdicts."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from numpy.typing import NDArray

from cadder.fem.ccx import Tensor, local_axes
from cadder.fem.mesh import Mesh
from cadder.types import Vec3

#: Share of a limit used at which a passing result is still called marginal.
MARGINAL_FROM = 0.85


class Status(StrEnum):
    """Outcome of one criterion or of a whole check, worst last."""

    PASS = "PASS"
    MARGINAL = "MARGINAL"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"


def status_for(utilization: float) -> Status:
    """PASS up to :data:`MARGINAL_FROM` of the limit, MARGINAL up to the limit, FAIL beyond."""
    if utilization > 1:
        return Status.FAIL
    return Status.MARGINAL if utilization > MARGINAL_FROM else Status.PASS


def worst(statuses: Sequence[Status]) -> Status:
    """The most serious status (INCONCLUSIVE, then FAIL, MARGINAL, PASS)."""
    order = [Status.PASS, Status.MARGINAL, Status.FAIL, Status.INCONCLUSIVE]
    return max(statuses, key=order.index, default=Status.PASS)


@dataclass(frozen=True)
class Strengths:
    """Allowable stresses (MPa) of the real part, before the safety factor (see
    :class:`~cadder.materials.Material` for the axial and transverse directions)."""

    axial: float  #: tension along the material axis (across a print's layers)
    transverse: float  #: across the axis, in tension (and compression unless given below)
    shear: float  #: in planes that contain the axis (between a print's layers)
    #: judge by the von Mises stress over ``transverse`` (an isotropic material) instead
    isotropic: bool = False
    transverse_compression: float | None = None  #: across the axis in compression
    #: bending along the axis: the stress along it beyond its section's mean tension
    bending: float | None = None

    @property
    def compression(self) -> float:
        """Allowable compression across the axis."""
        return self.transverse if self.transverse_compression is None else self.transverse_compression

    def across(self, principal: float) -> float:
        """The allowable of a principal stress across the axis (by its sign)."""
        return self.compression if principal < 0 else self.transverse


#: Failure modes, by the index :func:`failure_indices` gives them
MODES = ("transverse", "axial", "von Mises")


def to_local(stresses: NDArray[np.float64], axis: Vec3) -> NDArray[np.float64]:
    """Stress tensors (rows ``xx, yy, zz, xy, yz, zx``) as 3 × 3 matrices in material axes (1, 2 in
    the transverse plane, 3 along the material axis)."""
    axes = np.array(local_axes(axis))
    xx, yy, zz, xy, yz, zx = np.asarray(stresses, dtype=float).T
    matrices = np.stack([np.stack([xx, xy, zx], -1), np.stack([xy, yy, yz], -1), np.stack([zx, yz, zz], -1)], -2)
    local: NDArray[np.float64] = np.einsum("ia,nab,jb->nij", axes, matrices, axes)
    return local


def von_mises(stresses: NDArray[np.float64]) -> NDArray[np.float64]:
    """The von Mises stress of every row ``xx, yy, zz, xy, yz, zx``."""
    xx, yy, zz, xy, yz, zx = np.asarray(stresses, dtype=float).T
    normal = (xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2
    result: NDArray[np.float64] = np.sqrt(normal / 2 + 3 * (xy**2 + yz**2 + zx**2))
    return result


def section_means(mesh: Mesh, stresses: Mapping[int, Tensor], axis: Vec3) -> NDArray[np.float64]:
    """For every node of ``stresses`` (in its order), the mean stress along the axis over the
    part's cross-section through it: the elements are cut into slices across the axis, one
    element size thick, and each slice's stress is averaged by volume. For a member along the
    axis (a beam, a board, a plate) that is its tension or compression; the rest is bending."""
    unit = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    order = {n: i for i, n in enumerate(stresses)}
    along = to_local(np.array(list(stresses.values())), axis)[:, 2, 2]
    positions = np.array([mesh.nodes[n] for n in stresses])
    tets = np.array([[order[n] for n in tet] for tet in mesh.tets])
    corners = positions[tets[:, :4]]
    volumes = np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6
    width = max(mesh.size, 1e-6)
    tet_slice = np.floor(corners.mean(axis=1) @ unit / width).astype(np.int64)
    node_slice = np.floor(positions @ unit / width).astype(np.int64)
    low = min(int(tet_slice.min()), int(node_slice.min()))
    count = max(int(tet_slice.max()), int(node_slice.max())) - low + 1
    volume = np.bincount(tet_slice - low, volumes, count)
    weighted = np.bincount(tet_slice - low, volumes * along[tets].mean(axis=1), count)
    means = np.divide(weighted, volume, out=np.zeros(count), where=volume > 0)
    # a node beyond the last slice with elements (an end face) is taken as all tension
    result: NDArray[np.float64] = np.where(volume[node_slice - low] > 0, means[node_slice - low], along)
    return result


def failure_indices(
    stresses: NDArray[np.float64],
    axis: Vec3,
    allow: Strengths,
    section_mean: NDArray[np.float64] | None = None,
) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Failure index of every stress row (1 = at the allowable), and the mode that governs it (an
    index into :data:`MODES`).

    Modes: ``transverse`` (the principal stresses in the transverse plane, tension over the
    transverse strength and compression over the transverse compression strength) and ``axial``
    (tension along the axis and shear in planes that contain it, combined quadratically: a
    print's delamination); an isotropic material has one, ``von Mises``.

    With a bending strength and the stress's ``section_mean`` along the axis (see
    :func:`section_means`), tension along the axis is the section's mean tension over the axial
    strength plus the rest over the bending strength (EN 1995's tension and bending).
    """
    if allow.isotropic:
        return von_mises(stresses) / allow.transverse, np.full(len(stresses), MODES.index("von Mises"))
    local_stress = to_local(stresses, axis)
    mean = (local_stress[:, 0, 0] + local_stress[:, 1, 1]) / 2
    radius = np.hypot((local_stress[:, 0, 0] - local_stress[:, 1, 1]) / 2, local_stress[:, 0, 1])
    tension_across = np.maximum(mean + radius, 0.0) / allow.transverse
    compression_across = np.maximum(radius - mean, 0.0) / allow.compression
    transverse = np.maximum(tension_across, compression_across)
    along = local_stress[:, 2, 2]
    if allow.bending is None or section_mean is None:
        tension = np.maximum(along, 0.0) / allow.axial
    else:
        mean_tension = np.maximum(section_mean, 0.0)
        bent = np.maximum(along - mean_tension, 0.0)
        tension = np.where(along > 0, np.minimum(along, mean_tension) / allow.axial + bent / allow.bending, 0.0)
    shear = np.hypot(local_stress[:, 0, 2], local_stress[:, 1, 2]) / allow.shear
    axial = np.hypot(tension, shear)
    modes = np.where(transverse >= axial, MODES.index("transverse"), MODES.index("axial"))
    return np.maximum(transverse, axial), modes.astype(np.int64)


def failure_index(stress: Tensor, axis: Vec3, allow: Strengths) -> tuple[float, str]:
    """Failure index of one stress state and the mode that governs it (see :func:`failure_indices`)."""
    values, modes = failure_indices(np.array([stress]), axis, allow)
    return float(values[0]), MODES[int(modes[0])]


def stress_components(stress: Tensor, axis: Vec3) -> tuple[float, float, float, float]:
    """Transverse principal stress of largest magnitude, stress along the axis (signed), shear in
    planes that contain the axis, and the von Mises stress, all in MPa."""
    local_stress = to_local(np.array([stress]), axis)[0]
    mean = (local_stress[0][0] + local_stress[1][1]) / 2
    radius = math.hypot((local_stress[0][0] - local_stress[1][1]) / 2, local_stress[0][1])
    principal = mean + radius if abs(mean + radius) >= abs(mean - radius) else mean - radius
    shear = math.hypot(local_stress[0][2], local_stress[1][2])
    return float(principal), float(local_stress[2][2]), shear, float(von_mises(np.array([stress]))[0])


@dataclass(frozen=True)
class StressResult:
    """Peak failure index of a load case, with and without the singular spots."""

    peak: float  #: over all nodes
    peak_node: int
    peak_mode: str
    robust: float  #: excluding nodes near the edges of loaded and supported patches
    robust_node: int
    robust_mode: str
    #: the mean stress along the axis over the section through the robust peak (with a bending
    #: strength)
    robust_section_mean: float | None = None


def stress_result(
    mesh: Mesh,
    stresses: Mapping[int, Tensor],
    axis: Vec3,
    allow: Strengths,
    excluded: set[int],
) -> StressResult:
    """Failure index over all nodes, and over the nodes away from loads and supports."""
    nodes = np.fromiter(stresses, dtype=np.int64, count=len(stresses))
    means = section_means(mesh, stresses, axis) if allow.bending is not None else None
    values, modes = failure_indices(np.array(list(stresses.values())), axis, allow, means)
    peak = int(np.argmax(values))
    kept = ~np.isin(nodes, np.fromiter(excluded, dtype=np.int64, count=len(excluded)))
    robust = int(np.flatnonzero(kept)[np.argmax(values[kept])]) if kept.any() else peak
    return StressResult(
        float(values[peak]),
        int(nodes[peak]),
        MODES[int(modes[peak])],
        float(values[robust]),
        int(nodes[robust]),
        MODES[int(modes[robust])],
        None if means is None else float(means[robust]),
    )


def near_nodes(mesh: Mesh, seeds: set[int], radius: float) -> set[int]:
    """Nodes within ``radius`` of any seed node (spatial hash, so it stays fast)."""
    cell = max(radius, 1e-6)
    grid: dict[tuple[int, int, int], list[Vec3]] = {}
    for node in seeds:
        position = mesh.nodes[node]
        grid.setdefault((int(position[0] // cell), int(position[1] // cell), int(position[2] // cell)), []).append(
            position
        )
    found: set[int] = set()
    for node, position in mesh.nodes.items():
        cx, cy, cz = int(position[0] // cell), int(position[1] // cell), int(position[2] // cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for other in grid.get((cx + dx, cy + dy, cz + dz), ()):
                        if (position[0] - other[0]) ** 2 + (position[1] - other[1]) ** 2 + (
                            position[2] - other[2]
                        ) ** 2 <= radius**2:
                            found.add(node)
    return found


def displacement_value(
    displacement: dict[int, Vec3], nodes: Sequence[int], direction: Vec3 | None
) -> tuple[float, int]:
    """Largest displacement (magnitude, or absolute component along ``direction``) and its node."""
    unit = None
    if direction is not None:
        length = math.sqrt(sum(c * c for c in direction))
        unit = tuple(c / length for c in direction)
    best = (-1.0, nodes[0])
    for n in nodes:
        moved = displacement[n]
        value = (
            math.sqrt(sum(c * c for c in moved)) if unit is None else abs(sum(moved[i] * unit[i] for i in range(3)))
        )
        if value > best[0]:
            best = (value, n)
    return best
