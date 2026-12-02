"""FreeCAD assemblies: export (shared shapes, manifest) and, with FreeCAD, the build."""

import json
from pathlib import Path

import pytest
from demo.project import SLIDE
from demo.slide import RAIL, SLED, SLED_ASSEMBLY
from pythonscad import cube

from cadder.assembly import Assembly, AssemblyBuilder, Slider
from cadder.freecad import Body, Component, FreeCadAssembly, Joint
from cadder.freecad.export import build_assembly, export_assembly, shared_name
from cadder.freecad.from_model import from_assembly
from cadder.tools import find_tool


def _has_freecad() -> bool:
    try:
        find_tool("freecadcmd")
    except RuntimeError:
        return False
    return True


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
    # ground + Fixed block_1 + the slider
    assert lines[0] == "solve() -> 0; 3 components (1 shared shapes), 3 joints", lines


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
