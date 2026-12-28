"""VTK renders: the inspection views from OpenSCAD's camera angles."""

import io
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("build123d")
pytest.importorskip("vtk")
from PIL import Image

from cadder.cad import _occt
from cadder.handles import handle
from cadder.part import Part
from cadder.project import Project
from cadder.render import INSPECT_VIEWS, cut_out, render_close_ups
from cadder.render_vtk import (
    BACKGROUND,
    MAX_PIXELS,
    Camera,
    Edges,
    ImageOptions,
    Section,
    camera_direction,
    draw,
    render_image,
    render_png,
    scene,
    solid_mesh,
)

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


def test_a_transparent_render_over_the_background_is_the_plain_one(tmp_path: Path) -> None:
    solids = [_occt.cube([10, 20, 5]).color("Blue"), _occt.cube([10, 5, 15]).color("Red", 0.4)]
    render_png(solids, tmp_path / "plain.png")
    render_png(solids, tmp_path / "clear.png", options=ImageOptions(transparent=True))
    clear = Image.open(tmp_path / "clear.png")
    assert clear.mode == "RGBA" and clear.getpixel((5, 5))[3] == 0
    page = Image.new("RGBA", clear.size, (*(round(c * 255) for c in BACKGROUND), 255))
    over = np.asarray(Image.alpha_composite(page, clear).convert("RGB"), dtype=int)
    assert np.abs(over - np.asarray(Image.open(tmp_path / "plain.png"))).max() <= 2


def test_a_cropped_render_keeps_what_it_shows_and_a_margin(tmp_path: Path) -> None:
    box = [_occt.cube([40, 10, 5]).color("Blue")]
    render_png(box, tmp_path / "plain.png")
    render_png(box, tmp_path / "cropped.png", options=ImageOptions(crop=True))
    ys, xs = np.nonzero(silhouette(tmp_path / "plain.png"))
    width, height = Image.open(tmp_path / "cropped.png").size
    assert 0 < width - np.ptp(xs) < 0.07 * width and 0 < height - np.ptp(ys) < 0.07 * width
    assert silhouette(tmp_path / "cropped.png").sum() == len(xs)


def test_a_larger_render_shows_the_same_in_more_pixels(tmp_path: Path) -> None:
    box = [_occt.cube([10, 20, 5]).color("Blue")]
    shares = []
    for scale in (1, 2):
        path = tmp_path / f"{scale}.png"
        render_png(box, path, edges=Edges(), options=ImageOptions(scale=scale))
        assert Image.open(path).size == (1600 * scale, 1200 * scale)
        shares.append([silhouette(path).mean(), (np.asarray(Image.open(path).convert("L")) < 20).mean()])
    assert shares[0] == pytest.approx(shares[1], rel=0.02)


def test_an_image_stays_below_the_largest_size() -> None:
    mesh = solid_mesh(_occt.cube([10, 10, 10]))
    data = render_image(
        [mesh], Camera((0, -50, 5), (5, 5, 5), (0, 0, 1)), (400, 100), options=ImageOptions(scale=1000)
    )
    width, height = Image.open(io.BytesIO(data)).size
    assert width * height == pytest.approx(MAX_PIXELS, rel=0.01) and width == pytest.approx(4 * height, rel=0.01)


def test_the_target_is_where_the_camera_puts_it() -> None:
    mesh = solid_mesh(_occt.cube([2, 2, 2], center=True))
    drawn = draw([mesh], Camera((0, -60, 0), (0, 0, 0), (0, 0, 1), target_at=(0.5, -0.25)), (400, 200))
    ys, xs = np.nonzero(drawn[..., 3])
    assert (xs.mean(), ys.mean()) == pytest.approx((300, 125), abs=1)


def test_a_section_cuts_faces_and_edges_away() -> None:
    mesh = solid_mesh(_occt.cube([20, 20, 20], center=True))
    camera = Camera((0, -100, 0), (0, 0, 0), (0, 0, 1))
    whole = draw([mesh], camera, (400, 400), edges=Edges())[..., 3] > 0
    left = draw([mesh], camera, (400, 400), edges=Edges(), section=Section((0, 0, 0), (-1, 0, 0)))[..., 3] > 0
    assert not left[:, 201:].any()
    assert (left[:, :199] == whole[:, :199]).all()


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


def test_the_command_crops_and_scales_and_leaves_out_the_background(tmp_path: Path) -> None:
    result = run_render("plate", "--transparent", "--crop", "--scale", "0.5", out=tmp_path)
    assert result.returncode == 0, result.stderr
    picture = Image.open(tmp_path / "plate.png")
    assert picture.mode == "RGBA" and picture.width < 800 and picture.height < 600


def test_inspect_renders_every_view(tmp_path: Path) -> None:
    result = run_render("stack", "--inspect", out=tmp_path)
    assert result.returncode == 0, result.stderr
    assert {p.name for p in (tmp_path / "inspect").glob("*.png")} == {f"stack_{v}.png" for v in INSPECT_VIEWS}


def test_a_cut_out_is_solid_where_it_was_cut_and_keeps_its_color() -> None:
    long = _occt.cube([100, 10, 2]).color("Red")
    far = _occt.cube([5, 5, 5]).translate([80, 0, 0])
    [piece] = cut_out([long, far], (50, 5, 1), 20)
    assert piece.volume == pytest.approx(20 * 10 * 2)  # an open cut would enclose no such volume
    assert piece.position == pytest.approx((40, 0, 0)) and piece.size == pytest.approx((20, 10, 2))
    assert {tuple(color) for color in scene([piece])[2]} == {(1.0, 0.0, 0.0, 1.0)}


def test_a_cut_out_leaves_out_what_only_touches_or_surrounds_the_cube() -> None:
    touching = _occt.cube([10, 10, 10]).translate([10, 0, 0])
    frame = _occt.cube([60, 60, 60], center=True) - _occt.cube([40, 40, 40], center=True)
    assert cut_out([touching], (5, 5, 5), 10) == []
    assert cut_out([frame], (0, 0, 0), 10) == []


def test_edges_are_drawn_when_asked_for(tmp_path: Path) -> None:
    box = _occt.cube([20, 20, 20]).color([0.8, 0.8, 0.8])
    render_png([box], tmp_path / "plain.png", INSPECT_VIEWS["iso"])
    render_png([box], tmp_path / "edges.png", INSPECT_VIEWS["iso"], edges=Edges())
    dark = [(np.asarray(Image.open(tmp_path / name).convert("L")) < 80).sum() for name in ("plain.png", "edges.png")]
    assert dark[0] == 0 and dark[1] > 1000


def test_a_close_up_takes_its_point_in_the_model_frame(tmp_path: Path) -> None:
    """A part that is turned for its output: the point is the one its source has."""
    rod = Part(
        name="rod",
        description="",
        builder=lambda: _occt.cube([100, 4, 4]),
        print_pose=handle([0, 0, 0], [0, 90, 0]),
    )
    project = Project(name="turned", spec="", root=tmp_path, parts=lambda: {"rod": rod}, assemblies=dict)
    written = render_close_ups(project, "rod", [(98, 2, 2)], 10, tmp_path, log=lambda _: None)
    assert {p.name for p in written} == {f"rod_at_98_2_2_{view}.png" for view in INSPECT_VIEWS}
    with pytest.raises(ValueError, match="nothing within"):
        render_close_ups(project, "rod", [(2, 2, -98)], 10, tmp_path, log=lambda _: None)


def test_the_command_renders_close_ups_of_each_point(tmp_path: Path) -> None:
    result = run_render("stack", "--at", "0,0,0", "--at", "-1,0,2.5", "--size", "12", out=tmp_path)
    assert result.returncode == 0, result.stderr
    expected = {f"stack_at_{point}_{view}.png" for point in ("0_0_0", "-1_0_2.5") for view in INSPECT_VIEWS}
    assert {p.name for p in tmp_path.rglob("*.png")} == expected


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--at", "0,0,0"], "name it"),
        (["plate", "stack", "--at", "0,0,0"], "name it"),
        (["plate", "--at", "0,0"], "three numbers"),
        (["plate", "--at", "0,0,nan"], "three numbers"),
        (["plate", "--at", "0,0,0", "--size", "0"], "above 0"),
        (["plate", "--size", "5"], "goes with --at"),
        (["plate", "--at", "500,0,0"], "nothing within"),
    ],
)
def test_a_close_up_that_cannot_be_drawn_is_an_error(args: list[str], message: str, tmp_path: Path) -> None:
    result = run_render(*args, out=tmp_path)
    assert result.returncode != 0
    errors = re.sub(r"\x1b\[[\d;]*m", "", result.stderr)  # styled on GitHub, even though it is no terminal
    assert message in errors and "Traceback" not in errors
    assert not list(tmp_path.rglob("*.png"))
