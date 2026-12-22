"""A machine-wide pool of the memory CalculiX runs may take, shared by every cadder process (C14).

Without it each process assumes it owns the machine's budget, so several checks started together
(``cadder fem A`` beside ``cadder fem B``) exhaust the memory. A job asks the pool for what its solves
need and waits its turn; there is no daemon, only a directory of small files under an ``fcntl.flock``:
one lease file per holder and one ticket per waiter. A file's modification time is its heartbeat; a
dead pid or a stale heartbeat (a ``kill -9``, a crashed machine) is reclaimed by the next process."""

import contextlib
import fcntl
import json
import math
import os
import resource
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from cadder.fem.ccx import SolverMemoryError

#: Share of the machine's memory all the solves of all processes together may take, unless
#: ``CADDER_FEM_MEMORY_GB`` says how many GB (the machine-wide total, not one process's).
MEMORY_SHARE = 0.6
MEMORY_ENV = "CADDER_FEM_MEMORY_GB"
#: Where the leases and tickets live, unless ``CADDER_POOL_DIR`` says otherwise.
POOL_DIR_ENV = "CADDER_POOL_DIR"
#: Seconds between a holder's (or waiter's) heartbeats, and the age after which one counts as dead.
HEARTBEAT_S = 10.0
STALE_S = 60.0
#: Seconds between a waiter's looks at the queue.
POLL_S = 0.5
#: Seconds between the waiter's log lines.
LOG_EVERY_S = 30.0
#: Seconds the head of the queue may be passed by smaller jobs: after that, it is waited for.
BACKFILL_PATIENCE_S = 600.0


def memory_budget_gb() -> float:
    """Memory (GB) the solves of all processes together may take: ``CADDER_FEM_MEMORY_GB``, else
    :data:`MEMORY_SHARE` of the machine's."""
    override = os.environ.get(MEMORY_ENV)
    if override:
        return float(override)
    return MEMORY_SHARE * os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30


def pool_dir() -> Path:
    """The pool's state directory: ``CADDER_POOL_DIR``, else ``~/.cache/cadder/pool``."""
    override = os.environ.get(POOL_DIR_ENV)
    return Path(override) if override else Path.home() / ".cache" / "cadder" / "pool"


@dataclass(frozen=True)
class Entry:
    """A lease (memory held) or a ticket (memory waited for), as read from its file."""

    path: Path
    pid: int
    min_gb: float  #: a ticket: the least that will do (one run); a lease: the same
    gb: float  #: a lease: the memory held; a ticket: the most it wants
    label: str
    since: float  #: when the file was made (wall clock): a ticket's place in the queue

    @property
    def alive(self) -> bool:
        """Whether its process still exists and its heartbeat is recent."""
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:  # another user's process: it exists
            pass
        try:
            return time.time() - self.path.stat().st_mtime < STALE_S
        except FileNotFoundError:
            return False


@dataclass(frozen=True)
class Lease:
    """Memory granted to a job: ``gb`` GB, ``runs`` runs of ``min_gb`` each at once."""

    gb: float
    runs: int


def grant_for(min_gb: float, want_gb: float, free_gb: float) -> float:
    """What a job gets of ``free_gb``: whole multiples of one run (``min_gb``), as many as it wants
    and fit; 0 if not even one fits."""
    runs = min(math.ceil(want_gb / min_gb - 1e-9), int(free_gb / min_gb + 1e-9))
    return max(runs, 0) * min_gb


class _Pool:
    """The state directory, with its lock."""

    def __init__(self, directory: Path) -> None:
        """Make sure the directory exists."""
        self.leases = directory / "leases"
        self.tickets = directory / "tickets"
        self.leases.mkdir(parents=True, exist_ok=True)
        self.tickets.mkdir(parents=True, exist_ok=True)
        self.lock_file = directory / "lock"

    @contextlib.contextmanager
    def locked(self) -> Iterator[None]:
        """Exclusive access to the state, across processes."""
        with self.lock_file.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def entries(self, directory: Path) -> list[Entry]:
        """The live entries of ``directory``, oldest first; the dead ones are removed (call locked)."""
        found = []
        for path in directory.glob("*.json"):
            try:
                data = json.loads(path.read_text())
                entry = Entry(path, data["pid"], data["min_gb"], data["gb"], data["label"], data["since"])
            except OSError, ValueError, KeyError:
                if time.time() - _mtime(path) > STALE_S:  # unreadable for long: nobody is writing it
                    path.unlink(missing_ok=True)
                continue
            if entry.alive:
                found.append(entry)
            else:
                path.unlink(missing_ok=True)
        return sorted(found, key=lambda e: (e.since, e.path.name))

    def write(self, directory: Path, name: str, min_gb: float, gb: float, label: str, since: float) -> Path:
        """Make (or replace) one entry file of this process."""
        path = directory / f"{name}.json"
        data = {"pid": os.getpid(), "min_gb": min_gb, "gb": gb, "label": label, "since": since}
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        temporary.replace(path)
        return path


def _mtime(path: Path) -> float:
    """When ``path`` was last touched (0 if it is gone)."""
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return 0.0


def _decide(me: Entry, tickets: list[Entry], leases: list[Entry], budget_gb: float, now: float) -> float:
    """The GB ``me`` is granted now (0: it waits). The queue is walked in order, each ticket taking
    what it can of the free memory; once one has to wait, a later (smaller) one may still go first
    (backfill) while the waiting one has been passed for less than :data:`BACKFILL_PATIENCE_S`."""
    free = budget_gb - sum(lease.gb for lease in leases)
    blocked_since: float | None = None
    for ticket in tickets:
        granted = grant_for(ticket.min_gb, ticket.gb, free)
        if granted > 0 and (blocked_since is None or now - blocked_since < BACKFILL_PATIENCE_S):
            if ticket.path == me.path:
                return granted
            free -= granted
        elif ticket.path == me.path:
            return 0.0
        elif blocked_since is None:
            blocked_since = ticket.since
    return 0.0


def _describe(leases: list[Entry]) -> str:
    """Who holds the memory, for the log."""
    if not leases:
        return "nobody holds memory"
    return "held by " + ", ".join(f"{lease.label} {lease.gb:.0f} GB (pid {lease.pid})" for lease in leases)


def held_gb(pid: int) -> float | None:
    """The memory (GB) the process ``pid`` holds from the pool right now, None if it holds none. Only
    reads: unlike the pool's own look at the leases it removes nothing, so it can be asked of a
    process that has just died."""
    total, found = 0.0, False
    for path in (pool_dir() / "leases").glob("*.json"):
        try:
            data = json.loads(path.read_text())
            if data["pid"] == pid:
                total, found = total + float(data["gb"]), True
        except OSError, ValueError, KeyError:
            continue
    return total if found else None


def _peak_child_gb() -> float:
    """The largest resident size (GB) any child process of this one (a CalculiX run) has reached."""
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return peak / (2**30 if sys.platform == "darwin" else 2**20)  # bytes on macOS, KB on Linux


@contextlib.contextmanager
def acquire(
    min_gb: float,
    want_gb: float,
    label: str,
    log: Callable[[str], None] = lambda _: None,
    unknowns: int = 0,
) -> Iterator[Lease]:
    """Hold memory for the solves inside the ``with``: as much of ``want_gb`` as is free, in whole
    multiples of ``min_gb`` (one run), waiting for at least one. First come, first served, except that a
    smaller job that fits goes first when the one ahead can't start (backfill). Released on leaving,
    however that happens (Ctrl-C, SIGTERM: cadder turns them into ``KeyboardInterrupt``).
    More than the whole budget for one run raises :class:`~cadder.fem.ccx.SolverMemoryError` at once."""
    budget = memory_budget_gb()
    if min_gb > budget:
        raise SolverMemoryError(unknowns, min_gb, budget)
    want_gb = max(want_gb, min_gb)
    pool = _Pool(pool_dir())
    name = f"{time.time_ns():020d}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    since = time.time()
    ticket = pool.tickets / f"{name}.json"
    lease_path = pool.leases / f"{name}.json"
    stop = threading.Event()
    held = [ticket]  # the file the heartbeat keeps alive

    def beat() -> None:
        while not stop.wait(HEARTBEAT_S):
            with contextlib.suppress(OSError):
                os.utime(held[0])

    try:  # from before the ticket exists: an interrupt at any point removes it
        pool.write(pool.tickets, name, min_gb, want_gb, label, since)
        threading.Thread(target=beat, daemon=True).start()
        waited_since, last_log = time.monotonic(), -LOG_EVERY_S
        while True:
            with pool.locked():
                leases, tickets = pool.entries(pool.leases), pool.entries(pool.tickets)
                me = next((t for t in tickets if t.path == ticket), None)
                if me is None:  # reclaimed as stale (a long suspend): queue again
                    ticket = pool.write(pool.tickets, name, min_gb, want_gb, label, since)
                    held[0] = ticket
                    continue
                granted = _decide(me, tickets, leases, budget, time.time())
                if granted > 0:
                    pool.write(pool.leases, name, min_gb, granted, label, since)
                    ticket.unlink(missing_ok=True)
                    held[0] = lease_path
                    break
                ahead = sum(
                    1 for t in tickets if t.path != ticket and (t.since, t.path.name) < (me.since, ticket.name)
                )
                holders = _describe(leases)
            if time.monotonic() - last_log >= LOG_EVERY_S:
                last_log = time.monotonic()
                log(
                    f"    {label}: waiting for {min_gb:.0f} GB of the {budget:.0f} GB the solves may take; "
                    f"{holders}; {ahead} ahead"
                )
            time.sleep(POLL_S)
        if time.monotonic() - waited_since > POLL_S:
            log(f"    {label}: got {granted:.0f} GB after waiting {time.monotonic() - waited_since:.0f} s")
        yield Lease(granted, round(granted / min_gb))
    finally:
        stop.set()
        for path in (ticket, lease_path):
            path.unlink(missing_ok=True)
        if held[0] == lease_path:
            log(
                f"    {label}: released {granted:.0f} GB; the largest CalculiX run so far peaked at "
                f"{_peak_child_gb():.1f} GB, estimated {min_gb:.1f} GB"
            )
