"""The committed verdicts file (``fem/verdicts.toml``): reading it, and recording one entry.

Several ``cadder fem`` processes may run at once (one per part, the way to use several cores),
so recording is a locked read-modify-write and the file is replaced atomically: no run loses
another's verdict, and a reader never sees a half-written file.
"""

import contextlib
import hashlib
import os
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: no lock (run the checks one after another there)
    fcntl = None  # type: ignore[assignment]

HEADER = "# Last FEM verdict per part (written by the `fem` command)."


def read(path: Path | None) -> dict[str, dict[str, str]]:
    """The file's entries by part (or assembly check) name; none if there is no file."""
    if path is None or not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Hold an exclusive lock for ``path`` (a lock file in the temp folder, not beside it)."""
    if fcntl is None:
        yield
        return
    key = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
    with (Path(tempfile.gettempdir()) / f"cadder-verdicts-{key}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def record(path: Path, name: str, entry: dict[str, str]) -> None:
    """Set the entry ``name`` (sorted by name in the file), keeping every other entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        entries = read(path) | {name: entry}
        lines = [HEADER, ""]
        for key in sorted(entries):
            lines.append(f"[{key}]")
            lines += [f'{k} = "{v}"' for k, v in entries[key].items()]
            lines.append("")
        handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        with os.fdopen(handle, "w") as f:
            f.write("\n".join(lines))
        Path(temp).replace(path)
