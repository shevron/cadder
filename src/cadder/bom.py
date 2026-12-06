"""Bills of materials: the parts of an assembly (all its sub-assemblies included), how many of
each, and what they are.

One logic for every front end: :func:`bom` builds a :class:`Bom` from an assembly model, and the
CLI (``cadder bom``) and cadder studio's server render that same object (:func:`bom_text`,
:func:`bom_csv`, :meth:`Bom.to_dict`)::

    table = bom(project.top_assembly().model())
    print(bom_text(table))

Every listed part of the model (not reference geometry, :attr:`~cadder.part.PartKind.REFERENCE`)
is counted wherever it sits in the tree of sub-assemblies. A line is a part number (IPN,
:mod:`cadder.naming`): parts with one IPN are one line, and two different parts must not share
one (:class:`BomError`).
"""

import csv
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from cadder.assembly.model import AssemblyModel
from cadder.ledger import IpnLedger, LedgerError, managed
from cadder.naming import BomInfo
from cadder.part import MaterialPart, Part

#: the CSV's columns, and the keys of a line's JSON
COLUMNS = ("ipn", "qty", "name", "description", "kind", "material", "manufacturer", "mpn", "supplier_url")


class BomError(ValueError):
    """The parts of a bill of materials don't have unique part numbers."""


@dataclass(frozen=True)
class BomLine:
    """``count`` parts with one IPN; ``part`` is the first of them."""

    part: Part
    count: int
    info: BomInfo

    @property
    def material(self) -> str:
        """The material's name; "" when the part has none (a bought part)."""
        return self.part.material.name if isinstance(self.part, MaterialPart) else ""

    def cells(self) -> list[object]:
        """The values of :data:`COLUMNS`."""
        info = self.info
        return [
            info.ipn,
            self.count,
            info.name,
            info.description,
            self.part.kind.value,
            self.material,
            info.manufacturer,
            info.mpn,
            info.supplier_url,
        ]


@dataclass(frozen=True)
class Bom:
    """The bill of materials of the assembly at ``path`` ("": the model's own), by IPN."""

    assembly: str
    path: str
    lines: tuple[BomLine, ...]

    @property
    def total(self) -> int:
        """How many parts in all."""
        return sum(line.count for line in self.lines)

    def to_dict(self, part_id: Callable[[Part], str] | None = None) -> dict[str, object]:
        """JSON-ready data; ``part_id`` adds each line's part id (``id``)."""
        lines = []
        for line in self.lines:
            data = dict(zip(COLUMNS, line.cells(), strict=True))
            if part_id is not None:
                data["id"] = part_id(line.part)
            lines.append(data)
        return {
            "assembly": self.assembly,
            "path": self.path,
            "columns": list(COLUMNS),
            "lines": lines,
            "total": self.total,
        }


def bom(model: AssemblyModel, path: str = "", ledger: IpnLedger | None = None) -> Bom:
    """The bill of materials of ``model``, or of its sub-assembly at ``path``. With a ``ledger``
    (:mod:`cadder.ledger`) the project's own parts have its numbers, not their names'."""
    sub = model.submodel(path)
    return Bom(path.rpartition("/")[2] or sub.assembly.name, path, tuple(_lines(sub.bom(), ledger)))


def _lines(parts: Sequence[tuple[Part, int]], ledger: IpnLedger | None = None) -> list[BomLine]:
    """One line per IPN, in IPN order. Parts with one IPN and one name are the same purchase (a
    belt cut to 768.8 and one cut to 768.4 mm are both "L769"); with different names they are
    a clash, and so is one name under two IPNs: both are errors."""
    found: dict[str, tuple[Part, BomInfo, int]] = {}
    names: dict[str, str] = {}
    for part, count in parts:
        info = part.bom_entry()
        if ledger is not None and managed(part):
            try:
                info = replace(info, ipn=ledger.ipn(part))
            except LedgerError as error:
                raise BomError(str(error)) from None
        if info.ipn in found:
            first, known, total = found[info.ipn]
            if (known.name, known.description) != (info.name, info.description):
                raise BomError(f"IPN {info.ipn} is two different parts: {first.name!r} and {part.name!r}")
            found[info.ipn] = (first, known, total + count)
        else:
            found[info.ipn] = (part, info, count)
        if names.setdefault(info.name, info.ipn) != info.ipn:
            raise BomError(f"{info.name!r} has two IPNs: {names[info.name]} and {info.ipn}")
    return [BomLine(part, count, info) for _, (part, info, count) in sorted(found.items())]


def bom_text(table: Bom) -> str:
    """The bill of materials as text: a line per part, then the totals."""
    if not table.lines:
        return "No parts.\n"
    width = max(len(line.info.name) for line in table.lines)
    ipn_width = max(len(line.info.ipn) for line in table.lines)
    lines = [
        f"{line.count:>4} × {line.info.ipn:<{ipn_width}}  {line.info.name:<{width}}  "
        + " · ".join(filter(None, (line.part.kind.value, line.material)))
        for line in table.lines
    ]
    return "\n".join([*lines, "", f"{len(table.lines)} distinct parts, {table.total} in all"]) + "\n"


def bom_csv(table: Bom) -> str:
    """The bill of materials as CSV (:data:`COLUMNS`)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(line.cells() for line in table.lines)
    return buffer.getvalue()


def write_bom(table: Bom, out_dir: Path, name: str, suffixes: Sequence[str]) -> list[Path]:
    """Write ``<name>.csv`` and/or ``<name>.txt`` (``suffixes``) into ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    texts = {"csv": bom_csv, "txt": bom_text}
    paths = []
    for suffix in suffixes:
        paths.append(out_dir / f"{name}.{suffix}")
        paths[-1].write_text(texts[suffix](table))
    return paths
