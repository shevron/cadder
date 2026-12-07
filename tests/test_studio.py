"""cadder studio's server and scene encoding, on the demo project (the worker is a real
subprocess)."""

import json
import struct
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from cadder.project import load_project
from cadder.studio import scene
from cadder.studio.server import create_app

FIXTURE = Path(__file__).parent / "fixture"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    root = tmp_path_factory.mktemp("root")
    (root / "src").symlink_to(FIXTURE / "src")
    app = create_app("demo.project:PROJECT", root, static_dir=None, watch=False)
    with TestClient(app) as found:
        yield found


def _walk(node):
    yield node
    for child in node.get("children", ()):
        yield from _walk(child)


def test_project_lists_parts_and_assemblies(client):
    data = client.get("/api/project").json()
    assert data["name"] == "demo"
    assert {"block", "plate"} <= {p["name"] for p in data["parts"]}
    assert "slide" in {a["name"] for a in data["assemblies"]}
    assert data["settings"]["bed_mm"] == [220, 220]
    block = next(p for p in data["parts"] if p["name"] == "block")
    assert block["fields"]["material"] == "petg"  # what tells same-named parts apart in a BOM


def test_assembly_scene_has_the_tree_and_moves_with_a_parameter(client):
    slide = next(a for a in client.get("/api/project").json()["assemblies"] if a["name"] == "slide")
    (parameter, *_) = slide["parameters"]
    low, high = parameter["range"]

    def sled_x(value):
        data = client.get("/api/assembly/slide", params={"values": json.dumps({parameter["name"]: value})}).json()
        nodes = {node["path"]: node for node in _walk(data["root"])}
        assert data["problems"] == []
        sled = next(node for path, node in nodes.items() if node["kind"] == "assembly" and path)
        return sled["placement"][0][3], data

    x_low, data = sled_x(low)
    x_high, _ = sled_x(high)
    assert x_high != pytest.approx(x_low)
    parts = [node for node in _walk(data["root"]) if node["kind"] == "part"]
    assert all(node["part"] in data["parts"] for node in parts)
    assert data["connections"] and all(len(c["own_frame"]) == 4 for c in data["connections"])
    assert data["boms"][""]["total"] == len(parts)


def test_part_info_and_mesh(client):
    block = next(p for p in client.get("/api/project").json()["parts"] if p["name"] == "block")
    info = client.get(f"/api/part/{block['id']}").json()
    assert info["kind"] == "printed" and info["volume_mm3"] > 0 and info["mass_g"] > 0
    assert info["source"]["module"] == "demo.project"
    response = client.get(f"/api/part/{block['id']}/mesh")
    data = response.content
    assert data[:4] == b"CDM1"
    vertices, triangles, colors = struct.unpack("<3I", data[4:16])
    assert vertices > 0 and triangles > 0 and colors > 0
    assert len(data) == -(-(16 + 12 * vertices + 12 * triangles + 16 * colors + 2 * triangles) // 4) * 4


def test_unknown_names_are_404(client):
    assert client.get("/api/assembly/nothing").status_code == 404
    assert client.get("/api/part/nothing").status_code == 404
    assert client.get("/api/assembly/slide", params={"values": "[1]"}).status_code == 400


def _part_id(client, name):
    return next(p["id"] for p in client.get("/api/project").json()["parts"] if p["name"] == name)


def test_fem_state_of_parts(client):
    block = client.get(f"/api/part/{_part_id(client, 'block')}/fem").json()
    assert block["checked_as"] == "block" and block["unchecked"] is None and not block["geometry_checked"]
    assert {"verdict", "result"} <= set(block)
    plate = client.get(f"/api/part/{_part_id(client, 'plate')}/fem", params={"geometry": True}).json()
    assert plate["unchecked"] == "not structural" and plate["result"] is None
    assert client.get("/api/part/nothing/fem").status_code == 404


def test_fem_result_files_are_served_from_the_results_folder(client, tmp_path):
    (tmp_path / "block" / "viz").mkdir(parents=True)
    (tmp_path / "block" / "viz" / "push_sheet.png").write_bytes(b"\x89PNG")
    (tmp_path / "block" / "final.frd").write_text("results")
    (tmp_path / "secret.png").write_bytes(b"\x89PNG")
    state = client.app.state.studio
    state.fem_folder = tmp_path
    try:
        response = client.get("/api/fem/block/files/viz/push_sheet.png")
        assert response.status_code == 200 and response.headers["content-type"] == "image/png"
        assert client.get("/api/fem/block/files/final.frd").status_code == 404  # not a page's file
        assert client.get("/api/fem/block/files/..%2Fsecret.png").status_code == 404
        assert client.get("/api/fem/block/files/viz/none.png").status_code == 404
    finally:
        state.fem_folder = None


def test_fem_check_runs_the_command_and_keeps_its_output(client, monkeypatch):
    import sys
    import time

    from cadder.studio import femjob

    script = "print('block:'); print('  meshing'); raise SystemExit(1)"
    monkeypatch.setattr(femjob, "fem_command", lambda spec, name: [sys.executable, "-c", script])
    assert client.get("/api/fem").json()["state"] in ("none", "finished")
    assert client.post("/api/fem/block").json()["part"] == "block"
    for _ in range(100):
        status = client.get("/api/fem").json()
        if status["state"] == "finished":
            break
        time.sleep(0.05)
    assert status["code"] == 1 and status["output"] == ["block:", "  meshing"] and status["step"] == "meshing"


def test_reload_starts_a_new_worker(client):
    before = client.get("/api/status").json()["generation"]
    assert client.post("/api/reload").json()["generation"] == before + 1
    assert client.get("/api/project").status_code == 200


def test_part_ids_are_per_distinct_part():
    project = load_project("demo.project:PROJECT")
    ids = scene.PartIds()
    first = {name: ids.id(part) for name, part in project.parts().items()}
    assert len(set(first.values())) == len(first)
    assert {name: ids.id(part) for name, part in project.parts().items()} == first
    part = next(iter(project.parts().values()))
    assert scene.fingerprint(part) == scene.fingerprint(part)


def test_plates_and_downloads(client):
    data = client.get("/api/assembly/slide/plates", params={"bed": "100x100", "gap": 3, "height": 50}).json()
    assert data["bed"] == [100, 100] and data["gap"] == 3 and data["height"] == 50
    (plate,) = data["plates"]
    assert plate["setup"] == "petg, default"
    assert sorted(p["name"] for p in plate["parts"]) == ["cover", "sled", "tab", "tab_right"]
    too_tall = client.get("/api/assembly/slide/plates", params={"height": 5}).json()["too_big"]
    assert {p["name"] for p in too_tall} == {"sled", "tab", "tab_right"}
    response = client.get("/api/assembly/slide/plates.zip", params={"bed": "100x100"})
    assert response.headers["content-disposition"] == 'attachment; filename="slide-plates.zip"'
    assert response.content[:2] == b"PK"
    block = next(p for p in client.get("/api/project").json()["parts"] if p["name"] == "block")
    response = client.get(f"/api/part/{block['id']}/stl")
    assert response.headers["content-disposition"] == 'attachment; filename="block.stl"'
    assert len(response.content) == 84 + 50 * struct.unpack("<I", response.content[80:84])[0]
    assert client.get("/api/assembly/slide/plates", params={"bed": "100"}).status_code == 400
    assert client.get("/api/assembly/slide/plates", params={"gap": -1}).status_code == 400
    assert client.get("/api/assembly/slide/plates", params={"height": 0}).status_code == 400


def test_diff_between_revisions(tmp_path, monkeypatch):
    """The Changes tab's diff: a cover hole moved in the working tree, matched by node path."""
    import shutil
    import subprocess
    import time

    pytest.importorskip("manifold3d")
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE, repo, ignore=shutil.ignore_patterns("__pycache__", "build"))
    run = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*run, "init", "-q"], check=True)
    subprocess.run([*run, "add", "."], check=True)
    subprocess.run([*run, "commit", "-qm", "demo"], check=True)
    slide = repo / "src/demo/slide.py"
    slide.write_text(slide.read_text().replace("HOLE_X = (5, 15)", "HOLE_X = (5, 14)"))
    monkeypatch.syspath_prepend(str(repo / "src"))  # the subprocesses import this copy

    app = create_app("demo.project:PROJECT", repo, static_dir=None, watch=False)
    with TestClient(app) as studio:
        assert studio.get("/api/diff").json() == {"state": "none"}
        names = [r["name"] for r in studio.get("/api/revisions").json()["revisions"]]
        assert names[:2] == ["WORKTREE", "HEAD"]
        assert studio.get("/api/diff/data").status_code == 409
        assert studio.post("/api/diff", params={"a": "HEAD", "b": "WORKTREE"}).json()["state"] == "running"
        deadline = time.monotonic() + 300
        while (status := studio.get("/api/diff").json())["state"] == "running":
            assert time.monotonic() < deadline, status
            time.sleep(0.5)
        assert status["state"] == "done", status["error"]
        data = studio.get("/api/diff/data").json()
    parts = {p["name"]: p for p in data["parts"]}
    assert parts["cover"]["status"] == "changed"
    assert parts["block"]["status"] == "unchanged"
    slide_diff = next(a for a in data["assemblies"] if a["name"] == "slide")
    changed = [i for i in slide_diff["instances"] if i["status"] != "unchanged"]
    assert changed
    assert all(i["path"] for i in slide_diff["instances"])
    assert any("cover" in i["path"] and i["status"] == "modified" for i in changed), changed
    assert data["meshes"][changed[0]["meshB"]]


def test_source_folders_skips_folders_that_only_older_revisions_have(tmp_path: Path) -> None:
    from cadder.studio.worker import source_folders

    (tmp_path / "src").mkdir()
    folders = source_folders(tmp_path, ("src", "vendored/src"))
    assert tmp_path / "src" in folders
    assert tmp_path / "vendored" / "src" not in folders


def test_bom_comes_with_the_scene_and_as_csv(client):
    project = client.get("/api/project").json()
    assert project["root_assembly"] == "slide"
    assert [t["assembly"] for t in project["assembly_trees"]] == ["slide", "stack"]
    tree = project["assembly_trees"][0]
    assert tree["path"] == "" and tree["children"]
    data = client.get("/api/assembly/slide").json()
    sub = tree["children"][0]["path"]
    assert set(data["boms"]) == {"", *(n["path"] for n in _walk(tree) if n["path"])}
    response = client.get("/api/assembly/slide/bom.csv", params={"path": sub})
    assert response.headers["content-disposition"] == f'attachment; filename="{sub.rpartition("/")[2]}-bom.csv"'
    rows = response.text.splitlines()
    assert rows[0] == ",".join(data["boms"][sub]["columns"]) and len(rows) == len(data["boms"][sub]["lines"]) + 1
    assert client.get("/api/assembly/slide/bom.csv", params={"path": "nope"}).status_code == 404
