"""The memory estimate of a CalculiX run (:mod:`cadder.fem.memory`): it follows the shape of the mesh."""

import itertools

import numpy as np
import pytest

from cadder.fem.ccx import BondTie, TiedNode
from cadder.fem.memory import MARGIN_GB, factor_pairs, solve_memory_gb
from cadder.fem.mesh import Mesh

#: The six tetrahedra a cube is split into, by the corners (x, y, z: 0 or 1) on the way from one corner to the other.
CUBE_TETS = [
    [tuple(int(axis in path[:step]) for axis in range(3)) for step in range(4)]
    for path in itertools.permutations(range(3))
]


def block_mesh(*cells: int) -> Mesh:
    """A block of ``cells`` cubes of 1 mm along each axis, meshed with quadratic tetrahedra."""
    numbers: dict[tuple[float, ...], int] = {}
    tets: list[tuple[int, ...]] = []
    for cell in itertools.product(*map(range, cells)):
        for tet in CUBE_TETS:
            corners = [tuple(float(c + step) for c, step in zip(cell, corner, strict=True)) for corner in tet]
            edges = [(0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3)]
            middles = [tuple((a + b) / 2 for a, b in zip(corners[i], corners[j], strict=True)) for i, j in edges]
            tets.append(tuple(numbers.setdefault(p, len(numbers) + 1) for p in [*corners, *middles]))
    return Mesh({n: (p[0], p[1], p[2]) for p, n in numbers.items()}, tets, [], 1.0)


def pairs(mesh: Mesh) -> float:
    """The size of the factor of ``mesh``."""
    centers = np.array([[mesh.nodes[n] for n in tet[:4]] for tet in mesh.tets]).mean(axis=1)
    return factor_pairs(centers, mesh.tets)


def test_a_solid_block_takes_more_memory_than_a_long_bar_of_as_many_nodes():
    block, bar = block_mesh(12, 12, 12), block_mesh(432, 2, 2)
    assert len(bar.nodes) > len(block.nodes)
    assert pairs(block) > 2 * pairs(bar)
    assert solve_memory_gb(block) > solve_memory_gb(bar) > MARGIN_GB


def test_the_factor_grows_faster_than_a_block_and_in_step_with_a_bar():
    assert pairs(block_mesh(80, 4, 4)) == pytest.approx(2 * pairs(block_mesh(40, 4, 4)), rel=0.15)
    assert pairs(block_mesh(12, 12, 12)) > 8 * 1.3 * pairs(block_mesh(6, 6, 6))  # eight times the elements


def test_separate_bodies_add_up():
    one = np.array(block_mesh(6, 6, 6).tets)
    centers = np.random.default_rng(1).random((len(one), 3))
    both = factor_pairs(np.concatenate([centers, centers + 10]), np.concatenate([one, one + one.max()]))
    assert both == pytest.approx(2 * factor_pairs(centers, one))


def test_a_bond_takes_memory():
    mesh = block_mesh(6, 6, 12)
    lower = [i for i, tet in enumerate(mesh.tets) if all(mesh.nodes[n][2] <= 6 for n in tet)]
    # the upper half as a body of its own, on the lower one
    shift = max(mesh.nodes)
    tets = [tet if i in set(lower) else tuple(n + shift for n in tet) for i, tet in enumerate(mesh.tets)]
    points = {**mesh.nodes, **{n + shift: p for n, p in mesh.nodes.items()}}
    halves = Mesh({n: points[n] for tet in tets for n in tet}, tets, [], 1.0)
    top = [[n for n in tets[i] if mesh.nodes[n][2] == 6] for i in lower]
    face_at = {n: face for face in top if len(face) == 6 for n in face}
    tied = tuple(
        TiedNode(n + shift, tuple(tuple((m, axis, 1 / 6) for m in face) for axis in range(3)))
        for n, face in face_at.items()
    )
    apart, bonded = solve_memory_gb(halves), solve_memory_gb(halves, [BondTie("halves", tied)])
    assert apart < bonded < 2 * solve_memory_gb(mesh)


def test_the_numbering_of_the_nodes_does_not_matter():
    mesh = block_mesh(6, 5, 4)
    tets = [tuple(7 * n + 100 for n in tet) for tet in mesh.tets]
    renumbered = Mesh({7 * n + 100: p for n, p in mesh.nodes.items()}, tets, [], 1.0)
    assert solve_memory_gb(renumbered) == solve_memory_gb(mesh)
