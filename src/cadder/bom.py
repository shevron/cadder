"""Bills of materials: the parts of an assembly (all its sub-assemblies included), how many of
each, and what they are.

One logic for every front end: :func:`bom` builds a :class:`Bom` from an assembly model, and the
CLI (``cadder bom``) and cadder studio's server render that same object (:func:`bom_text`,
:func:`bom_csv`, :meth:`Bom.to_dict`)::

    table = bom(project.top_assembly().model())
    print(bom_text(table))

Every listed part of the model (not reference geometry, :attr:`~cadder.part.PartKind.REFERENCE`)
is counted wherever it sits in the tree of sub-assemblies, equal parts as one line.
"""

import csv
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields
from pathlib import Path

from cadder.assembly.model import AssemblyModel
from cadder.part import MaterialPart, Part, PrintedPart, part_fields

#: the CSV's columns, and the keys of a line's JSON
COLUMNS = ("count", "part", "kind", "class", "material", "details", "description")

#: the fields every printed or material part has (modelling, not what it is): not details
_MODELLING = {f.name for cls in (MaterialPart, PrintedPart) for f in fields(cls)}


@dataclass(frozen=True)
class BomLine:
    """``count`` equal parts."""

    part: Part
    count: int

    @property
    def material(self) -> str:
        """The material's name; "" when the part has none (a bought part)."""
        return self.part.material.name if isinstance(self.part, MaterialPart) else ""

    @property
    def details(self) -> str:
        """What tells it from same-named parts: its class's own fields ("size 3; length 12")."""
        found = {k: v for k, v in part_fields(self.part).items() if k not in _MODELLING}
        return "; ".join(f"{k} {' × '.join(map(str, v)) if isinstance(v, tuple) else v}" for k, v in found.items())

    def cells(self) -> list[object]:
        """The values of :data:`COLUMNS`."""
        part = self.part
        return [
            self.count,
            part.name,
            part.kind.value,
            type(part).__name__,
            self.material,
            self.details,
            part.description,
        ]


@dataclass(frozen=True)
class Bom:
    """The bill of materials of the assembly at ``path`` ("": the model's own), by part name."""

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


def bom(model: AssemblyModel, path: str = "") -> Bom:
    """The bill of materials of ``model``, or of its sub-assembly at ``path``."""
    sub = model.submodel(path)
    return Bom(path.rpartition("/")[2] or sub.assembly.name, path, tuple(BomLine(p, n) for p, n in sub.bom()))


def bom_text(table: Bom) -> str:
    """The bill of materials as text: a line per part, then the totals."""
    if not table.lines:
        return "No parts.\n"
    width = max(len(line.part.name) for line in table.lines)
    lines = [
        f"{line.count:>4} × {line.part.name:<{width}}  "
        + " · ".join(filter(None, (line.part.kind.value, line.material, line.details)))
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
