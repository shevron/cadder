"""Tetrahedral meshing of a cleaned STL with fTetWild, cadder's mesher when gmsh fails.

Run in a subprocess (``python -m cadder.fem.tetwild REQUEST.json``) so a crash or a hang only
costs that attempt: the request names the STL, the size field and the ``.npz`` file to write the
linear tetrahedra to (``points``, ``tets``).
"""

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
from numpy.typing import NDArray

from cadder.fem.stl import read_triangles

#: How far fTetWild may move the surface, as a fraction of the bounding-box diagonal (its own
#: default; 0.14 mm on a part of 140 mm).
EPSILON = 1e-3
#: Most background-grid points per axis: the size field is sampled at least this finely, and at
#: the near size where that is coarser.
GRID_POINTS = 48


def _wrapper() -> ModuleType:
    """pytetwild's compiled extension, loaded without running the package's ``__init__``, which
    imports PyVista (an optional dependency of pytetwild that cadder does not need)."""
    spec = importlib.util.find_spec("pytetwild")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("pytetwild not found: install cadder's fem extra (uv sync --extra fem)")
    folder = Path(next(iter(spec.submodule_search_locations)))
    library = next(folder.glob("PyfTetWildWrapper*.so"), None) or next(folder.glob("PyfTetWildWrapper*.pyd"))
    loader = importlib.machinery.ExtensionFileLoader("pytetwild.PyfTetWildWrapper", str(library))
    module_spec = importlib.util.spec_from_loader(loader.name, loader)
    assert module_spec is not None
    module = importlib.util.module_from_spec(module_spec)
    loader.exec_module(module)
    return module


def background_grid(
    low: NDArray[np.float64],
    high: NDArray[np.float64],
    near: float,
    far: float,
    boxes: list[tuple[list[float], list[float]]],
    transition: float,
) -> tuple[NDArray[np.float64], NDArray[np.int32], NDArray[np.float64]]:
    """The size field as fTetWild takes it: a grid of tetrahedra (hexahedra split in six) over
    ``low``-``high`` with the edge length at each point: ``near`` in the boxes, rising linearly to
    ``far`` over ``transition`` around them (as gmsh's Box field does)."""
    spacing = max(near, float((high - low).max()) / (GRID_POINTS - 1))
    counts = np.maximum(2, np.ceil((high - low) / spacing).astype(int) + 1)
    axes = [np.linspace(low[i], high[i], counts[i]) for i in range(3)]
    points = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    distance = np.full(len(points), np.inf)
    for box_low, box_high in boxes:
        outside = np.maximum(np.maximum(np.array(box_low) - points, points - np.array(box_high)), 0)
        distance = np.minimum(distance, np.linalg.norm(outside, axis=1))
    if transition > 0:
        values = near + (far - near) * np.clip(distance / transition, 0, 1)
    else:
        values = np.where(distance <= 0, near, far)
    index = np.arange(len(points)).reshape(tuple(counts))
    corners = [
        index[i : counts[0] - 1 + i, j : counts[1] - 1 + j, k : counts[2] - 1 + k].ravel()
        for i, j, k in ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))
    ]
    six = ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6))
    tets = np.concatenate([np.stack([corners[c] for c in tet], axis=1) for tet in six]).astype(np.int32)
    return points, tets, values.astype(np.float64)


def tetrahedralize(request: dict[str, Any]) -> tuple[NDArray[np.float64], NDArray[np.int32]]:
    """Linear tetrahedra filling the request's STL, sized by its size field."""
    points, triangles = read_triangles(Path(request["stl"]))
    near, far = float(request["near"]), float(request["far"])
    boxes = request["boxes"]
    grid: tuple[NDArray[np.float64], NDArray[np.int32], NDArray[np.float64]]
    if boxes:
        grid = background_grid(
            points.min(axis=0) - far, points.max(axis=0) + far, near, far, boxes, float(request["transition"])
        )
    else:
        grid = np.empty((0, 3)), np.empty((0, 4), dtype=np.int32), np.empty(0)
    nodes, tets = _wrapper().tetrahedralize_mesh(
        points,
        triangles.astype(np.uint32),
        True,  # optimize
        False,  # skip_simplify
        0.05,  # edge_length_r (unused: edge_length_abs is given)
        far,  # edge_length_abs
        EPSILON,
        10.0,  # stop_energy
        False,  # coarsen
        int(request.get("threads", 0)),
        80,  # num_opt_iter
        6,  # loglevel: off
        True,  # quiet
        False,  # vtk_ordering
        False,  # disable_filtering
        *grid,
    )
    return np.asarray(nodes, dtype=np.float64), np.asarray(tets, dtype=np.int32)


def main(arguments: list[str]) -> None:
    """Mesh the STL of the request file given and write the ``.npz`` it names."""
    request = json.loads(Path(arguments[0]).read_text())
    nodes, tets = tetrahedralize(request)
    np.savez(request["out"], points=nodes, tets=tets)


if __name__ == "__main__":
    main(sys.argv[1:])
