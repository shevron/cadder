"""Interlocking miters: neighbors with parallel faces share a cut and nest into each other's wedge."""

import json
import math
from dataclasses import replace
from xml.etree import ElementTree

import pytest

from cadder.cad import linear_extrude, polygon
from cadder.cutlist import CutRow
from cadder.cutplan import BarLength, BarSpec, plan, plan_dict, plan_pages, plan_text
from cadder.cutplan.bars import units
from cadder.cutplan.interlock import pack
from cadder.cutplan.model import Bar
from cadder.miters import NO_MITER, Miter, joint_saving, orientations
from cadder.part import CutPiece, Part, PartKind

STOCK = "Flat bar 40×20"
KERF = 3 / math.cos(math.radians(45))  # 4.2426: the kerf along the bar at 45°


def _trapezoid(length: float) -> CutPiece:
    """Both ends at 45°, the long points on the same face (y = 0): a mitered rail."""
    shape = linear_extrude(polygon([(0, 0), (length, 0), (length - 40, 40), (40, 40)]), height=20)
    return Part(name="p", description="", builder=lambda: shape, kind=PartKind.CUT, stock=STOCK).cut_piece()


def _parallelogram(length: float) -> CutPiece:
    shape = linear_extrude(polygon([(0, 0), (length - 40, 0), (length, 40), (40, 40)]), height=20)
    return Part(name="p", description="", builder=lambda: shape, kind=PartKind.CUT, stock=STOCK).cut_piece()


def _spec(capacity: float, interlock: bool = True, **fields: float) -> dict[str, BarSpec]:
    return {STOCK: BarSpec((BarLength(capacity),), kerf_mm=3, interlock=interlock, **fields)}


def _bars(found) -> list[tuple[Bar, int]]:
    return [(board, count) for board, count in found.groups[0].boards if isinstance(board, Bar)]


# --- the geometry -------------------------------------------------------------------------------

LEAN_UP = Miter(45.0, 1, 1, 40.0)
LEAN_DOWN = Miter(45.0, -1, 1, 40.0)


def test_faces_are_parallel_when_they_lean_the_same_angle_in_the_same_plane_opposite_ways():
    assert joint_saving(LEAN_UP, LEAN_DOWN) == 40 and joint_saving(LEAN_DOWN, LEAN_UP) == 40
    assert joint_saving(LEAN_UP, LEAN_UP) == 0  # a V, not a zigzag
    assert joint_saving(LEAN_UP, replace(LEAN_DOWN, angle_deg=30.0)) == 0
    assert joint_saving(LEAN_UP, replace(LEAN_DOWN, plane=2)) == 0
    assert joint_saving(LEAN_UP, NO_MITER) == 0 and joint_saving(NO_MITER, NO_MITER) == 0
    assert joint_saving(LEAN_UP, replace(LEAN_DOWN, setback_mm=25.0)) == 25  # the smaller wedge


def test_a_piece_lies_in_the_bar_in_as_many_ways_as_it_looks_different():
    trapezoid = [(name, start.side, end.side) for name, start, end in orientations(LEAN_UP, LEAN_UP)]
    assert trapezoid == [("", 1, 1), ("flipped", -1, -1)]
    parallelogram = [(name, start.side, end.side) for name, start, end in orientations(LEAN_UP, LEAN_DOWN)]
    assert parallelogram == [("", 1, -1), ("flipped", -1, 1)]  # turning it end for end is the same as flipping it
    assert len(orientations(NO_MITER, NO_MITER)) == 1


def test_parallelograms_nest_as_modeled_and_trapezoids_by_alternating_faces():
    para = _parallelogram(700)
    assert (para.start_miter.side, para.end_miter.side) == (1, -1)
    assert joint_saving(para.end_miter, para.start_miter) == pytest.approx(40)  # no turning needed
    trap = _trapezoid(700)
    assert joint_saving(trap.end_miter, trap.start_miter) == 0  # the same lean twice: no


def test_the_packer_alternates_the_faces_and_holds_what_one_bar_without_interlocking_cannot():
    piece = (units(700), LEAN_UP, LEAN_UP)
    kerf = units(KERF)
    assert pack([piece] * 4, units(2700), kerf) == [[(0, 0), (1, 1), (2, 0), (3, 1)]]
    assert len(pack([piece] * 4, units(2400), kerf)) == 2  # a fourth does not fit even so
    with pytest.raises(ValueError, match="longer"):
        pack([piece], units(500), kerf)
    assert pack([], units(500), kerf) == []


# --- the plan -----------------------------------------------------------------------------------


def test_interlocking_fits_four_rails_in_a_bar_that_holds_three_without_it():
    rails = [CutRow("rail", _trapezoid(700), 4)]
    plain = plan(rails, _spec(2700, interlock=False))
    nested = plan(rails, _spec(2700))
    assert plain.groups[0].board_count == 2 and nested.groups[0].board_count == 1
    bar = _bars(nested)[0][0]
    assert [p.orientation for p in bar.placements] == ["", "flipped", "", "flipped"]
    assert [p.joined for p in bar.placements] == [False, True, True, True]
    # each piece starts a kerf after the end of the one before, less the 40 mm wedge it nests into
    assert [p.start_mm for p in bar.placements] == pytest.approx([0, 664.25, 1328.5, 1992.75], abs=0.02)


def test_a_shared_joint_is_one_cut_at_the_angle_and_the_bar_is_cut_at_its_own_ends():
    bar = _bars(plan([CutRow("rail", _trapezoid(700), 4)], _spec(2700)))[0][0]
    assert [(cut.at_mm, cut.angle_deg, cut.shared) for cut in bar.cuts] == [
        (0, 45, False),  # the first piece's miter, at the end of the bar
        (700, 45, True),
        (pytest.approx(1364.25, abs=0.02), 45, True),
        (pytest.approx(2028.5, abs=0.02), 45, True),
        (pytest.approx(2692.75, abs=0.02), 45, False),  # the last piece's own end
    ]


def test_the_areas_of_an_interlocked_bar_add_up_and_the_wedges_are_only_the_unshared_ends():
    bar = _bars(plan([CutRow("rail", _trapezoid(700), 4)], _spec(2700)))[0][0]
    assert bar.pieces_mm == pytest.approx(4 * 660)  # each rail's material: 700 less half of 2 × 40
    assert bar.wedge_mm == pytest.approx(40)  # only the bar's first and last ends: 2 × half of 40
    assert bar.kerf_total_mm == pytest.approx(4 * units(KERF) / 100, abs=0.05)  # three joints and the last cut
    assert bar.pieces_mm + bar.wedge_mm + bar.kerf_total_mm + bar.offcut_mm == pytest.approx(2700)
    assert bar.waste_mm == pytest.approx(40 + bar.offcut_mm)  # a 3 mm remainder is waste


def test_parallelograms_interlock_without_being_turned():
    bar = _bars(plan([CutRow("p", _parallelogram(700), 4)], _spec(2700)))[0][0]
    assert {p.orientation for p in bar.placements} == {""} and [p.joined for p in bar.placements] == [
        False,
        True,
        True,
        True,
    ]


def test_pieces_of_different_angles_or_square_ones_are_not_forced_together():
    square = CutPiece(STOCK, "", 500)
    found = plan([CutRow("rail", _trapezoid(700), 2), CutRow("brace", square, 2)], _spec(3000))
    for bar, _ in _bars(found):
        for before, after in zip(bar.placements, bar.placements[1:], strict=False):
            assert after.joined == (joint_saving(before.end_miter, after.start_miter) > 0)
    assert sum(len(bar.placements) * count for bar, count in _bars(found)) == 4


def test_without_the_opt_in_nothing_is_turned_or_shared():
    bar = _bars(plan([CutRow("rail", _trapezoid(700), 3)], _spec(3000, interlock=False)))[0][0]
    assert {p.orientation for p in bar.placements} == {""} and not any(
        p.joined or c.shared for p, c in zip(bar.placements, bar.cuts, strict=False)
    )


def test_every_piece_is_still_cut_exactly_once():
    rows = [
        CutRow("rail", _trapezoid(700), 5),
        CutRow("side", _trapezoid(520), 6),
        CutRow("brace", CutPiece(STOCK, "", 410), 3),
    ]
    found = plan(rows, _spec(3000))
    placed: dict[str, int] = {}
    for bar, count in _bars(found):
        for p in bar.placements:
            placed[p.part] = placed.get(p.part, 0) + count
    assert placed == {"rail": 5, "side": 6, "brace": 3}


def test_the_plan_says_which_pieces_are_turned_and_which_cuts_are_shared():
    found = plan([CutRow("rail", _trapezoid(700), 4)], _spec(2700), name="frame")
    data = json.loads(json.dumps(plan_dict(found)))
    board = data["groups"][0]["boards"][0]
    assert [piece["joined"] for piece in board["pieces"]] == [False, True, True, True]
    assert [piece["orientation"] for piece in board["pieces"]] == ["", "flipped", "", "flipped"]
    assert [cut["shared"] for cut in board["cuts"]] == [False, True, True, True, False]
    assert "1:700[45°/45°]" in plan_text(found)
    pages = plan_pages(found)
    svg = pages[-1].to_svg()
    ElementTree.fromstring(svg)
    assert svg.count("<polygon") == 4 and "shared" in svg
