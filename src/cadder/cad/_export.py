"""Writing solids to files: STL, STEP and OpenCASCADE's BREP."""

from pathlib import Path

import numpy as np
from OCP.BRepTools import BRepTools

from cadder.cad._occt import Solid, _closed_mesh
from cadder.cad._occt_step import write_step
from cadder.cad._step import StepNode


def export_step(root: StepNode, path: str) -> None:
    """Write a tree of parts and assemblies as STEP (names, face colors, placements, shared shapes)."""
    write_step(root, path)


def export(solid: Solid, path: str) -> None:
    """Write ``solid`` to ``path``: an ASCII STL (``.stl``), a STEP file (``.step``, ``.stp``) or
    OpenCASCADE's own BREP file (``.brep``: the exact solid, without colors)."""
    suffix = Path(path).suffix.lower()
    if suffix == ".brep":
        BRepTools.Write_s(solid.baked().shape.wrapped, str(path))
        return
    if suffix in (".step", ".stp"):
        export_step(StepNode(Path(path).stem, solid), path)
        return
    if suffix != ".stl":
        raise ValueError(f"the OCCT backend exports .stl, .step and .brep, not {suffix or path}")
    # a B-rep is written as OpenCASCADE triangulates it (manifold3d, which carries the mesh of a moved
    # one, may flip diagonals)
    points, triangles, _ = _closed_mesh(solid.shape) if solid._make is None else solid.body().arrays()
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    normals = normals / np.where(lengths > 0, lengths, 1)[:, None]
    lines = ["solid part"]
    for normal, triangle in zip(normals, corners, strict=True):
        lines.append("facet normal {:.9e} {:.9e} {:.9e}\n outer loop".format(*normal))
        lines += ["  vertex {:.9e} {:.9e} {:.9e}".format(*corner) for corner in triangle]
        lines.append(" endloop\nendfacet")
    lines.append("endsolid part")
    Path(path).write_text("\n".join(lines) + "\n")
