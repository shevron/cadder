"""Booleans OpenCASCADE is prone to get wrong (hulls of 3D solids, tangent round surfaces), on the
meshes the backend works with and in the B-rep it builds for STEP."""

import inspect
import math
import os
import random
import subprocess
import sys
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("build123d")

from cadder import cad
from cadder.cad import BooleanError, _occt
from cadder.fem.stl import read_triangles
from cadder.geometry import teardrop_between
from cadder.report import export_part_stl
from cadder.testing import shell_count


def open_edges(faces) -> int:
    """How many directed edges of a triangle mesh have no opposite one."""
    edges = [edge for a, b, c in faces for edge in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a)))]
    return len(set(edges) ^ {(b, a) for a, b in edges})


def mesh_volume(points, faces) -> float:
    a, b, c = (np.asarray(points)[np.asarray(faces)[:, i]] for i in range(3))
    return float(np.einsum("ij,ij->", a, np.cross(b, c))) / 6


def boss_and_hull():
    """A boss with a fillet round its foot, and the hull that ties it to a post."""
    fillet = _occt.rotate_extrude(
        _occt.square([2, 2]).translate([5.99, 0]) - _occt.circle(r=2).translate([8, 2]),
    )
    boss = _occt.cylinder(d=12, h=9) | fillet.translate([0, 0, 5])
    return boss, _occt.hull(boss, _occt.cube([3, 4, 30]).translate([-14, -2, 0]))


def capsule(start, end, dia=8):
    """A cylinder from ``start`` to ``end`` with a ball of its diameter on each end."""
    ball = _occt.sphere(d=dia)
    dx, dy, dz = (q - p for p, q in zip(start, end, strict=True))
    length = math.dist(start, end)
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, dz / length))))
    rod = _occt.cylinder(d=dia, h=length).rotate([0, tilt, math.degrees(math.atan2(dy, dx))])
    return _occt.union(rod.translate(start), ball.translate(start), ball.translate(end))


def chain(path):
    return [capsule(start, end) for start, end in pairwise(path)]


def bend():
    """A straight run that turns up through 60 degrees: a cable loom."""
    arc = [(15 * math.sin(math.radians(15 * i)), 0, 15 * math.cos(math.radians(15 * i)) - 15) for i in range(5)]
    return [(-20, 0, 0), *arc]


def test_a_union_with_a_hull_of_what_it_wraps_is_closed() -> None:
    boss, web = boss_and_hull()
    solid = boss | web
    points, faces = solid.mesh()
    assert open_edges(faces) == 0
    assert solid.volume == pytest.approx(mesh_volume(points, faces), rel=2e-3)


def test_a_hull_encloses_the_round_solids_it_wraps() -> None:
    ball = _occt.sphere(d=10)
    wrapped = _occt.hull(ball, ball.translate([20, 0, 0]))
    assert (ball - wrapped).volume == pytest.approx(0, abs=1e-6)
    exact = math.pi * 25 * 20 + 4 / 3 * math.pi * 125
    assert exact * 0.99 < wrapped.volume < exact  # inside the exact hull, as far as facets are
    assert exact < wrapped.exact().volume < exact * 1.01  # the B-rep: outside the balls, by hundredths


def test_a_hull_keeps_its_flat_faces_in_place() -> None:
    post = _occt.cylinder(d=10, h=6)
    wrapped = _occt.hull(post, _occt.cube([2, 2, 6]).translate([15, -1, 0]))
    points, _ = wrapped.mesh()
    heights = np.asarray(points)[:, 2]
    assert heights.min() == pytest.approx(0, abs=1e-9)
    assert heights.max() == pytest.approx(6, abs=1e-9)


def test_an_exported_stl_keeps_close_vertices_apart(tmp_path) -> None:
    boss, web = boss_and_hull()
    target = tmp_path / "web.stl"
    cad.export((boss | web).translate([0, 800, 0]), str(target))
    _, faces = read_triangles(target)
    assert open_edges(faces) == 0
    assert all(len(set(map(int, face))) == 3 for face in faces)


def test_a_union_with_a_hull_keeps_the_other_solid() -> None:
    plate = _occt.cube([42.3, 5, 48.3]).translate([-21.15, 27.5, 0])
    rib = _occt.hull(
        _occt.cube([3.8, 14, 3.1]).translate([17.35, 19.5, 0]),
        _occt.cube([3.8, 8, 0.01]).translate([17.35, 25.5, 48.29]),
    )
    overlap = (plate & rib).volume
    assert overlap == pytest.approx(3.8 * 5 * 48.3, rel=1e-3)
    assert (plate | rib).volume == pytest.approx(plate.volume + rib.volume - overlap, rel=1e-6)


def test_a_union_of_unions_of_tangent_solids_is_whole() -> None:
    capsules = chain(bend())
    solid = _occt.union(*capsules)
    _, faces = solid.mesh()
    assert open_edges(faces) == 0
    assert solid.volume == pytest.approx(2060.5, rel=3e-3)


def test_a_retried_union_keeps_its_colors_and_placement() -> None:
    capsules = [part.color("red").translate([0, 0, 100]) for part in chain(bend())]
    solid = _occt.union(*capsules)
    points, _, palette, _ = solid.mesh(color=True)
    assert palette == [list(_occt.parse_color("red"))]
    assert np.asarray(points)[:, 2].min() > 80
    assert solid.volume == pytest.approx(2060.5, rel=3e-3)


def test_a_boolean_opencascade_cannot_do_still_works_and_is_an_error_only_for_its_brep() -> None:
    rng = random.Random(5)  # a generator of its own: the global one is the other tests'
    path = [(0.0, 0.0, 0.0)]
    for _ in range(15):
        path.append(tuple(c + rng.uniform(-6, 12) for c in path[-1]))
    least = 0.98 * sum(math.pi * 16 * math.dist(a, b) for a, b in pairwise(path))
    solid = _occt.union(*chain(path))
    assert open_edges(solid.mesh()[1]) == 0
    assert solid.volume > least
    try:
        exact = solid.exact()
    except BooleanError as error:  # never a wrong B-rep
        assert "union" in str(error)
    else:  # a newer OpenCASCADE may manage it
        assert exact.volume > least


def test_a_brep_that_every_attempt_gets_wrong_is_a_boolean_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """With every attempt rejected, the B-rep of a union is a ``BooleanError`` (never a wrong
    solid), and only the B-rep: the mesh of the same union is fine."""
    union = _occt.cube([10, 10, 10]) | _occt.cube([10, 10, 10]).translate([5, 0, 0])
    monkeypatch.setattr(_occt, "_checked", lambda *args, **kwargs: None)
    monkeypatch.setattr(_occt, "_one_at_a_time", lambda *args, **kwargs: None)
    assert union.volume == pytest.approx(1500)
    with pytest.raises(BooleanError, match="union of 2 solids"):
        union.exact()


def test_solids_that_only_touch_intersect_in_nothing() -> None:
    """A pin in a bore of its own diameter: their facets overlap slightly, the solids do not."""
    bore = teardrop_between(6, "z", -5, 5, (0, 0, 0), (1, 0, 0))
    part = _occt.cube([12, 12, 8]).translate([-6, -6, -4]) - bore
    pin = _occt.cylinder(d=6, h=20)
    assert (part & pin).volume == 0
    assert (part | pin).volume == pytest.approx(part.volume + mesh_volume(*pin.mesh()), rel=2e-3)
    assert (part | pin).exact().volume == pytest.approx(part.exact().volume + pin.volume, rel=1e-6)


def test_a_flat_face_the_mesher_leaves_open_is_closed() -> None:
    """A large thin plate with a few holes and slots, on which OpenCASCADE's mesher loses part of a face."""
    holes = [(545.002, 450.0, 5.4), (165.002, 675.0, 10.0), (545.002, 750.0, 5.4)]
    cuts = [_occt.circle(d=dia).translate([x, y]) for x, y, dia in holes]
    cuts += [_occt.square([520, 5.05]).translate([90, y]) for y in (454.95, 739.996)]
    plate = _occt.linear_extrude(_occt.square([699, 900]) - cuts, height=6)
    points, faces = plate.mesh()
    assert open_edges(faces) == 0
    assert mesh_volume(points, faces) == pytest.approx(plate.volume, rel=1e-5)


def test_booleans_of_solids_are_meshes_until_the_brep_is_asked_for() -> None:
    plate = _occt.cube([20, 20, 5]).color("red") - _occt.cylinder(d=6, h=20, center=True).translate([10, 10, 0])
    moved = plate.translate([100, 0, 0]).rotate([0, 0, 90]).color("blue")
    points, _, palette, _ = moved.mesh(color=True)
    assert palette == [list(_occt.parse_color("blue"))]
    assert np.asarray(points)[:, 1].min() == pytest.approx(100)
    assert moved._built is None and plate._built is None  # nothing exact was needed so far
    exact = moved.exact()
    assert exact.volume == pytest.approx(2000 - math.pi * 9 * 5)
    assert moved.volume == pytest.approx(exact.volume, rel=2e-3)


def test_a_mirrored_or_scaled_boolean_is_right_side_out() -> None:
    wedge = _occt.cube([4, 2, 1]) - _occt.cube([2, 2, 2]).translate([2, 1, -0.5])
    assert wedge.mirror([1, 0, 0]).volume == pytest.approx(wedge.volume)
    assert wedge.scale(2).volume == pytest.approx(8 * wedge.volume)
    assert wedge.mirror([1, 0, 0]).exact().volume == pytest.approx(wedge.volume)


def test_a_boolean_keeps_the_colors_of_its_faces() -> None:
    solid = _occt.cube([10, 10, 10]).color("red") - _occt.cylinder(d=4, h=30, center=True).color("blue")
    _, faces, palette, indexes = solid.mesh(color=True)
    assert len(indexes) == len(faces)
    assert sorted(palette) == sorted([list(_occt.parse_color("red")), list(_occt.parse_color("blue"))])


def test_the_brep_of_a_long_chain_of_booleans_is_not_built_by_recursion() -> None:
    solid = _occt.cube([1, 1, 1])
    for i in range(1, 30):
        solid = solid | _occt.cube([1, 1, 1]).translate([i, 0, 0])
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(len(inspect.stack()) + 120)
    try:
        assert solid.exact().volume == pytest.approx(30)
    finally:
        sys.setrecursionlimit(limit)


def test_faces_that_rounding_leaves_apart_still_meet() -> None:
    """10.5 reached in two ways, a gap of 2e-15 mm between them, as sums of dimensions can be."""
    near = _occt.cube([10, 10.5, 10]) - _occt.cube([1, 1, 1])
    far = (_occt.cube([10, 5, 10]) - _occt.cube([1, 1, 1])).translate([0, 10.500000000000002, 0])
    far_again = far.translate([0, 1e-14, 0])
    assert shell_count(near | far) == 1
    assert shell_count(near | far_again) == 1


@pytest.mark.parametrize("width", [10 / 3, 1 / 3, 100 / 3, 10 / 7])
def test_touching_solids_are_one_shell_whichever_grid_their_faces_are_on(width: float) -> None:
    """A face native in one operand and moved in the other is the same face: a width that is not
    a decimal fraction must not leave the two a hair apart (two shells on the mesh, one in the B-rep)."""
    joined = _occt.cube([width, 10, 10]) | _occt.cube([10, 10, 10]).translate([width, 0, 0])
    assert shell_count(joined) == 1
    assert shell_count(joined.exact()) == 1


def test_a_hull_stays_true_at_the_fem_tessellation() -> None:
    """``CADDER_MESH_TOL`` and ``CADDER_MESH_ANGLE`` (the FEM export's coarse facets) must not
    swell a hull: the mesher is fed its B-rep."""
    code = (
        "import math; from cadder.cad import _occt\n"
        "ball = _occt.sphere(d=10)\n"
        "print(_occt.hull(ball, ball.translate([20, 0, 0])).exact().volume)\n"
        "print(math.pi * 25 * 20 + 4 / 3 * math.pi * 125)"
    )
    env = {**os.environ, "CADDER_MESH_TOL": "0.1", "CADDER_MESH_ANGLE": "0.314"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    volume, true = map(float, out.stdout.split())
    assert true < volume < true * 1.01


def test_the_fem_stl_is_made_from_the_brep(tmp_path) -> None:
    """A mesh boolean of coarse facets leaves needles where curved surfaces coincide, which shift
    FEM results: the mesher gets the facets of the exact solid."""
    post = _occt.cylinder(d=10, h=5)
    solid = post | post.rotate([0, 0, 7]).translate([0, 0, 3])
    part = SimpleNamespace(analysis_geometry=lambda: solid)
    export_part_stl("post", tmp_path / "fem.stl", {"post": part})
    cad.export(solid.exact(), str(tmp_path / "exact.stl"))
    cad.export(solid, str(tmp_path / "facets.stl"))
    assert (tmp_path / "fem.stl").read_text() == (tmp_path / "exact.stl").read_text()
    assert (tmp_path / "fem.stl").read_text() != (tmp_path / "facets.stl").read_text()


def test_the_fem_stl_is_the_same_in_every_process(tmp_path) -> None:
    """A verdict is stale when the hash of the cleaned STL changes, so the STL of one part must
    not depend on the process (hash seeds, set orders) that wrote it."""
    code = (
        "import sys; from types import SimpleNamespace; from pathlib import Path\n"
        "from cadder.cad import _occt; from cadder.report import export_part_stl\n"
        "post = _occt.cylinder(d=10, h=5)\n"
        "hole = _occt.cylinder(d=3, h=20).translate([2, 1, -5])\n"
        "solid = post | post.rotate([0, 0, 7]).translate([0, 0, 3]) - hole\n"
        "export_part_stl('post', Path(sys.argv[1]), {'post': SimpleNamespace(analysis_geometry=lambda: solid)})"
    )
    written = []
    for seed in ("1", "2"):
        env = {**os.environ, "CADDER_MESH_TOL": "0.1", "PYTHONHASHSEED": seed}
        target = tmp_path / f"{seed}.stl"
        subprocess.run([sys.executable, "-c", code, str(target)], env=env, check=True)
        written.append(target.read_bytes())
    assert written[0] == written[1] and len(written[0]) > 1000


def test_the_stl_of_a_moved_brep_is_opencascades_triangulation(tmp_path) -> None:
    """Moving it must not send its triangles through manifold3d, which may split flat faces otherwise."""
    plate = _occt.linear_extrude(_occt.square([20, 10]) - _occt.circle(d=4).translate([5, 5]), height=2)
    moved = plate.rotate([0, 0, 90]).translate([3, 0, 0])
    cad.export(moved, str(tmp_path / "moved.stl"))
    points, triangles, _ = _occt._closed_mesh(moved.shape)
    written = [line.split()[1:] for line in (tmp_path / "moved.stl").read_text().splitlines() if "vertex" in line]
    assert np.allclose(np.asarray(written, dtype=float), points[triangles].reshape(-1, 3))
