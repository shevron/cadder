"""cadder studio's server and scene encoding, on the demo project (the worker is a real
subprocess)."""

import io
import json
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote

import numpy as np
import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient
from PIL import Image

from cadder.cad._occt_step import read_step
from cadder.project import load_project
from cadder.studio import femjob, scene
from cadder.studio.server import _download, create_app
from cadder.studio.sources import source_folders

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
    kinds = {node["path"]: data["parts"][node["part"]]["kind"] for node in parts}  # the tree's hardware filter
    assert kinds["sled/screw_0"] == "purchased" and kinds["sled/cover"] == "printed"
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


def test_assembly_info_has_size_mass_and_materials(client):
    def info(name, **params):
        response = client.get(f"/api/assembly/{name}/info", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def mass(part):
        return client.get(f"/api/part/{_part_id(client, part)}").json()["mass_g"]

    slide = info("slide")
    assert slide["materials"] == ["petg"]
    assert slide["unweighed"] == 3  # the bought rail and two screws
    assert slide["mass_g"] == pytest.approx(sum(map(mass, ("sled", "cover", "tab", "tab_right"))), abs=0.3)
    assert slide["bbox"][0][0] == 0 and slide["bbox"][1][0] == 100  # the sled is within the rail's length
    sled = info("slide", path="sled")
    assert sled["mass_g"] == slide["mass_g"] and sled["unweighed"] == 2
    assert sled["bbox"][1][0] - sled["bbox"][0][0] == pytest.approx(20)
    assert client.get("/api/assembly/slide/info", params={"path": "rail"}).status_code == 404  # a part


def test_assembly_info_leaves_out_reference_geometry(client):
    stack = client.get("/api/assembly/stack/info").json()
    assert stack["materials"] == ["petg", "steel"]
    assert stack["unweighed"] == 1  # the leg only names its material; the floor doesn't count
    assert stack["bbox"][1][0] - stack["bbox"][0][0] < 60  # the floor is 60 wide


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
    script = "print('block:'); print('  meshing'); raise SystemExit(1)"
    monkeypatch.setattr(femjob, "fem_command", lambda spec, name: [sys.executable, "-c", script])
    assert client.get("/api/fem").json()["state"] in ("none", "finished")
    assert client.post("/api/fem/block").json()["part"] == "block"
    deadline = time.monotonic() + 60
    while (status := client.get("/api/fem").json())["state"] != "finished":
        assert time.monotonic() < deadline, status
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
    response = client.get(f"/api/part/{block['id']}/download/stl")
    assert response.headers["content-disposition"] == 'attachment; filename="block.stl"'
    assert len(response.content) == 84 + 50 * struct.unpack("<I", response.content[80:84])[0]
    assert client.get("/api/assembly/slide/plates", params={"bed": "100"}).status_code == 400
    assert client.get("/api/assembly/slide/plates", params={"gap": -1}).status_code == 400
    assert client.get("/api/assembly/slide/plates", params={"height": 0}).status_code == 400


def test_diff_between_revisions(tmp_path, monkeypatch):
    """The Changes tab's diff: a cover hole moved in the working tree, matched by node path."""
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


def test_a_diff_against_a_base_that_cannot_be_built_is_an_error_message_not_a_traceback(tmp_path, monkeypatch):
    """The Changes tab shows the error of the diff job: for a revision that does not build, the clear message."""
    pytest.importorskip("manifold3d")
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE, repo, ignore=shutil.ignore_patterns("__pycache__", "build"))
    slide = repo / "src/demo/slide.py"
    good = slide.read_text()
    slide.write_text("import a_module_that_is_not_installed  # noqa\n" + good)  # the committed revision is broken
    run = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*run, "init", "-q"], check=True)
    subprocess.run([*run, "add", "."], check=True)
    subprocess.run([*run, "commit", "-qm", "broken"], check=True)
    slide.write_text(good)
    monkeypatch.syspath_prepend(str(repo / "src"))

    app = create_app("demo.project:PROJECT", repo, static_dir=None, watch=False)
    with TestClient(app) as studio:
        studio.post("/api/diff", params={"a": "HEAD", "b": "WORKTREE"})
        deadline = time.monotonic() + 300
        while (status := studio.get("/api/diff").json())["state"] == "running":
            assert time.monotonic() < deadline, status
            time.sleep(0.5)
    assert status["state"] == "error"
    assert status["error"].startswith("the base revision HEAD could not be built: ")
    assert "a_module_that_is_not_installed" in status["error"] and "Traceback" not in status["error"]


def test_source_folders_skips_folders_that_only_older_revisions_have(tmp_path: Path) -> None:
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
    response = client.get("/api/assembly/slide/download/bom", params={"path": sub})
    assert response.headers["content-disposition"] == f'attachment; filename="{sub.rpartition("/")[2]}-bom.csv"'
    rows = response.text.splitlines()
    assert rows[0] == ",".join(data["boms"][sub]["columns"]) and len(rows) == len(data["boms"][sub]["lines"]) + 1
    assert client.get("/api/assembly/slide/download/bom", params={"path": "nope"}).status_code == 404


def _step(response, tmp_path):
    assert response.status_code == 200, response.text
    path = tmp_path / "download.step"
    path.write_bytes(response.content)
    return read_step(path)


def _filename(response):
    return response.headers["content-disposition"].partition("filename=")[2].strip('"')


def test_every_part_and_assembly_lists_the_formats_that_fit_it(client):
    def keys(of):
        assert all(f["label"] and f["hint"] for f in of["downloads"])
        return [f["key"] for f in of["downloads"]]

    parts = client.get("/api/project").json()["parts"]
    assert {p["kind"] for p in parts} >= {"printed", "sheet", "purchased", "reference"}
    for part in parts:
        assert keys(part) == (["stl", "step"] if part["kind"] == "printed" else ["step"])
        assert keys(client.get(f"/api/part/{part['id']}").json()) == keys(part)
    scene_data = client.get("/api/assembly/slide").json()
    assert all(keys(n) == ["step", "bom"] for n in _walk(scene_data["root"]) if n["kind"] == "assembly")
    assert {p["name"]: keys(p) for p in scene_data["parts"].values()}["rail"] == ["step"]


def test_part_as_step(client, tmp_path):
    plate = next(p for p in client.get("/api/project").json()["parts"] if p["name"] == "plate")
    response = client.get(f"/api/part/{plate['id']}/download/step")
    assert _filename(response) == "plate.step"
    part = _step(response, tmp_path)
    assert (part.name, part.solids, part.children) == ("plate", 1, [])
    assert part.volume == pytest.approx(40 * 20 * 2)
    assert client.get(f"/api/part/{plate['id']}/download/nope").status_code == 404
    assert client.get("/api/part/nope/download/step").status_code == 404


def test_assembly_as_step_has_every_part_where_the_parameters_put_it(client, tmp_path):
    slide = next(a for a in client.get("/api/project").json()["assemblies"] if a["name"] == "slide")
    (parameter, *_) = slide["parameters"]
    sled_x = []
    for value in parameter["range"]:
        params = {"values": json.dumps({parameter["name"]: value})}
        response = client.get("/api/assembly/slide/download/step", params=params)
        assert _filename(response) == "slide.step"
        root = _step(response, tmp_path)
        scene_root = client.get("/api/assembly/slide", params=params).json()["root"]
        parts = [n for n in _walk(scene_root) if n["kind"] == "part"]
        assert sorted(n.name for n in root.walk() if n.solids) == sorted(n["name"] for n in parts)
        sled_x.append(next(n for n in root.children if n.name == "sled").placement[0][3])
        sled = next(n for n in scene_root["children"] if n["name"] == "sled")
        assert sled_x[-1] == pytest.approx(sled["placement"][0][3])
    assert sled_x[0] != pytest.approx(sled_x[1])
    assert response.text.count("MANIFOLD_SOLID_BREP") < len(parts)  # the two screws share one shape
    assert client.get("/api/assembly/slide/download/nope").status_code == 404
    assert client.get("/api/assembly/nope/download/step").status_code == 404


def test_the_studio_offers_the_stack_with_and_without_its_floor(client, tmp_path):
    url = "/api/assembly/stack"
    downloads = client.get(url).json()["root"]["downloads"]
    assert [f["key"] for f in downloads] == ["step", "step-no-reference", "bom"]
    full = client.get(f"{url}/download/step")
    assert _filename(full) == "stack.step"
    stack = _step(full, tmp_path)
    assert "floor" in {c.name for c in stack.children}
    filtered = client.get(f"{url}/download/step-no-reference")
    assert _filename(filtered) == "stack-no-reference.step"
    parts = _step(filtered, tmp_path)
    assert [(c.name, c.placement) for c in parts.children] == [
        (c.name, c.placement) for c in stack.children if c.name != "floor"
    ]


def test_sub_assembly_as_step(client, tmp_path):
    response = client.get("/api/assembly/slide/download/step", params={"path": "sled"})
    assert _filename(response) == "sled_assembly.step"  # sled.step is the part of that name
    root = _step(response, tmp_path)
    assert root.name == "sled"
    assert {"cover", "screw_0", "screw_1"} <= {n.name for n in root.children}
    for path in ("nope", "rail"):  # no such instance; a part
        assert client.get("/api/assembly/slide/download/step", params={"path": path}).status_code == 404


@pytest.mark.parametrize("name", ["Mutter M3 × 8 “lang”.step", 'plate 1/4".step', "крышка.step"])
def test_a_file_name_that_a_header_cannot_hold_is_encoded(name):
    header = _download(b"", name, "model/step").headers["content-disposition"]
    assert unquote(header.removeprefix("attachment; filename*=UTF-8''")) == name


VIEW = {
    "camera": {"position": [50, -300, 20], "target": [50, 0, 20], "up": [0, 0, 1], "view_angle": 35},
    "size": [400, 300],
    "background": "#102030",
    "kinds": {"printed": "#ff0000", "purchased": "#00ff00"},
}
CLEAR = {"transparent": True}


def _picture(client, view, url="/api/assembly/slide/picture", **params):
    response = client.post(url, json=VIEW | view, params=params)
    assert response.status_code == 200, response.text
    return Image.open(io.BytesIO(response.content)), response.headers["content-disposition"]


def _visible(client, view, **params):
    return np.asarray(_picture(client, {"options": CLEAR} | view, **params)[0])[..., 3] > 0


def _columns(shown):
    return np.flatnonzero(shown.any(axis=0))


def test_the_view_as_png_has_the_page_s_background_and_colors(client):
    picture, header = _picture(client, {})
    assert 'filename="slide.png"' in header
    assert picture.size == (400, 300) and picture.getpixel((2, 2)) == (16, 32, 48)
    image = np.asarray(picture.convert("RGB"), dtype=int)
    assert (image[..., 1] > 150).any()  # the bought rail


def test_the_view_as_png_can_be_larger_cropped_and_transparent(client):
    picture, _ = _picture(client, {"options": {"transparent": True, "crop": True, "scale": 2}})
    columns = _columns(_visible(client, {}))
    assert picture.mode == "RGBA" and picture.getpixel((0, 0))[3] == 0
    assert picture.width == pytest.approx(2 * len(columns), rel=0.1)


def test_the_view_as_png_follows_the_parameters_and_leaves_out_hidden_parts(client):
    paths = [n["path"] for n in _walk(client.get("/api/assembly/slide").json()["root"]) if n["kind"] == "part"]
    rail = {"hidden": [path for path in paths if path != "rail"]}
    sled = {"hidden": ["rail"]}
    everything = _visible(client, {})
    assert (everything == (_visible(client, rail) | _visible(client, sled))).mean() > 0.995
    near, far = (_columns(_visible(client, sled, values=json.dumps({"position": at}))) for at in (20, 60))
    assert far[0] - near[0] == far[-1] - near[-1] > 10
    response = client.post("/api/assembly/slide/picture", json=VIEW | {"hidden": paths})
    assert response.status_code == 404 and "shows no part" in response.text


def test_the_view_as_png_is_cut_at_the_section_and_fades_the_ghosts(client):
    cut = _visible(client, {"section": {"axis": "x", "position": 50}})
    columns = _columns(cut)
    assert abs(columns[-1] - 200) <= 6 and columns[0] == _columns(_visible(client, {}))[0]
    ghost, _ = _picture(client, {"options": CLEAR, "ghosts": ["rail"], "hidden": ["sled/sled"]})
    alphas = np.asarray(ghost)[..., 3]
    assert ((alphas > 0) & (alphas < 200)).sum() > 100


def test_a_part_as_png_of_its_view(client):
    plate = _part_id(client, "plate")
    picture, header = _picture(client, {"edges": "#ffffff"}, f"/api/part/{plate}/picture")
    assert 'filename="plate.png"' in header and len(picture.getcolors(100_000)) > 1
    assert client.post("/api/part/nope/picture", json=VIEW).status_code == 404


@pytest.mark.parametrize(
    "wrong", [{"size": [0, 10]}, {"background": "red"}, {"options": {"scale": 0}}, {"section": {"axis": "w"}}]
)
def test_a_view_that_makes_no_sense_is_refused(client, wrong):
    assert client.post("/api/assembly/slide/picture", json=VIEW | wrong).status_code == 422
