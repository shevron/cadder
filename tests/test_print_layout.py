"""Print plates: packing, the plate meshes and STLs, the zip and the ``plates`` command."""

import dataclasses
import io
import struct
import zipfile

import numpy as np
import pytest
from typer.testing import CliRunner

from cadder.assembly import Assembly
from cadder.cli import make_app
from cadder.layout import (
    Layout,
    footprint,
    pack,
    parse_bed,
    plate_mesh,
    plates_zip,
    print_mesh,
    print_setup,
    printed_parts,
    stl_bytes,
)
from cadder.project import load_project

PROJECT = load_project("demo.project:PROJECT")
PLATE = PROJECT.parts()["plate"]


def _gaps_ok(layout: Layout) -> bool:
    """Every two parts on a plate are at least the gap apart (along x or y)."""
    for plate in layout.plates:
        for i, a in enumerate(plate.parts):
            for b in plate.parts[i + 1 :]:
                gap_x = max(b.x - (a.x + a.size[0]), a.x - (b.x + b.size[0]))
                gap_y = max(b.y - (a.y + a.size[1]), a.y - (b.y + b.size[1]))
                if max(gap_x, gap_y) < layout.gap - 1e-6:
                    return False
    return True


def _inside(layout: Layout) -> bool:
    return all(
        p.x >= 0 and p.y >= 0 and p.x + p.size[0] <= layout.bed[0] + 1e-6 and p.y + p.size[1] <= layout.bed[1] + 1e-6
        for plate in layout.plates
        for p in plate.parts
    )


def test_printed_parts_leave_out_purchased_ones():
    parts = dict(printed_parts(PROJECT.assemblies()["slide"].model()))
    assert {p.name: n for p, n in parts.items()} == {"cover": 1, "sled": 1, "tab": 1, "tab_right": 1}


def test_parts_are_packed_apart_on_the_bed_with_their_counts():
    sled = PROJECT.parts()["sled"]
    tab = PROJECT.parts()["tab"]
    layout = pack([(sled, 7), (tab, 5)], bed=(60, 40), gap=3)
    assert len(layout.plates) > 1  # 7 sleds don't fit one 60 × 40 bed
    placed = [p.part for plate in layout.plates for p in plate.parts]
    assert placed.count(sled) == 7 and placed.count(tab) == 5
    assert _inside(layout) and _gaps_ok(layout)
    assert "plate_1.stl" in layout.parts_list()


def test_a_part_turns_when_only_that_fits():
    sled = PROJECT.parts()["sled"]  # 20 × 10
    layout = pack([(sled, 1)], bed=(12, 30), gap=0)
    (placed,) = layout.plates[0].parts
    assert placed.turned and placed.size == (10, 20)
    points, _ = plate_mesh(layout.plates[0])
    assert np.allclose(points.min(axis=0)[:2], [placed.x, placed.y])
    assert np.allclose(points.max(axis=0)[:2], [placed.x + 10, placed.y + 20])


def test_a_part_too_big_for_the_bed_is_reported():
    sled = PROJECT.parts()["sled"]
    layout = pack([(sled, 2)], bed=(15, 15))
    assert layout.plates == () and layout.too_big == (sled,)
    assert "Too big" in layout.parts_list()


def test_parts_taller_than_the_printer_are_reported():
    block = PROJECT.parts()["block"]  # 10 mm high as printed
    assert pack([(block, 1)], height=10).too_big == ()
    layout = pack([(block, 1)], height=9)
    assert layout.too_big == (block,) and "up to 9 mm high" in layout.parts_list()


def test_parts_printed_differently_get_their_own_plates():
    tag, tab = PROJECT.parts()["tag"], PROJECT.parts()["tab"]  # no print setup; PETG, default
    assert print_setup(tag) == "" and print_setup(tab) == "petg, default"
    layout = pack([(tag, 2), (tab, 2)], bed=(100, 100))
    assert {plate.setup: len(plate.parts) for plate in layout.plates} == {"": 2, "petg, default": 2}
    assert "plate_2.stl (petg, default)" in layout.parts_list()


def test_plate_mesh_keeps_every_copy_as_its_own_body():
    tab = PROJECT.parts()["tab"]
    layout = pack([(tab, 3)], bed=(100, 100))
    points, faces = plate_mesh(layout.plates[0])
    one_points, one_faces = print_mesh(tab)
    assert len(points) == 3 * len(one_points) and len(faces) == 3 * len(one_faces)
    assert points[:, 2].min() == pytest.approx(0)  # on the bed


def test_stl_bytes_are_binary_stl():
    data = stl_bytes(print_mesh(PROJECT.parts()["block"]), "block")
    (count,) = struct.unpack("<I", data[80:84])
    assert len(data) == 84 + 50 * count and count > 0
    width, depth = footprint(PROJECT.parts()["block"])
    vertices = np.frombuffer(data[84:], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])["v"]
    assert vertices[..., 0].max() == pytest.approx(width) and vertices[..., 1].max() == pytest.approx(depth)


def test_plates_zip_has_the_stls_and_the_parts_list():
    layout = pack(printed_parts(PROJECT.assemblies()["slide"].model()))
    with zipfile.ZipFile(io.BytesIO(plates_zip(layout))) as archive:
        assert archive.namelist() == ["plate_1.stl", "parts.txt"]
        assert "1 × cover" in archive.read("parts.txt").decode()


def test_parse_bed():
    assert parse_bed("220x220") == (220, 220)
    assert parse_bed("250×210") == (250, 210)
    with pytest.raises(ValueError, match="WIDTHxDEPTH"):
        parse_bed("220")


def test_plates_command_writes_plates(tmp_path):
    result = CliRunner().invoke(make_app(PROJECT), ["plates", "slide", "--bed", "100x100", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in tmp_path.iterdir()) == ["parts.txt", "plate_1.stl"]
    result = CliRunner().invoke(make_app(PROJECT), ["plates", "slide", "--bed", "5x5", "--out", str(tmp_path)])
    assert result.exit_code == 1 and "Too big" in result.output
    assert not (tmp_path / "plate_1.stl").exists()  # the old plates are gone


def test_plates_command_without_printed_parts_writes_nothing(tmp_path):
    bare = Assembly(name="bare", description="Only a plate cut from sheet", define=lambda asm: asm.ground(PLATE))
    project = dataclasses.replace(PROJECT, assemblies=lambda: {"bare": bare})
    out = tmp_path / "plates"
    result = CliRunner().invoke(make_app(project), ["plates", "bare", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "no printed parts" in result.output
    assert not out.exists()
