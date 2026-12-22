"""Exports of a project: STL files of its parts and PNG renders of parts and assemblies.

STL export goes through :mod:`cadder.cad`; the PNG renders are drawn by VTK
(:mod:`cadder.render_vtk`).
"""

from collections.abc import Callable, Collection, Iterable
from pathlib import Path

from cadder.project import Project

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
    log: Callable[[str], None] = print,
) -> list[Path]:
    """Render parts and assemblies to PNG with VTK.

    One normal view per name (``<renders>/<name>.png``), or with ``inspect`` every view of
    ``INSPECT_VIEWS`` (``<renders>/inspect/<name>_<view>.png``) for checking a change from
    all sides.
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
            render_png(solids, path, rotation or INSPECT_VIEWS["iso"])
            log(f"wrote {shown(project, path)}")
            written.append(path)
    return written
