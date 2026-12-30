"""STEP export: parts and assemblies with names, colors and placements, one shape per distinct part."""

import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("build123d")

from demo.project import FLOOR
from demo.slide import RAIL

from cadder import cad
from cadder.assembly import Assembly, AssemblyBuilder
from cadder.cad import _occt, _occt_step
from cadder.cad._step import StepNode
from cadder.step import assembly_node

FIXTURE = Path(__file__).parent / "fixture"


def shift(x: float) -> list[list[float]]:
    matrix = np.eye(4)
    matrix[0, 3] = x
    return matrix.tolist()


@pytest.fixture
def plate() -> _occt.Solid:
    return _occt.cube([20, 20, 10]).color("Red") - _occt.cylinder(d=6, h=30, center=True).translate([10, 10, 5]).color(
        "Blue"
    )


def test_a_part_keeps_its_exact_surfaces_and_face_colors(plate: _occt.Solid, tmp_path: Path) -> None:
    target = tmp_path / "plate.step"
    cad.export(plate, str(target))
    text = target.read_text()
    assert "CYLINDRICAL_SURFACE" in text  # the bore is a cylinder, not facets
    part = _occt_step.read_step(target)
    assert part.name == "plate"
    assert part.solids == 1
    assert part.volume == pytest.approx(plate.exact().volume)
    assert part.colors == {(1.0, 0.0, 0.0), (0.0, 0.0, 1.0)}


def test_an_assembly_shares_the_shape_of_a_part_placed_many_times(plate: _occt.Solid, tmp_path: Path) -> None:
    screw = _occt.cylinder(d=5, h=10).color("Silver")
    tree = StepNode(
        "machine",
        children=(
            StepNode("plate", plate),
            *(StepNode(f"screw_{i}", screw, placement=shift(30 + 10 * i), product="screw") for i in range(3)),
            StepNode("sub", children=(StepNode("plate_2", plate, placement=shift(0)),), placement=shift(100)),
        ),
    )
    target = tmp_path / "machine.step"
    cad.export_step(tree, str(target))
    text = target.read_text()
    assert text.count("MANIFOLD_SOLID_BREP") == 2  # the plate and the screw, however often placed
    root = _occt_step.read_step(target)
    assert root.name == "machine"
    assert [c.name for c in root.children] == ["plate", "screw_0", "screw_1", "screw_2", "sub"]
    assert [c.product for c in root.children[1:4]] == ["screw"] * 3
    assert [round(c.placement[0][3]) for c in root.children[1:4]] == [30, 40, 50]
    sub = root.children[4]
    assert round(sub.placement[0][3]) == 100
    assert sub.children[0].product == "plate"
    assert sub.children[0].volume == pytest.approx(plate.exact().volume)
    assert root.children[1].colors == {(0.753, 0.753, 0.753)}


def test_a_repainted_instance_does_not_repaint_the_others(tmp_path: Path) -> None:
    screw = _occt.cylinder(d=5, h=10).color("Silver")
    tree = StepNode(
        "m",
        children=(
            StepNode("a", screw, product="screw"),
            StepNode("b", screw, product="screw", color="Green", placement=shift(20)),
            StepNode("c", screw, product="screw", placement=shift(40)),
        ),
    )
    cad.export_step(tree, str(tmp_path / "m.step"))
    colors = {c.name: c.colors for c in _occt_step.read_step(tmp_path / "m.step").children}
    assert colors == {"a": {(0.753, 0.753, 0.753)}, "b": {(0.0, 0.502, 0.0)}, "c": {(0.753, 0.753, 0.753)}}


def test_a_node_is_a_part_or_an_assembly() -> None:
    with pytest.raises(ValueError, match=r"a part \(a solid\) or an assembly"):
        StepNode("both", _occt.cube(1), (StepNode("x", _occt.cube(1)),))
    with pytest.raises(ValueError, match=r"a part \(a solid\) or an assembly"):
        StepNode("neither")


def test_an_unreadable_file_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "bad.step").write_text("not a step file")
    with pytest.raises(ValueError, match="not a STEP file"):
        _occt_step.read_step(tmp_path / "bad.step")


def run_step(*args: str, out: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(FIXTURE / "src")}
    return subprocess.run(
        [sys.executable, "-m", "cadder", "step", *args, "--out", str(out)],
        cwd=FIXTURE,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_command_writes_parts_and_assemblies(tmp_path: Path) -> None:
    result = run_step("plate", "stack", "slide", out=tmp_path)
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in tmp_path.glob("*.step")) == ["plate.step", "slide.step", "stack.step"]
    stack = _occt_step.read_step(tmp_path / "stack.step")
    assert stack.name == "stack"
    assert {c.name for c in stack.children} >= {"plate", "block", "floor"}
    assert all(c.solids >= 1 for c in stack.children)
    assert _occt_step.read_step(tmp_path / "plate.step").volume == pytest.approx(40 * 20 * 2)


def test_the_command_can_leave_out_the_floor(tmp_path: Path) -> None:
    result = run_step("stack", "--no-reference", out=tmp_path)
    assert result.returncode == 0, result.stderr
    stack = _occt_step.read_step(tmp_path / "stack-no-reference.step")
    assert stack.name == "stack"
    assert len(stack.children) == 3
    assert "floor" not in {c.name for c in stack.children}


def test_a_sub_assembly_of_only_reference_geometry_disappears_but_a_bought_part_stays() -> None:
    def floor(asm: AssemblyBuilder) -> None:
        asm.ground(FLOOR)

    room = Assembly(name="room", description="The floor", define=floor)

    def machine(asm: AssemblyBuilder) -> None:
        asm.ground(room)
        asm.ground(RAIL)

    model = Assembly(name="machine", description="A rail in the room", define=machine).model()
    assert [c.name for c in assembly_node(model).children] == ["room", "rail"]
    assert [c.name for c in assembly_node(model, include_reference=False).children] == ["rail"]
    with pytest.raises(ValueError, match=r"room.*no parts"):
        assembly_node(room.model(), include_reference=False)


def test_a_name_that_is_a_part_and_an_assembly_exports_both(tmp_path: Path) -> None:
    result = run_step("sled", out=tmp_path)
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in tmp_path.glob("*.step")) == ["sled.step", "sled_assembly.step"]
    sled = _occt_step.read_step(tmp_path / "sled_assembly.step")
    parts = [n for n in sled.walk() if n.solids]
    assert len(parts) > 1
    assert (tmp_path / "sled_assembly.step").read_text().count("MANIFOLD_SOLID_BREP") <= len(
        {n.product for n in parts}
    )


def test_the_default_is_the_assemblies_and_the_made_parts(tmp_path: Path) -> None:
    result = run_step(out=tmp_path)
    assert result.returncode == 0, result.stderr
    names = {p.name for p in tmp_path.glob("*.step")}
    assert {"stack.step", "slide.step", "sled_assembly.step"} <= names
    assert "floor.step" not in names  # reference geometry is no part the project makes


@pytest.mark.parametrize("repaint", [None, "Red"])
def test_a_moved_part_keeps_its_name_and_colors(repaint: str | None, tmp_path: Path) -> None:
    solid = _occt.cube([2, 3, 4]).color("Red").rotate([30, 0, 0]).translate([20, 0, 0])
    cad.export_step(StepNode("moved", solid, color=repaint), str(tmp_path / "moved.step"))
    part = _occt_step.read_step(tmp_path / "moved.step")
    assert (part.name, part.product, part.children) == ("moved", "moved", [])
    assert part.colors == {(1.0, 0.0, 0.0)}
    assert part.volume == pytest.approx(24)


def test_each_step_file_is_written_once(tmp_path: Path) -> None:
    result = run_step(out=tmp_path)
    assert result.returncode == 0, result.stderr
    wrote = [line for line in result.stdout.splitlines() if line.startswith("wrote ")]
    assert any("sled_assembly.step" in line for line in wrote)  # sled is both a part and an assembly
    assert len(wrote) == len(set(wrote))
