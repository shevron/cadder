"""Exporting a part's geometry for the FEM mesher."""

import math
import os
import subprocess
import sys
from pathlib import Path

#: Facet count for the part's STL: coarse holes keep the mesher fast.
FEM_FACETS = 20


def export_part_stl(name: str, dest: Path, project: str) -> None:
    """Export the part ``name`` in its analysis frame with coarse facets: a subprocess, because the
    facet count is read when the geometry modules are imported. ``project`` is the project's spec."""
    if not project:
        raise RuntimeError(f"STL export of {name}: no project spec to export it from")
    # facets per circle: the tessellation's two tolerances
    facets = {"CADDER_MESH_ANGLE": str(math.tau / FEM_FACETS), "CADDER_MESH_TOL": "0.1"}
    env = {**os.environ, **facets}
    cmd = [sys.executable, "-m", "cadder", "--project", project, "part", name]
    result = subprocess.run(
        [*cmd, "--stl", str(dest)],
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0 or not dest.is_file():
        raise RuntimeError(f"STL export of {name} failed: {result.stderr.strip()[-300:]}")
