"""Cut lists: an assembly's cut parts (stock cut to length, parts cut from sheet), by stock.

Every part of kind :attr:`~cadder.part.PartKind.CUT` or :attr:`~cadder.part.PartKind.SHEET` in the
assembly's bill of materials, with what it is cut from, its material, its length or outline and
how many (:meth:`~cadder.part.Part.cut_piece`)::

    rows = cut_list(assembly.model())
    print(cut_list_text(rows))

Used by ``cadder cutlist``.
"""

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cadder.assembly.model import AssemblyModel
from cadder.ledger import IpnLedger, LedgerError, managed
from cadder.part import CutPiece, Part


@dataclass(frozen=True)
class CutRow:
    """One line of the cut list: ``count`` pieces of the part ``part``."""

    part: str
    piece: CutPiece
    count: int
    ipn: str = ""  #: its part number, as in the bill of materials ("": the ledger has none yet)

    @property
    def group(self) -> tuple[str, str]:
        """What it is cut from: stock and material."""
        return self.piece.stock, self.piece.material


def stock_groups(rows: Sequence[CutRow]) -> dict[tuple[str, str], list[CutRow]]:
    """The rows by the stock they are cut from, and its material. Parts of one stock where only some
    name a material (the plywood of a panel that is checked by FEM, and one that is not) are one
    stock: the ones without go with the one material the others name. Where the others name several
    materials, they stay apart. Longest first within a stock."""
    found: dict[tuple[str, str], list[CutRow]] = {}
    for row in rows:
        found.setdefault(row.group, []).append(row)
    named: dict[str, set[str]] = {}
    for stock, material in found:
        if material:
            named.setdefault(stock, set()).add(material)
    merged: dict[tuple[str, str], list[CutRow]] = {}
    for (stock, material), members in found.items():
        alone = len(named.get(stock, ())) == 1
        key = (stock, next(iter(named[stock]))) if not material and alone else (stock, material)
        merged.setdefault(key, []).extend(members)
    return {
        key: sorted(members, key=lambda row: (-row.piece.length_mm, -(row.piece.width_mm or 0), row.part))
        for key, members in merged.items()
    }


def cut_list(model: AssemblyModel, ledger: IpnLedger | None = None) -> list[CutRow]:
    """The assembly's cut parts, grouped by stock and material, longest first. With a ``ledger``
    (:mod:`cadder.ledger`) the project's own parts have its numbers, not their names'."""
    rows = [
        CutRow(part.name, part.cut_piece(), count, _ipn(part, ledger)) for part, count in model.bom() if part.kind.cut
    ]
    return sorted(rows, key=lambda row: (*row.group, -row.piece.length_mm, -(row.piece.width_mm or 0), row.part))


def _ipn(part: Part, ledger: IpnLedger | None) -> str:
    if ledger is None or not managed(part):
        return part.bom_entry().ipn
    try:
        return ledger.ipn(part)
    except LedgerError:  # `cadder check` reports it: the pieces can be cut without a number
        return ""


def _total(rows: Sequence[CutRow]) -> str:
    """How much stock a group takes: the pieces' total length, or area for sheet."""
    pieces = sum(row.count for row in rows)
    counted = f"{pieces} piece{'s' if pieces != 1 else ''}"
    if any(row.piece.width_mm is not None for row in rows):
        area = sum(row.count * row.piece.length_mm * (row.piece.width_mm or 0) for row in rows)
        return f"{counted}, {area / 1e6:.3g} m² in all"
    return f"{counted}, {sum(row.count * row.piece.length_mm for row in rows):g} mm in all"


def cut_list_text(rows: Sequence[CutRow]) -> str:
    """The cut list as text: a heading per stock with its total, a line per part (mm)."""
    if not rows:
        return "No cut parts.\n"
    width = max(len(row.part) for row in rows)
    blocks = []
    for (stock, material), members in stock_groups(rows).items():
        heading = stock + (f" ({material})" if material else "") + f": {_total(members)}"
        size = max(len(row.piece.size) for row in members)
        lines = [
            f"  {row.count:>3} × {row.part:<{width}}  {row.piece.size:<{size}}  {row.ipn}".rstrip() for row in members
        ]
        blocks.append("\n".join([heading, *lines]))
    return "\n\n".join(blocks) + "\n"


def cut_list_csv(rows: Sequence[CutRow]) -> str:
    """The cut list as CSV: part, stock, material, length_mm, width_mm (empty: cut to length), count, ipn."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["part", "stock", "material", "length_mm", "width_mm", "count", "ipn"])
    for row in rows:
        width = "" if row.piece.width_mm is None else f"{row.piece.width_mm:g}"
        length = f"{row.piece.length_mm:g}"
        writer.writerow([row.part, row.piece.stock, row.piece.material, length, width, row.count, row.ipn])
    return buffer.getvalue()


def write_cut_list(rows: Sequence[CutRow], out_dir: Path, name: str) -> list[Path]:
    """Write ``<name>.csv`` and ``<name>.txt`` into ``out_dir``; returns the paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    table, text = out_dir / f"{name}.csv", out_dir / f"{name}.txt"
    table.write_text(cut_list_csv(rows))
    text.write_text(cut_list_text(rows))
    return [table, text]
