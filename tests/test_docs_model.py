"""What a booklet derives from the model (``cadder.docs``): units, letters, the way things go in,
and the values in its text."""

from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("build123d")
pytest.importorskip("sphinx")
from demo.project import PROJECT

from cadder.docs.config import DocsConfig
from cadder.docs.model import Contact, Models, contacts, letters, module_kinds, units, way_out
from cadder.docs.pictures import PictureRequest, build_scene
from cadder.docs.values import count, handle_position, number, parameter, printed, size, volume


@pytest.fixture(scope="module")
def models() -> Models:
    return Models(PROJECT)


SETTINGS = DocsConfig(params="demo.params")


def test_a_pattern_names_units_at_its_depth() -> None:
    paths = ["rail", "sled/sled", "sled/screw_0", "sled/screw_1"]
    assert units(paths, ["sled"]) == ["sled"]
    assert units(paths, ["sled/screw_*", "rail"]) == ["rail", "sled/screw_0", "sled/screw_1"]


def test_each_thing_is_pulled_out_of_the_face_it_sits_on(models: Models) -> None:
    found = contacts(models.assembly("sled"))
    assert way_out("cover", {"sled"}, found) == pytest.approx((0, 0, 1))
    assert way_out("screw_0", {"sled", "cover"}, found) == pytest.approx((0, 0, 1))  # along its axis
    assert way_out("tab", {"sled"}, found) == pytest.approx((0, 1, 0))
    assert way_out("tab_right", {"sled"}, found) == pytest.approx((0, -1, 0))
    assert way_out("cover", set(), found) is None


def test_hardware_stacked_on_other_hardware_goes_its_way() -> None:
    """A bolt on a washer on a face: the bolt touches only the washer."""
    found = [Contact("bolt", (0, 0, -1), "washer", (0, 0, 1)), Contact("washer", (0, -1, 0), "wall", (0, 1, 0))]
    assert way_out("bolt", {"wall"}, found) is None
    assert way_out("bolt", {"wall"}, found, {"bolt", "washer"}) == (0, 1, 0)


def test_a_connection_of_a_sub_assembly_is_followed_to_its_part(models: Models) -> None:
    found = contacts(models.assembly("slide"))
    assert way_out("sled", {"rail"}, found) == pytest.approx((-1, 0, 0))  # off the rail's start


def test_equal_parts_share_a_letter_and_equal_modules_are_counted_together(models: Models) -> None:
    lettered = letters(models.assembly("slide"), "sled")
    assert lettered["sled/sled"] == "A" and lettered["sled/screw_0"] == lettered["sled/screw_1"]
    assert len(set(lettered.values())) == 5
    assert [(kind.path, kind.count, kind.name) for kind in module_kinds(models.assembly("slide"))] == [
        ("sled", 1, "Sled")
    ]


def request(**asked: object) -> PictureRequest:
    return PictureRequest("slide", 180, 100, **asked)  # type: ignore[arg-type]


def test_a_step_pulls_out_what_it_adds_and_greys_what_was_there(models: Models) -> None:
    scene = build_scene(PROJECT, request(new=("sled",), before=("rail",)), models)
    rail = next(piece for piece in scene.shown if piece.path == "rail")
    assert {tuple(round(c, 2) for c in rgb[:3]) for rgb in rail.solid.mesh(color=True)[2]} == {(0.84, 0.84, 0.84)}
    (arrow,) = scene.arrows
    assert arrow.tip[0] > arrow.tail[0]  # pulled out towards -x, it points back


def test_a_step_leaves_out_what_no_step_has_added(models: Models) -> None:
    scene = build_scene(PROJECT, request(new=("rail",)), models)
    assert [piece.path for piece in scene.shown] == ["rail"]
    assert scene.arrows == []


def test_explode_overrides_what_is_derived(models: Models) -> None:
    scene = build_scene(PROJECT, request(new=("sled",), before=("rail",), explode=(("sled", (0, 0, 90)),)), models)
    (arrow,) = scene.arrows
    assert arrow.tail[2] > arrow.tip[2] and arrow.tail[0] == pytest.approx(arrow.tip[0])


def test_a_module_is_put_together_in_the_order_its_parts_are_added(models: Models) -> None:
    lettered = letters(models.assembly("slide"), "sled")
    scene = build_scene(PROJECT, request(base="sled", letters=tuple(lettered.items())), models)
    assert all(piece.path.startswith("sled/") for piece in scene.shown)
    assert sorted(mark.text for mark in scene.letters) == ["A", "B", "C", "D", "E"]  # one for both screws
    assert len(scene.arrows) == 5  # the cover, two screws and two tabs: the sled stays


@pytest.mark.parametrize(
    ("value", "text"), [(10.0, "10"), (7.25, "7.2"), (-0.001, "0"), ((1.0, 2.5, 3.0), "1, 2.5 and 3")]
)
def test_values_are_printed_rounded_and_lists_in_words(value: object, text: str) -> None:
    assert printed(value) == text


def test_number_keeps_the_zeros_before_the_point() -> None:
    assert number(100, 0) == "100"


def test_a_parameter_is_read_from_the_projects_module() -> None:
    assert parameter(PROJECT, SETTINGS, "SLIDE.hole_pitch") == "10"
    assert parameter(PROJECT, SETTINGS, "SLIDE.hole_x[1]:.2f") == "15.00"
    assert parameter(PROJECT, SETTINGS, "SLIDE.screw") == "ISO 4762 SHCS M3x8"
    with pytest.raises(KeyError, match="no parameter"):
        parameter(PROJECT, SETTINGS, "SLIDE.nothing")
    with pytest.raises(ValueError, match="not a parameter's name"):
        parameter(PROJECT, SETTINGS, "SLIDE.hole_pitch * 2")


def test_the_parameters_module_is_the_projects_params_file_by_default(tmp_path: Path) -> None:
    project = replace(PROJECT, params_file="src/demo/params.py", root=tmp_path)
    assert parameter(project, DocsConfig(), "SLIDE.travel") == "80"


def test_a_handle_is_measured_from_its_parts_edge(models: Models) -> None:
    assert handle_position(models, "sled.holes[0].x") == "5"
    assert handle_position(models, "sled/cover.holes_top[1].x") == "15"
    with pytest.raises(KeyError, match="no handle"):
        handle_position(models, "sled.lid.x")


def test_counts_are_of_the_root_assembly(models: Models) -> None:
    assert count(models, "modules") == "1"
    assert count(models, "sled/screw_*") == "2"
    with pytest.raises(KeyError, match="nothing is named"):
        count(models, "lid")


def test_a_parts_size_and_volume_are_measured(models: Models) -> None:
    assert size(models, "cover") == "20 × 10 × 2"
    assert size(models, "rail") == "100 × 10 × 5"  # a bought part: as modeled
    assert volume(models, "sled") == "2"


def test_a_part_can_be_shown_as_printed_and_an_assembly_cannot(models: Models) -> None:
    assert build_scene(PROJECT, PictureRequest("cover", 80, 60, printed=True), models).shown
    with pytest.raises(ValueError, match="only a part"):
        build_scene(PROJECT, request(printed=True), models)
