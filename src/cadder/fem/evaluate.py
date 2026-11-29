"""Judging results: failure index of printed material, displacement limits and verdicts."""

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
    """Allowable stresses (MPa) of the real part, before the safety factor."""

    in_plane: float
    build: float  #: across the layers
    shear_build: float  #: shear between layers (ASSUMED equal to ``build``)


def to_local(stresses: NDArray[np.float64], build: Vec3) -> NDArray[np.float64]:
    """Stress tensors (rows ``xx, yy, zz, xy, yz, zx``) as 3 × 3 matrices in material axes (1, 2 in
    the layer plane, 3 along the build)."""
    axes = np.array(local_axes(build))
    xx, yy, zz, xy, yz, zx = np.asarray(stresses, dtype=float).T
    matrices = np.stack([np.stack([xx, xy, zx], -1), np.stack([xy, yy, yz], -1), np.stack([zx, yz, zz], -1)], -2)
    local: NDArray[np.float64] = np.einsum("ia,nab,jb->nij", axes, matrices, axes)
    return local


def failure_indices(
    stresses: NDArray[np.float64], build: Vec3, allow: Strengths
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """Failure index of every stress row (1 = at the allowable), and whether the in-plane mode
    governs it (else the interlayer mode).

    Modes: ``in-plane`` (largest in-plane principal stress, tension or compression, over the
    in-plane strength) and ``interlayer`` (tension across the layers and shear between them,
    combined quadratically).
    """
    local_stress = to_local(stresses, build)
    mean = (local_stress[:, 0, 0] + local_stress[:, 1, 1]) / 2
    radius = np.hypot((local_stress[:, 0, 0] - local_stress[:, 1, 1]) / 2, local_stress[:, 0, 1])
    in_plane = (np.abs(mean) + radius) / allow.in_plane
    tension = np.maximum(local_stress[:, 2, 2], 0.0) / allow.build
    shear = np.hypot(local_stress[:, 0, 2], local_stress[:, 1, 2]) / allow.shear_build
    interlayer = np.hypot(tension, shear)
    governs_in_plane = in_plane >= interlayer
    return np.where(governs_in_plane, in_plane, interlayer), governs_in_plane


def _mode(governs_in_plane: bool) -> str:
    """Name of the governing failure mode."""
    return "in-plane" if governs_in_plane else "interlayer"


def failure_index(stress: Tensor, build: Vec3, allow: Strengths) -> tuple[float, str]:
    """Failure index of one stress state and the mode that governs it (see :func:`failure_indices`)."""
    values, in_plane = failure_indices(np.array([stress]), build, allow)
    return float(values[0]), _mode(bool(in_plane[0]))


def stress_components(stress: Tensor, build: Vec3) -> tuple[float, float, float]:
    """In-plane principal stress of largest magnitude, stress across the layers (signed) and
    shear between the layers, all in MPa."""
    local_stress = to_local(np.array([stress]), build)[0]
    mean = (local_stress[0][0] + local_stress[1][1]) / 2
    radius = math.hypot((local_stress[0][0] - local_stress[1][1]) / 2, local_stress[0][1])
    principal = mean + radius if abs(mean + radius) >= abs(mean - radius) else mean - radius
    return float(principal), float(local_stress[2][2]), math.hypot(local_stress[0][2], local_stress[1][2])


@dataclass(frozen=True)
class StressResult:
    """Peak failure index of a load case, with and without the singular spots."""

    peak: float  #: over all nodes
    peak_node: int
    peak_mode: str
    robust: float  #: excluding nodes near the edges of loaded and supported patches
    robust_node: int
    robust_mode: str


def stress_result(
    mesh: Mesh,
    stresses: Mapping[int, Tensor],
    build: Vec3,
    allow: Strengths,
    excluded: set[int],
) -> StressResult:
    """Failure index over all nodes, and over the nodes away from loads and supports."""
    nodes = np.fromiter(stresses, dtype=np.int64, count=len(stresses))
    values, in_plane = failure_indices(np.array(list(stresses.values())), build, allow)
    peak = int(np.argmax(values))
    kept = ~np.isin(nodes, np.fromiter(excluded, dtype=np.int64, count=len(excluded)))
    robust = int(np.flatnonzero(kept)[np.argmax(values[kept])]) if kept.any() else peak
    return StressResult(
        float(values[peak]),
        int(nodes[peak]),
        _mode(bool(in_plane[peak])),
        float(values[robust]),
        int(nodes[robust]),
        _mode(bool(in_plane[robust])),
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
