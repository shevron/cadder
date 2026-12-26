"""One-dimensional packing: pieces cut from bars, with the saw's kerf.

Lengths are whole units of 0.01 mm (:func:`units`), so no comparison needs a tolerance. A piece
takes its length plus one kerf, and a bar holds its usable length plus one kerf (the last cut of a
bar that is used up exactly does not exist), which is the same as "pieces plus the kerfs between
them fit the usable length".

:func:`pack` puts pieces of ``sizes`` into bins of ``capacity``: exactly (branch and bound) for a
few pieces, otherwise the better of first-fit and best-fit decreasing and seeded restarts of
them, each improved by moves and swaps that gather the free space into few bins. The same inputs
and seed give the same bins.
"""

import math
import random
from collections.abc import Sequence

#: whole units per mm
UNIT = 100
#: up to this many pieces the number of bins is proved optimal
EXACT_LIMIT = 12

Bins = list[list[int]]  #: per bin, the indices of its pieces in ``sizes``


def units(length_mm: float) -> int:
    """A length in whole units of 0.01 mm."""
    return round(length_mm * UNIT)


def pack(sizes: Sequence[int], capacity: int, effort: int = 100, seed: int = 0) -> Bins:
    """Bins of ``capacity`` that hold every piece of ``sizes``, as few as the search finds; their
    pieces by index. ``effort`` is the number of seeded restarts (not a time: the result must not
    depend on the machine). Each piece must fit a bin."""
    if any(size > capacity for size in sizes):
        raise ValueError("a piece is larger than a bin")
    if not sizes:
        return []
    if len(sizes) <= EXACT_LIMIT:
        return _exact(sizes, capacity)
    decreasing = sorted(range(len(sizes)), key=lambda index: (-sizes[index], index))
    generator = random.Random(seed)
    best = min(
        (_improved(fit(sizes, capacity, decreasing), sizes, capacity) for fit in (_first_fit, _best_fit)),
        key=lambda bins: _quality(bins, sizes),
    )
    for _ in range(effort):
        order = list(decreasing)
        for _ in range(max(1, len(order) // 4)):  # a few swaps of nearby pieces
            first = generator.randrange(len(order))
            second = min(len(order) - 1, first + generator.randrange(1, 4))
            order[first], order[second] = order[second], order[first]
        found = _improved(_best_fit(sizes, capacity, order), sizes, capacity)
        if _quality(found, sizes) < _quality(best, sizes):
            best = found
    return [sorted(bin_, key=lambda index: (-sizes[index], index)) for bin_ in best]


def fill_on_hand(sizes: Sequence[int], tiers: Sequence[Sequence[int]], longest: int) -> list[tuple[Bins, list[int]]]:
    """Ways to put pieces of ``sizes`` into bars already there, given by their capacities in ``tiers``
    that are to be filled one after the other: each way as the bins (aligned with the capacities of
    all tiers, empty ones kept) and the indices of the pieces that are left. Pieces larger than
    ``longest``, the capacity of the longest bar on sale, go first: they fit no other.

    The first way takes no notice of the tiers and puts the largest piece first into the tightest bin,
    which leaves the least to buy more often than filling every bar does."""
    capacities = [capacity for tier in tiers for capacity in tier]
    slots, start = [], 0
    for tier in tiers:
        slots.append(list(range(start, start + len(tier))))
        start += len(tier)
    found = []
    for way in ("tightest of all", "tightest", "fullest, shortest first", "fullest, longest first"):
        bins: Bins = [[] for _ in capacities]
        room = list(capacities)
        rest = sorted(range(len(sizes)), key=lambda piece: (-sizes[piece], piece))
        kept = _put_tightest([piece for piece in rest if sizes[piece] > longest], sizes, bins, room, range(start))
        rest = kept + [piece for piece in rest if sizes[piece] <= longest]
        for tier_slots in [list(range(start))] if way == "tightest of all" else slots:
            if way.startswith("tightest"):
                rest = _put_tightest(rest, sizes, bins, room, tier_slots)
                continue
            for slot in sorted(tier_slots, key=lambda each: (room[each], each), reverse=way.endswith("longest first")):
                taken = _fullest([sizes[piece] for piece in rest], room[slot])
                bins[slot] += [rest[position] for position in taken]
                room[slot] -= sum(sizes[rest[position]] for position in taken)
                rest = [piece for position, piece in enumerate(rest) if position not in taken]
        result = (bins, sorted(rest))
        if result not in found:
            found.append(result)
    return found


def _put_tightest(
    pieces: Sequence[int], sizes: Sequence[int], bins: Bins, room: list[int], slots: Sequence[int]
) -> list[int]:
    """Put ``pieces`` in their order into the tightest of the ``slots`` that holds each; the ones left."""
    rest = []
    for piece in pieces:
        fitting = [slot for slot in slots if room[slot] >= sizes[piece]]
        if not fitting:
            rest.append(piece)
            continue
        slot = min(fitting, key=lambda candidate: (room[candidate] - sizes[piece], candidate))
        bins[slot].append(piece)
        room[slot] -= sizes[piece]
    return rest


def _fullest(sizes: Sequence[int], capacity: int) -> set[int]:
    """The positions of the pieces that fill ``capacity`` best (exactly the best sum), of the first
    pieces where there is a choice. Bit n of a number says that some of the pieces add up to n."""
    if capacity <= 0:
        return set()
    mask = (1 << (capacity + 1)) - 1
    sums = [1]
    for size in sizes:
        sums.append(sums[-1] | (sums[-1] << size) & mask)
    left = sums[-1].bit_length() - 1
    taken = set()
    for position in range(len(sizes) - 1, -1, -1):
        if not sums[position] >> left & 1:
            taken.add(position)
            left -= sizes[position]
    return taken


def _quality(bins: Bins, sizes: Sequence[int]) -> tuple[int, int]:
    """Smaller is better: fewer bins, then more of the free space gathered in one (the sum of the
    squares of the loads is larger)."""
    return len(bins), -sum(sum(sizes[i] for i in bin_) ** 2 for bin_ in bins)


def _first_fit(sizes: Sequence[int], capacity: int, order: Sequence[int]) -> Bins:
    bins: Bins = []
    loads: list[int] = []
    for index in order:
        for slot, load in enumerate(loads):
            if load + sizes[index] <= capacity:
                bins[slot].append(index)
                loads[slot] += sizes[index]
                break
        else:
            bins.append([index])
            loads.append(sizes[index])
    return bins


def _best_fit(sizes: Sequence[int], capacity: int, order: Sequence[int]) -> Bins:
    bins: Bins = []
    loads: list[int] = []
    for index in order:
        fitting = [slot for slot, load in enumerate(loads) if load + sizes[index] <= capacity]
        if fitting:
            slot = max(fitting, key=lambda candidate: loads[candidate])  # the tightest fit
            bins[slot].append(index)
            loads[slot] += sizes[index]
        else:
            bins.append([index])
            loads.append(sizes[index])
    return bins


def _improved(bins: Bins, sizes: Sequence[int], capacity: int) -> Bins:
    """Move and swap pieces between bins while that makes the sum of the squares of the loads
    larger (it is bounded, so this ends); a bin that empties goes."""
    bins = [list(bin_) for bin_ in bins]
    loads = [sum(sizes[i] for i in bin_) for bin_ in bins]
    changed = True
    while changed:
        changed = False
        for first in range(len(bins)):
            for second in range(len(bins)):
                if first != second and _rebalance(bins, loads, first, second, sizes, capacity):
                    changed = True
    return [bin_ for bin_ in bins if bin_]


def _rebalance(bins: Bins, loads: list[int], first: int, second: int, sizes: Sequence[int], capacity: int) -> bool:
    """One move of a piece from bin ``first`` to ``second``, or swap of two, that gathers load in
    ``second``; True if it made one."""
    for moved in bins[first]:
        # the sum of the squares of the loads grows when the piece lands on the fuller bin
        if loads[second] + sizes[moved] <= capacity and loads[second] + sizes[moved] > loads[first]:
            bins[first].remove(moved)
            bins[second].append(moved)
            loads[first] -= sizes[moved]
            loads[second] += sizes[moved]
            return True
    for out in bins[first]:
        for into in bins[second]:
            change = sizes[into] - sizes[out]  # `first` gets `into`, `second` gets `out`
            # `second` gets heavier, and `first` stays the lighter: the squares' sum grows
            if change < 0 and loads[second] - change <= capacity and loads[first] + change < loads[second]:
                bins[first].remove(out)
                bins[second].remove(into)
                bins[first].append(into)
                bins[second].append(out)
                loads[first] += change
                loads[second] -= change
                return True
    return False


def _exact(sizes: Sequence[int], capacity: int) -> Bins:
    """The fewest bins, by branch and bound over the pieces from the largest."""
    order = sorted(range(len(sizes)), key=lambda index: (-sizes[index], index))
    best = _first_fit(sizes, capacity, order)
    lower = math.ceil(sum(sizes) / capacity)
    bins: Bins = []
    loads: list[int] = []

    def place(position: int) -> None:
        nonlocal best
        if len(best) == lower or len(bins) >= len(best):
            return
        if position == len(order):
            best = [list(bin_) for bin_ in bins]
            return
        index = order[position]
        seen: set[int] = set()  # bins with the same load are the same choice
        for slot in range(len(bins)):
            if loads[slot] + sizes[index] <= capacity and loads[slot] not in seen:
                seen.add(loads[slot])
                bins[slot].append(index)
                loads[slot] += sizes[index]
                place(position + 1)
                bins[slot].pop()
                loads[slot] -= sizes[index]
        if len(bins) + 1 < len(best):
            bins.append([index])
            loads.append(sizes[index])
            place(position + 1)
            bins.pop()
            loads.pop()

    place(0)
    return best
