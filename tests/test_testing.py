"""The measuring helpers the other tests rely on."""

import pytest

from cadder.cad import cube, cylinder, sphere
from cadder.geometry import teardrop_between
from cadder.testing import (
    bounding_box,
    collisions,
    connected_groups,
    contains,
    shared_volumes,
    shell_count,
    touching,
    volume,
)


def test_volume_and_bounding_box():
    block = cube([10, 20, 30]).translate([1, 2, 3])
    assert volume(block) == pytest.approx(6000)
    low, high = bounding_box(block)
    assert low == pytest.approx([1, 2, 3])
    assert high == pytest.approx([11, 22, 33])


def test_volume_of_a_part_with_a_hole():
    assert volume(cube(10) - cube([4, 4, 20]).translate([3, 3, -5])) == pytest.approx(840)


def test_shell_count_finds_loose_pieces_and_voids():
    assert shell_count(cube(10)) == 1
    assert shell_count(cube(10) | cube(10).translate([20, 0, 0])) == 2
    assert shell_count(cube(10) - sphere(r=2, fn=16).translate([5, 5, 5])) == 2


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(5, True), (10, True), (10.5, False)],
    ids=["overlapping", "face to face", "apart"],
)
def test_touching(offset, expected):
    assert touching(cube(10), cube(10).translate([offset, 0, 0])) is expected


def test_connected_groups_links_solids_through_a_third():
    a, b, c = cube(10), cube(10).translate([10, 0, 0]), cube(10).translate([20, 0, 0])
    floating = cube(10).translate([0, 0, 50])
    assert connected_groups([a, [c, floating], b]) == [[0, 1, 3], [2]]


def test_measurements_of_a_moved_solid_are_its_own():
    block = cube(10)
    assert bounding_box(block)[0] == pytest.approx([0, 0, 0])
    assert bounding_box(block.translate([5, 0, 0]))[0] == pytest.approx([5, 0, 0])
    assert bounding_box(block)[0] == pytest.approx([0, 0, 0])


def test_shell_count_of_many_loose_pieces():
    row = cube(1)
    for k in range(1, 12):
        row = row | cube(1).translate([2 * k, 0, 0])
    assert shell_count(row) == 12


def test_contains_points_inside_and_outside_the_material():
    ring = cube(10) - cube([4, 4, 20]).translate([3, 3, -5])
    points = [[1, 1, 1], [5, 5, 5], [20, 1, 1], [-1, 1, 1], [9, 9, 9]]
    assert contains(ring, points * 40) == [True, False, False, False, True] * 40


def test_shared_volumes_of_a_solid_with_each_of_others():
    block = cube(10)
    others = [cube(10).translate([8, 0, 0]), [cube(10).translate([10, 0, 0]), cube(10).translate([0, 0, 30])]]
    assert shared_volumes(block, others) == pytest.approx([200, 0, 0])
    assert shared_volumes(block, []) == []


def test_shared_volumes_of_a_pin_in_a_hole():
    plate = cube([20, 20, 5]) - cylinder(d=6, h=20, center=True).translate([10, 10, 0])
    pin = cylinder(d=5, h=10).translate([10, 10, 0])
    assert shared_volumes(pin, [plate]) == [0]
    assert shared_volumes(pin.translate([1, 0, 0]), [plate])[0] > 1


def test_collisions_lists_the_overlapping_pairs_largest_first():
    a, b = cube(10), cube(10).translate([9, 0, 0])
    c, floating = cube(10).translate([0, 5, 0]), cube(10).translate([0, 0, 50])
    found = collisions([a, [b, floating], c])
    assert [(i, j) for i, j, _ in found] == [(0, 3), (0, 1), (1, 3)]
    assert [shared for _, _, shared in found] == pytest.approx([500, 100, 50])
    assert [(i, j) for i, j, _ in collisions([a, b, c], min_volume=200)] == [(0, 2)]


def test_solids_that_meet_only_along_an_edge():
    pair = cube(10) | cube(10).translate([10, 10, 0])
    assert volume(pair) == pytest.approx(2000)
    assert shared_volumes(pair, [cube(5)]) == pytest.approx([125])


def test_the_facet_slivers_of_a_pin_in_its_bore_are_no_collision() -> None:
    """Coaxial surfaces of one diameter are faceted independently: their facets overlap, the solids do not."""
    bore = teardrop_between(6, "z", -5, 5, (0, 0, 0), (1, 0, 0))
    part = cube([12, 12, 8]).translate([-6, -6, -4]) - bore
    pin = cylinder(d=6, h=20)
    assert shared_volumes(part, [pin]) == [0.0]
    assert collisions([part, pin]) == []
    assert shared_volumes(part, [cylinder(d=6.2, h=20)])[0] > 0.5  # a press fit is one
