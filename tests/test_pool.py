"""The machine-wide memory pool of the FEM solves (``cadder.fem.pool``): no CalculiX, a 10 GB budget."""

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cadder.fem import pool
from cadder.fem.ccx import SolverMemoryError

#: Seconds until a test that waits for something gives up: only a failing test takes this long, so
#: it is far more than a busy machine needs.
PATIENCE_S = 60.0


@pytest.fixture(autouse=True)
def budget(monkeypatch):
    monkeypatch.setenv(pool.MEMORY_ENV, "10")
    monkeypatch.setattr(pool, "POLL_S", 0.02)


def held() -> float:
    """GB the leases in the pool directory hold. Under the pool's lock, so none is granted while they
    are read; a release doesn't take the lock, so one may vanish."""
    state = pool._Pool(pool.pool_dir())
    total = 0.0
    with state.locked():
        for lease in state.leases.glob("*.json"):
            with contextlib.suppress(FileNotFoundError):
                total += json.loads(lease.read_text())["gb"]
    return total


def tickets() -> int:
    return len(list((pool.pool_dir() / "tickets").glob("*.json")))


def wait_until(condition, seconds: float = PATIENCE_S) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def take(min_gb: float, want_gb: float, label: str, got: dict, release: threading.Event) -> threading.Thread:
    """A job in a thread that holds its lease until ``release`` is set."""

    def job() -> None:
        with pool.acquire(min_gb, want_gb, label) as lease:
            got[label] = lease
            release.wait(PATIENCE_S)

    thread = threading.Thread(target=job, daemon=True)
    thread.start()
    return thread


def test_all_that_is_wanted_is_granted_when_free():
    with pool.acquire(2, 6, "a") as lease:
        assert (lease.gb, lease.runs) == (6, 3)
        assert held() == 6
    assert held() == 0 and tickets() == 0


def test_a_partial_grant_is_whole_runs_of_the_minimum():
    got: dict = {}
    release = threading.Event()
    thread = take(3, 3, "small", got, release)  # 3 held, 7 free
    wait_until(lambda: "small" in got)
    with pool.acquire(4, 12, "partial") as lease:  # wants 12, one run is 4, 7 free: 4
        assert (lease.gb, lease.runs) == (4, 1)
    release.set()
    thread.join()


def test_two_6_gb_leases_serialize():
    got: dict = {}
    release_first, release_second = threading.Event(), threading.Event()
    first = take(6, 6, "first", got, release_first)
    wait_until(lambda: "first" in got)
    second = take(6, 6, "second", got, release_second)
    wait_until(lambda: tickets() == 1)
    time.sleep(0.1)
    assert "second" not in got and held() == 6
    release_first.set()
    wait_until(lambda: "second" in got)
    assert held() == 6
    release_second.set()
    first.join()
    second.join()
    assert held() == 0


def entry(label: str, gb: float, since: float) -> pool.Entry:
    """A lease or ticket for one run of ``gb`` GB, made at ``since``."""
    return pool.Entry(Path(label), os.getpid(), gb, gb, label, since)


def decide(me: pool.Entry, queue: list[pool.Entry], leases: list[pool.Entry], now: float = 10.0) -> float:
    return pool._decide(me, queue, leases, 10, now)


def test_first_come_first_served_with_backfill():
    holder, head, small, later = entry("holder", 6, 0), entry("head", 8, 1), entry("small", 1, 2), entry("next", 4, 3)
    assert decide(head, [head, small], [holder]) == 0  # 4 GB free: can't start
    assert decide(small, [head, small], [holder]) == 1  # fits: goes first
    assert decide(later, [head, later], [holder, small]) == 0  # 3 GB free: queued behind the head
    assert decide(head, [head, later], []) == 8  # all free: the head before the later one
    assert decide(later, [head, later], []) == 0


def test_backfill_stops_after_the_head_has_been_passed_long_enough():
    holder, head, small = entry("holder", 6, 0), entry("head", 8, 1), entry("small", 1, 2)
    limit = head.since + pool.BACKFILL_PATIENCE_S
    assert decide(small, [head, small], [holder], now=limit - 1) == 1
    assert decide(small, [head, small], [holder], now=limit) == 0


def test_a_run_over_the_whole_budget_fails_at_once():
    with pytest.raises(SolverMemoryError, match="CADDER_FEM_MEMORY_GB"), pool.acquire(11, 11, "huge"):
        pass
    assert tickets() == 0


def dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def plant(kind: str, pid: int, gb: float, age: float = 0.0) -> Path:
    directory = pool.pool_dir() / kind
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{time.time_ns():020d}-{pid}.json"
    path.write_text(json.dumps({"pid": pid, "min_gb": gb, "gb": gb, "label": "ghost", "since": time.time() - age}))
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


def test_a_lease_of_a_dead_process_is_reclaimed():
    ghost = plant("leases", dead_pid(), 10)
    with pool.acquire(10, 10, "after") as lease:
        assert lease.gb == 10
    assert not ghost.exists()


def test_a_lease_with_an_old_heartbeat_is_reclaimed_and_a_live_one_is_not():
    old = plant("leases", os.getpid(), 10, age=pool.STALE_S + 5)
    with pool.acquire(10, 10, "after") as lease:
        assert lease.gb == 10
    assert not old.exists()
    live = plant("leases", os.getpid(), 10)
    lines: list[str] = []
    gone = threading.Event()

    def later() -> None:
        with pool.acquire(10, 10, "blocked", lines.append):
            gone.set()

    thread = threading.Thread(target=later, daemon=True)
    thread.start()
    wait_until(lambda: lines)  # it has looked, and waits
    assert not gone.is_set() and live.exists()
    live.unlink()
    thread.join(PATIENCE_S)
    assert gone.is_set()
    assert any("waiting for 10 GB" in line and "ghost 10 GB" in line for line in lines)


def test_an_interrupted_waiter_leaves_no_ticket(monkeypatch):
    plant("leases", os.getpid(), 10)

    def interrupted(_seconds: float) -> None:  # Ctrl-C while it waits for its next look
        assert tickets() == 1
        raise KeyboardInterrupt

    monkeypatch.setattr(pool, "time", SimpleNamespace(**{**vars(time), "sleep": interrupted}))
    with pytest.raises(KeyboardInterrupt), pool.acquire(5, 5, "waiter"):
        pass
    assert tickets() == 0


def test_an_interrupt_right_after_the_ticket_is_written_leaves_no_ticket(monkeypatch):
    write = pool._Pool.write

    def interrupted(*args) -> None:
        write(*args)
        assert tickets() == 1
        raise KeyboardInterrupt

    monkeypatch.setattr(pool._Pool, "write", interrupted)
    with pytest.raises(KeyboardInterrupt), pool.acquire(5, 5, "waiter"):
        pass
    assert tickets() == 0


HOLDER = """
import sys, time
from cadder.fem import pool
with pool.acquire(4, 4, "proc") as lease:
    with open(sys.argv[1], "a") as log:
        log.write(f"{time.monotonic()} start\\n")
    time.sleep(0.4)
    with open(sys.argv[1], "a") as log:
        log.write(f"{time.monotonic()} end\\n")
"""


def test_two_real_processes_never_hold_more_than_the_budget(tmp_path):
    marks = tmp_path / "marks"
    env = {**os.environ, pool.MEMORY_ENV: "10"}
    procs = [subprocess.Popen([sys.executable, "-c", HOLDER, str(marks)], env=env) for _ in range(5)]
    peak = 0.0
    while any(p.poll() is None for p in procs):
        peak = max(peak, held())
        time.sleep(0.01)
    assert all(p.returncode == 0 for p in procs)
    assert peak <= 10  # 4 GB each: two at a time
    lines = [line.split() for line in marks.read_text().splitlines()]
    events = sorted((float(at), what) for at, what in lines)
    assert len(events) == 10
    running = most = 0
    for _, what in events:
        running += 1 if what == "start" else -1
        most = max(most, running)
    assert most <= 2  # whether two overlap depends on how fast they start
    assert held() == 0 and tickets() == 0


def test_held_gb_reads_the_lease_of_a_process_without_removing_the_leases_of_dead_ones(tmp_path, monkeypatch):
    monkeypatch.setenv(pool.POOL_DIR_ENV, str(tmp_path))
    leases = tmp_path / "leases"
    leases.mkdir()
    (leases / "a.json").write_text(json.dumps({"pid": 999999, "min_gb": 1, "gb": 12, "label": "x", "since": 0}))
    (leases / "b.json").write_text(json.dumps({"pid": 999999, "min_gb": 1, "gb": 4, "label": "x", "since": 0}))
    assert pool.held_gb(999999) == 16 and pool.held_gb(1) is None
    assert len(list(leases.glob("*.json"))) == 2
