"""The true outline of a sheet part: read from its geometry, carried in the plan, drawn in the pages."""

import json
import math
from xml.etree import ElementTree

import pytest

from cadder.cad import cube, cylinder, linear_extrude, polygon, translate
from cadder.cutlist import CutRow
from cadder.cutplan import SheetSize, SheetSpec, plan, plan_dict, plan_pages, sheet_svg
from cadder.cutplan.model import Sheet
from cadder.outlines import Outline, sheet_outline
from cadder.part import CutPiece, Part, PartKind

PLY = "Plywood 18 mm"


def _part(solid, name: str = "p") -> Part:
    return Part(name=name, description="", builder=lambda: solid, kind=PartKind.SHEET, stock=PLY)


def _l_shape(foot: float = 300, height: float = 400) -> Part:
    shape = [(0, 0), (foot, 0), (foot, 120), (120, 120), (120, height), (0, height)]
    return _part(linear_extrude(polygon(shape), height=18), "bracket")


# --- reading the outline ------------------------------------------------------------------------


def test_a_rectangle_and_a_pocketed_plate_have_nothing_to_draw():
    assert _part(cube([100, 60, 3])).cut_piece().outline is None
    pocketed = cube([100, 60, 6]) - translate(cube([30, 20, 10]), [20, 20, 3])  # a pocket is not a silhouette
    assert _part(pocketed).cut_piece().outline is None


def test_a_disk_is_one_ring_of_the_right_area_at_the_corner_of_its_box():
    outline = _part(cylinder(h=3, r=50)).cut_piece().outline
    assert outline is not None and len(outline.rings) == 1 and len(outline.rings[0]) > 24
    assert outline.area_mm2 == pytest.approx(math.pi * 50**2, rel=0.01)
    assert (min(x for x, _ in outline.rings[0]), min(y for _, y in outline.rings[0])) == (0, 0)
    assert outline.size_x == pytest.approx(100, abs=0.02) and outline.size_y == pytest.approx(100, abs=0.02)


def test_a_hole_is_a_second_ring_and_takes_its_area_off():
    drilled = cube([100, 60, 3]) - translate(cylinder(h=9, r=10, center=True), [50, 30, 1.5])
    outline = _part(drilled).cut_piece().outline
    assert outline is not None and len(outline.rings) == 2
    assert outline.area_mm2 == pytest.approx(6000 - math.pi * 100, rel=0.005)


def test_an_l_shape_is_exact():
    outline = _l_shape().cut_piece().outline
    assert outline is not None and len(outline.rings) == 1 and len(outline.rings[0]) == 6
    assert outline.area_mm2 == pytest.approx(300 * 120 + 120 * 280)  # the foot and the stem above it
    assert (outline.size_x, outline.size_y) == (300, 400)


def test_a_plate_standing_on_another_axis_is_read_along_its_thin_one():
    standing = linear_extrude(polygon([(0, 0), (300, 0), (300, 120), (120, 120), (120, 400), (0, 400)]), height=18)
    points, faces = standing.rotate([90, 0, 0]).mesh(triangulate=True)  # the thin axis is now y
    outline = sheet_outline(points, faces, 1)
    assert outline is not None and outline.area_mm2 == pytest.approx(300 * 120 + 120 * 280)


def test_a_part_turned_a_quarter_turn_stays_inside_its_box_and_keeps_its_area():
    outline = _l_shape().cut_piece().outline
    assert outline is not None
    turned = outline.placed(True)
    assert max(x for ring in turned for x, _ in ring) == pytest.approx(400)  # the box is now size_y wide
    assert max(y for ring in turned for _, y in ring) == pytest.approx(300)
    assert min(x for ring in turned for x, _ in ring) == 0 and min(y for ring in turned for _, y in ring) == 0
    assert outline.placed(False) is outline.rings
    assert outline.quarter_turn_needed(400, 300) and not outline.quarter_turn_needed(300, 400)
    assert not Outline(((),), 100, 100, 1).quarter_turn_needed(100, 100)  # a square box: as modeled


# --- in the plan --------------------------------------------------------------------------------


def _rows(*parts: tuple[Part, int]) -> list[CutRow]:
    return [CutRow(part.name, part.cut_piece(), count) for part, count in parts]


def _sheet(found) -> Sheet:
    board = found.groups[0].boards[0][0]
    assert isinstance(board, Sheet)
    return board


def test_shaped_pieces_keep_their_area_and_say_whether_they_were_turned_to_fit_their_box():
    disc = _part(cylinder(h=18, r=100), "disc")
    shelf = _part(cube([700, 250, 18]), "shelf")
    found = plan(_rows((disc, 2), (_l_shape(), 3), (shelf, 1)), {PLY: SheetSpec((SheetSize(2440, 1220),), kerf_mm=3)})
    sheet = _sheet(found)
    bracket = [p for p in sheet.placements if p.part == "bracket"]
    assert len(bracket) == 3 and all(p.area_mm2 == pytest.approx(300 * 120 + 120 * 280) for p in bracket)
    for piece in sheet.placements:
        if piece.part == "shelf":
            assert piece.area_mm2 == 0 and not piece.rotated and piece.material_mm2 == 700 * 250
        else:
            # the part's frame is 300 × 400 (a bracket) or round; a piece turned from it is drawn turned
            expected = piece.length_mm == pytest.approx(400, abs=0.1) and piece.part == "bracket"
            assert piece.rotated == expected


def test_a_shaped_piece_that_only_fits_a_box_turned_from_its_frame_is_drawn_rotated():
    # the bracket is 300 wide and 400 tall in its frame; on a 1000 × 350 sheet it can only lie 400 wide
    found = plan(_rows((_l_shape(), 1)), {PLY: SheetSpec((SheetSize(1000, 350),), kerf_mm=0)})
    piece = _sheet(found).placements[0]
    assert (piece.length_mm, piece.width_mm, piece.rotated) == (400, 300, True)
    outline = found.parts[0].outline
    assert outline is not None
    turned = outline.placed(piece.rotated)
    assert max(x for ring in turned for x, _ in ring) == pytest.approx(400)
    assert max(y for ring in turned for _, y in ring) == pytest.approx(300)
    assert (400.0, 0.0) in turned[0]  # (0, 0) in the frame, a quarter turn counterclockwise in a box 400 wide


def test_the_cutouts_of_shaped_pieces_count_as_waste_and_the_areas_still_add_up():
    parts = [(_part(cylinder(h=18, r=100), "disc"), 3), (_l_shape(), 2)]
    found = plan(_rows(*parts), {PLY: SheetSpec((SheetSize(2440, 1220),), kerf_mm=3, trim_mm=5)})
    sheet = _sheet(found)
    boxes = sum(p.length_mm * p.width_mm for p in sheet.placements)
    assert sheet.pieces_amount < boxes  # a disc is 78 % of its box
    assert sheet.waste_amount >= boxes - sheet.pieces_amount
    total = sheet.pieces_amount + sheet.kerf_amount + sheet.kept_amount + sheet.waste_amount
    assert total == pytest.approx(sheet.bought_amount) and sheet.kerf_amount >= -1e-6


def test_the_plan_as_data_carries_each_shape_once_and_a_client_can_place_it():
    found = plan(_rows((_l_shape(), 3)), {PLY: SheetSpec((SheetSize(2440, 1220),), kerf_mm=3)}, name="frame")
    data = json.loads(json.dumps(plan_dict(found)))
    outline = data["parts"][0]["outline"]
    assert (outline["size_x_mm"], outline["size_y_mm"]) == (300, 400) and len(outline["rings"][0]) == 6
    assert (
        plan_dict(plan(_rows((_part(cube([100, 60, 3]), "plain"), 1)), {PLY: SheetSpec((SheetSize(2440, 1220),))}))[
            "parts"
        ][0]["outline"]
        is None
    )
    for piece in data["groups"][0]["boards"][0]["pieces"]:  # the box of the placed shape is the piece's box
        size = (
            (outline["size_y_mm"], outline["size_x_mm"])
            if piece["rotated"]
            else (outline["size_x_mm"], outline["size_y_mm"])
        )
        assert size == (piece["length_mm"], piece["width_mm"]) and piece["area_mm2"] == pytest.approx(
            outline["area_mm2"]
        )


def test_the_pages_draw_the_true_shape_inside_a_dashed_box_and_say_so():
    found = plan(_rows((_part(cylinder(h=18, r=100), "disc"), 2)), {PLY: SheetSpec((SheetSize(2440, 1220),))})
    pages = plan_pages(found)
    svg = pages[-1].to_svg()
    ElementTree.fromstring(svg)
    assert 'fill-rule="evenodd"' in svg and "Shaped pieces are drawn in their true shape" in svg
    shapes = {line.label: line.outline for line in found.parts if line.outline is not None}
    alone = sheet_svg(_sheet(found), shapes=shapes)
    ElementTree.fromstring(alone)
    assert alone.count("<path") >= 2 and "<path" not in sheet_svg(_sheet(found))  # without shapes: boxes only


def test_cut_pieces_of_plain_plates_are_equal_to_ones_without_an_outline():
    assert _part(cube([40, 20, 2])).cut_piece() == CutPiece(PLY, "", 40, 20)
