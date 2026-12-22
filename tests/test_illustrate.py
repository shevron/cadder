# Skipped where VTK is not installed; it needs VTK throughout.
# ruff: noqa: TID253
"""Pictures for instructions (``cadder.illustrate``), drawn from the demo project's sled."""

from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest

pytest.importorskip("build123d")
pytest.importorskip("vtk")
import vtk
from demo.slide import GAUGE, SLIDE_ASSEMBLY
from PIL import Image

from cadder.cad import cube
from cadder.illustrate import (
    Arrow,
    Letter,
    Picture,
    Piece,
    arrow_to,
    best_view,
    bounds,
    explode,
    fit_scale,
    overlaps,
    paint,
    pieces,
    place,
    render,
    select,
)
from cadder.part import PurchasedPart

FRONT = (90, 0, 0)
TOP = (0, 0, 0)


@pytest.fixture(scope="module")
def slide() -> list[Piece]:
    return pieces(SLIDE_ASSEMBLY.model())


def block(size: tuple[float, float, float] = (20, 20, 20), color: str = "#ff0000", alpha: float = 1) -> Piece:
    part = PurchasedPart(name="block", description="A block")
    return Piece("block", cube(list(size), center=True).color(color, alpha), part)


def opaque(picture: Picture) -> np.ndarray:
    return picture.pixels[..., 3] == 255


# --- the scene ------------------------------------------------------------------------------------


def test_the_pieces_of_a_model_are_its_parts_by_path(slide: list[Piece]) -> None:
    assert {"rail", "sled/sled", "sled/cover", "sled/screw_0"} <= {piece.path for piece in slide}


def test_a_pattern_selects_an_instance_a_sub_assembly_or_a_glob(slide: list[Piece]) -> None:
    assert [p.path for p in select(slide, "rail")] == ["rail"]
    assert len(select(slide, "sled")) == len(slide) - 1
    assert sorted(p.path for p in select(slide, "sled/screw_*")) == ["sled/screw_0", "sled/screw_1"]
    with pytest.raises(KeyError, match="nothing is named 'lid'"):
        select(slide, "rail", "lid")


def test_exploding_moves_only_what_is_named(slide: list[Piece]) -> None:
    moved = explode(slide, {"sled": (0, 0, 50), "sled/screw_*": (0, 0, 25)})
    for before, after in zip(slide, moved, strict=True):
        rise = bounds([after])[0][2] - bounds([before])[0][2]
        expected = 75 if before.path.startswith("sled/screw") else 50 if before.path.startswith("sled/") else 0
        assert rise == pytest.approx(expected, abs=1e-6)
    with pytest.raises(KeyError):
        explode(slide, {"lid": (0, 0, 1)})


def test_painting_colors_the_pieces_and_leaves_the_originals(slide: list[Piece]) -> None:
    rail = select(slide, "rail")
    painted = render(paint(rail, "#0000ff"), TOP, size=(200, 100), edges=None)
    original = render(rail, TOP, size=(200, 100), edges=None)
    assert painted.pixels[opaque(painted)][:, 0].max() == 0
    assert original.pixels[opaque(original)][:, 0].max() > 0


def test_a_part_in_no_assembly_is_placed_by_its_handle() -> None:
    model = SLIDE_ASSEMBLY.model()
    sled = pieces(model)
    body = select(sled, "sled/sled")
    held = place(GAUGE, "face", model, "sled/sled.side_right")
    face = bounds(body)[0][1]  # the sled's side towards -y
    assert bounds([held])[1][1] == pytest.approx(face)
    lifted = place(GAUGE, "face", model, "sled/sled.side_right", lift=7, name="held")
    assert lifted.path == "held"
    assert bounds([lifted])[1][1] == pytest.approx(face - 7)
    assert [path for path, _ in overlaps(held, sled)] == ["sled/tab_right"]
    assert overlaps(lifted, body) == []


@pytest.mark.parametrize(
    ("handle", "on", "error", "message"),
    [
        ("top", "sled/sled.side_right", KeyError, "gauge has no handle 'top'"),
        ("face", "side_right", ValueError, "not instance.handle"),
        ("face", "sled/sled.rear", ValueError, "doesn't connect"),
        ("face", "sled/sled.lid", KeyError, "no handle 'lid'"),
    ],
)
def test_a_placement_that_cannot_be_is_an_error(handle: str, on: str, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        place(GAUGE, handle, SLIDE_ASSEMBLY.model(), on)


# --- drawing --------------------------------------------------------------------------------------


def test_the_background_is_transparent_and_bleeds_into_no_outline() -> None:
    picture = render([block(color="#ff0000")], (60, 0, 30), size=(400, 300), edges=None)
    alpha = picture.pixels[..., 3]
    assert alpha[0, 0] == 0 and alpha.max() == 255
    assert ((alpha > 0) & (alpha < 255)).any()  # anti-aliased
    shown = picture.pixels[alpha > 30]
    assert shown[:, 0].min() > 150 and shown[:, 1:3].max() <= 2  # red all the way out


def test_a_see_through_piece_stays_see_through() -> None:
    picture = render([block(alpha=0.4)], FRONT, size=(200, 200), edges=None)
    assert 100 < picture.pixels[picture.size[1] // 2, picture.size[0] // 2, 3] < 220


def test_edges_are_drawn_unless_left_out() -> None:
    color = "#d0d0d0"
    lined = render([block(color=color)], (60, 0, 30), size=(400, 300))
    plain = render([block(color=color)], (60, 0, 30), size=(400, 300), edges=None)
    assert (lined.pixels[opaque(lined)][:, 0] < 80).sum() > 100
    assert not (plain.pixels[opaque(plain)][:, 0] < 80).any()


def test_drawing_edges_leaves_vtks_settings_as_they_were() -> None:
    mapper = vtk.vtkMapper
    before = mapper.GetResolveCoincidentTopology()
    render([block()], (60, 0, 30), size=(100, 100))
    assert mapper.GetResolveCoincidentTopology() == before


def test_a_picture_is_cropped_to_its_content_with_a_margin() -> None:
    full = render([block()], TOP, size=(400, 300), crop=False, edges=None)
    assert full.size == (400, 300)
    cropped = full.cropped()
    assert cropped.size[0] < 400 and cropped.size[0] == cropped.size[1]
    assert cropped.pixels[0, 0, 3] == 0 and cropped.pixels[cropped.size[1] // 2, cropped.size[0] // 2, 3] == 255


def test_annotations_are_where_their_points_are_seen() -> None:
    cubes = block()
    low, high = bounds([cubes])
    corner = (float(high[0]), float(low[1]), float(high[2]))  # front, top, right
    picture = render([cubes], FRONT, size=(400, 300), crop=False, edges=None, letters=[Letter(corner, "A")])
    columns = np.nonzero(opaque(picture).any(axis=0))[0]
    rows = np.nonzero(opaque(picture).any(axis=1))[0]
    assert picture.letters[0].at == pytest.approx((columns.max() + 0.5, rows.min() + 0.5), abs=1.5)


def test_cropping_keeps_the_annotations() -> None:
    arrow = Arrow((0, 0, 40), (0, 0, 12))
    bare = render([block()], FRONT, size=(400, 400), frame=((-50, -10, -50), (50, 10, 50)))
    pointed = render([block()], FRONT, size=(400, 400), frame=((-50, -10, -50), (50, 10, 50)), arrows=[arrow])
    assert pointed.size[1] > bare.size[1]
    assert 0 <= pointed.arrows[0].tail[1] <= pointed.size[1]


def test_an_arrow_is_pulled_back_into_the_picture_and_one_from_outside_it_is_left_out() -> None:
    picture = render(
        [block()],
        FRONT,
        size=(400, 400),
        crop=False,
        arrows=[Arrow((0, 0, 0), (0, 0, 40)), Arrow((0, 0, 500), (0, 0, 0))],
    )
    (arrow,) = picture.arrows
    assert arrow.kept < 1 and arrow.tip[1] >= 0


def test_letters_that_would_overlap_are_pushed_apart() -> None:
    picture = render([block()], FRONT, size=(400, 400), letters=[Letter((0, 0, 0), "A"), Letter((0, 0, 0), "B")])
    first, second = picture.letters
    reach = picture.letter_style.radius * first.height
    assert np.hypot(*np.subtract(first.at, second.at)) >= 2 * reach


def test_the_arrow_of_exploded_pieces_points_back_to_where_they_go() -> None:
    lifted = explode([block()], {"block": (0, 0, 100)})
    arrow = arrow_to(lifted, (0, 0, 100))
    assert arrow.tail == pytest.approx((0, 0, 90)) and arrow.tip == pytest.approx((0, 0, 10))


#: A box that leaves room round the block for an arrow beside it
ROOMY = ((-60, -10, -40), (60, 10, 40))


def test_a_saved_picture_has_the_annotations_drawn_in_and_stays_transparent(tmp_path: Path) -> None:
    arrows, letters = [Arrow((40, 0, 0), (12, 0, 0))], [Letter((0, 0, 0), "A")]
    picture = render([block()], FRONT, size=(400, 400), frame=ROOMY, arrows=arrows, letters=letters)
    picture.save(tmp_path / "picture.png")
    image = Image.open(tmp_path / "picture.png")
    assert image.mode == "RGBA" and image.size == picture.size
    saved = np.asarray(image)
    assert saved[0, 0, 3] == 0
    at = picture.letters[0].at
    in_circle = saved[int(at[1]), int(at[0] - 0.7 * picture.letter_style.radius * 400)]
    assert in_circle.min() > 240  # white, over the red block


def test_svg_keeps_the_annotations_as_vectors() -> None:
    arrows, letters = [Arrow((40, 0, 0), (12, 0, 0))], [Letter((0, 0, 0), "<A>")]
    picture = render([block()], FRONT, size=(400, 400), frame=ROOMY, arrows=arrows, letters=letters)
    root = ElementTree.fromstring(picture.svg("block.png"))
    svg = "{http://www.w3.org/2000/svg}"
    assert root.find(f"{svg}image").get("href") == "block.png"  # type: ignore[union-attr]
    assert root.find(f"{svg}polygon").get("class") == "arrow"  # type: ignore[union-attr]
    assert root.find(f"{svg}g/{svg}text").text == "<A>"  # type: ignore[union-attr]
    assert 'href="data:image/png;base64,' in picture.svg()


# --- framing --------------------------------------------------------------------------------------


def test_the_best_view_shows_the_subject_largest_near_the_one_given() -> None:
    points = np.array([[x, y, z] for x in (0, 200) for y in (0, 20) for z in (0, 20)], dtype=float)
    base = (60, 0, 30)
    wide = best_view(points, base, 3.0)
    assert fit_scale(points, wide, 3.0) > fit_scale(points, base, 3.0)
    assert abs(wide[2] - base[2]) <= 20 and abs(wide[0] - base[0]) <= 8
    assert best_view(points, base, 3.0, turn=0, tilt=0) == base
    assert render([block((200, 20, 20))], base, size=(200, 150), aspect=3.0).view == wide
