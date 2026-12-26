"""What is asked of a cut plan, as data: the assembly, which of its parts, and how to cut.

A :class:`CutRequest` is the one input of :func:`cadder.cutplan.service.plan_request`: the command
line makes it from its options, an agent or a web page from JSON (:meth:`CutRequest.from_json`)::

    {"assembly": "cabinet", "parts": [{"part": "CUST-SHT-SHELF", "count": 2}], "kerf_mm": 3.2}

Only ``assembly`` is required. A field that is not known, or a value that can't be right, is a
:class:`RequestError`.
"""

import difflib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from enum import StrEnum
from typing import Any

from cadder.cutplan.inventory import Leftover


class RequestError(ValueError):
    """A cut plan request that can't be right: an unknown field or part, a count of 0."""


def closest(name: str, known: Iterable[str]) -> str:
    """The end of an error about an unknown ``name``: the known names most like it, or all of them."""
    names = sorted({str(item) for item in known})
    alike = difflib.get_close_matches(name, names, cutoff=0.5)
    return f"did you mean {' or '.join(map(repr, alike))}?" if alike else f"there are: {', '.join(names) or 'none'}"


class Layout(StrEnum):
    """How the pieces may lie on a sheet."""

    FREE = "free"  #: any cuts through the whole piece of sheet they divide
    RIP_FIRST = "rip-first"  #: rips over the whole sheet, then crosscuts of each strip, then trims to width
    CROSSCUT_FIRST = (
        "crosscut-first"  #: crosscuts over the whole sheet, then rips of each section, then trims to length
    )

    @classmethod
    def parse(cls, text: str) -> Layout:
        """The layout called ``text``."""
        if text not in list(cls):
            raise RequestError(f"layout {text!r}: {closest(text, cls)}")
        return cls(text)


class Order(StrEnum):
    """Which cut comes first."""

    EDGE = "edge"  #: from one edge to the other: the pieces come off one by one
    MIDDLE_OUT = "middle-out"  #: the cut nearest the middle, then the same with each half: long stock gets short soon

    @classmethod
    def parse(cls, text: str) -> Order:
        """The order called ``text``."""
        if text not in list(cls):
            raise RequestError(f"order {text!r}: {closest(text, cls)}")
        return cls(text)


@dataclass(frozen=True)
class CuttingRules:
    """How the workshop cuts. A project states its own in ``Project.cutting``; what a request states
    comes before it, and ``None`` is not stated."""

    layout: Layout | None = None  #: how sheets are cut (not stated anywhere: ``FREE``)
    #: the longest cut of a sheet that the saw can make; 0: any, also where the project has a limit.
    #: A plan breaks it only for a piece, or a ``layout``, that needs a longer cut
    max_cut_mm: float | None = None
    order: Order | None = None  #: of the cuts of sheets and bars (not stated anywhere: ``EDGE``)

    def __post_init__(self) -> None:
        if self.max_cut_mm is not None and self.max_cut_mm < 0:
            raise RequestError("max_cut_mm can't be negative")

    def over(self, other: CuttingRules) -> CuttingRules:
        """These rules, with the ones of ``other`` where these state none."""
        stated = {field.name: value for field in fields(self) if (value := getattr(self, field.name)) is not None}
        return replace(other, **stated)


@dataclass(frozen=True)
class PartCount:
    """``count`` pieces of a part (``None``: as many as the assembly has), named by its IPN or by its
    name on the cut list."""

    part: str
    count: int | None = None

    def __post_init__(self) -> None:
        if not self.part:
            raise RequestError("a part needs a name or an IPN")
        if self.count is not None and self.count < 1:
            raise RequestError(f"part {self.part!r}: the count must be at least 1")

    @classmethod
    def parse(cls, text: str) -> PartCount:
        """``"CUST-SHT-SHELF=2"``, or without a count ``"CUST-SHT-SHELF"``."""
        name, separator, count = text.rpartition("=")
        if not separator:
            return cls(text.strip())
        try:
            return cls(name.strip(), int(count))
        except ValueError as error:
            if isinstance(error, RequestError):
                raise
            raise RequestError(f"part {text!r}: give it as PART or PART=COUNT, e.g. shelf=2") from None


def parse_stock(text: str, priority: int | None = None) -> Leftover:
    """Stock on hand from ``"Plywood 18 mm=900x800"`` (a sheet, its size along the grain first) or
    ``"Flat bar 30×5=1500"`` (a bar), with ``*2`` at the end for two of them."""
    stock, _, rest = text.rpartition("=")
    size, times, count = rest.partition("*")
    sides = size.lower().replace("×", "x").split("x")
    try:
        if not stock.strip() or len(sides) > 2:
            raise ValueError
        lengths = [float(side) for side in sides]
        number = int(count) if times else 1
    except ValueError:
        raise RequestError(
            f"stock {text!r}: give it as STOCK=LENGTHxWIDTH or STOCK=LENGTH, e.g. 'Plywood 18 mm=900x800*2'"
        ) from None
    return _leftover(stock.strip(), lengths[0], lengths[1] if len(lengths) == 2 else None, number, priority)


def _leftover(stock: str, length: float, width: float | None, count: int, priority: int | None) -> Leftover:
    if not all(math.isfinite(side) for side in (length, width or 0)):
        raise RequestError(f"stock {stock!r}: its size is not a number")
    try:
        return Leftover(stock, length, width, count, priority)
    except ValueError as error:
        raise RequestError(str(error)) from None


@dataclass(frozen=True, kw_only=True)
class CutRequest:
    """A cut plan to make: which pieces of ``assembly``, and how. Give ``parts`` or ``done``, not both."""

    assembly: str
    name: str | None = None  #: the plan's title and its files' name (``None``: see :attr:`title`)
    parts: tuple[PartCount, ...] = ()  #: cut only these; more than the assembly has are spares
    done: tuple[PartCount, ...] = ()  #: cut already: plan everything but these
    #: stock on hand for this plan, besides the project's inventory (which a plan doesn't take it from)
    stock: tuple[Leftover, ...] = ()
    use_inventory: bool = True  #: cut the leftovers in the project's inventory too
    buy: bool = True  #: buy what the stock on hand doesn't hold (False: list those pieces as uncut)
    cutting: CuttingRules = CuttingRules()
    kerf_mm: float | None = None  #: replaces every stock's kerf
    seed: int = 0
    effort: int = 100  #: restarts of the search
    default_bar_mm: float | None = None  #: the length of bars for stock that ``Project.stock`` does not list
    default_sheet_mm: tuple[float, float] | None = None  #: the size of sheets for such stock, in either order

    def __post_init__(self) -> None:
        if not self.assembly:
            raise RequestError("the request names no assembly")
        if self.parts and self.done:
            raise RequestError("give the parts to cut or the ones that are done, not both")
        if self.name is not None and (not self.name.strip(". ") or any(sign in self.name for sign in "/\\\0")):
            raise RequestError(f"name {self.name!r}: it names the plan's files, so it can't be a path")
        if self.kerf_mm is not None and self.kerf_mm < 0:
            raise RequestError("kerf_mm can't be negative")
        if self.effort < 0:
            raise RequestError("effort can't be negative")
        if self.default_bar_mm is not None and self.default_bar_mm <= 0:
            raise RequestError("default_bar_mm must be larger than 0")
        if self.default_sheet_mm is not None and min(self.default_sheet_mm) <= 0:
            raise RequestError("default_sheet_mm: sizes must be larger than 0")

    @property
    def partial(self) -> bool:
        """It asks for some of the assembly's parts, not for all."""
        return bool(self.parts or self.done)

    @property
    def title(self) -> str:
        """The plan's name: a plan of some parts does not take the full plan's, whose files it would replace."""
        return self.name or (f"{self.assembly}-partial" if self.partial else self.assembly)

    def to_dict(self) -> dict[str, object]:
        """The request as plain data with every field, as :meth:`from_dict` reads it."""
        return asdict(self)

    @classmethod
    def from_json(cls, text: str, assembly: str | None = None) -> CutRequest:
        """The request written as a JSON object; ``assembly``, if given, in place of the one it names."""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise RequestError(f"the request is not JSON: {error}") from None
        if assembly is not None and isinstance(data, dict):
            data["assembly"] = assembly
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: object) -> CutRequest:
        """The request in plain data (parsed JSON); ``null`` is the field's default."""
        found = _object(data, "the request", cls)
        if "assembly" not in found:
            raise RequestError("the request names no assembly")
        values: dict[str, Any] = {}
        for name, value in found.items():
            match name:
                case "assembly" | "name":
                    values[name] = _text(value, name)
                case "parts" | "done":
                    values[name] = tuple(_part_count(item, name) for item in _list(value, name))
                case "stock":
                    values[name] = tuple(_stock(item) for item in _list(value, name))
                case "use_inventory" | "buy":
                    values[name] = _flag(value, name)
                case "cutting":
                    values[name] = _cutting(value)
                case "seed" | "effort":
                    values[name] = _whole(value, name)
                case "default_sheet_mm":
                    sides = _list(value, name)
                    if len(sides) != 2:
                        raise RequestError("default_sheet_mm: give two sizes, e.g. [2440, 1220]")
                    values[name] = (_number(sides[0], name), _number(sides[1], name))
                case _:
                    values[name] = _number(value, name)
        return cls(**values)


# --- reading plain data ------------------------------------------------------------------------


def _object(value: object, what: str, kind: type) -> dict[str, object]:
    """The fields of the dataclass ``kind`` that ``value`` gives, without the ones that are null."""
    if not isinstance(value, Mapping):
        raise RequestError(f"{what} must be an object")
    known = [field.name for field in fields(kind)]
    for name in value:
        if name not in known:
            raise RequestError(f"{what} has no field {name!r}: {closest(str(name), known)}")
    return {name: item for name, item in value.items() if item is not None}


def _part_count(value: object, what: str) -> PartCount:
    found = _object(value, f"an entry of {what}", PartCount)
    if "part" not in found:
        raise RequestError(f"an entry of {what} names no part")
    count = found.get("count")
    return PartCount(_text(found["part"], "part"), None if count is None else _whole(count, "count"))


def _stock(value: object) -> Leftover:
    found = _object(value, "an entry of stock", Leftover)
    for name in ("stock", "length_mm"):
        if name not in found:
            raise RequestError(f"an entry of stock needs {name}")
    width, priority = found.get("width_mm"), found.get("priority")
    return _leftover(
        _text(found["stock"], "stock"),
        _number(found["length_mm"], "length_mm"),
        None if width is None else _number(width, "width_mm"),
        _whole(found.get("count", 1), "count"),
        None if priority is None else _whole(priority, "priority"),
    )


def _cutting(value: object) -> CuttingRules:
    found = _object(value, "cutting", CuttingRules)
    layout, max_cut, order = found.get("layout"), found.get("max_cut_mm"), found.get("order")
    return CuttingRules(
        None if layout is None else Layout.parse(_text(layout, "layout")),
        None if max_cut is None else _number(max_cut, "max_cut_mm"),
        None if order is None else Order.parse(_text(order, "order")),
    )


def _text(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise RequestError(f"{what} must be text, not {value!r}")
    return value


def _list(value: object, what: str) -> Sequence[object]:
    if not isinstance(value, list | tuple):
        raise RequestError(f"{what} must be a list")
    return value


def _flag(value: object, what: str) -> bool:
    if not isinstance(value, bool):
        raise RequestError(f"{what} must be true or false, not {value!r}")
    return value


def _whole(value: object, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise RequestError(f"{what} must be a whole number, not {value!r}")
    return value


def _number(value: object, what: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(value):
        raise RequestError(f"{what} must be a number, not {value!r}")
    return value
