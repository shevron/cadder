"""Quick runs (``cadder fem NAME --quick``) and the rule that follows from them.

A quick run is a coarse, single-mesh look at a design: its results live in ``_quick`` beside the
official ones, it records no verdict and says so (``"official": false`` in ``result.json``). Its
use is to catch a spec that cannot work (a failed sanity check, a solver error) before an
official run, a second mesh and an analyst round are spent on it: an official run is refused when
the stored quick run made from the same spec and geometry failed that way.
"""

import json
from pathlib import Path

from cadder.assembly.bonded import BondedCheck
from cadder.fem.report import (
    _bonded_geometry,
    current_geometry_hash,
    file_hash,
    geometry_hash,
    spec_hash,
    stored_spec_hash,
)
from cadder.part import MaterialPart

#: Folder of the quick runs' results, inside the official results folder.
QUICK_DIR = "_quick"


def failure(data: dict[str, object]) -> str:
    """Why a quick run's ``result.json`` (its data) is not sound: a solver or spec error, or the
    failed sanity checks; empty if it is."""
    if data.get("error"):
        return f"the check could not be run: {data['error']}"
    failed = [c["name"] for c in data.get("checks", []) if not c["ok"]]  # type: ignore[attr-defined]
    return f"failed sanity checks: {', '.join(failed)}" if failed else ""


def quick_refusal(out_dir: Path, target: MaterialPart | BondedCheck, project: str) -> str | None:
    """The message refusing an official run of ``target``, or ``None`` if it may run: the quick run
    stored under ``out_dir`` for its current spec and geometry failed. No stored quick run, one
    made from other inputs, or one that passed, does not refuse. The geometry is exported (a few
    seconds) only when a failed quick run with the same spec exists;
    ``project`` is the spec of the project it is exported from."""
    folder = out_dir / QUICK_DIR / target.name
    path = folder / "result.json"
    if not path.is_file() or stored_spec_hash(folder) != spec_hash(target):
        return None
    why = failure(json.loads(path.read_text()))
    if not why:
        return None
    if not _same_geometry(folder, target, project):
        return None
    return (
        f"{target.name}: not run: the quick run of the same part ({folder / 'report.md'}) {why}. "
        "Fix that first and run `cadder fem NAME --quick` again, or use --bypass-quick-run to run the "
        "official check anyway."
    )


def _same_geometry(folder: Path, target: MaterialPart | BondedCheck, project: str) -> bool:
    """Whether the geometry the quick run in ``folder`` used is the target's now. Unknown (no
    exported STL, or no project to export from): not the same."""
    if not project:
        return False
    files = ["part.stl"] if isinstance(target, MaterialPart) else [f"part_{p.name}.stl" for p in target.parts()]
    if not all((folder / f).is_file() for f in files):
        return False

    def current(name: str) -> str:
        return current_geometry_hash(name, project)

    try:
        if isinstance(target, MaterialPart):
            return file_hash(folder / "part.stl") == current(target.name)
        return geometry_hash(folder, target) == _bonded_geometry(target, current)
    except RuntimeError:  # the export fails now: the official run reports that itself
        return False
