"""Tests for the design diff (``cadder.diff``): STL reading, measuring, part comparison."""

import struct
import subprocess
import zlib
from functools import partial
from pathlib import Path

import numpy as np
import pytest

from cadder.diff.boolean import solid_diff
from cadder.diff.compare import Status, compare_snapshots, format_report
from cadder.diff.snapshot import BuildConfig, PartFile, Snapshot, take_snapshot
from cadder.diff.stlio import measure, read_stl, same_surface

# Corner indices of a box's 12 triangles, outward facing.
_FACES = [
    (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
    (2, 3, 7), (2, 7, 6), (1, 2, 6), (1, 6, 5), (3, 0, 4), (3, 4, 7),
]  # fmt: skip


def box(x: float, y: float, z: float, at: float = 0.0) -> np.ndarray:
    """Triangles of a box with one corner at (at, 0, 0)."""
    corners = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])
    corners = corners * np.array([x, y, z]) + np.array([at, 0, 0])
    return np.array([[corners[i], corners[j], corners[k]] for i, j, k in _FACES], dtype=np.float64)


def write_ascii(path: Path, tris: np.ndarray) -> Path:
    lines = ["solid t"]
    for t in tris:
        lines.append("facet normal 0 0 0\nouter loop")
        lines += [f"vertex {v[0]:.6f} {v[1]:.6f} {v[2]:.6f}" for v in t]
        lines.append("endloop\nendfacet")
    lines.append("endsolid t")
    path.write_text("\n".join(lines))
    return path


def write_binary(path: Path, tris: np.ndarray) -> Path:
    body = b"".join(struct.pack("<3f", 0, 0, 0) + struct.pack("<9f", *t.flatten()) + b"\0\0" for t in tris)
    path.write_bytes(b"\0" * 80 + struct.pack("<I", len(tris)) + body)
    return path


def snap(label: str, **parts: Path | None) -> Snapshot:
    return Snapshot(label, label, {n: PartFile(p) for n, p in parts.items()})


def test_measure_box(tmp_path: Path) -> None:
    stats = measure(read_stl(write_ascii(tmp_path / "a.stl", box(2, 3, 4))))
    assert stats.volume == pytest.approx(24)
    assert stats.size == pytest.approx((2, 3, 4))
    assert stats.centroid == pytest.approx((1, 1.5, 2))


def test_binary_and_ascii_agree(tmp_path: Path) -> None:
    triangles = box(2, 3, 4)
    a = measure(read_stl(write_ascii(tmp_path / "a.stl", triangles)))
    b = measure(read_stl(write_binary(tmp_path / "b.stl", triangles)))
    assert a.hash == b.hash


def test_hash_ignores_facet_order_and_start_vertex() -> None:
    triangles = box(2, 3, 4)
    shuffled = np.roll(triangles[::-1], 1, axis=1)
    assert measure(triangles).hash == measure(shuffled).hash
    assert measure(triangles).hash != measure(box(2, 3, 4.1)).hash


def test_same_surface_tolerates_noise() -> None:
    triangles = box(2, 3, 4)
    assert same_surface(triangles, triangles + 1e-5, 1e-3)
    assert not same_surface(triangles, box(2, 3, 4.1), 1e-3)


def test_compare_statuses(tmp_path: Path) -> None:
    f = {n: write_ascii(tmp_path / f"{n}.stl", t) for n, t in {
        "same": box(1, 1, 1), "taller": box(1, 1, 1), "taller2": box(1, 1, 2),
        "gone": box(1, 1, 1), "new": box(2, 2, 2), "moved": box(1, 1, 1, at=5),
    }.items()}  # fmt: skip
    before = snap("A", same=f["same"], taller=f["taller"], gone=f["gone"], moved=f["same"])
    after = snap("B", same=f["same"], taller=f["taller2"], new=f["new"], moved=f["moved"])
    got = {c.name: c for c in compare_snapshots(before, after)}
    assert {n: c.status for n, c in got.items()} == {
        "same": Status.UNCHANGED, "taller": Status.CHANGED, "gone": Status.REMOVED,
        "new": Status.ADDED, "moved": Status.CHANGED,
    }  # fmt: skip
    assert got["taller"].volume_delta == pytest.approx(1)
    assert got["taller"].size_delta == pytest.approx((0, 0, 1))
    assert got["moved"].shift == pytest.approx((5, 0, 0))
    text = format_report(before, after, list(got.values()), show_all=False)
    assert "same" not in text.split("\n\n", 1)[1]
    assert "taller" in text


def test_part_without_stl_is_an_error(tmp_path: Path) -> None:
    ok = write_ascii(tmp_path / "ok.stl", box(1, 1, 1))
    before = snap("A", p=ok)
    after = Snapshot("B", "B", {"p": PartFile(None, "Traceback\nValueError: boom")})
    (change,) = compare_snapshots(before, after)
    assert change.status is Status.ERROR
    assert "boom" in change.note


def test_snapshot_of_a_commit_leaves_no_worktree(tmp_path: Path) -> None:
    """A snapshot of a revision without the package reports a build error, not a crash."""
    repo = tmp_path / "repo"
    repo.mkdir()
    run = ["git", "-C", str(repo)]
    subprocess.run([*run, "init", "-q"], check=True)
    (repo / "f.txt").write_text("x")
    subprocess.run([*run, "add", "."], check=True)
    subprocess.run([*run, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c"], check=True)
    config = BuildConfig("nothing.project:PROJECT")
    result = take_snapshot(repo, "HEAD", tmp_path / "cache", config)
    assert result.parts == {}
    assert result.error
    worktrees = subprocess.run([*run, "worktree", "list"], capture_output=True, text=True, check=True).stdout
    assert len(worktrees.strip().splitlines()) == 1


def test_report_embeds_changed_meshes_only(tmp_path: Path) -> None:
    import base64
    import json
    import re

    from cadder.diff.report import write_report

    same = write_ascii(tmp_path / "same.stl", box(1, 1, 1))
    tall = write_ascii(tmp_path / "tall.stl", box(1, 1, 2))
    before = snap("A", same=same, tall=same)
    after = snap("B", same=same, tall=tall)
    changes = compare_snapshots(before, after)
    template = tmp_path / "report.html"  # the built page's shape (studio-app/report.html)
    template.write_text('<script type="application/json" id="cadder-diff">__CADDER_DIFF_DATA__</script>')
    path = write_report(before, after, changes, tmp_path / "out", template=template)
    html = path.read_text()
    assert "__CADDER_DIFF_DATA__" not in html
    match = re.search(r'id="cadder-diff">(.*)</script>', html)
    assert match
    data = json.loads(match.group(1))
    parts = {p["name"]: p for p in data["parts"]}
    assert parts["same"]["meshA"] is None
    raw = zlib.decompress(base64.b64decode(data["meshes"][parts["tall"]["meshB"]]))
    assert len(raw) == 12 * 9 * 4  # 12 triangles, float32
    assert parts["tall"]["volume_delta"] == pytest.approx(1)


def test_report_needs_the_built_page(tmp_path: Path) -> None:
    from cadder.diff.report import write_report

    same = write_ascii(tmp_path / "same.stl", box(1, 1, 1))
    before, after = snap("A", same=same), snap("B", same=same)
    with pytest.raises(FileNotFoundError, match="make studio"):
        write_report(before, after, compare_snapshots(before, after), tmp_path, template=tmp_path / "missing.html")


def test_solid_diff_rejects_an_open_mesh() -> None:
    closed = box(1, 1, 1)
    with pytest.raises(ValueError, match="mesh is not a closed solid"):
        solid_diff(closed, closed[:-1])


def test_solid_diff_keeps_disjoint_additions() -> None:
    original = box(1, 1, 1)
    additions = [box(1, 1, 1, at=3), box(1, 1, 2, at=6)]
    result = solid_diff(original, np.concatenate([original, *additions]))
    assert result.added_volume == pytest.approx(3)
    assert result.added is not None
    assert same_surface(result.added, np.concatenate(additions), tolerance=1e-6)
    assert result.removed is None


def test_solid_diff_of_boxes() -> None:
    from cadder.diff.boolean import solid_diff

    # A 1×1×1 box grows to 1×1×2 and loses nothing; a box shifted by 0.5 in x gains and loses
    # a 0.5×1×1 slab.
    grown = solid_diff(box(1, 1, 1), box(1, 1, 2))
    assert grown.added_volume == pytest.approx(1)
    assert grown.removed is None
    moved = solid_diff(box(1, 1, 1), box(1, 1, 1, at=0.5))
    assert moved.added_volume == pytest.approx(0.5)
    assert moved.removed_volume == pytest.approx(0.5)
    same = solid_diff(box(1, 1, 1), box(1, 1, 1))
    assert same.added is None
    assert same.removed is None


def test_solid_diff_ignores_slivers() -> None:
    from cadder.diff.boolean import solid_diff

    result = solid_diff(box(10, 10, 10), box(10, 10, 10.00005))  # 0.005 mm³
    assert result.added is None
    assert result.removed is None


def _asm(tmp_path: Path, name: str, items: list[np.ndarray]) -> Path:
    path = tmp_path / f"{name}.npz"
    np.savez(path, **{f"i{k}": t.astype(np.float32) for k, t in enumerate(items)})
    return path


def test_assembly_instances_matched_by_geometry(tmp_path: Path) -> None:
    from cadder.diff.assembly import InstanceStatus, compare_assembly

    before = _asm(
        tmp_path,
        "a",
        [box(1, 1, 1), box(2, 1, 1), box(3, 3, 3, at=50), box(4, 1, 1, at=-40)],
    )
    after = _asm(
        tmp_path,
        "b",
        [
            box(1, 1, 1),  # unchanged
            box(2, 1, 1, at=10),  # moved
            box(3, 3, 3.5, at=50),  # modified (taller)
            box(1, 1, 1, at=90),  # added; the 4 mm box is removed
        ],
    )
    change = compare_assembly("asm", before, after, {box(2, 1, 1)[:, :, 0].size * 0 + 2.0: "bar"})
    by_status = {i.status: i for i in change.instances}
    assert change.status == "changed"
    assert [i.status for i in change.instances].count(InstanceStatus.UNCHANGED) == 1
    assert by_status[InstanceStatus.MOVED].shift == pytest.approx((10, 0, 0))
    assert by_status[InstanceStatus.MOVED].label == "bar"  # labelled by the part with the same volume
    assert by_status[InstanceStatus.MODIFIED].after is not None
    assert by_status[InstanceStatus.ADDED].before is None
    assert by_status[InstanceStatus.ADDED].label == "item 3 (1 mm³)"  # no part has its volume
    assert not by_status[InstanceStatus.ADDED].printed
    assert by_status[InstanceStatus.REMOVED].after is None


def test_identical_assemblies_are_unchanged(tmp_path: Path) -> None:
    from cadder.diff.assembly import compare_assembly

    items = [box(1, 1, 1), box(1, 1, 1, at=5), box(2, 2, 2)]
    change = compare_assembly("asm", _asm(tmp_path, "a", items), _asm(tmp_path, "b", items), {})
    assert change.status == "unchanged"


def test_assembly_instances_matched_by_path(tmp_path: Path) -> None:
    """With node paths (assembly models), two equal parts that swap places moved; geometry
    matching would call them unchanged."""
    from cadder.diff.assembly import InstanceStatus, compare_assembly

    def asm(name: str, items: dict[str, np.ndarray]) -> Path:
        path = tmp_path / f"{name}.npz"
        keys = [f"i{k}" for k in range(len(items))]
        arrays = {key: tris.astype(np.float32) for key, tris in zip(keys, items.values(), strict=True)}
        parts = [path.rsplit("/", 1)[-1].rstrip("0123456789_") for path in items]
        np.savez(path, keys=np.array(keys), paths=np.array(list(items)), parts=np.array(parts), **arrays)
        return path

    before = asm("a", {"left/pad": box(1, 1, 1), "right/pad": box(1, 1, 1, at=10), "old": box(2, 2, 2, at=-20)})
    after = asm("b", {"left/pad": box(1, 1, 1, at=10), "right/pad": box(1, 1, 1), "new": box(3, 3, 3, at=30)})
    change = compare_assembly("asm", before, after, {1.0: "pad"})
    by_path = {i.path: i for i in change.instances}
    assert by_path["left/pad"].status is InstanceStatus.MOVED
    assert by_path["left/pad"].shift == pytest.approx((10, 0, 0))
    assert by_path["left/pad"].label == "left/pad (pad)"
    assert by_path["left/pad"].printed
    assert by_path["old"].status is InstanceStatus.REMOVED
    assert by_path["new"].status is InstanceStatus.ADDED
    assert not by_path["new"].printed


def _commit(git: list[str], message: str) -> str:
    """Commit everything and return the new revision."""
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", message], check=True)
    return subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def _git_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """A repository with two commits: params.py and a part module changed, FEM verdict re-run."""
    repo = tmp_path / "gitrepo"
    (repo / "src/demo/parts").mkdir(parents=True)
    (repo / "fem").mkdir()
    run = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*run, "init", "-q"], check=True)

    commit = partial(_commit, run)

    (repo / "src/demo/params.py").write_text("W = 1\n")
    (repo / "src/demo/parts/p.py").write_text("T = 2\n")
    (repo / "fem/verdicts.toml").write_text('[p]\nverdict = "PASS"\n[q]\nverdict = "PASS"\n')
    first = commit("first")
    (repo / "src/demo/params.py").write_text("W = 2\n")
    (repo / "src/demo/parts/p.py").write_text("T = 3\n")
    (repo / "fem/verdicts.toml").write_text('[p]\nverdict = "FAIL"\n[q]\nverdict = "PASS"\n')
    return repo, first, commit("second")


def test_source_info_between_commits(tmp_path: Path) -> None:
    from cadder.diff.source import changed_files, commit_log, fem_hints, file_diff

    repo, first, second = _git_repo(tmp_path)
    assert commit_log(repo, first, second) == [f"{second[:7]} second"]
    files = {f.path: f for f in changed_files(repo, first, second)}
    assert set(files) == {"src/demo/params.py", "src/demo/parts/p.py"}
    diff = file_diff(repo, first, second, "src/demo/parts/p.py")
    assert "-T = 2" in diff
    assert "+T = 3" in diff
    assert "diff --git" not in diff
    hints = fem_hints(repo, first, second, ["p", "q", "none"])
    assert hints["p"] == "re-checked PASS → FAIL"
    assert "not re-run" in hints["q"]
    assert "none" not in hints


def test_source_info_against_worktree(tmp_path: Path) -> None:
    from cadder.diff.snapshot import WORKTREE
    from cadder.diff.source import changed_files

    repo, _, second = _git_repo(tmp_path)
    (repo / "src/demo/params.py").write_text("W = 3\n")
    files = changed_files(repo, second, WORKTREE)
    assert [f.path for f in files] == ["src/demo/params.py"]
    assert changed_files(repo, WORKTREE, WORKTREE) == []


def test_revisions_lists_what_can_be_compared(tmp_path: Path) -> None:
    from cadder.diff.snapshot import WORKTREE
    from cadder.diff.source import revisions

    repo, first, second = _git_repo(tmp_path)
    found = revisions(repo)
    names = [r["name"] for r in found]
    assert names[:2] == [WORKTREE, "HEAD"]
    assert second[:7] in found[1]["label"]
    assert {first, second} <= set(names)
    assert any(r["label"].startswith("branch ") for r in found)


def test_snapshot_builds_the_project_of_a_revision(tmp_path: Path) -> None:
    """The driver imports the project from the revision's own tree."""
    import shutil

    repo = tmp_path / "repo"
    shutil.copytree(Path(__file__).parent / "fixture", repo)
    run = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*run, "init", "-q"], check=True)
    subprocess.run([*run, "add", "."], check=True)
    subprocess.run([*run, "commit", "-qm", "demo"], check=True)
    config = BuildConfig("demo.project:PROJECT", ("src",))
    snapshot = take_snapshot(repo, "HEAD", tmp_path / "cache", config)
    assert snapshot.error is None, snapshot.error
    # made parts (printed or cut), not the purchased rail or the reference floor
    assert sorted(snapshot.parts) == ["block", "cover", "plate", "sled", "tab", "tab_right", "tag"]
    assert snapshot.parts["block"].source == "src/demo/project.py"
    assert sorted(snapshot.assemblies) == ["sled", "slide", "stack"]


def _fails_to_build(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    """Make the snapshot of revision ``bad`` fail to build, as one that needs a missing module does."""
    from cadder.diff import run as diff_run

    def fake(_repo: Path, rev: str, _cache: Path, _config: BuildConfig) -> Snapshot:
        if rev == bad:
            return Snapshot(
                rev, rev, error="Traceback (most recent call last):\nModuleNotFoundError: No module named 'gone'"
            )
        return Snapshot(rev, rev, {"p": PartFile(None)})

    monkeypatch.setattr(diff_run, "take_snapshot", fake)


def test_a_revision_that_cannot_be_built_is_an_error_not_every_part_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from demo.project import PROJECT

    from cadder.diff.run import DiffError, run_diff

    _fails_to_build(monkeypatch, "OLD")
    with pytest.raises(
        DiffError, match="the base revision OLD could not be built: ModuleNotFoundError: No module named 'gone'"
    ):
        run_diff(PROJECT, "OLD", "WORKTREE", tmp_path)
    _fails_to_build(monkeypatch, "WORKTREE")
    with pytest.raises(DiffError, match="the revision WORKTREE could not be built"):
        run_diff(PROJECT, "HEAD", "WORKTREE", tmp_path)


def test_the_diff_and_fem_changed_since_commands_exit_1_naming_the_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from demo.project import PROJECT
    from typer.testing import CliRunner

    from cadder.cli import make_app

    _fails_to_build(monkeypatch, "OLD")
    app = make_app(PROJECT)
    for args in (["diff", "OLD", "--no-html", "--out", str(tmp_path)], ["fem", "--changed-since", "OLD"]):
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 1, result.output
        assert "the base revision OLD could not be built: ModuleNotFoundError" in result.output
