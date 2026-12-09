"""``cadder fem --stale`` and ``--changed-since REV``: every check that needs running, one process each.

All the processes start at once; the memory pool (:mod:`cadder.fem.pool`, C14) holds back the ones
that don't fit, so there is nothing to divide by hand. Each process is an ordinary ``cadder fem NAME``
(independent: one failure doesn't stop the others) and records its own verdict under the lock of
``verdicts.toml``."""

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from cadder.project import Project

#: Options of ``cadder fem`` that choose the checks to run, and the ones among them that take a value.
SELECTORS = ("--stale", "--changed-since")
VALUED = ("--changed-since",)


def stale_names(project: Project, check_geometry: bool = True) -> list[str]:
    """The parts and bonded checks with no recorded result or an out-of-date one."""
    from cadder.cli import fem_summaries

    rows = fem_summaries(project, [], True, project.path("fem"), check_geometry)
    return [str(row["name"]) for row in rows]


def changed_names(project: Project, revision: str) -> list[str]:
    """The checkable parts whose geometry changed (or that were added) between git ``revision`` and
    the working tree, and the bonded checks with such a member. A mirror image counts for its original."""
    from cadder.diff.run import run_diff

    result = run_diff(project, revision, "WORKTREE", project.path("build") / "diff")
    changed = {c.name for c in result.parts if c.status.value in ("changed", "added")}
    parts = project.material_parts()
    changed |= {p.mirror_of for n, p in parts.items() if n in changed and p.mirror_of}
    names = [n for n, p in parts.items() if n in changed and p.unchecked_state() is None]
    bonded = project.bonded_checks()
    return names + [n for n, b in bonded.items() if any(p.name in changed for p in b.parts())]


def child_command(argv: Sequence[str], name: str) -> list[str]:
    """The command that runs ``cadder fem NAME`` the way this one was started: ``argv`` (``sys.argv``)
    up to and including its ``fem``, then ``NAME`` and the other options (not the selectors)."""
    if "fem" not in argv[1:]:
        raise RuntimeError("--stale and --changed-since need the command line to start the checks from")
    at = argv.index("fem", 1)
    entry = [sys.executable, "-m", "cadder"] if Path(argv[0]).name == "__main__.py" else [sys.executable, argv[0]]
    options: list[str] = []
    rest = iter(argv[at + 1 :])
    for arg in rest:
        if arg in VALUED:
            next(rest, None)
        elif arg not in SELECTORS and not arg.startswith("--changed-since="):
            options.append(arg)
    return [*entry, *argv[1:at], "fem", name, *options]


def run_all(names: Sequence[str], argv: Sequence[str], folder: Path) -> dict[str, int]:
    """Start ``cadder fem NAME`` for each of ``names`` at once, wait for all and return their exit codes.
    Each run's output goes to ``folder/NAME.log``; an interrupt stops them all."""
    running: dict[str, subprocess.Popen[bytes]] = {}
    try:
        for name in names:
            with (folder / f"{name}.log").open("wb") as log:  # the child keeps its own copy of the handle
                running[name] = subprocess.Popen(
                    child_command(argv, name), stdout=log, stderr=subprocess.STDOUT, cwd=Path.cwd()
                )
        return {name: process.wait() for name, process in running.items()}
    except BaseException:
        for process in running.values():
            if process.poll() is None:
                process.terminate()
        for process in running.values():
            process.wait()
        raise


def log_tail(folder: Path, name: str, lines: int = 4) -> str:
    """The last ``lines`` lines of what the check ``name`` printed."""
    path = folder / f"{name}.log"
    return "\n".join(path.read_text(errors="replace").splitlines()[-lines:]) if path.is_file() else ""
