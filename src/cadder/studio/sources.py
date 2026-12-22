"""What the studio's server, build worker and its handlers share: the source files a project's
geometry comes from, and the error for a name it doesn't have."""

import hashlib
from pathlib import Path

import cadder

#: Files whose change may change the geometry
SOURCE_SUFFIXES = (".py", ".toml", ".svg", ".cpsk", ".json")


class NotFoundError(KeyError):
    """The project has no assembly or part of that name or id."""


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
