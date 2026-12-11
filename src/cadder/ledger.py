"""The IPN ledger: sequential part numbers for a project's own parts, kept in a committed file.

By default a custom part's IPN is its registry name (``CUST-PRN-X-MOTOR-MOUNT``, C13), which needs
no upkeep but changes when the part is renamed. A project that wants opaque numbers
(``CUST-PRN-0007``) names a ledger file (``Project(ipn_ledger="ipn.toml")``)::

    # IPNs of the project's custom parts: `cadder ipn --sync` adds new parts. A number is never reused.
    [parts]
    x_motor_mount = "CUST-PRN-0001"

    [retired]
    old_mount = "CUST-PRN-0002"

``cadder ipn --sync`` gives every registered part the ledger manages the next number of its kind
(the prefix: printed, cut or sheet) and moves the entries of parts that are no longer registered
to ``[retired]``, so their numbers stay taken. To rename a part and keep its number, rename its
key in ``[parts]`` by hand. ``cadder check`` and the bill of materials fail while a managed part
has no entry. A part that states its own IPN (``bom=BomInfo(ipn=...)``) is not managed.
"""

import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from cadder.naming import CUST
from cadder.part import Part

_HEADER = (
    "# IPNs of the project's custom parts: `cadder ipn --sync` adds new parts (never edit a number).\n"
    "# To rename a part and keep its number, rename its key in [parts] by hand. Numbers are never reused.\n"
)


def managed(part: Part) -> bool:
    """The ledger numbers this part: the project makes it and it doesn't state an IPN of its own."""
    return part.kind.made and not part.bom.ipn and part.ipn_prefix().startswith(f"{CUST}-")


@dataclass(frozen=True)
class IpnLedger:
    """The numbers of a project's custom parts, by part name (:attr:`parts`; :attr:`retired` are the
    numbers of parts that are gone).

    A value: the two mappings are the ledger, :meth:`synced` returns a new one, and :meth:`load`
    and :meth:`write` only convert it from and to its file."""

    parts: Mapping[str, str] = field(default_factory=dict)
    retired: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> IpnLedger:
        """The ledger in ``path`` (empty when there is no such file yet)."""
        if not path.is_file():
            return cls()
        with path.open("rb") as f:
            data = tomllib.load(f)
        return cls(dict(data.get("parts", {})), dict(data.get("retired", {})))

    def ipn(self, part: Part) -> str:
        """The number of a managed ``part``, or an error that says how to get one."""
        try:
            return self.parts[part.name]
        except KeyError:
            raise LedgerError(f"part {part.name} has no IPN in the ledger: run `cadder ipn --sync`") from None

    def problems(self, parts: Iterable[Part]) -> list[str]:
        """What is wrong with the ledger for these registered parts: a missing entry, a number
        two parts share."""
        found = [
            f"part {p.name} has no IPN in the ledger: run `cadder ipn --sync`"
            for p in parts
            if managed(p) and p.name not in self.parts
        ]
        numbers: dict[str, str] = {}
        for name, number in {**self.retired, **self.parts}.items():
            if numbers.setdefault(number, name) != name:
                found.append(f"IPN {number} is both {numbers[number]} and {name}")
        return found

    def synced(self, parts: Iterable[Part]) -> IpnLedger:
        """This ledger with an entry for every managed part among ``parts`` and the entries of
        parts that are no longer there retired."""
        wanted = {p.name: p for p in parts if managed(p)}
        kept = {name: number for name, number in self.parts.items() if name in wanted}
        retired = {**self.retired, **{n: v for n, v in self.parts.items() if n not in wanted}}
        taken = [*kept.values(), *retired.values()]
        for name, part in wanted.items():
            if name not in kept:
                kept[name] = _next(part.ipn_prefix(), taken)
                taken.append(kept[name])
        return IpnLedger(kept, retired)

    def text(self) -> str:
        """The ledger as the file's text."""
        lines = [_HEADER, "[parts]"]
        lines += [f'{_key(name)} = "{number}"' for name, number in sorted(self.parts.items(), key=_by_number)]
        if self.retired:
            lines += ["", "[retired]"]
            lines += [f'{_key(name)} = "{number}"' for name, number in sorted(self.retired.items(), key=_by_number)]
        return "\n".join(lines) + "\n"

    def write(self, path: Path) -> None:
        """Write the ledger to ``path``."""
        path.write_text(self.text())


class LedgerError(ValueError):
    """A managed part has no number in the ledger."""


def _next(prefix: str, taken: Iterable[str]) -> str:
    """``prefix`` and the next free four-digit number of it (``CUST-PRN-0007``)."""
    used = [int(m.group(1)) for n in taken if (m := re.fullmatch(re.escape(prefix) + r"-(\d+)", n))]
    return f"{prefix}-{max(used, default=0) + 1:04d}"


def _by_number(item: tuple[str, str]) -> tuple[str, str]:
    name, number = item
    prefix, _, digits = number.rpartition("-")
    return prefix, digits.zfill(8) + name


def _key(name: str) -> str:
    """A TOML key: bare when it can be, quoted otherwise."""
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else '"' + name.replace('"', '\\"') + '"'
