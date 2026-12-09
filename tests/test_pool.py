"""The machine-wide memory pool of the FEM solves (``cadder.fem.pool``): no CalculiX, a 10 GB budget."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cadder.fem import pool
from cadder.fem.ccx import SolverMemoryError


@pytest.fixture(autouse=True)
def budget(monkeypatch):
    monkeypatch.setenv(pool.MEMORY_ENV, "10")
    monkeypatch.setattr(pool, "POLL_S", 0.02)


def held() -> float:
    """GB the leases in the pool directory hold."""
    return sum(json.loads(f.read_text())["gb"] for f in (pool.pool_dir() / "leases").glob("*.json"))


def tickets() -> int:
    return len(list((pool.pool_dir() / "tickets").glob("*.json")))


def wait_until(condition, seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def take(min_gb: float, want_gb: float, label: str, got: dict, release: threading.Event) -> threading.Thread:
    """A job in a thread that holds its lease until ``release`` is set."""

    def job() -> None:
        with pool.acquire(min_gb, want_gb, label) as lease:
            got[label] = lease
            release.wait(5)

    thread = threading.Thread(target=job)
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


def test_first_come_first_served_with_backfill():
    got: dict = {}
    gates = {name: threading.Event() for name in ("holder", "head", "small", "next")}
    threads = [take(6, 6, "holder", got, gates["holder"])]
    wait_until(lambda: "holder" in got)  # 4 GB free
    threads.append(take(8, 8, "head", got, gates["head"]))  # can't start
    wait_until(lambda: tickets() == 1)
    threads.append(take(1, 1, "small", got, gates["small"]))  # fits: goes first
    wait_until(lambda: "small" in got)
    assert "head" not in got
    threads.append(take(4, 4, "next", got, gates["next"]))  # 3 free: queued behind the head
    wait_until(lambda: tickets() == 2)
    gates["holder"].set()
    gates["small"].set()
    wait_until(lambda: "head" in got)  # the head before the later one
    assert "next" not in got
    gates["head"].set()
    wait_until(lambda: "next" in got)
    gates["next"].set()
    for thread in threads:
        thread.join()


def test_backfill_stops_after_the_head_has_been_passed_long_enough(monkeypatch):
    monkeypatch.setattr(pool, "BACKFILL_PATIENCE_S", 0.0)
    got: dict = {}
    release = threading.Event()
    holder = take(6, 6, "holder", got, release)
    wait_until(lambda: "holder" in got)
    head = take(8, 8, "head", got, threading.Event())
    wait_until(lambda: tickets() == 1)
    small = take(1, 1, "small", got, threading.Event())
    wait_until(lambda: tickets() == 2)
    time.sleep(0.2)
    assert "small" not in got
    release.set()
    holder.join()
    wait_until(lambda: "head" in got)
    head.join()
    small.join()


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

    thread = threading.Thread(target=later)
    thread.start()
    time.sleep(0.2)
    assert not gone.is_set() and live.exists()
    live.unlink()
    thread.join(5)
    assert gone.is_set()
    assert any("waiting for 10 GB" in line and "ghost 10 GB" in line for line in lines)


def test_an_interrupted_waiter_leaves_no_ticket():
    live = plant("leases", os.getpid(), 10)
    interrupted = threading.Event()

    def waiting() -> None:
        try:
            with pool.acquire(5, 5, "waiter"):
                pass
        except KeyboardInterrupt:
            interrupted.set()

    thread = threading.Thread(target=waiting)
    thread.start()
    wait_until(lambda: tickets() == 1)
    ctypes_raise(thread, KeyboardInterrupt)
    thread.join(5)
    assert interrupted.is_set() and tickets() == 0
    live.unlink()


def ctypes_raise(thread: threading.Thread, exception: type[BaseException]) -> None:
    """Raise ``exception`` in ``thread`` the way Ctrl-C does in the main thread."""
    import ctypes

    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread.ident), ctypes.py_object(exception))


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
    assert 0 < peak <= 10  # 4 GB each: two at a time
    events = sorted(line.split() for line in marks.read_text().splitlines())
    running = most = 0
    for _, what in events:
        running += 1 if what == "start" else -1
        most = max(most, running)
    assert most == 2
    assert held() == 0 and tickets() == 0
