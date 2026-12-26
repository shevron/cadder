"""Handles: the helpers agree with plain transforms; compatibility and mating."""

import pytest
from demo.slide import RAIL

from cadder.cad import cube, cylinder
from cadder.handles import (
    Handle,
    face_handle,
    face_handles,
    frame_axes,
    frame_handle,
    handle,
    mate,
    mate_placement,
    mirror_matrix,
    shift_handle,
    slide_depth,
)
from cadder.hardware import ISO_4762, CountersunkScrew, HexNut, SocketHeadScrew
from cadder.part import Part
from cadder.testing import bounding_box, handle_problems

IDENTITY = handle([0, 0, 0])


@pytest.mark.parametrize("rotation", [(0, 0, 0), (90, 0, 0), (-90, 0, 0), (0, -90, 0), (0, 0, 90)])
def test_align_to_handle_matches_rotate_and_translate(rotation):
    """``align(handle(p, r))`` places a part exactly like ``rotate(r).translate(p)``."""
    part = cylinder(d=2, h=5).translate([0.5, 0, 0])
    expected = bounding_box(part.rotate(list(rotation)).translate([1, 2, 3]))
    actual = bounding_box(part.align(handle([1, 2, 3], rotation)))
    assert [*actual[0], *actual[1]] == pytest.approx([*expected[0], *expected[1]], abs=1e-9)


def test_shift_handle_moves_in_the_outer_frame():
    moved = shift_handle(handle([1, 2, 3], [0, -90, 0]), [0, 0, 10])
    assert [row[3] for row in moved[:3]] == [1, 2, 13]


def test_frame_handle_roundtrips_a_left_handed_frame():
    """A chiral part's frame (here left-handed) survives frame_handle → frame_axes unchanged."""
    origin, u, v, w = [1, 2, 3], [0, 0, -1], [0, 1, 0], [-1, 0, 0]
    assert frame_axes(frame_handle(origin, u, v, w)) == (origin, u, v, w)


def _plate_with_hole(size: float = 3) -> Part:
    """A 20 × 20 × 5 plate with a clearance hole for an M``size`` screw, its handle on top."""
    return Part(
        name="plate",
        description="",
        builder=lambda: cube([20, 20, 5]) - cylinder(d=size + 0.4, h=7).translate([10, 10, -1]),
        handles={"hole": Handle(face_handle([10, 10, 5], (0, 0, 1)), "hole", size, symmetric=True)},
    )


def test_transformed_handle_keeps_what_connects():
    found = Handle(face_handle([1, 0, 0], (0, 0, 1)), "hole", 3, symmetric=True).transformed(
        handle([0, 0, 2], [90, 0, 0])
    )
    assert (found.kind, found.size, found.symmetric) == ("hole", 3, True)
    assert found.origin == pytest.approx((1, 0, 2))
    assert found.z == pytest.approx((0, -1, 0), abs=1e-12)


def test_mirror_matrix_matches_mirror():
    solid = cube([1, 2, 3]).translate([1, 1, 1])
    low, high = bounding_box(solid.align(mirror_matrix((1, 0, 0))))
    expected_low, expected_high = bounding_box(solid.mirror([1, 0, 0]))
    assert (low, high) == (pytest.approx(expected_low), pytest.approx(expected_high))


@pytest.mark.parametrize(
    ("a", "b", "ok"),
    [
        (Handle(IDENTITY, "screw_seat", 3), Handle(IDENTITY, "hole", 3), True),  # axial kinds connect
        (Handle(IDENTITY, "screw_seat", 5), Handle(IDENTITY, "hole", 3), False),  # an M5 screw in an M3 hole
        (Handle(IDENTITY, "tool_plate"), Handle(IDENTITY, "tool_plate"), True),  # a project's own kind
        (Handle(IDENTITY, "tool_plate"), Handle(IDENTITY, "hole", 3), False),
        (Handle(IDENTITY), Handle(IDENTITY, "hole", 3), True),  # a reference handle
    ],
)
def test_compatible_kinds_and_sizes(a, b, ok):
    assert a.compatible(b)[0] is ok
    assert b.compatible(a)[0] is ok


def _mated(part: Part, own: str, target: Handle | list[list[float]], **options: object) -> tuple[object, Handle]:
    """``part``'s solid mated by its handle ``own``, and that handle where it ended up."""
    target_handle = target if isinstance(target, Handle) else Handle(target)
    solid = mate(part.solid(), part.handle(own), target_handle, **options)  # type: ignore[arg-type]
    placement = mate_placement(target_handle.matrix, part.handle(own).matrix, **options)  # type: ignore[arg-type]
    return solid, part.handle(own).transformed(placement)


def test_screw_seated_in_a_hole_sits_flush():
    """The screw's seat on the hole's handle: head on the plate's top face, shank through it."""
    screw = SocketHeadScrew.iso4762(3, 10)
    solid, _ = _mated(screw, "seat", _plate_with_hole().handle("hole"))
    low, high = bounding_box(solid)
    assert low == pytest.approx([7.25, 7.25, -5], abs=0.01)  # 10 mm shank from the top face at z = 5
    assert high[2] == pytest.approx(5 + ISO_4762[3].head_height)


def test_mate_refuses_a_screw_of_the_wrong_size():
    screw = SocketHeadScrew.iso4762(5, 10)
    with pytest.raises(ValueError, match="size 5"):
        mate(screw.solid(), screw.handle("seat"), _plate_with_hole(3).handle("hole"))


def test_mate_offset_angle_and_aligned():
    """``offset`` leaves a gap along the target's normal, ``angle`` turns about it, ``aligned``
    keeps the z axes the same way."""
    target = face_handle([0, 0, 0], (0, 0, 1))
    _, found = _mated(HexNut.iso4032(3), "bottom", target, offset=1, angle=90)
    assert found.origin == pytest.approx((0, 0, 1))
    assert [row[0] for row in found.matrix[:3]] == pytest.approx([0, 1, 0])  # x turned a quarter
    flush, head = _mated(CountersunkScrew(3, 10, 6), "head", target, aligned=True)
    assert head.z == pytest.approx((0, 0, 1))
    assert bounding_box(flush)[1][2] == pytest.approx(0)


def test_mate_to_a_mirrored_frame():
    """A mirrored (left-handed) target frame still puts the faces together."""
    target = frame_handle([5, 0, 0], [-1, 0, 0], [0, 1, 0], [0, 0, 1])
    solid, seat = _mated(SocketHeadScrew.iso4762(3, 10), "seat", target)
    assert seat.origin == pytest.approx((5, 0, 0))
    assert bounding_box(solid)[0][2] == pytest.approx(-10)


def test_slide_depth_is_how_far_a_slider_takes_a_handle_in():
    start = RAIL.handle("start").matrix  # the rail's start face, z toward -x
    assert slide_depth(shift_handle(start, (30, 0, 0)), start) == pytest.approx(30)
    assert slide_depth(shift_handle(start, (-5, 2, 0)), start) == pytest.approx(-5)


def test_face_handles_mark_a_hole_pattern_on_a_face():
    points = [(5, 5, 5), (15, 5, 5)]
    plate = Part(
        name="plate",
        description="",
        builder=lambda: cube([20, 10, 5]),
        handles={"holes": face_handles(points, (0, 0, 1), "hole", 3)},
    )
    holes = plate.handles["holes"]
    assert [h.origin for h in holes] == points
    assert all(h.symmetric and h.kind == "hole" and h.size == 3 for h in holes)
    assert handle_problems(plate) == []
