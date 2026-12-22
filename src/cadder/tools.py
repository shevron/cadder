"""Locating external programs: CalculiX (``ccx``), gmsh, VTK's Python and FreeCAD's ``freecadcmd``.

The FEM tools come from the ``fem`` extra (gmsh and VTK are Python packages) and from
``cadder fem-setup``, which installs CalculiX into cadder's tools folder. A ``ccx`` of your own
(``CADDER_CCX``, or on ``PATH``) takes precedence; FreeCAD's bundled copies are the last resort.
"""

import importlib.util
import os
import shutil
import sys
from pathlib import Path

#: Where FreeCAD.app keeps ``ccx``, ``gmsh``, ``freecadcmd`` and its Python (override with
#: ``CADDER_FREECAD_BIN_DIR``).
FREECAD_BIN_DIR = Path("/Applications/FreeCAD.app/Contents/Resources/bin")

#: Runs gmsh's command line from the ``gmsh`` Python package (it ships no binary on ``PATH``).
GMSH_MAIN = "import sys, gmsh; gmsh.initialize(sys.argv, run=True); gmsh.finalize()"


def freecad_bin_dir() -> Path:
    """FreeCAD's ``bin`` folder."""
    return Path(os.environ.get("CADDER_FREECAD_BIN_DIR", FREECAD_BIN_DIR))


def tools_dir() -> Path:
    """cadder's folder for installed tools (``CADDER_TOOLS_DIR``, default ``~/.cache/cadder/tools``)."""
    default = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "cadder" / "tools"
    return Path(os.environ.get("CADDER_TOOLS_DIR", default))


def find_tool(name: str) -> Path:
    """Path of FreeCAD's executable ``name`` (``freecadcmd``, ``python``), or of ``name`` on ``PATH``."""
    candidate = freecad_bin_dir() / name
    if candidate.is_file():
        return candidate
    found = shutil.which(name)
    if found and name != "python":
        return Path(found)
    raise RuntimeError(
        f"{name} not found in {freecad_bin_dir()}. Install FreeCAD (26.3 is tested) or set CADDER_FREECAD_BIN_DIR "
        "to the folder holding it."
    )


def _ccx_on_path() -> Path | None:
    """``ccx`` on ``PATH``, or a versioned ``ccx_2.xx`` (Homebrew's name), newest first."""
    found = shutil.which("ccx")
    if found:
        return Path(found)
    versioned: list[Path] = []
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if folder and Path(folder).is_dir():
            versioned += [p for p in Path(folder).glob("ccx_2.*") if os.access(p, os.X_OK)]
    return max(versioned, key=lambda p: [int(n) for n in p.name[4:].split(".") if n.isdigit()], default=None)


def ccx_candidates() -> list[tuple[str, Path | None]]:
    """Where a CalculiX binary is looked for, in order, with what is found there."""
    override = os.environ.get("CADDER_CCX")
    installed = tools_dir() / "calculix" / "bin" / "ccx"
    freecad = freecad_bin_dir() / "ccx"
    return [
        ("CADDER_CCX", Path(override) if override else None),
        ("cadder fem-setup", installed if installed.is_file() else None),
        ("PATH", _ccx_on_path()),
        ("FreeCAD", freecad if freecad.is_file() else None),
    ]


def find_ccx() -> Path:
    """The CalculiX binary to use (the first of :func:`ccx_candidates` that exists)."""
    override = os.environ.get("CADDER_CCX")
    if override and not Path(override).is_file():
        raise RuntimeError(f"CADDER_CCX is set to {override}, which is not a file")
    for _, path in ccx_candidates():
        if path is not None:
            return path
    raise RuntimeError(
        "CalculiX (ccx) not found: run `cadder fem-setup` to install it, or set CADDER_CCX to a ccx binary"
    )


def gmsh_command() -> list[str]:
    """The command that runs gmsh: the ``gmsh`` Python package, else a ``gmsh`` binary."""
    if importlib.util.find_spec("gmsh") is not None:
        return [sys.executable, "-c", GMSH_MAIN]
    for candidate in (freecad_bin_dir() / "gmsh", shutil.which("gmsh")):
        if candidate and Path(candidate).is_file():
            return [str(candidate)]
    raise RuntimeError("gmsh not found: install cadder's fem extra (uv sync --extra fem)")


def vtk_python() -> Path:
    """A Python with VTK for the FEM pictures: this one if it has VTK, else FreeCAD's."""
    if importlib.util.find_spec("vtk") is not None:
        return Path(sys.executable)
    candidate = freecad_bin_dir() / "python"
    if candidate.is_file():
        return candidate
    raise RuntimeError("VTK not found: install cadder's fem extra (uv sync --extra fem)")


def tools_available() -> bool:
    """Whether a mesher and a solver can be found."""
    try:
        find_ccx()
        gmsh_command()
    except RuntimeError:
        return False
    return True


def fem_tool_lines() -> list[str]:
    """What the FEM check would use: one line per tool, and the CalculiX places looked at."""
    lines = []
    try:
        lines.append(f"ccx:    {find_ccx()}")
    except RuntimeError as exc:
        lines.append(f"ccx:    missing ({exc})")
    for where, path in ccx_candidates():
        lines.append(f"        {where:<17} {path or '-'}")
    for name, lookup in (("gmsh", gmsh_command), ("VTK", vtk_python)):
        try:
            found = lookup()
            shown = "the gmsh Python package" if found == [sys.executable, "-c", GMSH_MAIN] else found
            lines.append(f"{name + ':':<7} {shown}")
        except RuntimeError as exc:
            lines.append(f"{name + ':':<7} missing ({exc})")
    return lines
