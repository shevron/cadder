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
    assert sum(line["count"] for line in data["bom"]) == len(parts)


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
