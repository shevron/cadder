"""Mitered bar ends: found in the geometry, and carried through the plan, its cuts and its pages."""

import json
import math
from xml.etree import ElementTree

import pytest

from cadder import cad
from cadder.cad import cube, linear_extrude, polygon
from cadder.cutlist import CutRow
from cadder.cutplan import BarLength, BarSpec, plan, plan_dict, plan_pages, plan_text
from cadder.miters import NO_MITER, describe, kerf_at
from cadder.part import CutPiece, Part, PartKind

STOCK = "Flat bar 40×20"


def _bar(outline: list[tuple[float, float]], thickness: float = 20) -> Part:
    shape = linear_extrude(polygon(outline), height=thickness)
    return Part(name="p", description="", builder=lambda: shape, kind=PartKind.CUT, stock=STOCK)


def _trapezoid(length: float, setback: float = 40, width: float = 40) -> Part:
    """Both ends mitered, the long points at the bottom (y = 0)."""
    return _bar([(0, 0), (length, 0), (length - setback, width), (setback, width)])


def test_a_square_bar_has_square_ends():
    piece = Part(name="s", description="", builder=lambda: cube([300, 40, 20]), kind=PartKind.CUT).cut_piece()
    assert piece.start_miter == NO_MITER and piece.end_miter == NO_MITER and piece.length_mm == 300


def test_a_trapezoid_is_mitered_at_both_ends_and_its_length_is_long_point_to_long_point():
    piece = _trapezoid(300).cut_piece()
    assert piece.length_mm == 300
    assert (piece.start_miter.angle_deg, piece.start_miter.side) == (45.0, 1)
    assert (piece.end_miter.angle_deg, piece.end_miter.side) == (45.0, 1)
    assert (
        piece.start_miter.setback_mm == pytest.approx(40) and piece.start_miter.plane == 1
    )  # the section is 40 wide in y
    assert describe(piece.start_miter, piece.end_miter) == "45°/45°"


def test_a_parallelogram_leans_one_way_at_both_ends_and_the_angle_is_measured():
    piece = _bar([(0, 0), (260, 0), (300, 40), (40, 40)]).cut_piece()
    assert piece.start_miter.side == 1 and piece.end_miter.side == -1  # the long points are on opposite sides
    thirty = _trapezoid(400, setback=40 * math.tan(math.radians(30))).cut_piece()
    assert thirty.start_miter.angle_deg == pytest.approx(30, abs=0.05)


def test_the_bar_may_lie_along_any_axis():
    along_y = _bar([(0, 0), (40, 0), (40, 260), (0, 300)])  # length along y: only the far end is mitered
    piece = along_y.cut_piece()
    assert (
        piece.length_mm == 300
        and piece.start_miter == NO_MITER
        and piece.end_miter.angle_deg == pytest.approx(math.degrees(math.atan(40 / 40)), abs=0.05)
    )


def test_a_slot_in_a_square_bar_is_not_a_miter():
    slotted = cube([300, 40, 20]) - cad.translate(cube([10, 30, 30]), [30, 5, -5])
    piece = Part(name="s", description="", builder=lambda: slotted, kind=PartKind.CUT).cut_piece()
    assert piece.start_miter == NO_MITER and piece.end_miter == NO_MITER


def test_the_kerf_along_the_bar_grows_with_the_angle():
    assert kerf_at(3, []) == 3 and kerf_at(3, [0, 0]) == 3
    assert kerf_at(3, [0, 45]) == pytest.approx(3 / math.cos(math.radians(45)))
    assert kerf_at(3, [89.9]) == pytest.approx(3 / math.cos(math.radians(80)))  # capped: a steeper blade cannot cut


def _rows(*pieces: tuple[str, CutPiece, int]) -> list[CutRow]:
    return [CutRow(name, piece, count) for name, piece, count in pieces]


def test_mitered_pieces_take_a_cut_at_every_mitered_end_at_the_angle_with_the_wider_kerf():
    rail = _trapezoid(800).cut_piece()
    found = plan(_rows(("rail", rail, 2)), {STOCK: BarSpec((BarLength(3000),), kerf_mm=3)}, name="frame")
    bar = found.groups[0].boards[0][0]
    kerf = 3 / math.cos(math.radians(45))
    assert bar.kerf_mm == pytest.approx(kerf, abs=0.01)
    assert [(cut.at_mm, cut.angle_deg) for cut in bar.cuts] == [
        (0, 45),  # the first piece's own miter, at the bar's end
        (800, 45),
        (pytest.approx(800 + kerf, abs=0.01), 45),
        (pytest.approx(1600 + kerf, abs=0.01), 45),
    ]
    assert bar.placements[1].start_mm == pytest.approx(800 + kerf, abs=0.01)
    # the pieces' material (760 each), the wedges of their four ends, two cuts' kerf, the offcut
    assert bar.pieces_mm == pytest.approx(1520) and bar.wedge_mm == pytest.approx(80)
    assert bar.kerf_total_mm == pytest.approx(2 * kerf, abs=0.02)
    assert bar.pieces_mm + bar.wedge_mm + bar.kerf_total_mm + bar.offcut_mm == pytest.approx(3000)


def test_square_pieces_beside_mitered_ones_keep_their_single_shared_cut():
    square = CutPiece(STOCK, "", 500)
    found = plan(_rows(("a", square, 2)), {STOCK: BarSpec((BarLength(3000),), kerf_mm=3)})
    bar = found.groups[0].boards[0][0]
    assert [(cut.at_mm, cut.angle_deg) for cut in bar.cuts] == [(500, 0), (1003, 0)]
    mixed = plan(
        _rows(("a", square, 1), ("r", _trapezoid(800).cut_piece(), 1)), {STOCK: BarSpec((BarLength(3000),), kerf_mm=3)}
    )
    angles = [cut.angle_deg for cut in mixed.groups[0].boards[0][0].cuts]
    assert angles == [45, 45, 0]  # the rail's two ends, then the cut that ends the square piece


def test_a_bar_used_up_exactly_still_needs_the_cut_of_a_mitered_last_end():
    rail = _trapezoid(1000).cut_piece()
    found = plan(_rows(("r", rail, 1)), {STOCK: BarSpec((BarLength(1000),), kerf_mm=3)})
    bar = found.groups[0].boards[0][0]
    assert bar.offcut_mm == 0 and [cut.angle_deg for cut in bar.cuts] == [45, 45]


def test_the_plan_says_the_miters_in_text_data_and_pages():
    rail = _trapezoid(800).cut_piece()
    found = plan(_rows(("rail", rail, 2)), {STOCK: BarSpec((BarLength(3000, 12),), kerf_mm=3)}, name="frame")
    text = plan_text(found)
    assert "1:800[45°/45°]" in text and "kerf 3 mm (4.25 mm along the bar at the steepest miter)" in text
    data = json.loads(json.dumps(plan_dict(found)))
    piece = data["groups"][0]["boards"][0]["pieces"][0]
    assert piece["start_miter"] == {"angle_deg": 45.0, "side": 1, "setback_mm": 40.0}
    assert data["groups"][0]["boards"][0]["cuts"][0]["angle_deg"] == 45.0
    assert data["parts"][0]["end_miter"]["angle_deg"] == 45.0
    pages = plan_pages(found)
    svg = pages[-1].to_svg()
    ElementTree.fromstring(svg)
    assert "<polygon" in svg and "45°/45°" in svg and "set the saw to the angle" in svg
    assert any("miter 45°/45°" in page.to_svg() for page in pages[:1])


def test_cut_pieces_without_miters_are_equal_to_plain_ones():
    assert CutPiece(STOCK, "", 300) == CutPiece(STOCK, "", 300, start_miter=NO_MITER, end_miter=NO_MITER)
