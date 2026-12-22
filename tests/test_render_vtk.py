"""VTK renders: the inspection views from OpenSCAD's camera angles."""

import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("build123d")
pytest.importorskip("vtk")
from PIL import Image

from cadder.cad import _occt
from cadder.render import INSPECT_VIEWS
from cadder.render_vtk import BACKGROUND, camera_direction, render_png, scene

FIXTURE = Path(__file__).parent / "fixture"


def silhouette(path: Path) -> np.ndarray:
    """The pixels that are not background."""
    return np.asarray(Image.open(path).convert("L"), dtype=float) < 240


@pytest.mark.parametrize(
    ("view", "position"),
    [
        ("front", (0, -1, 0)),
        ("rear", (0, 1, 0)),
        ("left", (1, 0, 0)),  # OpenSCAD's names: its "left" view looks from +x
        ("right", (-1, 0, 0)),
        ("top", (0, 0, 1)),
    ],
)
def test_the_camera_stands_where_openscad_puts_it(view: str, position: tuple[int, int, int]) -> None:
    found, up = camera_direction(INSPECT_VIEWS[view])
    assert found == pytest.approx(position, abs=1e-9)
    assert math.isclose(math.hypot(*up), 1.0)
    assert abs(np.dot(found, up)) < 1e-9 or view == "top"  # up is across the view direction


def test_scene_gathers_vertices_triangles_and_a_color_per_triangle() -> None:
    red = _occt.cube([1, 1, 1]).color("Red")
    plain = _occt.cube([1, 1, 1]).translate([3, 0, 0])
    points, triangles, colors = scene([red, plain])
    assert len(points) == 16 and len(triangles) == 24 and len(colors) == 24
    assert triangles.max() < len(points)
    assert {tuple(np.round(c, 2)) for c in colors} == {
        (1.0, 0.0, 0.0, 1.0),
        (0.98, 0.84, 0.17, 1.0),
    }  # painted, and OpenSCAD yellow


def test_an_empty_scene_is_an_error() -> None:
    with pytest.raises(ValueError, match="nothing to render"):
        scene([])


def test_a_render_is_a_png_of_the_scene_on_the_background(tmp_path: Path) -> None:
    target = tmp_path / "box.png"
    render_png([_occt.cube([10, 20, 5]).color("Blue")], target, INSPECT_VIEWS["iso"])
    image = Image.open(target).convert("RGB")
    assert image.size == (1600, 1200)
    assert image.getpixel((5, 5)) == tuple(round(c * 255) for c in BACKGROUND)
    inside = silhouette(target)
    assert 0.02 < inside.mean() < 0.9
    ys, xs = np.nonzero(inside)
    assert xs.min() > 50 and ys.min() > 50 and xs.max() < 1550 and ys.max() < 1150  # all of it shown, with a margin
    assert abs((xs.min() + xs.max()) / 2 - 800) < 100 and abs((ys.min() + ys.max()) / 2 - 600) < 100  # about centered
    blue = np.asarray(image)[inside]
    assert (blue[:, 2] > blue[:, 0]).mean() > 0.95  # blue dominates


def pixels(solids: list[_occt.Solid], view: str, tmp_path: Path) -> np.ndarray:
    target = tmp_path / f"{view}.png"
    render_png(solids, target, INSPECT_VIEWS[view])
    return np.asarray(Image.open(target).convert("RGB"), dtype=float)


def center_pixel(solids: list[_occt.Solid], view: str, tmp_path: Path) -> np.ndarray:
    image = pixels(solids, view, tmp_path)
    return image[image.shape[0] // 2, image.shape[1] // 2]


@pytest.mark.parametrize("view", INSPECT_VIEWS)
def test_every_lit_face_is_close_to_its_own_color(view: str, tmp_path: Path) -> None:
    color = np.array([200, 160, 120])
    image = pixels([_occt.cube([20, 20, 20]).color([*(color / 255)])], view, tmp_path)
    covered = (np.abs(image - np.round(np.array(BACKGROUND) * 255)) > 3).any(axis=2)
    inner = (
        covered & np.roll(covered, 3, 0) & np.roll(covered, -3, 0) & np.roll(covered, 3, 1) & np.roll(covered, -3, 1)
    )
    faces = image[inner]
    assert (faces >= 0.65 * color - 1).all() and (faces <= color + 1).all()


def test_a_face_seen_head_on_is_nearly_its_own_color(tmp_path: Path) -> None:
    gray = center_pixel([_occt.cube([20, 20, 20], center=True).color([0.8, 0.8, 0.8])], "front", tmp_path)
    assert (gray >= 0.9 * 204).all()


def test_the_visible_faces_of_a_box_differ_in_shade(tmp_path: Path) -> None:
    image = pixels([_occt.cube([20, 20, 20]).color([0.8, 0.8, 0.8])], "iso", tmp_path)
    shades, counts = np.unique(image[..., 0], return_counts=True)
    faces = shades[(counts > 10_000) & (shades < 240)]
    assert len(faces) == 3 and np.diff(faces).min() > 15


def test_a_transparent_solid_shows_what_is_behind_it(tmp_path: Path) -> None:
    behind = _occt.cube([10, 10, 10], center=True).color("Red")
    wall = _occt.cube([30, 1, 30], center=True).translate([0, -10, 0])
    hidden = center_pixel([behind, wall.color("Blue")], "front", tmp_path)
    seen = center_pixel([behind, wall.color("Blue", 0.4)], "front", tmp_path)
    assert hidden[0] < 10 and hidden[2] > 200
    assert seen[0] > 50 and seen[2] > 50


def test_transparent_faces_blend_from_back_to_front(tmp_path: Path) -> None:
    """The nearer of two transparent walls weighs more, whichever is given first."""
    red = _occt.cube([30, 1, 30], center=True).translate([0, -5, 0]).color("Red", 0.6)
    blue = _occt.cube([30, 1, 30], center=True).translate([0, 5, 0]).color("Blue", 0.6)
    for solids in ([red, blue], [blue, red]):
        from_front = center_pixel(solids, "front", tmp_path)
        from_rear = center_pixel(solids, "rear", tmp_path)
        assert from_front[0] > from_front[2] + 50
        assert from_rear[2] > from_rear[0] + 50


def run_render(*args: str, out: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(FIXTURE / "src")}
    return subprocess.run(
        [sys.executable, "-m", "cadder", "render", *args, "--out", str(out)],
        cwd=FIXTURE,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_command_renders_parts_and_assemblies(tmp_path: Path) -> None:
    result = run_render("plate", "stack", out=tmp_path)
    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in tmp_path.glob("*.png")) == ["plate.png", "stack.png"]
    assert silhouette(tmp_path / "stack.png").sum() > silhouette(tmp_path / "plate.png").sum() * 0.5


def test_inspect_renders_every_view(tmp_path: Path) -> None:
    result = run_render("stack", "--inspect", out=tmp_path)
    assert result.returncode == 0, result.stderr
    assert {p.name for p in (tmp_path / "inspect").glob("*.png")} == {f"stack_{v}.png" for v in INSPECT_VIEWS}
