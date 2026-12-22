"""Export a :class:`~cadder.freecad.model.FreeCadAssembly`: STLs and a manifest for the builder.

Writes ``<out>/<name>/stl/*.stl`` and ``<out>/<name>/manifest.json``. Components that are the
same shape in another place or orientation (wheels, motors, shaft supports...) share one STL:
each component's entry gets the placement (a ``rotation`` matrix about the bounding-box
``center``) that takes the shared mesh to its place. Only proper rotations that map the axes
onto themselves are tried (mirror images are different shapes). A component with its own
``placement`` (one derived from an assembly model) needs no search: the components with the
same ``shape`` share its mesh in the part's own frame, and its entry has the ``placement``.

By default the shapes are exact: one BREP file per shared shape in ``brep/`` (in the shape's own
frame) and every component's entry has the ``placement`` that takes it to its place (a congruent
component's included: the found rotation about the centers, as a placement). With ``brep=False``
they are STL meshes in ``stl/``, as described above.

The manifest (``version`` 3)::

    {"version", "name", "label", "description", "output": "<out>/<name>.FCStd",
     "components": [{"name", "label", "body", "color", "transparency", "brep" | "stl",
                     "center", "rotation" | "placement"}],
     "bodies": [{"name", "root", "grounded"}],
     "joints": [{"kind", "a", "b", "origin", "direction", "label", "limits"}],
     "metadata": {...}}

``placement``: 12 numbers, the rows of the 3×4 rotation and translation that put the shape (in
its own frame) in the assembly; otherwise ``rotation`` (9 integers) about ``center`` puts the
mesh (centered on its bounding box) in place.
"""

import itertools
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import asdict
from functools import reduce
from pathlib import Path
from typing import Any

import numpy as np

from cadder.cad import Solid, export
from cadder.freecad.model import Component, FreeCadAssembly
from cadder.tools import find_tool

Rotation = tuple[tuple[int, ...], ...]

MANIFEST_VERSION = 3


def _rotations() -> list[Rotation]:
    """The 24 proper rotations that map the axes onto themselves (as integer matrices)."""
    found = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            rows = tuple(tuple(signs[r] if perm[r] == c else 0 for c in range(3)) for r in range(3))
            det = (
                rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
                - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
                + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0])
            )
            if det == 1:
                found.append(rows)
    return found


_ROTATIONS = _rotations()
_IDENTITY = _ROTATIONS[[r == ((1, 0, 0), (0, 1, 0), (0, 0, 1)) for r in _ROTATIONS].index(True)]
_TOL = 0.02  #: mm; two points closer than this are the same vertex


class _Shape:
    """Vertex cloud of an STL, centered on its bounding box."""

    def __init__(self, points: list[tuple[float, float, float]], facets: int) -> None:
        self.facets = facets
        low = [min(p[k] for p in points) for k in range(3)]
        high = [max(p[k] for p in points) for k in range(3)]
        self.center = tuple((a + b) / 2 for a, b in zip(low, high, strict=True))
        self.extents = tuple(round(b - a, 2) for a, b in zip(low, high, strict=True))
        self.points = [(p[0] - self.center[0], p[1] - self.center[1], p[2] - self.center[2]) for p in points]
        self.signature = (len(points), facets, tuple(sorted(self.extents)))

    @classmethod
    def read(cls, path: Path) -> _Shape:
        """Parse an ASCII STL."""
        vertices = [
            tuple(float(v) for v in line.split()[1:4])
            for line in path.read_text().splitlines()
            if line.lstrip().startswith("vertex")
        ]
        unique = list({(round(x, 3), round(y, 3), round(z, 3)) for x, y, z in vertices})
        return cls(unique, len(vertices) // 3)

    def maps_to(self, other: _Shape, rotation: Rotation) -> bool:
        """Whether ``other`` is this shape, rotated about the centers, point for point."""
        cell = 4 * _TOL
        grid: dict[tuple[int, int, int], list[tuple[float, float, float]]] = {}
        for p in other.points:
            grid.setdefault((round(p[0] / cell), round(p[1] / cell), round(p[2] / cell)), []).append(p)
        for x, y, z in self.points:
            q = tuple(r[0] * x + r[1] * y + r[2] * z for r in rotation)
            key = (round(q[0] / cell), round(q[1] / cell), round(q[2] / cell))
            if not any(
                abs(c[0] - q[0]) < _TOL and abs(c[1] - q[1]) < _TOL and abs(c[2] - q[2]) < _TOL
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
                for dz in (-1, 0, 1)
                for c in grid.get((key[0] + dx, key[1] + dy, key[2] + dz), ())
            ):
                return False
        return True


def _congruent_groups(shapes: dict[str, _Shape]) -> list[list[tuple[str, Rotation]]]:
    """Group components that are the same shape (rotation + translation, no mirroring).

    Each group is ``[(name, rotation)]`` with the first member as the master (identity)."""
    groups: list[list[tuple[str, Rotation]]] = []
    for name, shape in shapes.items():
        for group in groups:
            master = shapes[group[0][0]]
            if master.signature != shape.signature:
                continue
            rotation = next((r for r in _ROTATIONS if master.maps_to(shape, r)), None)
            if rotation is not None:
                group.append((name, rotation))
                break
        else:
            groups.append([(name, _IDENTITY)])
    return groups


def shared_name(first: Component, size: int) -> str:
    """STL name for a group of ``size`` congruent components whose first one is ``first``: its
    ``shape``, or its name without a side / position / number suffix."""
    if size == 1:
        return first.name
    if first.shape:
        return first.shape
    return re.sub(r"(_[LR])?(_(top|bottom))?(_?\d+)?$", "", first.name)


def _united(solid: Solid | Sequence[Solid]) -> Solid:
    """A component's solid: a list of them (the screws of one joint) is united."""
    return reduce(lambda a, b: a | b, solid) if isinstance(solid, Sequence) else solid


def export_assembly(
    assembly: FreeCadAssembly, out_dir: Path, log: Callable[[str], None] = print, brep: bool = True
) -> Path:
    """Write the assembly's shapes and manifest into ``out_dir/<name>/``; returns the manifest.

    The shapes are BREP files (exact solids; a :class:`~cadder.cad.BooleanError` if OpenCASCADE
    cannot build one), or STL meshes with ``brep=False``."""
    components, bodies, joints = assembly.resolve()
    folder = out_dir / assembly.name
    shape_dir = folder / ("brep" if brep else "stl")
    shape_dir.mkdir(parents=True, exist_ok=True)
    for old in [*(folder / "stl").glob("*.stl"), *(folder / "brep").glob("*.brep")]:
        old.unlink()
    by_name = {c.name: c for c in components}
    entries: dict[str, dict[str, Any]] = {
        c.name: {
            "name": c.name,
            "label": c.label or c.name,
            "body": c.body,
            "color": list(c.color),
            "transparency": c.transparency,
        }
        for c in components
    }
    placed = [c for c in components if c.placement is not None]
    _export_placed(placed, entries, shape_dir, log, brep)
    with tempfile.TemporaryDirectory() as tmp:
        shapes = {}  # of the components to be compared: their meshes
        for c in components:
            if c.placement is not None:
                continue
            path = Path(tmp) / f"{c.name}.stl"
            export(_united(c.solid), str(path))
            shapes[c.name] = _Shape.read(path)
        for members in _congruent_groups(shapes):
            master = members[0][0]
            stl_name = shared_name(by_name[master], len(members))
            if brep:
                export(_united(by_name[master].solid), str(shape_dir / f"{stl_name}.brep"))
            else:
                text = (Path(tmp) / f"{master}.stl").read_text()
                (shape_dir / f"{stl_name}.stl").write_text(text)
            for name, rotation in members:
                if brep:  # the master's own frame to this one: about the centers, as a placement
                    turn = np.asarray(rotation, dtype=float)
                    move = np.asarray(shapes[name].center) - turn @ np.asarray(shapes[master].center)
                    entries[name]["brep"] = stl_name
                    entries[name]["placement"] = [float(v) for row in np.column_stack([turn, move]) for v in row]
                    continue
                entries[name]["stl"] = stl_name
                entries[name]["center"] = list(shapes[name].center)
                entries[name]["rotation"] = [v for row in rotation for v in row]
            shared = f" (x{len(members)}: {', '.join(n for n, _ in members)})"
            log(f"wrote {stl_name}.{'brep' if brep else 'stl'}" + (shared if len(members) > 1 else ""))
    manifest = {
        "version": MANIFEST_VERSION,
        "name": assembly.name,
        "label": assembly.label,
        "description": assembly.description,
        "output": str(out_dir / f"{assembly.name}.FCStd"),
        "components": [entries[c.name] for c in components],
        "bodies": [asdict(b) for b in bodies],
        "joints": [asdict(j) for j in joints],
        "metadata": dict(assembly.metadata()),
    }
    path = folder / "manifest.json"
    path.write_text(json.dumps(manifest, indent=1) + "\n")
    log(f"wrote {path}")
    return path


def _export_placed(
    components: Sequence[Component],
    entries: dict[str, dict[str, Any]],
    shape_dir: Path,
    log: Callable[[str], None],
    brep: bool,
) -> None:
    """One file (BREP or STL) per ``shape`` of the components with a placement, in the shape's own frame."""
    by_shape: dict[str, list[Component]] = {}
    for c in components:
        by_shape.setdefault(c.shape or c.name, []).append(c)
    for shape, members in by_shape.items():
        export(_united(members[0].solid), str(shape_dir / f"{shape}.{'brep' if brep else 'stl'}"))
        for c in members:
            assert c.placement is not None
            entries[c.name]["brep" if brep else "stl"] = shape
            entries[c.name]["placement"] = [float(v) for row in c.placement[:3] for v in row]
        log(f"wrote {shape}.{'brep' if brep else 'stl'}" + (f" (x{len(members)})" if len(members) > 1 else ""))


#: The script ``freecadcmd`` runs to build the ``.FCStd``. ``freecadcmd`` runs a script by importing
#: it under its file name, so a module of that name in FreeCAD's Python (FreeCAD 26.3 ships the
#: ``build`` package) would run instead, silently: the name must be one only cadder uses.
BUILD_SCRIPT = "cadder_fcstd_build.py"


def build_assembly(manifest: Path, log: Callable[[str], None] = print) -> Path:
    """Build the ``.FCStd`` from a manifest with FreeCAD's command-line binary; returns it."""
    freecadcmd = find_tool("freecadcmd")
    builder = Path(__file__).with_name(BUILD_SCRIPT)
    env = {**os.environ, "CADDER_FREECAD_MANIFEST": str(manifest.resolve())}
    result = subprocess.run([str(freecadcmd), str(builder)], capture_output=True, text=True, env=env, check=False)
    output = Path(json.loads(manifest.read_text())["output"])
    summary = [ln for ln in result.stdout.splitlines() if ln.startswith(("solve()", "wrote"))]
    if result.returncode != 0 or not any(ln.startswith("wrote") for ln in summary):
        raise RuntimeError(
            f"FreeCAD build of {manifest.parent.name} failed:\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}"
        )
    for line in summary:
        log(line)
    return output
