"""The IPN ledger: sequential numbers for a project's own parts, kept in a file."""

from dataclasses import replace
from pathlib import Path

import pytest
from demo.project import PROJECT
from pythonscad import cube
from typer.testing import CliRunner

from cadder.bom import BomError, bom, bom_csv
from cadder.checks import DesignError
from cadder.cli import make_app
from cadder.ledger import IpnLedger, managed
from cadder.naming import BomInfo
from cadder.part import Part, PartKind


def _part(name: str, kind: PartKind = PartKind.PRINTED, **fields: object) -> Part:
    return Part(name=name, description="d", builder=lambda: cube(1), kind=kind, **fields)  # type: ignore[arg-type]


def test_only_the_projects_own_parts_without_an_ipn_of_their_own_are_managed():
    assert managed(_part("a")) and managed(_part("a", PartKind.SHEET))
    assert not managed(_part("a", PartKind.PURCHASED))
    assert not managed(_part("a", bom=BomInfo(ipn="CUST-PRN-X")))


def test_sync_numbers_new_parts_per_kind_and_never_reuses_a_number():
    a, b, c = _part("a"), _part("b"), _part("c", PartKind.SHEET)
    ledger = IpnLedger().synced([a, b, c])
    assert dict(ledger.parts) == {"a": "CUST-PRN-0001", "b": "CUST-PRN-0002", "c": "CUST-SHT-0001"}
    again = ledger.synced([a, c, _part("d")])  # b is gone: retired; d takes the next number
    assert dict(again.parts) == {"a": "CUST-PRN-0001", "c": "CUST-SHT-0001", "d": "CUST-PRN-0003"}
    assert dict(again.retired) == {"b": "CUST-PRN-0002"}
    assert again.synced([a, c, _part("d")]) == again  # nothing to do the second time


def test_the_ledger_round_trips_through_its_file(tmp_path: Path):
    ledger = IpnLedger().synced([_part("a"), _part("b")]).synced([_part("a")])
    path = tmp_path / "ipn.toml"
    ledger.write(path)
    assert IpnLedger.load(path) == ledger
    assert IpnLedger.load(tmp_path / "none.toml") == IpnLedger()


def test_problems_name_a_missing_entry_and_a_shared_number():
    assert IpnLedger().problems([_part("a")]) == ["part a has no IPN in the ledger: run `cadder ipn --sync`"]
    twice = IpnLedger({"a": "CUST-PRN-0001"}, {"b": "CUST-PRN-0001"})
    assert "both b and a" in twice.problems([_part("a")])[0] or "both a and b" in twice.problems([_part("a")])[0]


def _with_ledger(tmp_path: Path):
    return replace(PROJECT, root=tmp_path, ipn_ledger="ipn.toml")


def test_the_bom_uses_the_ledger_numbers_and_fails_without_an_entry(tmp_path: Path):
    project = _with_ledger(tmp_path)
    model = project.top_assembly().model()
    with pytest.raises(BomError, match="cadder ipn --sync"):
        bom(model, ledger=project.ledger())
    assert any(line.info.ipn.startswith("CUST-") for line in bom(model).lines)  # without a ledger: from names
    project.ledger().synced(project.parts().values()).write(tmp_path / "ipn.toml")  # type: ignore[union-attr]
    table = bom(model, ledger=project.ledger())
    made = [line.info.ipn for line in table.lines if managed(line.part)]
    assert made and all(ipn.rsplit("-", 1)[1].isdigit() for ipn in made)
    assert made[0] in bom_csv(table)


def test_check_fails_while_a_part_has_no_number(tmp_path: Path):
    project = _with_ledger(tmp_path)
    assert project.ledger_problems()
    with pytest.raises(DesignError):
        project.check_design()
    project.ledger().synced(project.parts().values()).write(tmp_path / "ipn.toml")  # type: ignore[union-attr]
    assert project.ledger_problems() == []
    assert replace(PROJECT, ipn_ledger=None).ledger_problems() == []


def test_ipn_command_shows_and_syncs(tmp_path: Path):
    app = make_app(_with_ledger(tmp_path))
    shown = CliRunner().invoke(app, ["ipn"])
    assert shown.exit_code == 1 and "cadder ipn --sync" in shown.output
    synced = CliRunner().invoke(app, ["ipn", "--sync"])
    assert synced.exit_code == 0, synced.output
    assert "added" in synced.output and (tmp_path / "ipn.toml").is_file()
    assert CliRunner().invoke(app, ["ipn"]).exit_code == 0
    assert CliRunner().invoke(make_app(PROJECT), ["ipn"]).exit_code != 0  # no ledger in this project
