"""Which layouts share a page of the cut plan's PDF."""

import re

import pytest

from cadder.cutlist import CutRow
from cadder.cutplan import BarLength, BarSpec, SheetSize, SheetSpec, plan, plan_pages
from cadder.cutplan.model import CutPlan
from cadder.part import CutPiece

FULL_SHEET = SheetSpec((SheetSize(2440, 1220),))
PLANK = SheetSpec((SheetSize(4200, 95),))
BAR = BarSpec((BarLength(3000),))


def _panels(stock: str, length: float, width: float) -> CutRow:
    return CutRow(f"{stock} panel", CutPiece(stock, "", length, width), 1)


def _layouts_by_page(found: CutPlan, paper: str = "a4") -> list[list[str]]:
    """The stock of the layouts on each page after the summary, from the top down."""
    titles = [group.title for group in found.groups]
    pattern = re.compile(rf">({'|'.join(map(re.escape, titles))})(?:: layout \d+ of \d+)?<")
    return [pattern.findall(page.to_svg()) for page in plan_pages(found, paper)[1:]]


def _text_heights(svg: str) -> list[float]:
    return [float(y) for y in re.findall(r'<text [^>]*?\by="([\d.]+)"', svg)]


def test_two_boards_share_a_page_and_a_third_goes_on_the_next():
    rows = [_panels(name, 1000, 95) for name in ("Ash", "Beech", "Cedar")]
    found = plan(rows, {name: PLANK for name in ("Ash", "Beech", "Cedar")})
    assert _layouts_by_page(found) == [["Ash", "Beech"], ["Cedar"]]


def test_layouts_that_fill_the_page_have_one_each():
    rows = [_panels(name, 1000, 1000) for name in ("Ash", "Beech")]
    found = plan(rows, {name: FULL_SHEET for name in ("Ash", "Beech")})
    assert _layouts_by_page(found) == [["Ash"], ["Beech"]]


def test_bars_of_different_stock_share_a_page_with_each_other_and_with_a_board():
    rows = [CutRow(name, CutPiece(name, "", 800), 1) for name in ("Angle", "Tube")] + [_panels("Ash", 1000, 95)]
    found = plan(rows, {"Angle": BAR, "Tube": BAR, "Ash": PLANK})
    pages = _layouts_by_page(found, "a3")
    assert len(pages) == 1 and sorted(pages[0]) == ["Angle", "Ash", "Tube"]


@pytest.mark.parametrize("paper", ["a4", "a3", "letter"])
def test_layouts_that_share_a_page_stay_on_it(paper: str):
    names = [f"Wood {number}" for number in range(6)]
    found = plan([_panels(name, 1000, 95) for name in names], {name: PLANK for name in names})
    pages = plan_pages(found, paper)[1:]
    assert len(pages) < len(names)
    for page in pages:
        heights = _text_heights(page.to_svg())
        assert heights and min(heights) > 0 and max(heights) < page.height
