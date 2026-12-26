"""Leftover stock in the workshop: the offcuts of earlier jobs, and the file that records them.

``Project.stock`` says what stock is *sold* in. What is in the workshop changes with every job, so
it lives in an inventory file the plan reads and, on request, rewrites: a plan uses it before it buys,
says what it used, and lists the offcuts worth keeping, so the inventory after the job is the one
before, less what was used, plus what is kept. The file (lengths in mm; a sheet's ``length_mm`` is along its grain)::

    [[bar]]
    stock = "Square tube 20×20×2 (S235)"   # the name the cut list gives it, with its material if it has one
    length_mm = 1487.25
    count = 1

    [[sheet]]
    stock = "Plywood 18 mm (birch)"
    length_mm = 1924
    width_mm = 700
    count = 2
    priority = 1   # cut before the stock with a higher number, and before the stock with none
"""

import json
import tomllib
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

_Key = tuple[str, float, float | None, int | None]


@dataclass(frozen=True)
class Leftover:
    """``count`` leftover bars of ``length_mm``, or sheets of ``length_mm`` (along the grain) ×
    ``width_mm``, of the stock called ``stock``: any stock that is in the workshop, whole or not."""

    stock: str
    length_mm: float
    width_mm: float | None = None  #: ``None``: a bar
    count: int = 1
    #: the lowest is cut first, stock without one last (but before any is bought)
    priority: int | None = None

    def __post_init__(self) -> None:
        if not self.stock or self.length_mm <= 0 or (self.width_mm is not None and self.width_mm <= 0):
            raise ValueError(
                f"leftover {self.stock!r} {self.length_mm:g} × {self.width_mm}: sizes must be larger than 0"
            )
        if self.count < 1:
            raise ValueError(f"leftover {self.stock!r}: count must be at least 1")

    @property
    def key(self) -> _Key:
        """What makes two leftovers the same kind: stock, size and priority."""
        width = None if self.width_mm is None else round(self.width_mm, 2)
        return self.stock, round(self.length_mm, 2), width, self.priority

    @property
    def is_sheet(self) -> bool:
        """It is a sheet, not a bar."""
        return self.width_mm is not None


def merge(items: Iterable[Leftover]) -> tuple[Leftover, ...]:
    """The leftovers with equal ones added together, by stock and then the largest first."""
    counts: Counter[_Key] = Counter()
    for item in items:
        counts[item.key] += item.count
    ordered = sorted(counts, key=lambda key: (key[0], -key[1], -(key[2] or 0), key[3] is None, key[3] or 0))
    return tuple(
        Leftover(stock, length, width, counts[(stock, length, width, priority)], priority)
        for stock, length, width, priority in ordered
    )


def subtract(items: Iterable[Leftover], used: Iterable[Leftover]) -> tuple[Leftover, ...]:
    """The leftovers less those used (never below none of a kind)."""
    counts: Counter[_Key] = Counter()
    for item in items:
        counts[item.key] += item.count
    for item in used:
        counts[item.key] -= item.count
    return merge(
        Leftover(stock, length, width, count, priority)
        for (stock, length, width, priority), count in counts.items()
        if count > 0
    )


def load_inventory(path: Path) -> tuple[Leftover, ...]:
    """The leftovers in an inventory file; none if the file is not there."""
    if not path.is_file():
        return ()
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    unknown = set(data) - {"bar", "sheet"}
    if unknown:
        raise ValueError(f"{path}: unknown table {', '.join(sorted(unknown))}: use [[bar]] and [[sheet]]")
    items = []
    for kind in ("bar", "sheet"):
        for entry in data.get(kind, []):
            try:
                width = float(entry["width_mm"]) if kind == "sheet" else None
                count, priority = int(entry.get("count", 1)), entry.get("priority")
                if priority is not None and (not isinstance(priority, int) or isinstance(priority, bool)):
                    raise ValueError(f"priority {priority!r} is not a whole number")
                items.append(Leftover(str(entry["stock"]), float(entry["length_mm"]), width, count, priority))
            except KeyError as error:
                raise ValueError(f"{path}: a [[{kind}]] needs {error.args[0]}") from None
            except ValueError as error:
                raise ValueError(f"{path}: {error}") from None
    return merge(items)


def _number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def inventory_toml(items: Sequence[Leftover]) -> str:
    """The leftovers as an inventory file."""
    blocks = ["# Leftover stock in the workshop (see cadder.cutplan.inventory); lengths in mm\n"]
    for kind, wanted in (("bar", False), ("sheet", True)):
        for item in merge(items):
            if item.is_sheet != wanted:
                continue
            lines = [
                f"[[{kind}]]",
                f"stock = {json.dumps(item.stock, ensure_ascii=False)}",
                f"length_mm = {_number(item.length_mm)}",
            ]
            if item.width_mm is not None:
                lines.append(f"width_mm = {_number(item.width_mm)}")
            lines.append(f"count = {item.count}")
            if item.priority is not None:
                lines.append(f"priority = {item.priority}")
            blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)
