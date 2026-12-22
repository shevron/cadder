"""The stock catalog: validation, lookup by the cut list's names, and the project's registry."""

import pytest
from demo.project import PROJECT

from cadder.cutlist import cut_list
from cadder.cutplan import BarLength, BarSpec, SheetSize, SheetSpec, find_spec


def test_the_projects_stock_is_found_by_what_the_cut_list_calls_it():
    catalog = PROJECT.stock()
    rows = cut_list(PROJECT.assemblies()["stack"].model())
    found = {(row.piece.stock, row.piece.material): find_spec(catalog, *row.group) for row in rows}
    assert all(spec is not None for spec in found.values()), found
    assert isinstance(found["Sheet 2 mm", "steel"], SheetSpec)
    assert isinstance(found["Square tube 20×20×2", "S235"], BarSpec)  # by the stock alone


def test_stock_with_its_material_wins_over_the_stock_alone():
    plain, steel = BarSpec((BarLength(3000),)), BarSpec((BarLength(6000),))
    catalog = {"Flat bar 30×5": plain, "Flat bar 30×5 (S235)": steel}
    assert find_spec(catalog, "Flat bar 30×5", "S235") is steel
    assert find_spec(catalog, "Flat bar 30×5", "6060") is plain
    assert find_spec(catalog, "Angle 30×30×3") is None


def test_the_cutplan_output_folder_is_a_default():
    assert PROJECT.path("cutplan") == PROJECT.root / "cutplan"


@pytest.mark.parametrize(
    "make",
    [
        lambda: SheetSpec(()),
        lambda: BarSpec(()),
        lambda: SheetSize(0, 100),
        lambda: BarLength(-1),
        lambda: BarSpec((BarLength(3000),), kerf_mm=-1),
        lambda: BarLength(3000, price=-5),
    ],
)
def test_a_spec_that_cannot_be_stock_is_refused(make):
    with pytest.raises(ValueError):
        make()
