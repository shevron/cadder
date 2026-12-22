"""SVG drawings, their PDF export and Markdown tables."""

import itertools
import re
from xml.etree import ElementTree

import pytest

from cadder.drawing import SvgDrawing, markdown_table, spread, stroke, write_pdf


def test_drawing_flips_y_and_sizes_the_sheet_in_mm() -> None:
    drawing = SvgDrawing(100, 50)
    drawing.rect(10, 5, 30, 15, stroke("#000", 0.4))
    drawing.circle(20, 40, 2.5, stroke("#c00", 0.5))
    svg = drawing.to_svg()
    assert 'width="100mm" height="50mm" viewBox="0 0 100 50"' in svg
    assert '<rect x="10" y="35" width="20" height="10" fill="none" stroke="#000"' in svg
    assert '<circle cx="20" cy="10" r="2.5"' in svg


def test_label_is_centered_text() -> None:
    drawing = SvgDrawing(10, 10)
    drawing.rect(0, 0, 10, 10, "", label="box")
    assert 'text-anchor="middle"' in drawing.elements[1] and ">box</text>" in drawing.elements[1]


def test_text_is_escaped_so_that_the_svg_stays_valid_xml() -> None:
    drawing = SvgDrawing(50, 50)
    drawing.text(1, 1, "Nut & bolt <M5>")
    drawing.rect(0, 0, 10, 10, "", label="A&B")
    root = ElementTree.fromstring(drawing.to_svg())
    texts = [element.text for element in root.iter("{http://www.w3.org/2000/svg}text")]
    assert texts == ["Nut & bolt <M5>", "A&B"]


def test_dashed_stroke_and_scale_bar() -> None:
    assert stroke("#06c", 0.4, "6 3").endswith('stroke-dasharray="6 3"')
    drawing = SvgDrawing(200, 100)
    drawing.scale_bar(20, 20, 100)
    assert drawing.elements == [
        '<path d="M20,80h100" stroke="#000" stroke-width="1"/>'
        '<path d="M20,76v8M120,76v8" stroke="#000" stroke-width="1"/>'
    ]


def test_markdown_table() -> None:
    table = markdown_table(("#", "Name", "x"), [(1, "hole", 2.5), (2, "slot", 10.0)])
    assert table.splitlines() == [
        "| # | Name | x |",
        "|---|------|---|",
        "| 1 | hole | 2.5 |",
        "| 2 | slot | 10 |",
    ]


def test_spread_keeps_labels_apart_and_leaves_clear_ones_alone() -> None:
    assert spread([0, 10, 20], 3) == [0, 10, 20]
    moved = spread([0, 10, 10.2, 10.4, 12], 3)
    assert moved[0] == 0
    assert all(b - a >= 3 - 1e-6 for a, b in itertools.pairwise(moved))


def test_scale_and_origin_place_model_points_on_the_sheet() -> None:
    drawing = SvgDrawing(100, 100, origin=(10, 20), scale=0.5)
    drawing.circle(40, 60, 4, "")
    assert drawing.elements == ['<circle cx="30" cy="50" r="2" />']


def test_chain_dimensions_label_the_spacings() -> None:
    drawing = SvgDrawing(100, 100)
    drawing.chain_dimensions([0, 12.5, 50], "x", 0, -1)
    assert [e.split(">")[1].split("<")[0] for e in drawing.elements if e.startswith("<text")] == ["12.5", "37.5"]


def test_pdf_pages_have_the_sheet_sizes(tmp_path) -> None:
    path = tmp_path / "sheets.pdf"
    write_pdf(path, [SvgDrawing(254, 127), SvgDrawing(127, 254)])
    boxes = re.findall(rb"/MediaBox \[ ?0 0 ([\d.]+) ([\d.]+) ?\]", path.read_bytes())
    assert [(float(w), float(h)) for w, h in boxes] == [
        pytest.approx((720, 360), abs=0.01),  # 254 mm = 10 in = 720 pt
        pytest.approx((360, 720), abs=0.01),
    ]
