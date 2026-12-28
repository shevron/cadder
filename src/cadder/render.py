"""Exports of a project: STL files of its parts and PNG renders of parts and assemblies.

STL export goes through :mod:`cadder.cad`; the PNG renders are drawn by VTK
(:mod:`cadder.render_vtk`).
"""

from collections.abc import Callable, Collection, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from cadder.handles import compose, handle
from cadder.project import Project
from cadder.types import Vec3

if TYPE_CHECKING:
    from cadder.cad import Solid
    from cadder.render_vtk import ImageOptions

#: Inspection views: name → camera rotation (x, y, z in degrees, OpenSCAD's convention; the
#: camera frames the whole model). The first is the normal view.
INSPECT_VIEWS: dict[str, tuple[float, float, float]] = {
    "iso": (55, 0, 25),
    "iso_rear": (55, 0, 205),
    "front": (90, 0, 0),
    "rear": (90, 0, 180),
    "left": (90, 0, 90),
    "right": (90, 0, 270),
    "top": (0, 0, 0),
}

#: The side of the cube a close-up shows (mm), unless told otherwise
CLOSE_UP_SIZE = 30.0


def shown(project: Project, path: Path) -> Path:
    """``path`` relative to the project root when it is inside it (for messages)."""
    return path.relative_to(project.root) if path.is_relative_to(project.root) else path


def select(names: Iterable[str] | None, available: Collection[str]) -> list[str]:
    """Validate ``names`` against ``available``; default to all of them."""
    if not names:
        return list(available)
    unknown = [n for n in names if n not in available]
    if unknown:
        raise SystemExit(f"Unknown name(s): {', '.join(unknown)}. Available: {', '.join(available)}")
    return list(names)


def export_stls(
    project: Project,
    names: Iterable[str] | None = None,
    out_dir: Path | None = None,
    log: Callable[[str], None] = print,
) -> list[Path]:
    """Export the project's parts as STL (default: all printed ones); returns the paths."""

    from cadder import cad  # noqa: PLC0415 - loads OpenCASCADE (0.5 s), and the CLI imports this module

    project.check_design()
    parts = project.parts()
    out_dir = out_dir or project.path("stl")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in select(names, [n for n, p in parts.items() if p.kind.printed]):
        path = out_dir / f"{name}.stl"
        cad.export(parts[name].print_solid(), str(path))
        log(f"wrote {shown(project, path)}")
        written.append(path)
    return written


def render_pngs(
    project: Project,
    names: Iterable[str] | None = None,
    out_dir: Path | None = None,
    inspect: bool = False,
    options: ImageOptions | None = None,
    log: Callable[[str], None] = print,
) -> list[Path]:
    """Render parts and assemblies to PNG with VTK.

    One normal view per name (``<renders>/<name>.png``), or with ``inspect`` every view of
    ``INSPECT_VIEWS`` (``<renders>/inspect/<name>_<view>.png``) for checking a change from
    all sides. ``options``: a transparent background, cropped, larger.
    """
    from cadder.render_vtk import render_png  # noqa: PLC0415 - loads numpy, and the CLI imports this module

    out_dir = out_dir or project.path("renders")
    views: dict[str, tuple[float, float, float] | None]
    if inspect:
        out_dir = out_dir / "inspect"
        views = dict(INSPECT_VIEWS)
    else:
        views = {"": None}
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    parts, assemblies = project.parts(), project.assemblies()
    for name in select(names, [*parts, *assemblies]):
        solids = [parts[name].print_solid()] if name in parts else assemblies[name].solids()
        for view, rotation in views.items():
            path = out_dir / (f"{name}_{view}.png" if view else f"{name}.png")
            render_png(solids, path, rotation or INSPECT_VIEWS["iso"], options=options)
            log(f"wrote {shown(project, path)}")
            written.append(path)
    return written


def cut_out(solids: Iterable[Solid], center: Sequence[float], size: float) -> list[Solid]:
    """What of ``solids`` is inside the cube with side ``size`` round ``center``, each solid's cut
    faces closed and in its main color. Solids with nothing in it are left out."""
    from cadder import cad  # noqa: PLC0415 - loads OpenCASCADE (0.5 s), and the CLI imports this module

    cube = cad.cube([size] * 3, center=True).translate(list(center))
    low, high = [c - size / 2 for c in center], [c + size / 2 for c in center]
    found = []
    for solid in solids:
        start, extent = solid.position, solid.size
        if any(start[i] >= high[i] or start[i] + extent[i] <= low[i] for i in range(3)):
            continue  # spares an assembly's far parts the boolean
        _, _, palette, indexes = solid.mesh(color=True, triangulate=True)
        # a cut face gets its color from the cube: the one most of the solid's triangles have
        piece = solid & (cube.color(palette[max(set(indexes), key=indexes.count)]) if palette else cube)
        if piece.mesh()[1]:
            found.append(piece)
    return found


def render_close_ups(
    project: Project,
    name: str,
    points: Iterable[Vec3],
    size: float = CLOSE_UP_SIZE,
    out_dir: Path | None = None,
    options: ImageOptions | None = None,
    log: Callable[[str], None] = print,
) -> list[Path]:
    """Render what is within a cube of side ``size`` round each of ``points`` of a part or
    assembly, with its edges drawn, in every view of ``INSPECT_VIEWS``
    (``<renders>/inspect/<name>_at_<x>_<y>_<z>_<view>.png``).

    The points are in the model frame, as in the part's source; a part is drawn in its output
    orientation, like its other renders. A point with nothing round it is a ``ValueError``, before
    anything is written.
    """
    from cadder.render_vtk import EDGES, render_png  # noqa: PLC0415 - loads numpy, and the CLI imports this module

    parts, assemblies = project.parts(), project.assemblies()
    select([name], [*parts, *assemblies])
    part = parts.get(name)
    solids = [part.print_solid()] if part else assemblies[name].solids()
    close_ups = {}
    for point in points:
        center: Sequence[float] = point
        if part and part.print_pose is not None:
            center = [row[3] for row in compose(part.print_pose, handle(point))[:3]]
        label = "_".join(f"{value:.10g}" for value in point)
        close_ups[label] = cut_out(solids, center, size)
        if not close_ups[label]:
            place = label.replace("_", ", ")
            raise ValueError(f"{name} has nothing within the {size:g} mm cube round ({place}), in its model frame")

    out_dir = (out_dir or project.path("renders")) / "inspect"
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for label, pieces in close_ups.items():
        for view, rotation in INSPECT_VIEWS.items():
            path = out_dir / f"{name}_at_{label}_{view}.png"
            render_png(pieces, path, rotation, edges=EDGES, options=options)
            log(f"wrote {shown(project, path)}")
            written.append(path)
    return written
