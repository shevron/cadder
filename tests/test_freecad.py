"""FreeCAD assemblies: export (shared shapes, manifest) and, with FreeCAD, the build."""

import importlib.util
import json
import operator
import os
import subprocess
import sys
import types
import xml.etree.ElementTree as ET
import zipfile
from functools import reduce
from pathlib import Path

import pytest
from demo.project import SLIDE
from demo.slide import RAIL, SLED, SLED_ASSEMBLY

from cadder.assembly import Assembly, AssemblyBuilder, Slider
from cadder.cad import cube
from cadder.freecad import Body, Component, FreeCadAssembly, Joint, export
from cadder.freecad.export import BUILD_SCRIPT, build_assembly, export_assembly, shared_name
from cadder.freecad.from_model import from_assembly
from cadder.testing import bounding_box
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
    manifest = json.loads(export_assembly(SLIDE, tmp_path, log=lambda _: None, brep=False).read_text())
    entries = {c["name"]: c for c in manifest["components"]}
    assert entries["block_0"]["stl"] == entries["block_1"]["stl"] == "block"
    assert entries["block_1"]["center"][0] - entries["block_0"]["center"][0] == pytest.approx(20)
    assert sorted(p.name for p in (tmp_path / "Slide" / "stl").iterdir()) == [
        "block.stl",
        "plate.stl",
    ]
    assert manifest["joints"][0]["limits"] == [-5, 5]
    assert manifest["output"] == str(tmp_path / "Slide.FCStd")


def test_congruent_components_share_one_brep(tmp_path: Path) -> None:
    manifest = json.loads(export_assembly(SLIDE, tmp_path, log=lambda _: None).read_text())
    entries = {c["name"]: c for c in manifest["components"]}
    assert entries["block_0"]["brep"] == entries["block_1"]["brep"] == "block"
    assert "stl" not in entries["block_0"]
    assert entries["block_1"]["placement"][3] - entries["block_0"]["placement"][3] == pytest.approx(20)
    assert sorted(p.name for p in (tmp_path / "Slide" / "brep").iterdir()) == ["block.brep", "plate.brep"]
    assert not (tmp_path / "Slide" / "stl").exists() or not list((tmp_path / "Slide" / "stl").iterdir())
    assert manifest["version"] == 3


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
    object_types = {o.get("name"): o.get("type") for o in document.iter("Object") if o.get("type")}
    origins = {name for name, kind in object_types.items() if kind in _ORIGIN_TYPES}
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
        export_assembly(
            from_assembly(_two_sleds(), name="Sleds"), tmp_path, log=lambda _: None, brep=False
        ).read_text()
    )
    entries = {c["label"]: c for c in manifest["components"]}
    assert manifest["version"] == 3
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


#: What FreeCAD says about every component of a built assembly: its shape in the world frame
_PLACED_SCRIPT = """
import json, os, FreeCAD as App
doc = App.openDocument(os.environ["FCSTD"])
found = {}

def visit(group, placement):
    for item in group:
        if item.TypeId not in ("App::Part", "App::Link"):
            continue
        source = item.LinkedObject if item.TypeId == "App::Link" else item
        shapes = [o for o in source.Group if o.TypeId == "Part::Feature"]
        if not shapes:  # a rigid body: its components
            visit(item.Group, placement * item.Placement)
            continue
        shape = shapes[0].Shape.copy()
        shape.transformShape((placement * item.Placement).toMatrix())
        box = shape.BoundBox
        found[item.Name] = {
            "box": [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax],
            "volume": shape.Volume,
            "solids": len(shape.Solids),
        }

visit(doc.getObject("Assembly").Group, App.Placement())
with open(os.environ["OUT"], "w") as handle:
    json.dump(found, handle)
"""


def _placed_shapes(fcstd: Path) -> dict[str, dict[str, object]]:
    script, out = fcstd.with_name("placed.py"), fcstd.with_name("placed.json")
    script.write_text(_PLACED_SCRIPT)
    env = {**os.environ, "FCSTD": str(fcstd), "OUT": str(out)}
    subprocess.run([str(find_tool("freecadcmd")), str(script)], env=env, capture_output=True, check=True)
    return json.loads(out.read_text())


@pytest.mark.skipif(not _has_freecad(), reason="FreeCAD not installed")
@pytest.mark.parametrize("assembly", ["slide", "sleds"])
def test_every_component_is_the_exact_solid_where_cadder_has_it(assembly: str, tmp_path: Path) -> None:
    """The B-rep file, its placement and the shared masters together put each component's exact
    solid in the place the model gives it (checked by FreeCAD itself)."""
    source = SLIDE if assembly == "slide" else from_assembly(_two_sleds(), name="Sleds")
    out = build_assembly(export_assembly(source, tmp_path, log=lambda _: None), log=lambda _: None)
    built = _placed_shapes(out)
    components = source.resolve()[0]
    assert set(built) == {c.name for c in components}
    for c in components:
        solid = c.solid if not isinstance(c.solid, list | tuple) else reduce(operator.or_, c.solid)
        if c.placement is not None:
            solid = solid.align(c.placement)
        exact = solid.exact()
        low, high = bounding_box(solid)
        assert built[c.name]["box"] == pytest.approx([*low, *high], abs=0.05), c.name
        assert built[c.name]["volume"] == pytest.approx(exact.volume, rel=1e-6), c.name
        assert built[c.name]["solids"] == 1


_GUI_SCRIPT = """
import json, os, FreeCAD as App, FreeCADGui as Gui
doc = App.openDocument(os.environ["FCSTD"])
status = doc.getObject("Assembly").solve()
found = {"solve": status, "shapes": {}, "joints_shown": [], "origins_shown": []}
for obj in doc.Objects:
    if obj.TypeId in ("Part::Feature", "Mesh::Feature"):
        view = obj.ViewObject
        found["shapes"][obj.Name] = {
            "type": obj.TypeId,
            "visible": bool(view.Visibility),
            "color": list(view.ShapeAppearance[0].DiffuseColor),
        }
    elif obj.TypeId == "App::FeaturePython" and obj.ViewObject.Visibility:
        found["joints_shown"].append(obj.Name)
    elif obj.isDerivedFrom("App::LocalCoordinateSystem") or obj.isDerivedFrom("App::DatumElement"):
        if obj.ViewObject.Visibility:
            found["origins_shown"].append(obj.Name)
with open(os.environ["OUT"], "w") as handle:
    json.dump(found, handle)
os._exit(0)
"""

#: A name of its own: FreeCAD imports the script by it, so a module of FreeCAD's by that name would run instead
_GUI_SCRIPT_NAME = "cadder_gui_check.py"


@pytest.mark.skipif(not _has_freecad(), reason="FreeCAD not installed")
@pytest.mark.parametrize("brep", [True, False], ids=["B-rep solids", "meshes"])
def test_the_gui_opens_the_shapes_visible_and_colored(brep: bool, tmp_path: Path) -> None:
    """FreeCAD's GUI (without a window) accepts the file's ``GuiDocument.xml`` and opens it as built:
    the shapes show in their components' colors, the joints and origins are hidden, the assembly
    solves. Without a readable ``GuiDocument.xml`` the colors and visibility are lost."""
    try:
        gui = find_tool("freecad")
    except RuntimeError:
        pytest.skip("FreeCAD's GUI binary is not installed")
    source = from_assembly(_two_sleds(), name="Sleds")
    out = build_assembly(export_assembly(source, tmp_path, log=lambda _: None, brep=brep), log=lambda _: None)
    script, result = tmp_path / _GUI_SCRIPT_NAME, tmp_path / "gui.json"
    script.write_text(_GUI_SCRIPT)
    env = {**os.environ, "FCSTD": str(out), "OUT": str(result), "QT_QPA_PLATFORM": "offscreen"}
    run = subprocess.run([str(gui), str(script)], env=env, capture_output=True, text=True, timeout=300, check=False)
    if not result.is_file():
        pytest.skip("FreeCAD's GUI does not start here (no display and no offscreen platform)")
    assert "Reading failed from embedded file" not in run.stdout + run.stderr
    found = json.loads(result.read_text())
    assert found["solve"] == 0
    assert found["joints_shown"] == [] and found["origins_shown"] == []
    kinds = {s["type"] for s in found["shapes"].values()}
    assert kinds == {"Part::Feature" if brep else "Mesh::Feature"}
    assert all(s["visible"] for s in found["shapes"].values())
    orange = {tuple(round(c, 2) for c in s["color"][:3]) for s in found["shapes"].values()}
    assert (1.0, 0.65, 0.0) in orange and len(orange) > 2, orange  # the model's own colors


# --- GuiDocument.xml, built without FreeCAD -------------------------------------------------------


class _Fake:
    """Enough of a FreeCAD object for ``add_gui_state``: a name, a type, and what kind of thing it is."""

    def __init__(
        self,
        name: str,
        type_id: str,
        *,
        derived: tuple[str, ...] = (),
        owner: _Fake | None = None,
        rgb: tuple[int, int, int] = (10, 20, 30),
    ) -> None:
        self.Name, self.TypeId, self.RGB, self.Transparency = name, type_id, rgb, 25
        self._derived, self._owner = derived, owner
        if type_id == "App::FeaturePython" and name.startswith("Ground"):
            self.ObjectToGround = None

    def isDerivedFrom(self, type_id: str) -> bool:  # noqa: N802 (FreeCAD's name)
        return type_id in self._derived or type_id == self.TypeId

    def getParentGeoFeatureGroup(self) -> _Fake | None:  # noqa: N802
        return self._owner


class _FakeDocument:
    def __init__(self, objects: list[_Fake]) -> None:
        self.Objects = objects

    def getObject(self, name: str) -> _Fake:  # noqa: N802
        return next(o for o in self.Objects if o.Name == name)


def _build_module(monkeypatch: pytest.MonkeyPatch) -> object:
    """The build script imported with stand-ins for FreeCAD's modules (it runs in FreeCAD's Python)."""
    for name in ("FreeCAD", "Mesh", "Part", "JointObject"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["FreeCAD"].getResourceDir = lambda: "/nowhere"  # type: ignore[attr-defined]

    path = Path(export.__file__).with_name(BUILD_SCRIPT)
    spec = importlib.util.spec_from_file_location("cadder_fcstd_build_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_gui_document_is_complete_without_freecad(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every kind of object gets an entry made from its prototype, with no placeholder left, every
    ``file=`` it names in the zip, and ``Count`` right. The FreeCAD tests are skipped where FreeCAD
    is not installed; this one is not."""
    pytest.importorskip("lxml")
    module = _build_module(monkeypatch)
    master = _Fake("Master", "App::Part")
    body = _Fake("Body", "App::Part")
    objects = [
        _Fake("Assembly", "Assembly::AssemblyObject"),
        _Fake("Joints", "Assembly::JointGroup"),
        _Fake("Parts", "App::DocumentObjectGroup"),
        body,
        master,
        _Fake("Link", "App::Link"),
        _Fake("Mesh_shape", "Mesh::Feature", owner=body),
        _Fake("Mesh_master", "Mesh::Feature", owner=master),
        _Fake("Solid", "Part::Feature", owner=body),
        _Fake("Solid_master", "Part::Feature", owner=master),
        _Fake("Joint", "App::FeaturePython"),
        _Fake("Ground_base", "App::FeaturePython"),
        _Fake("Origin", "App::Origin"),
        _Fake("X_Axis", "App::Line", derived=("App::DatumElement",)),
        _Fake("Lcs", "PartDesign::CoordinateSystem", derived=("App::LocalCoordinateSystem",)),
    ]
    monkeypatch.setattr(module, "assembly_corners", lambda asm: [])
    monkeypatch.setattr(module, "isometric_camera", lambda corners: "OrthographicCamera {}")
    fcstd = tmp_path / "x.FCStd"
    with zipfile.ZipFile(fcstd, "w") as zipped:
        zipped.writestr("Document.xml", "<Document/>")
    module.add_gui_state(str(fcstd), _FakeDocument(objects), {"m": master})  # type: ignore[attr-defined]

    with zipfile.ZipFile(fcstd) as zipped:
        names = set(zipped.namelist())
        gui = ET.fromstring(zipped.read("GuiDocument.xml"))
    data = gui.find("ViewProviderData")
    assert data is not None
    providers = data.findall("ViewProvider")
    assert data.get("Count") == str(len(providers)) == str(len(objects))
    assert sorted(p.get("name") or "" for p in providers) == sorted(o.Name for o in objects)
    assert not [p for p in providers if p.get("template")], "a prototype was left in the output"
    for element in gui.iter():
        for key, value in element.attrib.items():
            assert "@" not in value, f"placeholder left in {element.tag} {key}={value!r}"
        file = element.get("file")
        if file:  # file="" is what FreeCAD itself saves for an empty list
            assert file in names, f"{element.tag} names {file!r}, which is not in the file"
    assert gui.find("Camera").get("settings") == "OrthographicCamera {}"  # type: ignore[union-attr]
