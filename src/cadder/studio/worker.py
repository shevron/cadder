"""The build worker: a subprocess that imports the project and answers the studio server's
requests (the project, an assembly's scene, a part's information and mesh).

Project code runs only here, so a crash or a hang in it never takes the server down, and a
source change is picked up by starting a new worker. Meshes are cached on disk under
``build/studio/meshes/``, by a hash of the sources and of the part's fields.
"""

import hashlib
import multiprocessing
import threading
import traceback
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import cadder

#: Files whose change may change the geometry
SOURCE_SUFFIXES = (".py", ".toml", ".svg", ".cpsk", ".json")


class NotFoundError(KeyError):
    """The project has no assembly or part of that name or id."""


class WorkerError(RuntimeError):
    """The project raised an error (the message has its traceback), or the worker died."""


def source_folders(root: Path, source_dirs: tuple[str, ...]) -> list[Path]:
    """The folders the project's geometry comes from: its source folders that exist (a project
    may list one that only older revisions have) and cadder's own."""
    return [*(root / name for name in source_dirs if (root / name).is_dir()), Path(cadder.__file__).parent]


def sources_hash(folders: list[Path]) -> str:
    """A hash of the source files' names, sizes and modification times."""
    digest = hashlib.sha256()
    for folder in folders:
        for path in sorted(folder.rglob("*")):
            if path.suffix in SOURCE_SUFFIXES and "__pycache__" not in path.parts:
                stat = path.stat()
                digest.update(f"{path}:{stat.st_size}:{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()[:16]


def serve(spec: str, cache_dir: str, conn: Connection) -> None:
    """The worker's loop (in the subprocess): answer ``(operation, args)`` requests with
    ``("ok", result)``, ``("not_found", message)`` or ``("error", traceback)``."""
    from cadder.studio.handlers import Handlers

    try:
        handlers: Handlers | None = Handlers(spec, Path(cache_dir))
        failure = ""
    except Exception:
        handlers, failure = None, traceback.format_exc()
    while True:
        try:
            operation, args = conn.recv()
        except EOFError, KeyboardInterrupt:
            return
        if handlers is None:
            conn.send(("error", f"the project could not be loaded:\n{failure}"))
            continue
        try:
            conn.send(("ok", handlers.handle(operation, args)))
        except NotFoundError as error:
            conn.send(("not_found", str(error.args[0] if error.args else error)))
        except Exception:
            conn.send(("error", traceback.format_exc()))


class Worker:
    """The server's handle on the build worker: one request at a time; restarted on a reload
    or after it died."""

    def __init__(self, spec: str, cache_dir: Path) -> None:
        self.spec = spec
        self.cache_dir = cache_dir
        self._lock = threading.Lock()
        self._process: multiprocessing.process.BaseProcess | None = None
        self._conn: Connection | None = None
        self.generation = 0  #: how many workers have started (the page reloads its data on a change)

    def _start(self) -> None:
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=serve, args=(self.spec, str(self.cache_dir), child), daemon=True)
        process.start()
        child.close()
        self._process, self._conn = process, parent
        self.generation += 1

    def call(self, operation: str, *args: Any) -> Any:
        """Ask the worker; raises :class:`NotFoundError` or :class:`WorkerError`."""
        with self._lock:
            if self._conn is None:
                self._start()
            assert self._conn is not None
            try:
                self._conn.send((operation, args))
                status, result = self._conn.recv()
            except (EOFError, BrokenPipeError, ConnectionResetError) as error:
                self._stop()
                raise WorkerError(f"the build worker stopped ({error!r}); it restarts on the next request") from None
        if status == "not_found":
            raise NotFoundError(result)
        if status == "error":
            raise WorkerError(result)
        return result

    def restart(self) -> None:
        """Stop the worker; the next request starts a new one (with the current sources)."""
        with self._lock:
            self._stop()
            self._start()

    def _stop(self) -> None:
        if self._conn is not None:
            self._conn.close()
        if self._process is not None and self._process.is_alive():
            self._process.terminate()
            self._process.join(5)
        self._process, self._conn = None, None

    def close(self) -> None:
        """Stop the worker for good."""
        with self._lock:
            self._stop()
