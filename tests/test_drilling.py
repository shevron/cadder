"""Drilling templates: the cutters match the holes, and the drawings and table list them."""

import xml.etree.ElementTree as ET
from dataclasses import replace

import pytest
from pythonscad import cube

from cadder.drawing import SvgDrawing
from cadder.drilling import SIDE_UNDER, DrilledBoard, DrillingSheets, Hole
from cadder.testing import contains, volume

BOARD = DrilledBoard(
    name="Test panel",
    size=(200, 100, 10),
    holes=(
        Hole("Plain", 20, 20, 5, note="M5 bolt"),
        Hole("Countersunk", 60, 20, 5, countersink_dia=11),
        Hole("Pilot, blind", 100, 50, 3, side=SIDE_UNDER, depth=6),
    ),
    command="`make panel`",
    landmarks=(Hole("Plain", 20, 20, 5),),
)


def _drilled():
    board_x, board_y, thickness = BOARD.size
    solid = cube([board_x, board_y, thickness]).translate([0, 0, -thickness])
    for hole in BOARD.holes:
        solid = solid - BOARD.cutter(hole)
    return solid


def test_cutters_drill_through_countersink_and_stop_blind_holes():
    board = _drilled()
    assert contains(board, [(20, 20, -5), (60, 20, -0.5), (100, 50, -1)]) == [False, False, True]
    assert contains(board, [(100, 50, -9.5), (100, 50, -4.5), (63, 20, -0.5)]) == [False, False, False]
    assert contains(board, [(100, 50, -3.5)]) == [True]  # 6 deep from the underside, no deeper


def test_files_list_every_hole(tmp_path):
    drawn = []
    svg, template, sheets, table = DrillingSheets(BOARD).write(tmp_path, drawn.append)
    assert svg.name == "test-panel-layout.svg"
    root = ET.parse(svg).getroot()
    assert (root.get("width"), root.get("height")) == ("200mm", "100mm")
    assert len(drawn) == 2 and all(isinstance(d, SvgDrawing) for d in drawn)  # SVG and A0
    assert template.read_bytes().startswith(b"%PDF") and sheets.read_bytes().startswith(b"%PDF")
    text = table.read_text()
    assert text.startswith("# Test panel holes (generated)") and "`make panel`" in text
    assert text.count("\n| ") == len(BOARD.holes) + 1  # and the header
    assert "countersink Ø11" in text and "6 deep" in text


def test_hole_note_lists_countersink_and_depth():
    assert BOARD.holes[0].full_note() == "M5 bolt"
    assert BOARD.holes[2].full_note() == "; 6 deep"
    assert volume(BOARD.cutter(BOARD.holes[1])) > volume(BOARD.cutter(BOARD.holes[0]))


@pytest.mark.parametrize("sheet", range(3))
def test_dimension_sheets_are_a4(sheet):
    page = DrillingSheets(BOARD).dimension_sheets()[sheet]
    root = ET.fromstring(page.to_svg())
    assert (root.get("width"), root.get("height")) == ("210mm", "297mm")


def test_board_draws_its_own_outlines(tmp_path):
    drawn = []
    DrillingSheets(replace(BOARD, outlines=drawn.append)).write(tmp_path)
    assert len(drawn) == 2  # the SVG and the A0 PDF
