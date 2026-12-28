"""The committed verdicts file (``fem/verdicts.toml``): reading it, and recording one entry.

Several ``cadder fem`` processes may run at once (one per part, the way to use several cores),
so recording is a locked read-modify-write and the file is replaced atomically: no run loses
another's verdict, and a reader never sees a half-written file.

An entry's ``spec`` is the :func:`data_hash` of what was checked; :func:`is_current` compares them.
"""

import contextlib
import hashlib
import json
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

#: Numbers are rounded to this many decimals before hashing, so that the last digits of a matrix
#: product don't count.
_HASH_DECIMALS = 9


def data_hash(data: object) -> str:
    """Hash of JSON-ready data by its values: equal numbers count as equal however they are written
    (``484`` and ``484.0``, ``0.0`` and ``-0.0``)."""
    return _text_hash(_uniform(data))


def is_current(recorded: str | None, data: object) -> bool:
    """Whether the hash ``recorded`` in an entry is that of ``data``. Entries made before numbers
    were hashed by value have the hash of the text; they stay current while the text is the same."""
    return recorded in (data_hash(data), _text_hash(data))


def _text_hash(data: object) -> str:
    """Hash of the data's JSON text."""
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def _uniform(data: object) -> object:
    """``data`` with every number a rounded float, and no negative zeros."""
    if isinstance(data, dict):
        return {key: _uniform(value) for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [_uniform(value) for value in data]
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        return round(float(data), _HASH_DECIMALS) + 0.0  # -0.0 + 0.0 is 0.0
    return data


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
