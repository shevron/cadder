"""Names, descriptions and IPNs of parts in a bill of materials."""

import csv
import dataclasses
import io

import pytest
from demo.project import PROJECT

from cadder.bom import COLUMNS, BomError, _lines, bom, bom_csv
from cadder.cad import cube
from cadder.hardware import B608, Gt2Belt, HexNut, Nema17, ServoFt90m, SocketHeadScrew, TNut, VSlot, Washer
from cadder.naming import BomInfo, ascii_name, check_ipn, humanize, join, num, num_up, slug
from cadder.part import Part, PartKind, PurchasedPart


def test_numbers_are_written_the_same_way_everywhere():
    assert (num(25.0), num(39.2), num(5.04)) == ("25", "39.2", "5")
    assert (num_up(768.82), num_up(769.0), num_up(63.0)) == ("769", "769", "63")
    assert join("ISO 4762 SHCS", "M5x16", "") == "ISO 4762 SHCS M5x16"


def test_text_helpers():
    assert ascii_name("Ø10×5 · A2") == "D10x5 - A2"
    assert humanize("x_motor_mount") == "X Motor Mount"
    assert humanize("psu_hood") == "PSU Hood" and humanize("PSU_hood") == "PSU Hood"
    assert slug("Square tube 20×20×2") == "SQUARE-TUBE-20X20X2"


def test_an_ipn_is_ascii_segments():
    assert check_ipn("COTS-FAST-SHCS-ISO4762-M5x16-A2")
    for bad in ("", "COTS FAST", "COTS--FAST", "Ø-1", "-A"):
        with pytest.raises(ValueError, match="bad IPN"):
            check_ipn(bad)


def test_standard_parts_generate_their_name_description_and_ipn():
    screw = SocketHeadScrew.iso4762(5, 16, "A2").bom_entry()
    assert screw.name == "ISO 4762 SHCS M5x16 A2"
    assert screw.description == "ISO 4762 socket-head cap screw, M5x16 mm, A2 stainless steel"
    assert screw.ipn == "COTS-FAST-SHCS-ISO4762-M5x16-A2"
    plain = SocketHeadScrew.iso4762(5, 16).bom_entry()  # no grade: left out everywhere
    assert (plain.name, plain.ipn) == ("ISO 4762 SHCS M5x16", "COTS-FAST-SHCS-ISO4762-M5x16")
    assert SocketHeadScrew.iso4762(5, 16, "A2") != SocketHeadScrew.iso4762(5, 16)
    assert HexNut.iso4032(3).bom_entry().ipn == "COTS-FAST-NUT-ISO4032-M3"
    assert Washer.iso7089(5).bom_entry().ipn == "COTS-FAST-WSH-ISO7089-M5"
    assert TNut(5).bom_entry().ipn == "COTS-FAST-TNUT-VSLOT20-M5"
    assert B608.bom_entry().ipn == "COTS-BRNG-608"
    assert Nema17().bom_entry().ipn == "COTS-MOTR-NEMA17-L39.2"
    assert VSlot(520, (1, 2)).bom_entry().ipn == "COTS-EXTR-VSLOT-2040-L520"


def test_a_vendor_specific_part_is_vend():
    assert ServoFt90m().bom_entry().ipn == "VEND-MOTR-FT90M"


def test_belts_cut_to_measure_round_up_so_equal_purchases_share_an_ipn():
    a, b = Gt2Belt(768.82), Gt2Belt(768.4)
    assert a != b and a.bom_entry().ipn == b.bom_entry().ipn == "COTS-BELT-GT2-W6-L769"


def test_made_parts_are_custom_and_named_after_the_registry_name():
    def made(kind: PartKind) -> Part:
        return Part(name="x_motor_mount", description="Plate", builder=lambda: cube(1), kind=kind)

    printed = made(PartKind.PRINTED).bom_entry()
    assert (printed.name, printed.ipn) == ("X Motor Mount", "CUST-PRN-X-MOTOR-MOUNT")
    assert made(PartKind.CUT).bom_entry().ipn == "CUST-CUT-X-MOTOR-MOUNT"
    assert made(PartKind.SHEET).bom_entry().ipn == "CUST-SHT-X-MOTOR-MOUNT"
    assert printed.description == "Plate"


def test_a_one_off_part_gives_its_own_strings_and_they_win_over_the_generated_ones():
    info = BomInfo(name="Pen M2x8", ipn="COTS-FAST-PEN", manufacturer="Acme", mpn="A-1", supplier_url="https://x.test")
    part = PurchasedPart(name="horn_pin", description="Pin", builder=lambda: cube(1), bom=info)
    entry = part.bom_entry()
    assert (entry.name, entry.description, entry.ipn, entry.mpn) == ("Pen M2x8", "Pin", "COTS-FAST-PEN", "A-1")
    bare = PurchasedPart(name="psu", description="Supply", builder=lambda: cube(1)).bom_entry()
    assert (bare.name, bare.ipn) == ("PSU", "VEND-PSU")
    screw = SocketHeadScrew.iso4762(3, 8)
    assert dataclasses.replace(screw, bom=BomInfo(ipn="X-1")).bom_entry().ipn == "X-1"
    assert dataclasses.replace(screw, bom=BomInfo(name="Mine")).name == "Mine"


def test_a_mirrored_part_has_its_own_ipn():
    part = Part(name="mount_left", description="d", builder=lambda: cube(1))
    assert part.mirrored((1, 0, 0), name="mount_right").bom_entry().ipn == "CUST-PRN-MOUNT-RIGHT"


def test_the_csv_has_the_columns_a_vendor_import_wants():
    table = bom(PROJECT.top_assembly().model())
    rows = list(csv.DictReader(io.StringIO(bom_csv(table))))
    assert tuple(rows[0]) == COLUMNS == tuple(COLUMNS)
    assert "class" not in COLUMNS and "details" not in COLUMNS
    ipns = [row["ipn"] for row in rows]
    assert ipns == sorted(ipns) and len(set(ipns)) == len(ipns)
    assert all(row["name"] and row["description"] and int(row["qty"]) > 0 for row in rows)


def test_one_ipn_for_two_different_parts_is_an_error():
    clash = [
        (PurchasedPart(name="a", description="one", builder=lambda: cube(1), bom=BomInfo(ipn="VEND-A")), 1),
        (PurchasedPart(name="b", description="two", builder=lambda: cube(1), bom=BomInfo(ipn="VEND-A")), 1),
    ]
    with pytest.raises(BomError, match="VEND-A"):
        _lines(clash)
    twice = [
        (PurchasedPart(name="a", description="one", builder=lambda: cube(1), bom=BomInfo(name="N", ipn="VEND-A")), 1),
        (PurchasedPart(name="b", description="one", builder=lambda: cube(1), bom=BomInfo(name="N", ipn="VEND-B")), 1),
    ]
    with pytest.raises(BomError, match="two IPNs"):
        _lines(twice)
