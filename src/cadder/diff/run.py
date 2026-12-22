"""Run a whole design diff of a project: build both revisions, compare parts and assemblies,
collect the source changes. Used by ``cadder diff`` and cadder studio's Changes tab."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cadder.diff.assembly import AssemblyChange, compare_assemblies
from cadder.diff.compare import PartChange, compare_snapshots
from cadder.diff.report import report_data
from cadder.diff.snapshot import BuildConfig, Snapshot, take_snapshot
from cadder.diff.source import SourceLayout, collect
from cadder.project import Project


class DiffError(RuntimeError):
    """A revision of the diff could not be built (it needs a module that is not installed, its
    project does not import, ...): comparing it would report every part as added or removed."""


def _built(snapshot: Snapshot, role: str) -> Snapshot:
    """``snapshot``, or a :class:`DiffError` naming why its revision (``role``: ``"base "`` or
    ``""``) could not be built: the last line of its error."""
    if snapshot.error:
        reason = snapshot.error.strip().splitlines()[-1] if snapshot.error.strip() else "unknown error"
        raise DiffError(f"the {role}revision {snapshot.label} could not be built: {reason}")
    return snapshot


@dataclass
class DiffResult:
    """Two revisions compared."""

    before: Snapshot
    after: Snapshot
    parts: list[PartChange]
    assemblies: list[AssemblyChange]
    source: dict[str, Any]  #: :func:`cadder.diff.source.collect`

    def report_data(self) -> dict[str, Any]:
        """Everything the Changes view shows, with meshes (:func:`cadder.diff.report.report_data`)."""
        return report_data(self.before, self.after, self.parts, self.assemblies, self.source)


def run_diff(
    project: Project, rev_a: str, rev_b: str, out: Path, step: Callable[[str], None] = lambda _: None
) -> DiffResult:
    """Compare ``rev_a`` with ``rev_b`` (``WORKTREE``: the files on disk); work files and the
    snapshot cache go in ``out``. ``step`` hears what it is doing. A :class:`DiffError` if either
    revision cannot be built."""
    config = BuildConfig(project.spec, project.source_dirs, project.legacy_specs)
    step(f"building {rev_a}")
    before = _built(take_snapshot(project.root, rev_a, out / "snapshots", config), "base ")
    step(f"building {rev_b}")
    after = _built(take_snapshot(project.root, rev_b, out / "snapshots", config), "")
    step("comparing parts")
    parts = compare_snapshots(before, after)
    volumes = {c.name: stats.volume for c in parts if (stats := c.after or c.before)}
    step("comparing assemblies")
    assemblies = compare_assemblies(before, after, volumes)
    changed = [c.name for c in parts if c.status.value not in ("unchanged", "error")]
    layout = SourceLayout(project.source_dirs, project.params_file, project.verdicts_file)
    return DiffResult(before, after, parts, assemblies, collect(project.root, before, after, changed, layout))
