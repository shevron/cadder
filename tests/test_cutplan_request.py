"""Cut plan requests: from JSON and the command line, and plans of some of an assembly's parts."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from click.testing import Result
from demo.project import LEG, PLATE, PROJECT
from typer.testing import CliRunner

from cadder.assembly import Assembly, AssemblyBuilder
from cadder.cad import cube
from cadder.cli import make_app
from cadder.cutlist import cut_list
from cadder.cutplan import (
    BarLength,
    BarSpec,
    CutPlan,
    CutRequest,
    CuttingRules,
    Layout,
    PartCount,
    RequestError,
    SheetSize,
    SheetSpec,
    plan_dict,
    plan_request,
)
from cadder.cutplan.inventory import Leftover, inventory_toml, load_inventory
from cadder.cutplan.request import parse_stock
from cadder.ledger import IpnLedger
from cadder.part import Part, PartKind


def _board(name: str, length: float, width: float) -> Part:
    return Part(name=name, description="", builder=lambda: cube([length, width, 18]), kind=PartKind.SHEET)


def _rail(length: float) -> Part:
    """Lengths that round to one IPN and one name (as a tube's do) are still different pieces."""
    return replace(LEG, length=length)


SIDE, SHELF = _board("side_panel", 800, 400), _board("shelf", 600, 300)


def _define(asm: AssemblyBuilder) -> None:
    parts = [SIDE, SIDE, SHELF, SHELF, SHELF, _rail(500.1), _rail(500.3)]
    for index, part in enumerate(parts):
        asm.place(part, [[1, 0, 0, 0], [0, 1, 0, 1000 * index], [0, 0, 1, 0], [0, 0, 0, 1]], name=f"p{index}")


#: 2 side panels, 3 shelves and two rails that are nearly equal
CABINET = replace(
    PROJECT,
    assemblies=lambda: {"cabinet": Assembly(name="cabinet", description="", define=_define)},
    root_assembly="cabinet",
    stock=lambda: {
        "Sheet 18 mm": SheetSpec((SheetSize(2440, 1220),)),
        "Square tube 20×20×2": BarSpec((BarLength(3000),)),
    },
)
SHELF_IPN = SHELF.bom_entry().ipn


def _cut(plan: CutPlan) -> dict[str, int]:
    """How many of each part the plan's boards hold."""
    placed: dict[str, int] = {}
    for group in plan.groups:
        for board, count in group.boards:
            for piece in board.placements:
                placed[piece.part] = placed.get(piece.part, 0) + count
    return placed


def _planned(**fields: object) -> dict[str, int]:
    return _cut(plan_request(CABINET, CutRequest(assembly="cabinet", **fields)))


def _run(*arguments: str, stdin: str | None = None) -> Result:
    return CliRunner().invoke(make_app(CABINET), ["cutplan", *arguments], input=stdin)


# --- which parts --------------------------------------------------------------------------------


def test_a_request_of_an_assembly_alone_plans_all_of_it():
    assert _planned() == {"side_panel": 2, "shelf": 3, _rail(500.1).name: 2}


def test_only_the_parts_asked_for_are_cut_by_name_or_ipn():
    assert _planned(parts=(PartCount(SHELF_IPN, 2), PartCount("side_panel"))) == {"shelf": 2, "side_panel": 2}


def test_more_than_the_assembly_has_can_be_cut_as_spares():
    assert _planned(parts=(PartCount("shelf", 5),)) == {"shelf": 5}


def test_parts_that_are_done_are_left_out():
    left = _planned(done=(PartCount("shelf", 1), PartCount("side_panel"), PartCount(_rail(500.1).bom_entry().ipn)))
    assert left == {"shelf": 2}
    with pytest.raises(RequestError, match="4 of 'shelf' are done, but the assembly has only 3"):
        _planned(done=(PartCount("shelf", 4),))


def test_a_plan_with_nothing_left_to_cut_says_so():
    done = tuple(PartCount(row.part) for row in cut_list(CABINET.top_assembly().model())[:3])
    found = plan_request(CABINET, CutRequest(assembly="cabinet", done=done))
    assert found.groups == () and found.problems == () and "nothing is left to cut" in found.notes


def test_pieces_keep_the_numbers_they_have_in_the_full_plan():
    full = plan_request(CABINET, CutRequest(assembly="cabinet"))
    some = plan_request(CABINET, CutRequest(assembly="cabinet", parts=(PartCount("shelf"),)))
    number = next(line.label for line in full.parts if line.part == "shelf")
    assert number != 1 and [line.label for line in some.parts] == [number]
    assert {piece.label for board, _ in some.groups[0].boards for piece in board.placements} == {number}


def test_a_part_that_is_not_there_is_an_error_with_the_names_like_it():
    with pytest.raises(RequestError, match=r"no part 'shelv'.*did you mean 'shelf'"):
        _planned(parts=(PartCount("shelv"),))
    with pytest.raises(RequestError, match=r"no assembly 'cabinett'.*did you mean 'cabinet'"):
        plan_request(CABINET, CutRequest(assembly="cabinett"))


def test_a_count_of_a_name_that_is_several_pieces_is_an_error():
    ipn = _rail(500.1).bom_entry().ipn
    with pytest.raises(RequestError, match=r"several different pieces.*500\.3 mm"):
        _planned(parts=(PartCount(ipn, 1),))
    assert sum(_planned(parts=(PartCount(ipn),)).values()) == 2


def test_a_part_named_twice_is_an_error():
    with pytest.raises(RequestError, match="given twice"):
        _planned(parts=(PartCount("shelf", 1), PartCount(SHELF_IPN, 1)))


def test_the_cut_list_has_the_ledgers_numbers_and_none_for_a_part_it_lacks():
    ledger = IpnLedger({"shelf": "CUST-SHT-0007"})
    numbers = {row.part: row.ipn for row in cut_list(CABINET.top_assembly().model(), ledger)}
    assert numbers["shelf"] == "CUST-SHT-0007" and numbers["side_panel"] == ""


# --- the request as data ------------------------------------------------------------------------


def test_a_request_survives_json_with_every_field():
    request = CutRequest(
        assembly="cabinet",
        name="recut",
        parts=(PartCount("shelf", 2), PartCount("side_panel")),
        cutting=CuttingRules(Layout.RIP_FIRST),
        stock=(Leftover("Sheet 18 mm", 900, 800, 2, priority=1), Leftover("Square tube 20×20×2", 1500)),
        use_inventory=False,
        buy=False,
        kerf_mm=2.5,
        seed=3,
        effort=20,
        default_bar_mm=3000,
        default_sheet_mm=(1220, 2440),
    )
    assert CutRequest.from_json(json.dumps(request.to_dict())) == request
    assert CutRequest.from_dict(request.to_dict()) == request
    assert CutRequest.from_json('{"assembly": "cabinet", "kerf_mm": null}') == CutRequest(assembly="cabinet")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "must be an object"),
        ({}, "names no assembly"),
        ({"assembly": "a", "part": []}, "no field 'part': did you mean 'parts'"),
        ({"assembly": "a", "parts": "shelf"}, "parts must be a list"),
        ({"assembly": "a", "parts": [{"count": 1}]}, "names no part"),
        ({"assembly": "a", "parts": [{"part": "b", "qty": 1}]}, "no field 'qty'"),
        ({"assembly": "a", "parts": [{"part": "b", "count": 0}]}, "at least 1"),
        ({"assembly": "a", "parts": [{"part": "b", "count": 1.5}]}, "whole number"),
        ({"assembly": "a", "parts": [{"part": "b"}], "done": [{"part": "c"}]}, "not both"),
        ({"assembly": "a", "cutting": {"layout": "rip"}}, "did you mean 'rip-first'"),
        ({"assembly": "a", "kerf_mm": True}, "must be a number"),
        ({"assembly": "a", "default_sheet_mm": [2440]}, "two sizes"),
        ({"assembly": "a", "stock": [{"stock": "b"}]}, "needs length_mm"),
        ({"assembly": "a", "stock": [{"stock": "b", "length_mm": 0}]}, "larger than 0"),
        ({"assembly": "a", "stock": [{"stock": "b", "length_mm": 9, "priority": 1.5}]}, "whole number"),
        ({"assembly": "a", "buy": "no"}, "true or false"),
        ({"assembly": "a", "name": "../plan"}, "can't be a path"),
    ],
)
def test_a_request_that_can_t_be_right_is_an_error(data: object, message: str):
    with pytest.raises(RequestError, match=message):
        CutRequest.from_dict(data)


def test_the_request_in_a_plans_json_gives_the_same_plan_again():
    request = CutRequest(assembly="cabinet", done=(PartCount("shelf", 1),), kerf_mm=4)
    first = json.loads(json.dumps(plan_dict(plan_request(CABINET, request))))
    again = plan_request(CABINET, CutRequest.from_dict(first["request"]))
    assert json.loads(json.dumps(plan_dict(again))) == first


# --- the command --------------------------------------------------------------------------------


def test_the_command_writes_a_partial_plan_beside_the_full_one(tmp_path: Path):
    assert _run("cabinet", "--out", str(tmp_path)).exit_code == 0
    full = (tmp_path / "cabinet.json").read_bytes()
    result = _run("cabinet", "--part", "shelf=2", "--part", "side_panel", "--out", str(tmp_path))
    assert result.exit_code == 0, result.output
    assert (tmp_path / "cabinet.json").read_bytes() == full
    data = json.loads((tmp_path / "cabinet-partial.json").read_text())
    assert [(line["part"], line["count"]) for line in data["parts"]] == [("side_panel", 2), ("shelf", 2)]
    assert _run("cabinet", "--done", "shelf", "--name", "rest", "--out", str(tmp_path)).exit_code == 0
    assert (tmp_path / "rest.pdf").exists()


def test_the_command_and_a_json_request_give_the_same_plan(tmp_path: Path):
    options = _run("cabinet", "--part", "shelf=2", "--kerf", "4", "--layout", "rip-first", "--json")
    data = {
        "assembly": "cabinet",
        "parts": [{"part": "shelf", "count": 2}],
        "kerf_mm": 4,
        "cutting": {"layout": "rip-first"},
    }
    assert options.exit_code == 0, options.output
    assert json.loads(_run("--request", "-", "--json", stdin=json.dumps(data)).output) == json.loads(options.output)
    path = tmp_path / "request.json"
    path.write_text(json.dumps(data))
    assert json.loads(_run("--request", str(path), "--json").output) == json.loads(options.output)


def test_options_override_the_request_they_are_given_with():
    data = json.dumps({"parts": [{"part": "shelf"}], "kerf_mm": 4, "seed": 5})
    result = _run("cabinet", "--request", "-", "--done", "side_panel", "--kerf", "2", "--json", stdin=data)
    assert result.exit_code == 0, result.output
    asked = json.loads(result.output)["request"]
    assert (asked["assembly"], asked["parts"], asked["kerf_mm"], asked["seed"]) == ("cabinet", [], 2, 5)
    assert asked["done"] == [{"part": "side_panel", "count": None}]


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["cabinet", "--part", "nope"],
        ["cabinet", "--part", "shelf=0"],
        ["cabinet", "--part", "shelf=two"],
        ["cabinet", "--part", "shelf", "--done", "side_panel"],
        ["--request", "missing.json"],
        ["cabinet", "--stock", "Sheet 18 mm"],
        ["cabinet", "--stock", "Sheet 18 mm=9x8x7"],
        ["cabinet", "--stock", "Sheet 19 mm=900x800"],
    ],
)
def test_the_command_refuses_a_wrong_request(arguments: list[str]):
    result = _run(*arguments)
    assert result.exit_code == 2 and "Traceback" not in result.output


def test_a_partial_plan_of_the_demo_project_needs_only_that_parts_stock():
    project = replace(PROJECT, stock=lambda: {"Sheet 2 mm": SheetSpec((SheetSize(2000, 1000),))})
    found = plan_request(project, CutRequest(assembly="stack", parts=(PartCount(PLATE.name),)))
    assert found.problems == () and _cut(found) == {"plate": 1}


# --- stock on hand --------------------------------------------------------------------------------


def test_stock_is_read_from_text_with_the_side_along_the_grain_first():
    assert parse_stock("Sheet 18 mm (birch)=800x900*2") == Leftover("Sheet 18 mm (birch)", 800, 900, 2)
    assert parse_stock("Square tube 20×20×2=1500", 3) == Leftover("Square tube 20×20×2", 1500, None, 1, 3)


def test_stock_given_for_a_plan_is_used_before_the_inventory_and_not_taken_from_it(tmp_path: Path):
    inventory = tmp_path / "inventory.toml"
    before = [Leftover("Sheet 18 mm", 700, 700, 1, priority=1)]
    inventory.write_text(inventory_toml(before))
    arguments = ["cabinet", "--part", "shelf=2", "--inventory", str(inventory), "--out", str(tmp_path)]
    result = _run(*arguments, "--stock", "Sheet 18 mm=700x700", "--update-inventory")
    assert result.exit_code == 0, result.output
    data = json.loads((tmp_path / "cabinet-partial.json").read_text())
    assert data["purchase"] == [] and data["stock_used"][0]["count"] == 1 and data["leftovers_used"] == []
    assert load_inventory(inventory) == tuple(before)  # both were 700 × 700: the one in the file is still there


def test_the_inventory_can_be_left_out(tmp_path: Path):
    path = tmp_path / "inventory.toml"
    path.write_text(inventory_toml([Leftover("Sheet 18 mm", 700, 700)]))
    project = replace(CABINET, inventory=str(path))
    asked = CutRequest(assembly="cabinet", parts=(PartCount("shelf", 1),))
    assert plan_request(project, asked).purchase() == []
    assert plan_request(project, replace(asked, use_inventory=False)).purchase() != []


def test_without_buying_the_pieces_that_do_not_fit_are_uncut_and_no_problem(tmp_path: Path):
    result = _run("cabinet", "--stock", "Sheet 18 mm=900x800", "--no-buy", "--out", str(tmp_path))
    assert result.exit_code == 0, result.output
    assert "Not cut:" in result.output and "Problems:" not in result.output
    data = json.loads((tmp_path / "cabinet.json").read_text())
    assert data["purchase"] == [] and data["problems"] == []
    on_boards = {
        piece["label"]: 0 for group in data["groups"] for board in group["boards"] for piece in board["pieces"]
    }
    for group in data["groups"]:
        for board in group["boards"]:
            for piece in board["pieces"]:
                on_boards[piece["label"]] += board["count"]
    uncut = {line["label"]: line["count"] for line in data["uncut"]}
    for line in data["parts"]:  # every piece is on a board or uncut
        assert on_boards.get(line["label"], 0) + uncut.get(line["label"], 0) == line["count"]
