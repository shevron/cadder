"""Leftover stock in the workshop: the offcuts of earlier jobs, and the file that records them.

``Project.stock`` says what stock is *sold* in (and ``on_hand`` there, a few bars or sheets that stay
as they are). Leftovers change with every job, so they live in an inventory file the plan reads and,
on request, rewrites: a plan uses them before it buys, says which it used, and lists the offcuts
worth keeping, so the inventory after the job is the one before, less what was used, plus what is
kept. The file (lengths in mm; a sheet's ``length_mm`` is along its grain)::

    [[bar]]
    stock = "Square tube 20×20×2 (S235)"   # the name the cut list gives it, with its material if it has one
    length_mm = 1487.25
    count = 1

    [[sheet]]
    stock = "Plywood 18 mm (birch)"
    length_mm = 1924
    width_mm = 700
    count = 2
"""

import json
import tomllib
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path


@dataclass(frozen=True)
class Leftover:
    """``count`` leftover bars of ``length_mm``, or sheets of ``length_mm`` (along the grain) ×
    ``width_mm``, of the stock called ``stock``."""

    stock: str
    length_mm: float
    width_mm: float | None = None  #: ``None``: a bar
    count: int = 1

    def __post_init__(self) -> None:
        if not self.stock or self.length_mm <= 0 or (self.width_mm is not None and self.width_mm <= 0):
            raise ValueError(
                f"leftover {self.stock!r} {self.length_mm:g} × {self.width_mm}: sizes must be larger than 0"
            )
        if self.count < 1:
            raise ValueError(f"leftover {self.stock!r}: count must be at least 1")

    @property
    def key(self) -> tuple[str, float, float | None]:
        """What makes two leftovers the same kind: stock and size."""
        return self.stock, round(self.length_mm, 2), None if self.width_mm is None else round(self.width_mm, 2)

    @property
    def is_sheet(self) -> bool:
        """It is a sheet, not a bar."""
        return self.width_mm is not None


def merge(items: Iterable[Leftover]) -> tuple[Leftover, ...]:
    """The leftovers with equal ones added together, by stock and then the largest first."""
    counts: Counter[tuple[str, float, float | None]] = Counter()
    for item in items:
        counts[item.key] += item.count
    ordered = sorted(counts, key=lambda key: (key[0], -key[1], -(key[2] or 0)))
    return tuple(Leftover(stock, length, width, counts[(stock, length, width)]) for stock, length, width in ordered)


def subtract(items: Iterable[Leftover], used: Iterable[Leftover]) -> tuple[Leftover, ...]:
    """The leftovers less those used (never below none of a kind)."""
    counts: Counter[tuple[str, float, float | None]] = Counter()
    for item in items:
        counts[item.key] += item.count
    for item in used:
        counts[item.key] -= item.count
    return merge(Leftover(*key, count) for key, count in counts.items() if count > 0)


def used_once(items: Sequence[Leftover]) -> tuple[Leftover, ...]:
    """The leftovers taken, given once for every one taken, as inventory entries that add up."""
    return merge(replace(item, count=1) for item in items)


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
                items.append(
                    Leftover(str(entry["stock"]), float(entry["length_mm"]), width, int(entry.get("count", 1)))
                )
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
            blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)
