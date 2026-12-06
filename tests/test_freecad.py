"""FreeCAD assemblies: export (shared shapes, manifest) and, with FreeCAD, the build."""

import json
import os
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from demo.project import SLIDE
from demo.slide import RAIL, SLED, SLED_ASSEMBLY
from pythonscad import cube

from cadder.assembly import Assembly, AssemblyBuilder, Slider
from cadder.freecad import Body, Component, FreeCadAssembly, Joint
from cadder.freecad.export import BUILD_SCRIPT, build_assembly, export_assembly, shared_name
from cadder.freecad.from_model import from_assembly
from cadder.tools import find_tool


def _has_freecad() -> bool:
    try:
        find_tool("freecadcmd")
    except RuntimeError:
        return False
    return True


@pytest.mark.skipif(not _has_freecad(), reason="FreeCAD not installed")
def test_no_module_in_freecads_python_shadows_the_build_script(tmp_path: Path) -> None:
    # freecadcmd imports a script by its file name: a module of that name would run instead
    probe = tmp_path / "probe.py"
    name = Path(BUILD_SCRIPT).stem
    probe.write_text(f"import importlib.util\nprint('spec:', importlib.util.find_spec({name!r}))\n")
    result = subprocess.run([str(find_tool("freecadcmd")), str(probe)], capture_output=True, text=True, check=True)
    assert "spec: None" in result.stdout


def test_congruent_components_share_one_stl(tmp_path: Path) -> None:
    manifest = json.loads(export_assembly(SLIDE, tmp_path, log=lambda _: None).read_text())
    entries = {c["name"]: c for c in manifest["components"]}
    assert entries["block_0"]["stl"] == entries["block_1"]["stl"] == "block"
    assert entries["block_1"]["center"][0] - entries["block_0"]["center"][0] == pytest.approx(20)
    assert sorted(p.name for p in (tmp_path / "Slide" / "stl").iterdir()) == [
        "block.stl",
        "plate.stl",
    ]
    assert manifest["joints"][0]["limits"] == [-5, 5]
    assert manifest["output"] == str(tmp_path / "Slide.FCStd")


def test_shared_name_prefers_the_components_shape() -> None:
    first = Component("motor_L", cube(1), "base", (0, 0, 0))
    assert shared_name(first, 2) == "motor"
    assert shared_name(Component("x_1", cube(1), "b", (0, 0, 0), shape="nema17"), 2) == "nema17"
    assert shared_name(first, 1) == "motor_L"


def test_assembly_is_checked_before_export(tmp_path: Path) -> None:
    broken = FreeCadAssembly(
        name="Broken",
        label="",
        description="",
        components=lambda: [Component("a", cube(1), "base", (0, 0, 0))],
        bodies=(Body("base", "a", grounded=True),),
        joints=lambda: [Joint("Slider", "a", "nope", (0, 0, 0), (1, 0, 0), "bad")],
    )
    with pytest.raises(ValueError, match="unknown component"):
        export_assembly(broken, tmp_path)


@pytest.mark.skipif(not _has_freecad(), reason="FreeCAD not installed")
def test_build_makes_an_fcstd_that_solves(tmp_path: Path) -> None:
    lines: list[str] = []
    manifest = export_assembly(SLIDE, tmp_path, log=lambda _: None)
    out = build_assembly(manifest, log=lines.append)
    assert out.is_file()
    # the ground and the slider; block_1 rides in block_0's body, with no joint of its own
    assert lines[0] == "solve() -> 0; 3 components (1 shared shapes) in 2 bodies, 2 joints", lines
    assert _structure(out) == {
        "assembly": ["Joints", "base_body", "slider_body"],
        "base_body": ["plate"],
        "slider_body": ["block_0", "block_1"],
        "joints": ["Block slides", "Ground_base"],
    }


#: Object types of the reference geometry every part has (its origin, axes, planes and point)
_ORIGIN_TYPES = {"App::Origin", "App::Line", "App::Plane", "App::Point"}


@pytest.mark.skipif(not _has_freecad(), reason="FreeCAD not installed")
def test_origins_open_hidden(tmp_path: Path) -> None:
    """Each part's origin, axes, planes and point are hidden both on the object and in the GUI
    state: FreeCAD 26 opens an object without a GUI entry as the object says (shown)."""
    out = build_assembly(export_assembly(SLIDE, tmp_path, log=lambda _: None), log=lambda _: None)
    with zipfile.ZipFile(out) as fcstd:
        document = ET.fromstring(fcstd.read("Document.xml"))
        gui = ET.fromstring(fcstd.read("GuiDocument.xml"))
    types = {o.get("name"): o.get("type") for o in document.iter("Object") if o.get("type")}
    origins = {name for name, kind in types.items() if kind in _ORIGIN_TYPES}
    assert len(origins) >= 4 * 3  # one origin with 3 axes, 3 planes and a point per part

    def visibility(element: ET.Element | None) -> str | None:
        found = None if element is None else element.find('.//Property[@name="Visibility"]/Bool')
        return None if found is None else found.get("value")

    saved = {o.get("name"): o for o in document.iter("Object") if o.find("Properties") is not None}
    shown = {o.get("name"): o for o in gui.iter("ViewProvider")}
    assert {name: visibility(saved.get(name)) for name in origins} == dict.fromkeys(origins, "false")
    assert {name: visibility(shown.get(name)) for name in origins} == dict.fromkeys(origins, "false")
    assert visibility(shown["Assembly"]) == "true"  # the rest still shows


_STRUCTURE_SCRIPT = """
import json, os, FreeCAD as App
doc = App.openDocument(os.environ["FCSTD"])
asm = doc.getObject("Assembly")
kinds = ("App::Part", "App::Link", "Assembly::JointGroup")
found = {"assembly": sorted(o.Name for o in asm.Group if o.TypeId in kinds)}
for o in asm.Group:
    if o.TypeId == "Assembly::JointGroup":
        found["joints"] = sorted(j.Label for j in o.Group)
    elif o.TypeId == "App::Part" and o.Name.endswith("_body"):
        found[o.Name] = sorted(c.Name for c in o.Group if c.TypeId in ("App::Part", "App::Link"))
with open(os.environ["OUT"], "w") as handle:
    json.dump(found, handle)
"""


def _structure(fcstd: Path) -> dict[str, list[str]]:
    """The assembly's objects, its bodies' components and its joints, read by FreeCAD."""
    script, out = fcstd.with_name("structure.py"), fcstd.with_name("structure.json")
    script.write_text(_STRUCTURE_SCRIPT)
    env = {**os.environ, "FCSTD": str(fcstd), "OUT": str(out)}
    subprocess.run([str(find_tool("freecadcmd")), str(script)], env=env, capture_output=True, check=True)
    return json.loads(out.read_text())


def _turning_wheel() -> FreeCadAssembly:
    """A wheel turning on its plate inside one body, a cap Fixed to it, and a slide."""

    def components() -> list[Component]:
        return [
            Component("plate", cube([40, 20, 2]), "base", (0, 0, 0)),
            Component("wheel", cube([4, 4, 4]).translate([5, 5, 2]), "base", (0, 0, 0)),
            Component("cap", cube([2, 2, 2]).translate([30, 5, 2]), "base", (0, 0, 0)),
            Component("block", cube([5, 5, 5]).translate([0, 10, 2]), "slide", (0, 0, 0)),
        ]

    return FreeCadAssembly(
        name="Wheel",
        label="",
        description="",
        components=components,
        bodies=(Body("base", "plate", grounded=True), Body("slide", "block")),
        joints=lambda: [
            Joint("Revolute", "plate", "wheel", (7, 7, 2), (0, 0, 1), "wheel turns"),
            Joint("Fixed", "plate", "cap", (31, 6, 2), (0, 0, 1), "cap"),
            Joint("Slider", "plate", "block", (0, 10, 2), (1, 0, 0), "block slides", (0, 10)),
        ],
    )


@pytest.mark.skipif(not _has_freecad(), reason="FreeCAD not installed")
def test_a_part_moving_inside_its_body_is_a_part_of_the_assembly(tmp_path: Path) -> None:
    lines: list[str] = []
    out = build_assembly(export_assembly(_turning_wheel(), tmp_path, log=lambda _: None), log=lines.append)
    assert lines[0] == "solve() -> 0; 4 components (0 shared shapes) in 2 bodies, 3 joints", lines
    assert _structure(out) == {
        "assembly": ["Joints", "base_body", "slide_body", "wheel"],
        "base_body": ["cap", "plate"],
        "slide_body": ["block"],
        "joints": ["Ground_base", "block slides", "wheel turns"],
    }


def _two_sleds() -> Assembly:
    """A rail with two sleds: one slides (limits), one only set in place (no limits)."""

    def define(asm: AssemblyBuilder) -> None:
        rail = asm.ground(RAIL)
        asm.add(SLED_ASSEMBLY, name="moving").connect(
            "rear", rail.handle("start"), Slider(20, limits=(0, 80), aligned=True)
        )
        asm.add(SLED, name="set").connect("rear", rail.handle("start"), Slider(60, aligned=True))

    return Assembly(name="two_sleds", description="Two sleds on a rail", define=define)


def test_from_assembly_finds_bodies_and_joints() -> None:
    components, bodies, joints = from_assembly(_two_sleds(), name="Sleds").resolve()
    by_label = {c.label: c for c in components}
    assert set(by_label) == {
        "rail",
        "set",
        "moving/sled",
        "moving/cover",
        "moving/screw_0",
        "moving/screw_1",
        "moving/tab",
        "moving/tab_right",
    }
    # the sled without limits stays with the rail; the sub-assembly is one body that slides
    assert by_label["set"].body == by_label["rail"].body
    assert len({by_label[label].body for label in by_label if label.startswith("moving/")}) == 1
    assert [b.grounded for b in bodies] == [True, False]
    (joint,) = joints
    assert joint.kind == "Slider"
    assert (joint.a, joint.b) == ("rail", "moving__sled")
    assert joint.label == "moving/sled slides on rail"
    assert joint.limits == (-20, 60)  # relative to the modeled position
    assert joint.direction == pytest.approx((1, 0, 0))  # into the rail
    # equal parts share a mesh; each is placed
    assert by_label["moving/screw_0"].shape == by_label["moving/screw_1"].shape
    assert by_label["set"].shape == by_label["moving/sled"].shape == "sled"
    assert by_label["set"].placement is not None


def test_placed_components_export_one_stl_per_shape(tmp_path: Path) -> None:
    manifest = json.loads(
        export_assembly(from_assembly(_two_sleds(), name="Sleds"), tmp_path, log=lambda _: None).read_text()
    )
    entries = {c["label"]: c for c in manifest["components"]}
    assert manifest["version"] == 2
    assert entries["set"]["stl"] == entries["moving/sled"]["stl"] == "sled"
    assert entries["set"]["placement"][3] == pytest.approx(60)  # x of the translation
    assert "center" not in entries["set"]
    stls = sorted(p.stem for p in (tmp_path / "Sleds" / "stl").iterdir())
    assert len(stls) == len({c["stl"] for c in manifest["components"]})


@pytest.mark.skipif(not _has_freecad(), reason="FreeCAD not installed")
def test_assembly_from_a_model_builds_and_solves(tmp_path: Path) -> None:
    lines: list[str] = []
    manifest = export_assembly(from_assembly(_two_sleds(), name="Sleds"), tmp_path, log=lambda _: None)
    assert build_assembly(manifest, log=lines.append).is_file()
    assert lines[0].startswith("solve() -> 0; 8 components"), lines
    assert lines[0].endswith("in 2 bodies, 2 joints"), lines
