"""``cadder fem --stale`` and ``--changed-since REV``: every check that needs running, one process each.

All the processes start at once; the memory pool (:mod:`cadder.fem.pool`, C14) holds back the ones
that don't fit, so there is nothing to divide by hand. Each process is an ordinary ``cadder fem NAME``
(independent: one failure doesn't stop the others) and records its own verdict under the lock of
``verdicts.toml``."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from cadder.diff.run import run_diff
from cadder.fem import pool
from cadder.fem.report import project_summaries
from cadder.fem.summary import elapsed_text
from cadder.project import Project

#: Seconds between the looks at the running checks.
POLL_S = 0.2

#: Options of ``cadder fem`` that choose the checks to run, and the ones among them that take a value.
SELECTORS = ("--stale", "--changed-since")
VALUED = ("--changed-since",)


def stale_names(project: Project, check_geometry: bool = True) -> list[str]:
    """The parts and bonded checks with no recorded result or an out-of-date one."""
    rows = project_summaries(project, [], True, project.path("fem"), check_geometry)
    return [str(row["name"]) for row in rows]


def changed_names(project: Project, revision: str) -> list[str]:
    """The checkable parts whose geometry changed (or that were added) between git ``revision`` and
    the working tree, and the bonded checks with such a member. A mirror image counts for its original."""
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


def killed_by(code: int) -> signal.Signals | None:
    """The signal that ended a process with exit ``code`` (negative as Popen reports it, or 128 + n as
    a shell does), None if it exited by itself (a failing check exits 1)."""
    number = -code if code < 0 else code - 128 if code > 128 else 0
    try:
        found = signal.Signals(number)
    except ValueError:
        return None
    return found if number else None


def end_line(name: str, code: int, seconds: float, leased: float | None) -> str:
    """The line that says how the check ``name`` ended after ``seconds``."""
    took = elapsed_text(seconds)
    if (cause := killed_by(code)) is None:
        return f"{name}: {'finished' if code == 0 else f'failed (exit {code})'} after {took}"
    text = f"{name}: KILLED by {cause.name} after {took}"
    if cause is signal.SIGKILL:
        text += ": most likely the operating system ran out of memory and killed it or its CalculiX run"
        if leased is not None:
            text += f" (the memory pool had leased it {leased:.0f} GB)"
        text += "; lower CADDER_FEM_MEMORY_GB, or check fewer parts at once"
    return text


def run_all(
    names: Sequence[str], argv: Sequence[str], folder: Path, say: Callable[[str], None] = lambda _: None
) -> dict[str, int]:
    """Start ``cadder fem NAME`` for each of ``names`` at once, wait for all and return their exit codes.
    Each run's output goes to ``folder/NAME.log`` as it is written (the children don't buffer it); ``say``
    gets a line when each check starts and when it ends, and says by which signal one was killed. An
    interrupt stops them all."""
    running: dict[str, subprocess.Popen[bytes]] = {}
    began: dict[str, float] = {}
    leased: dict[str, float] = {}
    codes: dict[str, int] = {}
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    try:
        for name in names:
            with (folder / f"{name}.log").open("wb") as log:  # the child keeps its own copy of the handle
                running[name] = subprocess.Popen(
                    child_command(argv, name), stdout=log, stderr=subprocess.STDOUT, cwd=Path.cwd(), env=env
                )
            began[name] = time.monotonic()
            say(f"{name}: started (log: {folder / f'{name}.log'})")
        while len(codes) < len(running):
            for name, process in running.items():
                if name in codes:
                    continue
                if (code := process.poll()) is None:
                    if (held := pool.held_gb(process.pid)) is not None:
                        leased[name] = held  # remembered: the lease of a killed process is reclaimed
                    continue
                codes[name] = code
                say(end_line(name, code, time.monotonic() - began[name], leased.get(name)))
            if len(codes) < len(running):
                time.sleep(POLL_S)
        return codes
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
