"""How much memory CalculiX's direct solver takes on a mesh, estimated from the mesh's shape (C14).

SPOOLES factors the stiffness matrix by nested dissection: it cuts the mesh in two, sets the nodes on the cut aside,
and goes on with each half. The factor holds a dense block for each cut, so the memory follows the size of the cuts,
not only the number of nodes: a long tube has small ones, and a solid block takes several times the memory of a tube
with as many nodes. Joints add to it: a tied node's elements are joined to the nodes of the other member that it
follows. The estimate makes such cuts and adds up the blocks, without factoring anything."""

from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from cadder.fem.ccx import BondTie, ContactJoint
from cadder.fem.mesh import TET_FACES, Mesh

#: SPOOLES's factor over the one worked out here: its cuts are not as good (0.94 to 1.25 in 13 measured runs).
SOLVER_FACTOR = 1.15
#: The safety margin: a share of the whole, and GB on top (they matter for small meshes).
MARGIN_SHARE, MARGIN_GB = 0.1, 0.2
#: Memory (GB) per node outside the factor: the matrix, the mesh and the results.
NODE_GB = 1.5e-6
#: Elements in a piece that is not cut further.
SMALLEST_PIECE = 64
#: The least share of a piece's elements on either side of its cut.
SMALLEST_SIDE = 0.2
#: How much a cut off the middle counts as larger: ``1 + CUT_PENALTY · (share - 0.5)²``.
CUT_PENALTY = 4.0
#: Bytes of the factor for a pair of nodes: 3 × 3 numbers of 8 bytes.
PAIR_BYTES = 72


def solve_memory_gb(mesh: Mesh, bonds: Sequence[BondTie] = (), joints: Sequence[ContactJoint] = ()) -> float:
    """Memory (GB) one CalculiX run on ``mesh``, its members tied by ``bonds`` and pressing on each other at
    ``joints``, is estimated to take, with a safety margin (:data:`MARGIN_SHARE`, :data:`MARGIN_GB`)."""
    corners = np.array([[mesh.nodes[n] for n in tet[:4]] for tet in mesh.tets])
    links = {gap.node: [n for n, _ in gap.opposite] for joint in joints for gap in joint.gaps}
    for bond in bonds:
        links |= _bond_links(mesh, bond)
    factor_gb = PAIR_BYTES * factor_pairs(corners.mean(axis=1), mesh.tets, links) / 2**30
    return (1 + MARGIN_SHARE) * SOLVER_FACTOR * (factor_gb + NODE_GB * len(mesh.nodes)) + MARGIN_GB


def _bond_links(mesh: Mesh, bond: BondTie) -> dict[int, list[int]]:
    """The nodes that each tied node of ``bond`` follows: those of the face with the nearest center."""
    if not bond.nodes or not bond.faces:
        return {}
    faces = []
    for element, number in bond.faces:
        tet = mesh.tets[element - 1]
        a, b, c = TET_FACES[number - 1]
        faces.append([tet[i] for i in (a, b, c, _middle(a, b), _middle(b, c), _middle(c, a))])
    centers = np.array([[mesh.nodes[n] for n in face[:3]] for face in faces]).mean(axis=1)
    return {n: faces[int(((centers - mesh.nodes[n]) ** 2).sum(axis=1).argmin())] for n in bond.nodes}


def _middle(one: int, other: int) -> int:
    """The place in a C3D10 element of the node between two of its corners."""
    return {(0, 1): 4, (1, 2): 5, (0, 2): 6, (0, 3): 7, (1, 3): 8, (2, 3): 9}[min(one, other), max(one, other)]


def factor_pairs(
    centers: NDArray[np.float64],
    elements: Sequence[Sequence[int]] | NDArray[np.int64],
    links: Mapping[int, Sequence[int]] | None = None,
) -> float:
    """How many pairs of nodes the factor of a mesh holds, from each element's center and nodes. ``links``: the
    nodes that a tied node follows. The solver replaces it by them, so its elements are joined to them."""
    tets = np.asarray(elements, dtype=np.int64)
    owner = np.repeat(np.arange(len(tets)), tets.shape[1])
    linked_owner, linked = _linked(tets, links or {})
    used, node = np.unique(np.concatenate([tets.ravel(), linked]), return_inverse=True)
    # an element and a node on it, in pairs; to choose the cuts, its corners will do
    decides = np.concatenate([np.tile(np.arange(tets.shape[1]) < 4, len(tets)), np.ones(len(linked), dtype=bool)])
    element = np.concatenate([owner, linked_owner])
    ranks = np.argsort(np.argsort(centers, axis=0), axis=0)
    piece = np.zeros(len(tets), dtype=np.int64)  # the piece each element is in
    eliminated = np.zeros(len(used), dtype=bool)  # nodes on the cuts made so far
    pairs = 0.0
    while len(piece):
        count = int(piece.max()) + 1
        cut = np.bincount(piece, minlength=count) > SMALLEST_PIECE
        piece_of = np.zeros(len(used), dtype=np.int64)
        piece_of[node] = piece[element]
        far = _far_side(element[decides], node[decides], ranks, piece, piece_of, eliminated) & cut[piece]

        # a piece's block: the nodes on its cut (all that are left, if it isn't cut) with each other and with
        # the nodes of earlier cuts on it
        near_nodes, far_nodes = np.zeros((2, len(used)), dtype=bool)
        beyond = far[element]
        near_nodes[node[~beyond]] = True
        far_nodes[node[beyond]] = True
        on_cut = ~eliminated & np.where(cut[piece_of], near_nodes & far_nodes, near_nodes)
        earlier = eliminated[node]
        edge = np.unique(node[earlier] * count + piece[element[earlier]]) % count
        own = np.bincount(piece_of[on_cut], minlength=count).astype(float)
        pairs += float((own * (own / 2 + np.bincount(edge, minlength=count))).sum())

        eliminated |= on_cut
        kept = cut[piece]
        in_kept = kept[element]
        element, node, decides = (np.cumsum(kept) - 1)[element[in_kept]], node[in_kept], decides[in_kept]
        ranks = ranks[kept]
        piece = np.unique(2 * piece[kept] + far[kept], return_inverse=True)[1]
    return pairs


def _linked(
    tets: NDArray[np.int64], links: Mapping[int, Sequence[int]]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """The elements with a tied node, each with every node that one follows, in pairs."""
    tied = np.isin(tets, np.fromiter(links, dtype=np.int64, count=len(links)))
    found = [(element, other) for element, slot in np.argwhere(tied) for other in links[int(tets[element, slot])]]
    pairs = np.array(found, dtype=np.int64).reshape(-1, 2)
    return pairs[:, 0], pairs[:, 1]


def _far_side(
    element: NDArray[np.int64],
    node: NDArray[np.int64],
    ranks: NDArray[np.int64],
    piece: NDArray[np.int64],
    piece_of: NDArray[np.int64],
    eliminated: NDArray[np.bool_],
) -> NDArray[np.bool_]:
    """Which elements are beyond the cut of their piece: the cut, across one of the axes, with the fewest nodes."""
    total = len(piece)
    sizes = np.bincount(piece)
    starts = np.cumsum(sizes) - sizes
    fewest = np.full(len(sizes), np.inf)
    far = np.zeros(total, dtype=bool)
    for axis in range(3):
        order = np.argsort(piece * (int(ranks.max()) + 1) + ranks[:, axis])
        inside = np.arange(total) - starts[piece[order]]  # places along the axis, in each piece
        place = np.empty(total, dtype=np.int64)
        place[order] = np.arange(total)
        # the nodes on a cut before each place: those with elements on both sides of it
        first, last = np.full(len(eliminated), total), np.full(len(eliminated), -1)
        np.minimum.at(first, node, place[element])
        np.maximum.at(last, node, place[element])
        crossing = ~eliminated & (last > first)
        begin = np.bincount(first[crossing] + 1, minlength=total + 1)
        end = np.bincount(last[crossing] + 1, minlength=total + 1)
        share = inside / sizes[piece[order]]
        cost = np.cumsum(begin - end)[:-1] * (1 + CUT_PENALTY * (share - 0.5) ** 2)
        cost[(inside == 0) | (share < SMALLEST_SIDE) | (share > 1 - SMALLEST_SIDE)] = np.inf
        cheapest = np.minimum.reduceat(cost, starts)
        here = np.flatnonzero(cost == cheapest[piece[order]])
        at = np.full(len(sizes), total)
        np.minimum.at(at, piece[order[here]], here)
        better = cheapest < fewest
        fewest = np.where(better, cheapest, fewest)
        far = np.where(better[piece], place >= at[piece], far)
    return far
