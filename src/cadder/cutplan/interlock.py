"""Packing mitered bar pieces so that neighbors share their cuts.

Two pieces whose faces are parallel (:func:`cadder.miters.joint_saving`) are cut with one cut and
nest into each other's wedge: the second starts ``kerf - saving`` after the first one's end, so
their bounding boxes overlap. How much a piece takes then depends on its neighbor, so bin sizes are
not additive and :func:`pack` builds each bar piece by piece, choosing for each the orientation
(:func:`cadder.miters.orientations`) and the bar where it interlocks, then where it fits tightest.
The same inputs and seed give the same bars.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass, field

from cadder.cutplan.bars import units
from cadder.miters import NO_MITER, Miter, joint_saving, orientations

#: a piece for :func:`pack`: its length (units of 0.01 mm) and its two ends
Piece = tuple[int, Miter, Miter]
#: a piece in a bar: its index in the pieces, and which of its orientations
Slot = tuple[int, int]


@dataclass
class _Bar:
    slots: list[Slot] = field(default_factory=list)
    total: int = 0  #: from the bar's start to the end of the last piece
    end: Miter = NO_MITER  #: the last piece's end, as it lies in the bar


def pack(pieces: Sequence[Piece], capacity: int, kerf: int, effort: int = 100, seed: int = 0) -> list[list[Slot]]:
    """Bars of ``capacity`` that hold the pieces, as few as the search finds, each as the pieces in
    order with the orientation of each. Every piece must fit a bar alone."""
    if any(length > capacity for length, _, _ in pieces):
        raise ValueError("a piece is longer than a bar")
    if not pieces:
        return []
    options = [orientations(start, end) for _, start, end in pieces]
    decreasing = sorted(range(len(pieces)), key=lambda index: (-pieces[index][0], index))
    generator = random.Random(seed)
    orders = [decreasing]
    for _ in range(effort):
        order = list(decreasing)
        for _ in range(max(1, len(order) // 4)):
            first = generator.randrange(len(order))
            second = min(len(order) - 1, first + generator.randrange(1, 4))
            order[first], order[second] = order[second], order[first]
        orders.append(order)
    best: list[_Bar] | None = None
    best_key: tuple[int, int] | None = None
    for order in orders:
        bars = _fill(pieces, options, order, capacity, kerf)
        key = (len(bars), -sum(bar.total**2 for bar in bars))
        if best_key is None or key < best_key:
            best, best_key = bars, key
    assert best is not None or not pieces
    return [bar.slots for bar in best or []]


def _fill(
    pieces: Sequence[Piece],
    options: Sequence[Sequence[tuple[str, Miter, Miter]]],
    order: Sequence[int],
    capacity: int,
    kerf: int,
) -> list[_Bar]:
    """One pass: each piece, in ``order``, goes where it interlocks with the end of a bar and fits,
    else where it fits tightest, else starts a bar."""
    bars: list[_Bar] = []
    for index in order:
        length = pieces[index][0]
        best: tuple[tuple[int, int, int], int, int, int] | None = None
        for number, bar in enumerate(bars):
            for turn, (_, start, _) in enumerate(options[index]):
                saving = units(joint_saving(bar.end, start))
                total = bar.total + length + kerf - saving
                if total <= capacity:
                    score = (0 if saving > 0 else 1, capacity - total, number)
                    if best is None or score < best[0]:
                        best = (score, number, turn, total)
        if best is None:
            bars.append(_Bar([(index, 0)], length, options[index][0][2]))
            continue
        _, number, turn, total = best
        bar = bars[number]
        bar.slots.append((index, turn))
        bar.total = total
        bar.end = options[index][turn][2]
    return bars
