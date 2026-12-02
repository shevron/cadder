"""Print plates: an assembly's printed parts laid out on print beds (RFC studio §5.4).

The parts are their print geometry (``print_solid()``), packed by their footprints (bounding
rectangles, turned 90° where that packs better) with a gap between them, as many beds as it
takes. Parts printed differently (material, print profile) go on different plates. A plate's
STL holds the parts as separate bodies (no union, RFC §4.8)::

    layout = pack(printed_parts(assembly.model()), bed=(220, 220), gap=5)
    for i, plate in enumerate(layout.plates, 1):
        Path(f"plate_{i}.stl").write_bytes(stl_bytes(plate_mesh(plate)))

Used by ``cadder plates`` and the studio's downloads.
"""

from __future__ import annotations

import io
import math
import struct
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np
import numpy.typing as npt
import rectpack

from cadder.assembly.model import AssemblyModel
from cadder.part import MaterialPart, Part, PrintedPart

#: rectpack works in whole units: footprints are rounded up to this (mm)
_RESOLUTION = 0.1

Mesh = tuple[npt.NDArray[np.float64], npt.NDArray[np.int64]]  #: points (n × 3), triangles (m × 3)


@dataclass(frozen=True)
class Placed:
    """A copy of a part on a plate: its footprint's lowest corner at ``x``, ``y`` (mm, the bed's
    corner at 0, 0), turned 90° about z (counterclockwise) if ``turned``."""

    part: Part
    x: float
    y: float
    turned: bool

    @property
    def size(self) -> tuple[float, float]:
        """The footprint on the bed (x, y), turned."""
        width, depth = footprint(self.part)
        return (depth, width) if self.turned else (width, depth)


@dataclass(frozen=True)
class Plate:
    """One bed's worth of parts, all printed the same way (``setup``: :func:`print_setup`)."""

    parts: tuple[Placed, ...]
    setup: str = ""

    def counts(self) -> list[tuple[Part, int]]:
        """The parts on this plate and how many, by name."""
        return sorted(Counter(p.part for p in self.parts).items(), key=lambda item: item[0].name)


@dataclass(frozen=True)
class Layout:
    """The plates, and the parts that fit on no bed (in either orientation, or too tall)."""

    bed: tuple[float, float]
    gap: float
    plates: tuple[Plate, ...]
    too_big: tuple[Part, ...] = ()
    height: float | None = None  #: the printer's largest print height (None: not checked)

    def parts_list(self) -> str:
        """What is on each plate, as text (the zip's ``parts.txt``)."""
        volume = f", up to {_mm(self.height)} mm high" if self.height is not None else ""
        lines = [f"Bed {_mm(self.bed[0])} × {_mm(self.bed[1])} mm{volume}, gap {_mm(self.gap)} mm"]
        for i, plate in enumerate(self.plates, 1):
            lines += ["", f"plate_{i}.stl" + (f" ({plate.setup})" if plate.setup else "")]
            lines += [f"  {count} × {part.name}" for part, count in plate.counts()]
        if self.too_big:
            lines += ["", "Too big for the printer (not on a plate):"]
            lines += [f"  {part.name} ({' × '.join(map(_mm, print_size(part)))} mm)" for part in self.too_big]
        return "\n".join(lines) + "\n"


def printed_parts(model: AssemblyModel) -> list[tuple[Part, int]]:
    """The parts of an assembly that are printed (``stl`` set), and how many of each."""
    return [(part, count) for part, count in model.bom() if part.stl]


def pack(
    parts: Iterable[tuple[Part, int]],
    bed: tuple[float, float] = (220, 220),
    gap: float = 5,
    height: float | None = None,
) -> Layout:
    """Lay out ``count`` copies of each part on beds of size ``bed`` (x, y), at least ``gap``
    apart (the parts may touch the bed's edges), on as few beds as the packers find; parts
    printed differently (:func:`print_setup`) on different beds. A part taller than ``height``
    (the printer's largest print height), or larger than the bed, is left out."""
    if min(bed) <= 0 or gap < 0 or (height is not None and height <= 0):
        raise ValueError(f"bed {bed}, height {height}, gap {gap}: sizes must be larger than 0, the gap not negative")
    bed_units = (units(bed[0] + gap), units(bed[1] + gap))
    groups: dict[str, list[Part]] = {}
    too_big: list[Part] = []
    for part, count in parts:
        width, depth = (units(size + gap) for size in footprint(part))
        fits = max(width, depth) <= max(bed_units) and min(width, depth) <= min(bed_units)
        if not fits or (height is not None and print_size(part)[2] > height + 1e-6):
            too_big.append(part)
        else:
            groups.setdefault(print_setup(part), []).extend([part] * count)
    plates = [plate for setup in sorted(groups) for plate in _pack_group(groups[setup], setup, bed_units, gap)]
    return Layout(bed, gap, tuple(plates), tuple(too_big), height)


def _pack_group(copies: list[Part], setup: str, bed_units: tuple[int, int], gap: float) -> list[Plate]:
    """Parts printed the same way, on as few beds as the packers find."""
    rects = [tuple(units(size + gap) for size in footprint(part)) for part in copies]
    best = min(
        (_pack_once(rects, bed_units, algorithm, order) for algorithm, order in _STRATEGIES),
        key=len,  # the first of the fewest plates
    )
    return [
        Plate(
            tuple(
                Placed(copies[rid], x * _RESOLUTION, y * _RESOLUTION, width != rects[rid][0])
                for x, y, width, rid in placed
            ),
            setup,
        )
        for placed in best
    ]


def print_setup(part: Part) -> str:
    """How a part is printed: ``"petg, default"`` (material and print profile; "" if unknown).
    Parts printed differently don't share a plate."""
    if isinstance(part, PrintedPart):
        return f"{part.material.name}, {part.profile.name}"
    return part.material.name if isinstance(part, MaterialPart) else ""


#: the packing algorithms and orders tried (rectpack's; none is best for every set of parts)
_STRATEGIES = [
    (algorithm, order)
    for algorithm in (rectpack.MaxRectsBssf, rectpack.MaxRectsBl, rectpack.GuillotineBssfSas, rectpack.SkylineMwf)
    for order in (rectpack.SORT_AREA, rectpack.SORT_PERI, rectpack.SORT_LSIDE, rectpack.SORT_SSIDE)
]


def _pack_once(
    rects: list[tuple[int, ...]], bed: tuple[int, int], algorithm: object, order: object
) -> list[list[tuple[int, int, int, int]]]:
    """Rectangles (rect id = index) packed on beds: per bed, ``(x, y, width, rect id)``."""
    packer = rectpack.newPacker(pack_algo=algorithm, sort_algo=order, rotation=True)
    packer.add_bin(*bed, count=float("inf"))
    for rid, (width, depth) in enumerate(rects):
        packer.add_rect(width, depth, rid=rid)
    packer.pack()
    beds: dict[int, list[tuple[int, int, int, int]]] = {}
    for index, x, y, width, _, rid in packer.rect_list():
        beds.setdefault(index, []).append((x, y, width, rid))
    if sum(len(placed) for placed in beds.values()) != len(rects):
        raise RuntimeError("rectpack left parts out")  # it doesn't, with unlimited beds
    return [beds[i] for i in sorted(beds)]


def units(value: float) -> int:
    """A length in rectpack's whole units, rounded up."""
    return math.ceil(value / _RESOLUTION - 1e-6)


@cache
def print_mesh(part: Part) -> Mesh:
    """The part's print geometry, triangulated, its bounding box's lowest corner at the origin."""
    points, faces = part.print_solid().mesh(triangulate=True)
    array = np.asarray(points, dtype=float)
    return array - array.min(axis=0), np.asarray(faces, dtype=np.int64)


def print_size(part: Part) -> tuple[float, float, float]:
    """The part's size as printed: on the bed (x, y) and its height."""
    points, _ = print_mesh(part)
    width, depth, height = points.max(axis=0)
    return float(width), float(depth), float(height)


def footprint(part: Part) -> tuple[float, float]:
    """The part's size on the bed (x, y) as printed."""
    width, depth, _ = print_size(part)
    return width, depth


def plate_mesh(plate: Plate) -> Mesh:
    """All the plate's parts in place, as one mesh of separate bodies."""
    all_points: list[npt.NDArray[np.float64]] = []
    all_faces: list[npt.NDArray[np.int64]] = []
    offset = 0
    for placed in plate.parts:
        points, faces = print_mesh(placed.part)
        if placed.turned:  # 90° about z, then back onto x ≥ 0
            points = np.column_stack([points[:, 1].max() - points[:, 1], points[:, 0], points[:, 2]])
        all_points.append(points + np.array([placed.x, placed.y, 0.0]))
        all_faces.append(faces + offset)
        offset += len(points)
    if not all_points:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    return np.concatenate(all_points), np.concatenate(all_faces)


def stl_bytes(mesh: Mesh, name: str = "cadder") -> bytes:
    """A binary STL of the mesh (facet normals from the triangles' winding)."""
    points, faces = mesh
    triangles = points[faces] if len(faces) else np.zeros((0, 3, 3))
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, lengths, out=np.zeros_like(normals), where=lengths > 0)
    records = np.zeros(len(faces), dtype=[("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")])
    records["normal"] = normals
    records["vertices"] = triangles
    header = name.encode()[:80].ljust(80, b" ")
    return header + struct.pack("<I", len(faces)) + records.tobytes()


def plates_zip(layout: Layout, prefix: str = "") -> bytes:
    """A zip with each plate's STL (``plate_1.stl``...) and ``parts.txt``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for i, plate in enumerate(layout.plates, 1):
            archive.writestr(f"{prefix}plate_{i}.stl", stl_bytes(plate_mesh(plate), f"plate {i}"))
        archive.writestr(f"{prefix}parts.txt", layout.parts_list())
    return buffer.getvalue()


def write_plates(layout: Layout, out_dir: Path) -> list[Path]:
    """Write each plate's STL and ``parts.txt`` into ``out_dir`` (replacing older plates there);
    returns the paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("plate_*.stl"):
        old.unlink()
    written = []
    for i, plate in enumerate(layout.plates, 1):
        path = out_dir / f"plate_{i}.stl"
        path.write_bytes(stl_bytes(plate_mesh(plate), f"plate {i}"))
        written.append(path)
    (out_dir / "parts.txt").write_text(layout.parts_list())
    return [*written, out_dir / "parts.txt"]


def parse_bed(text: str) -> tuple[float, float]:
    """``"220x220"`` (or ``220×220``, ``220,220``) → (220, 220)."""
    parts = text.lower().replace("×", "x").replace(",", "x").split("x")
    if len(parts) != 2:
        raise ValueError(f"bed {text!r}: give it as WIDTHxDEPTH, e.g. 220x220")
    width, depth = (float(part) for part in parts)
    return width, depth


def _mm(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def layout_dict(layout: Layout, part_id: Callable[[Part], str] = lambda part: part.name) -> dict[str, object]:
    """The layout as plain data (the studio's plate preview); ``part_id`` names the parts."""
    return {
        "bed": list(layout.bed),
        "height": layout.height,
        "gap": layout.gap,
        "plates": [
            {
                "setup": plate.setup,
                "parts": [
                    {
                        "part": part_id(placed.part),
                        "name": placed.part.name,
                        "x": placed.x,
                        "y": placed.y,
                        "size": list(placed.size),
                        "turned": placed.turned,
                    }
                    for placed in plate.parts
                ],
            }
            for plate in layout.plates
        ],
        "too_big": [
            {"part": part_id(part), "name": part.name, "size": list(print_size(part))} for part in layout.too_big
        ],
    }
