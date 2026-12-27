"""The geometry backend against OpenSCAD's results: volume, extent, area and colors of constructions.

The reference numbers (``data/cad_reference.json``) were measured on the mesh backend cadder had
before (#41), so they are OpenSCAD's: boxy shapes agree to rounding, round ones differ by design
(its 64- to 256-gons against exact circles), within the tolerance given with each case.
"""

import json
import math
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from cadder import cad
from cadder.cad import _occt
from cadder.fem.stl import read_triangles
from cadder.hardware.vslot import SKETCH_DIR

Build = Callable[[ModuleType], object]
#: case group → case name → (volume or area, low corner, high corner); colors: name → palette keys
REFERENCE = json.loads((Path(__file__).parent / "data" / "cad_reference.json").read_text())


def stats(solid) -> tuple[float, np.ndarray, np.ndarray]:
    """Volume and bounding box of a 3D solid, from its mesh."""
    points, faces = solid.mesh()
    pts = np.asarray(points, dtype=float)
    volume = 0.0
    for face in faces:
        for i in range(1, len(face) - 1):
            a, b, c = pts[face[0]], pts[face[i]], pts[face[i + 1]]
            volume += float(np.dot(a, np.cross(b, c))) / 6
    return volume, pts.min(axis=0), pts.max(axis=0)


def outline_area(sketch) -> tuple[float, np.ndarray, np.ndarray]:
    """Net area (holes negative) and bounding box of a 2D sketch."""
    outlines = sketch.mesh()
    area = sum((a[0] * b[1] - b[0] * a[1]) / 2 for o in outlines for a, b in zip(o, o[1:] + o[:1], strict=True))
    pts = np.asarray([p for o in outlines for p in o])
    return area, pts.min(axis=0), pts.max(axis=0)


def reference(group: str, name: str) -> tuple[float, np.ndarray, np.ndarray]:
    """OpenSCAD's measure of a case: volume or area, low and high corner of the bounding box."""
    measure, low, high = REFERENCE[group][name]
    return measure, np.asarray(low), np.asarray(high)


# case name: (construction, relative tolerance of the volume)
SOLIDS: dict[str, tuple[Build, float]] = {
    "cube": (lambda m: m.cube([3, 4, 5]), 1e-9),
    "cube centered": (lambda m: m.cube([3, 4, 5], center=True), 1e-9),
    "cylinder": (lambda m: m.cylinder(d=10, h=7), 2e-3),
    "cylinder centered": (lambda m: m.cylinder(d=10, h=7, center=True), 2e-3),
    "cone": (lambda m: m.cylinder(d1=10, d2=4, h=7), 2e-3),
    "sphere": (lambda m: m.sphere(r=5), 2e-2),
    "translate": (lambda m: m.cube([1, 2, 3]).translate([5, -6, 7]), 1e-9),
    "rotate x then y then z": (lambda m: m.cube([1, 2, 3]).rotate([30, 40, 50]), 1e-6),
    "rotate 90 about x": (lambda m: m.cylinder(d=2, h=10).rotate([90, 0, 0]), 1e-2),
    "mirror": (lambda m: m.cube([1, 2, 3]).translate([5, 0, 0]).mirror([1, 0, 0]), 1e-9),
    "mirror oblique": (lambda m: m.cube([1, 2, 3]).translate([5, 0, 0]).mirror([1, 1, 0]), 1e-9),
    "union": (lambda m: m.cube([4, 4, 4]) | m.cube([4, 4, 4]).translate([2, 2, 2]), 1e-9),
    "difference": (lambda m: m.cube([10, 10, 10]) - m.cube([2, 2, 20]).translate([4, 4, -5]), 1e-9),
    "difference of a list": (
        lambda m: m.cube([20, 20, 5]) - [m.cylinder(d=3, h=9).translate([3 + 4 * i, 10, -2]) for i in range(4)],
        4e-3,
    ),
    "intersection": (lambda m: m.cube([4, 4, 4]) & m.cube([4, 4, 4]).translate([2, 2, 2]), 1e-9),
    "extrude square": (lambda m: m.linear_extrude(m.square([3, 4]), height=5), 1e-9),
    "extrude centered": (lambda m: m.linear_extrude(m.square([3, 4]), height=5, center=True), 1e-9),
    "extrude polygon": (lambda m: m.linear_extrude(m.polygon([[0, 0], [4, 0], [0, 3]]), height=2), 1e-9),
    "extrude a list": (
        lambda m: m.linear_extrude([m.square(2), m.square(2).translate([5, 0])], height=3),
        1e-9,
    ),
    "extrude an annulus": (
        lambda m: m.linear_extrude(m.circle(d=10) - m.circle(d=4), height=2),
        2e-3,
    ),
    "hull of 2D": (
        lambda m: m.linear_extrude(m.hull(m.circle(d=4), m.square(2).translate([8, 0])), height=1),
        2e-3,
    ),
    "hull of boxes": (
        lambda m: m.hull(m.cube([4, 6, 1]), m.cube([6, 4, 1]).translate([-1, 1, 0])),
        1e-9,
    ),
    "rotate_extrude": (lambda m: m.rotate_extrude(m.square([2, 3]).translate([5, 0])), 2e-3),
    "rotate_extrude a quarter turn": (
        lambda m: m.rotate_extrude(m.square([2, 3]).translate([5, 0]), angle=90),
        2e-3,
    ),
    "rotate_extrude clockwise": (
        lambda m: m.rotate_extrude(m.square([2, 3]).translate([5, 0]), angle=-90),
        2e-3,
    ),
    "rotate_extrude left of the axis": (
        lambda m: m.rotate_extrude(m.square([2, 3]).translate([-7, 0]), angle=90),
        2e-3,
    ),
    "rotate_extrude up to the axis": (lambda m: m.rotate_extrude(m.square([2, 3])), 2e-3),
    "rotate_extrude below y=0": (lambda m: m.rotate_extrude(m.square([1, 1]).translate([3, -4])), 2e-3),
    "rotate_extrude a list": (
        lambda m: m.rotate_extrude([m.square(2).translate([5, 0]), m.square(1).translate([10, 0])], angle=90),
        2e-3,
    ),
    "rotate_extrude a cove": (  # a square less a circle: a fillet round a boss
        lambda m: m.rotate_extrude(m.square([4.01, 4]).translate([5.99, 0]) - m.circle(r=4).translate([10, 4])),
        1e-2,
    ),
    "chamfered offset": (
        lambda m: m.linear_extrude(m.square([36.3, 36.3], center=True).offset(delta=3, chamfer=True), height=10),
        1e-9,
    ),
    "teardrop": (
        lambda m: m.linear_extrude(m.circle(d=6) | m.square([3, 3]).rotate([0, 0, 45]), height=4),
        3e-3,
    ),
    "align": (
        lambda m: m.cube([1, 2, 3]).align(
            [[0, -1, 0, 5], [1, 0, 0, 6], [0, 0, 1, 7], [0, 0, 0, 1]],
        ),
        1e-9,
    ),
    "align with a mirror": (
        lambda m: (
            m.cube([1, 2, 3])
            .translate([1, 1, 1])
            .align(
                [[-1, 0, 0, 5], [0, 1, 0, 6], [0, 0, 1, 7], [0, 0, 0, 1]],
            )
        ),
        1e-9,
    ),
}


@pytest.mark.parametrize("name", SOLIDS)
def test_solids_have_the_same_volume_and_extent(name: str) -> None:
    build, tolerance = SOLIDS[name]
    volume_a, low_a, high_a = reference("solids", name)
    volume_b, low_b, high_b = stats(build(_occt))
    assert volume_b == pytest.approx(volume_a, rel=tolerance)
    assert volume_b > 0
    assert low_b == pytest.approx(low_a, abs=max(1e-6, 2e-2 * float(np.ptp([low_a, high_a])) * (tolerance > 1e-6)))
    assert high_b == pytest.approx(high_a, abs=max(1e-6, 2e-2 * float(np.ptp([low_a, high_a])) * (tolerance > 1e-6)))


SKETCHES: dict[str, tuple[Build, float]] = {
    "square": (lambda m: m.square([3, 4]), 1e-9),
    "centered square": (lambda m: m.square([3, 4], center=True), 1e-9),
    "circle": (lambda m: m.circle(d=10), 1e-3),
    "polygon": (lambda m: m.polygon([[0, 0], [4, 0], [0, 3]]), 1e-9),
    "union": (lambda m: m.square(4) | m.square(4).translate([2, 2]), 1e-9),
    "difference": (lambda m: m.square(10) - m.circle(d=4).translate([5, 5]), 1e-3),
    "rotated": (lambda m: m.square([3, 4]).rotate([0, 0, 30]), 1e-9),
}


@pytest.mark.parametrize("name", SKETCHES)
def test_sketches_have_the_same_area_and_extent(name: str) -> None:
    build, tolerance = SKETCHES[name]
    area_a, low_a, high_a = reference("sketches", name)
    area_b, low_b, high_b = outline_area(build(_occt))
    assert area_b == pytest.approx(area_a, rel=tolerance)
    assert area_b > 0
    assert low_b == pytest.approx(low_a, abs=1e-2)
    assert high_b == pytest.approx(high_a, abs=1e-2)


def palette_of(solid) -> dict[tuple[float, ...], int]:
    """How many triangles each color has (rounded), uncolored ones under the key ``()``."""
    _, _faces, palette, face_colors = solid.mesh(color=True, triangulate=True)
    counts: dict[tuple[float, ...], int] = {}
    for index in face_colors:
        key = tuple(round(c, 2) for c in palette[index])
        counts[key] = counts.get(key, 0) + 1
    return counts


def test_colors_follow_the_faces_through_booleans() -> None:
    def build(m: ModuleType) -> object:
        body = m.cube([20, 20, 10]).color("Red") - m.cylinder(d=6, h=30, center=True).translate([10, 10, 5]).color(
            "Blue"
        )
        return body | m.cube([4, 4, 4]).translate([30, 0, 0])

    colors = set(palette_of(build(_occt)))
    assert colors == {(1.0, 0.0, 0.0, 1.0), (0.0, 0.0, 1.0, 1.0), (0.98, 0.84, 0.17, 1.0)}


def test_recoloring_replaces_every_color() -> None:
    m = _occt
    solid = (m.cube([1, 1, 1]).color("Red") | m.cube([1, 1, 1]).translate([1, 0, 0])).color("#2a2a2a")
    assert set(palette_of(solid)) == {(0.16, 0.16, 0.16, 1.0)}


def test_nothing_colored_has_an_empty_palette() -> None:
    _, _, palette, face_colors = _occt.cube([1, 1, 1]).mesh(color=True, triangulate=True)
    assert palette == [] and face_colors == []


def test_named_and_hex_colors_agree() -> None:
    for spec, keys in REFERENCE["colors"].items():
        assert set(palette_of(_occt.cube([1, 1, 1]).color(spec))) == {tuple(key) for key in keys}


def test_the_surface_is_closed_and_welded() -> None:
    """Every edge of the mesh is shared by two triangles: vertices are shared between faces."""
    m = _occt
    _, faces = (m.cube([10, 10, 10]) - m.cylinder(d=4, h=30, center=True).translate([5, 5, 5])).mesh()
    edges: dict[tuple[int, int], int] = {}
    for a, b, c in faces:
        for edge in ((a, b), (b, c), (c, a)):
            edges[edge] = edges.get(edge, 0) + 1
    assert all(count == 1 for count in edges.values())  # each directed edge once...
    assert all((b, a) in edges for a, b in edges)  # ...with its opposite from the neighbor


def test_the_mesh_faces_outward() -> None:
    volume, _, _ = stats(_occt.cube([2, 3, 4]).mirror([1, 0, 0]).translate([1, 0, 0]))
    assert volume == pytest.approx(24)


@pytest.mark.parametrize("sides", [3, 6, 8, 9, 16])
def test_sides_make_a_regular_polygon_or_prism_of_any_count(sides: int) -> None:
    radius, height = 5, 4
    area = sides / 2 * radius**2 * math.sin(math.tau / sides)

    outline = _occt.circle(r=radius, sides=sides)
    assert len(outline.mesh()[0]) == sides
    assert outline_area(outline)[0] == pytest.approx(area)

    prism = _occt.cylinder(d=2 * radius, h=height, sides=sides, center=True)
    assert len(prism.shape.faces()) == sides + 2
    volume, low, high = stats(prism)
    assert volume == pytest.approx(area * height)
    assert high[0] == pytest.approx(radius)  # a corner on +x
    assert (low[2], high[2]) == pytest.approx((-height / 2, height / 2))


@pytest.mark.parametrize("sides", [0, 2])
def test_a_polygon_has_at_least_three_sides(sides: int) -> None:
    for build in (_occt.circle, _occt.cylinder):
        with pytest.raises(ValueError, match="at least 3 sides"):
            build(d=3, sides=sides)


def test_an_oversized_difference_of_many_tools_is_one_fast_operation() -> None:
    """256 holes cut at once (sequential cuts took minutes): well under the time of a test run."""
    plate = _occt.cube([200, 200, 5])
    holes = [_occt.cylinder(d=5.4, h=7).translate([6 + x * 12, 6 + y * 12, -1]) for x in range(16) for y in range(16)]
    start = time.perf_counter()
    result = plate - holes
    assert time.perf_counter() - start < 5
    assert result.volume == pytest.approx(200 * 200 * 5 - 256 * math.pi * 2.7**2 * 5, rel=1e-3)


def test_stl_export_is_ascii_and_matches_the_mesh(tmp_path) -> None:
    solid = _occt.cube([10, 10, 10]) - _occt.cylinder(d=4, h=30, center=True).translate([5, 5, 5])
    target = tmp_path / "part.stl"
    cad.export(solid, str(target))
    points, triangles = read_triangles(target)
    volume = sum(float(np.dot(points[a], np.cross(points[b], points[c]))) / 6 for a, b, c in triangles)
    assert volume == pytest.approx(solid.volume, rel=1e-3)


def test_svg_sketches_agree(tmp_path) -> None:
    area_a, low_a, high_a = reference("svg", "vslot_2020.svg")
    area_b, low_b, high_b = outline_area(_occt.osimport(str(SKETCH_DIR / "vslot_2020.svg")))
    assert area_b == pytest.approx(area_a, rel=2e-3)
    assert low_b == pytest.approx(low_a, abs=1e-3)
    assert high_b == pytest.approx(high_a, abs=1e-3)


def test_a_rotate_extrude_across_the_axis_is_an_error_on_occt() -> None:
    with pytest.raises(ValueError, match="must not cross the axis"):
        _occt.rotate_extrude(_occt.square([2, 3]).translate([-1, 0]))


def test_a_rotate_extrude_beyond_a_full_turn_is_a_full_turn_on_occt() -> None:
    profile = _occt.square([2, 3]).translate([5, 0])
    assert _occt.rotate_extrude(profile, angle=450).volume == pytest.approx(math.pi * (7**2 - 5**2) * 3)


def two_squares(m: ModuleType, gap: float) -> object:
    return m.union(m.square(10), m.square(10).translate([10 + gap, 0]))


def dumbbell(m: ModuleType) -> object:
    return m.union(m.square(10), m.square([10, 1]).translate([9, 4]), m.square(10).translate([18, 0]))


# offsets that merge, split, fill or lose pieces of the outlines
TOPOLOGY_OFFSETS: dict[str, Build] = {
    "merges neighbors": lambda m: two_squares(m, 1).offset(r=1),
    "merges neighbors with chamfers": lambda m: two_squares(m, 1).offset(delta=1, chamfer=True),
    "fills a hole": lambda m: (m.square(20, center=True) - m.circle(d=2)).offset(r=2),
    "splits at a neck": lambda m: dumbbell(m).offset(delta=-1),
    "splits at a neck with chamfers": lambda m: dumbbell(m).offset(delta=-1, chamfer=True),
    "loses a thin tab": lambda m: m.union(m.square(20), m.square([8, 1]).translate([19, 9])).offset(r=-1),
    "closes a mouth": lambda m: (
        m.square(20, center=True) - m.square(10, center=True) - m.square([12, 1]).translate([0, -0.5])
    ).offset(r=1),
}


@pytest.mark.parametrize("name", TOPOLOGY_OFFSETS)
def test_offsets_that_change_the_outlines_agree(name: str) -> None:
    exact = _occt.linear_extrude(TOPOLOGY_OFFSETS[name](_occt), height=1)
    assert stats(exact)[0] == pytest.approx(reference("topology_offsets", name)[0], rel=5e-3)
    assert exact.shape.is_valid


# chamfered offsets of 2D boolean results: (construction, delta)
CHAMFERED: dict[str, tuple[Build, float]] = {
    "a notched corner": (lambda m: m.square(10) - m.square(5).translate([5, 5]), 1),
    "a notched edge": (lambda m: m.square(20) - m.square([2, 10]).translate([9, 11]), 0.5),
    "a mirrored notch": (lambda m: (m.square(10) - m.square(5).translate([5, 5])).mirror([1, 0, 0]), 1),
    "a notch that closes": (lambda m: m.square(20) - m.square([2, 10]).translate([9, 11]), 3),
    "a turned notch": (lambda m: m.square(10, center=True) - m.square(5).rotate([0, 0, 45]), 3),
    "teeth that merge": (
        lambda m: m.union(m.square([20, 2]), [m.square([1, 5]).translate([2 * i, 2]) for i in range(10)]),
        1,
    ),
}


@pytest.mark.parametrize("name", CHAMFERED)
def test_chamfered_offsets_of_boolean_results_agree(name: str) -> None:
    build, delta = CHAMFERED[name]
    exact = _occt.linear_extrude(build(_occt).offset(delta=delta, chamfer=True), height=1)
    assert stats(exact)[0] == pytest.approx(reference("chamfered_offsets", name)[0], rel=1e-4)
    assert exact.shape.is_valid


def test_an_offset_that_leaves_nothing_is_empty() -> None:
    assert _occt.circle(r=1).offset(r=-2).mesh() == []
    assert _occt.square(2).offset(delta=-3).mesh() == []


def test_a_simple_offset_keeps_exact_curves() -> None:
    ring = (_occt.circle(r=10) - _occt.circle(r=4)).offset(r=1)
    assert [e.geom_type.name for e in ring.shape.edges()] == ["CIRCLE"] * len(ring.shape.edges())
    assert sum(f.area for f in ring.shape.faces()) == pytest.approx(math.pi * (11**2 - 3**2))


CYLINDERS: dict[str, Build] = {
    "positional radius": lambda m: m.cylinder(10, 5),
    "positional radii": lambda m: m.cylinder(10, 5, 3),
    "positional center": lambda m: m.cylinder(10, 5, 3, True),
    "equal diameters": lambda m: m.cylinder(h=5, d1=4, d2=4),
    "only r1": lambda m: m.cylinder(h=10, r1=4),
}


@pytest.mark.parametrize("name", CYLINDERS)
def test_cylinder_arguments_mean_the_same(name: str) -> None:
    mesh_volume, mesh_low, mesh_high = reference("cylinders", name)
    volume, low, high = stats(CYLINDERS[name](_occt))
    assert volume == pytest.approx(mesh_volume, rel=2e-3)
    np.testing.assert_allclose(low, mesh_low, atol=2e-2)
    np.testing.assert_allclose(high, mesh_high, atol=2e-2)


def test_a_cylinder_end_not_given_takes_r() -> None:
    """OpenSCAD's rule."""
    cone = _occt.cylinder(h=5, r=3, r2=1)
    assert cone.volume == pytest.approx(math.pi * 5 / 3 * (9 + 3 + 1))


FUNCTION_FORMS: dict[str, Build] = {
    "translate": lambda m: m.translate(m.cube([1, 2, 3]), [5, 0, 0]),
    "mirror": lambda m: m.mirror(m.cube([1, 2, 3]).translate([5, 0, 0]), [1, 0, 0]),
    "multmatrix": lambda m: m.multmatrix(m.cube([1, 2, 3]), [[1, 0, 0, 7], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]),
}


@pytest.mark.parametrize("name", FUNCTION_FORMS)
def test_the_function_forms_agree(name: str) -> None:
    for one, other in zip(reference("function_forms", name), stats(FUNCTION_FORMS[name](_occt)), strict=True):
        np.testing.assert_allclose(other, one, atol=1e-6)


OPERATORS: dict[str, Build] = {
    "solid + vector": lambda m: m.cube([1, 2, 3]) + [5, -6, 7],  # noqa: RUF005
    "solid - vector": lambda m: m.cube([1, 2, 3]) - (5, -6, 7),
    "solid * number": lambda m: m.cube([1, 2, 3]) * 2,
    "solid * equal factors": lambda m: m.cube([1, 2, 3]) * [2, 2, 2],
    "solid + solid": lambda m: m.cube(2) + m.cube(2).translate([1, 1, 1]),
    "solid - list of solids": lambda m: m.cube(4) - [m.cube(1).translate([-1, 0, 0]), m.cube(1).translate([3, 3, 3])],
}


@pytest.mark.parametrize("name", OPERATORS)
def test_the_operators_agree(name: str) -> None:
    for one, other in zip(reference("operators", name), stats(OPERATORS[name](_occt)), strict=True):
        np.testing.assert_allclose(other, one, atol=1e-6)


def test_numpy_numbers_work_where_python_numbers_do() -> None:
    cube = _occt.cube([1, 2, 3])
    np.testing.assert_allclose(stats(cube.rotate(np.int64(90)))[1], stats(cube.rotate(90))[1])
    np.testing.assert_allclose(stats(cube.rotate(np.array([0, 0, 90.0])))[2], stats(cube.rotate([0, 0, 90]))[2])
    assert stats(cube * np.float64(2))[0] == pytest.approx(8 * 6)
    np.testing.assert_allclose(stats(cube + np.array([1, 2, 3]))[1], [1, 2, 3])


def test_a_union_of_nothing_says_so() -> None:
    with pytest.raises(ValueError, match="union of nothing"):
        _occt.union([])


SQUARE_WITH_HOLE = "M0,0H20V20H0Z M5,5H15V15H5Z"
SVG_SHAPES = {
    "unfilled rectangle": ('<rect width="20" height="20" fill="none" stroke="#000"/>', 400),
    "unfilled path with a hole": (f'<path style="fill:none;stroke:#000" d="{SQUARE_WITH_HOLE}"/>', 300),
    "overlapping elements": ('<rect width="20" height="20"/><rect x="10" width="20" height="20"/>', 600),
    "nested elements": ('<rect width="20" height="20"/><rect x="5" y="5" width="10" height="10"/>', 400),
    "an unfilled open line is no area": ('<rect width="2" height="2"/><path fill="none" d="M5,5L9,5L9,9"/>', 4),
}


@pytest.mark.parametrize("name", SVG_SHAPES)
def test_every_closed_svg_outline_is_filled_and_united(name: str, tmp_path) -> None:
    body, area = SVG_SHAPES[name]
    svg = tmp_path / "sketch.svg"
    svg.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">{body}</svg>'
    )
    assert outline_area(_occt.osimport(str(svg)))[0] == pytest.approx(area, rel=1e-6)
