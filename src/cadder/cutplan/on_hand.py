"""Stock on hand as the planners take it: one entry per bar or sheet, in tiers by priority."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from cadder.cutplan.inventory import Leftover
from cadder.cutplan.model import Bar, Sheet


@dataclass(frozen=True)
class OnHand:
    """One bar or sheet in the workshop. ``listed``: it is in the inventory file, which the plan then
    takes it from; if not, it was given for this plan only."""

    stock: Leftover
    listed: bool


@dataclass(frozen=True)
class Boards:
    """What a planner makes of one stock: the boards, the stock on hand they take, and what is
    wrong (``""``: nothing), if some pieces are on no board."""

    boards: tuple[tuple[Bar | Sheet, int], ...]
    used: tuple[OnHand, ...] = ()
    problem: str = ""


def one_by_one(items: Iterable[Leftover], listed: bool) -> list[OnHand]:
    """Each bar or sheet of ``items`` on its own."""
    return [OnHand(replace(item, count=1), listed) for item in items for _ in range(item.count)]


def by_priority(items: Sequence[OnHand]) -> list[list[OnHand]]:
    """The stock in tiers: the lowest priority first, what has none last; the smallest first in a tier."""
    tiers: dict[tuple[bool, int], list[OnHand]] = {}
    for item in sorted(items, key=lambda each: (each.stock.length_mm * (each.stock.width_mm or 1), each.listed)):
        priority = item.stock.priority
        tiers.setdefault((priority is None, priority or 0), []).append(item)
    return [tiers[key] for key in sorted(tiers)]
