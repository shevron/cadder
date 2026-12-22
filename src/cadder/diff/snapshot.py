"""Build the made parts (printed or cut) of one revision (a git commit or the working tree).

A commit is checked out into a temporary ``git worktree`` and built in a subprocess with that
tree's own source folders on the path, so two revisions never share one interpreter. Results are
cached by commit hash in ``build/diff/snapshots/``; the working tree is rebuilt every time.
"""

import json
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

#: Name of the revision that means "the files on disk right now".
WORKTREE = "WORKTREE"

_DRIVER = textwrap.dedent(
    """\
    import importlib, inspect, json, sys, traceback
    from pathlib import Path
    root, out, config = Path(sys.argv[1]).resolve(), Path(sys.argv[2]), json.loads(sys.argv[3])
    for folder in reversed(config["source_dirs"]):
        if (root / folder).is_dir():
            sys.path.insert(0, str(root / folder))
    out.mkdir(parents=True, exist_ok=True)
    result = {"parts": {}, "error": None, "version": 3}


    def load(spec):
        module_name, _, attribute = spec.partition(":")
        module = importlib.import_module(module_name)
        here = Path(module.__file__).resolve()
        if not here.is_relative_to(root):
            raise ImportError(f"revision has no {module_name}; imported {here}")
        return getattr(module, attribute)


    def builder(item):
        return getattr(item, "build", item)  # a Part / Assembly, or a bare build function


    def assembly_items(assembly):
        # a function giving the assembly's items: (node path, part name, placed solid); the
        # path and name are None for revisions whose assemblies have no model
        if hasattr(assembly, "model"):
            def items():
                for placed in assembly.model().walk():
                    solid = placed.part.solid()
                    if placed.placement != [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]:
                        solid = solid.align(placed.placement)
                    yield placed.path, placed.part.name, solid
            return items
        build = assembly.solids if hasattr(assembly, "solids") else assembly.build  # older ones: build
        return lambda: ((None, None, solid) for solid in build())


    def part_builder(part):  # its print geometry, and where its code is (old revisions: build)
        if hasattr(part, "print_solid"):
            return part.print_solid, getattr(part, "builder", None) or type(part)
        return part.build, part.build


    def made(part):  # printed or cut (older revisions: exported as STL)
        kind = getattr(part, "kind", None)
        return kind.made if kind is not None else part.stl


    PARTS, ASSEMBLIES = {}, {}
    try:
        from cadder.cad import export

        try:
            project = load(config["spec"])
            PARTS = {n: part_builder(p) for n, p in project.parts().items() if made(p)}
            ASSEMBLIES = {n: assembly_items(a) for n, a in project.assemblies().items()}
        except ImportError:  # a revision from before the project used cadder
            for parts_spec, assemblies_spec in config["legacy"]:
                try:
                    PARTS = {n: (builder(v), builder(v)) for n, v in load(parts_spec).items()}
                except ImportError:
                    continue
                try:
                    ASSEMBLIES = {n: assembly_items(v) for n, v in load(assemblies_spec).items()}
                except Exception:
                    ASSEMBLIES = {}
                break
            else:
                raise
    except Exception:
        result["error"] = traceback.format_exc()
    for name, (build, code) in PARTS.items():
        try:
            export(build(), str(out / (name + ".stl")))
            try:
                src = str(Path(inspect.getsourcefile(code)).resolve().relative_to(root))
            except Exception:
                src = None
            result["parts"][name] = {"file": name + ".stl", "error": None, "source": src}
        except Exception:
            result["parts"][name] = {"file": None, "error": traceback.format_exc(limit=3)}
    result["assemblies"] = {}
    try:
        import numpy as np
    except Exception:
        ASSEMBLIES = {}
    for name, build in ASSEMBLIES.items():
        try:
            arrays, keys, paths, parts = {}, [], [], []
            for i, (path, part, item) in enumerate(build()):
                verts, faces = item.mesh()
                # faces may be polygons: fan-triangulate them
                tri = [(f[0], f[k], f[k + 1]) for f in faces for k in range(1, len(f) - 1)]
                if tri:
                    arrays["i%d" % i] = np.asarray(verts, dtype=np.float32)[np.asarray(tri)]
                    keys.append("i%d" % i)
                    paths.append(path or "")
                    parts.append(part or "")
            if any(paths):  # each item's node path and part name (assemblies with a model)
                arrays.update(keys=np.asarray(keys), paths=np.asarray(paths), parts=np.asarray(parts))
            np.savez(out / ("asm_" + name + ".npz"), **arrays)
            result["assemblies"][name] = {"file": "asm_" + name + ".npz", "error": None}
        except Exception:
            result["assemblies"][name] = {"file": None, "error": traceback.format_exc(limit=3)}
    (out / "parts.json").write_text(json.dumps(result, indent=1))
    """
)


@dataclass(frozen=True)
class BuildConfig:
    """How to build a revision of a project: what to import and from where."""

    spec: str  #: the project's ``"package.module:PROJECT"``
    source_dirs: tuple[str, ...] = ("src",)  #: put on ``sys.path``, relative to the tree's root
    #: ``(parts registry, assemblies registry)`` specs for revisions from before the project
    #: used cadder: dicts of build functions or of objects with a ``build`` method
    legacy: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PartFile:
    """One built part: its STL (or why there is none)."""

    path: Path | None
    error: str | None = None
    source: str | None = None  #: the module that defines it, relative to the repository root


@dataclass
class Snapshot:
    """The made parts (printed or cut) of one revision."""

    label: str  #: what the user asked for ("HEAD", "main~3", "WORKTREE")
    commit: str  #: full hash, or ``WORKTREE``
    parts: dict[str, PartFile] = field(default_factory=dict)
    assemblies: dict[str, PartFile] = field(default_factory=dict)  #: path is an .npz of items
    error: str | None = None  #: the revision could not be built at all


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def resolve(repo: Path, rev: str) -> str:
    """The commit hash of ``rev``, or ``WORKTREE``."""
    if rev == WORKTREE:
        return WORKTREE
    return _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}")


def _build(tree: Path, out_dir: Path, config: BuildConfig) -> Snapshot:
    """Run the driver in ``tree`` and read back its manifest."""
    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "driver.py"
        driver.write_text(_DRIVER)
        # the driver puts the tree's source folders first on sys.path
        settings = json.dumps({"spec": config.spec, "source_dirs": config.source_dirs, "legacy": config.legacy})
        proc = subprocess.run(
            [sys.executable, str(driver), str(tree), str(out_dir), settings],
            cwd=tree,
            capture_output=True,
            text=True,
            check=False,
        )
    if not (out_dir / "parts.json").exists():
        return Snapshot(label="", commit="", error=f"build failed:\n{proc.stdout}\n{proc.stderr}")
    return _read_manifest(out_dir)


def _read_manifest(out: Path) -> Snapshot:
    data = json.loads((out / "parts.json").read_text())
    snap = Snapshot(label="", commit="", error=data["error"])
    for name, entry in data["parts"].items():
        file = out / entry["file"] if entry["file"] else None
        snap.parts[name] = PartFile(file, entry["error"], entry.get("source"))
    for name, entry in data.get("assemblies", {}).items():
        file = out / entry["file"] if entry["file"] else None
        snap.assemblies[name] = PartFile(file, entry["error"])
    return snap


def take_snapshot(repo: Path, rev: str, cache_dir: Path, config: BuildConfig) -> Snapshot:
    """Build all parts and assemblies of ``rev`` (cached for commits)."""
    commit = resolve(repo, rev)
    if commit == WORKTREE:
        out = cache_dir / WORKTREE
        if out.exists():
            for old in out.glob("*"):
                old.unlink()
        snap = _build(repo, out, config)
    else:
        out = cache_dir / commit
        if (out / "parts.json").exists() and json.loads((out / "parts.json").read_text()).get("version", 1) >= 3:
            snap = _read_manifest(out)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                tree = Path(tmp) / "tree"
                _git(repo, "worktree", "add", "--detach", str(tree), commit)
                try:
                    snap = _build(tree, out, config)
                finally:
                    _git(repo, "worktree", "remove", "--force", str(tree))
    snap.label, snap.commit = rev, commit
    return snap
