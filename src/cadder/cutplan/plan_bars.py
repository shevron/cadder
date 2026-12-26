"""The bars of one stock: pieces packed by :mod:`cadder.cutplan.bars` (or :mod:`cadder.cutplan.interlock`),
then laid out with their cuts as :class:`~cadder.cutplan.model.Bar`."""

import math
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from cadder.cutlist import CutRow
from cadder.cutplan.bars import UNIT, fill_on_hand, pack, units
from cadder.cutplan.interlock import pack as interlock_pack
from cadder.cutplan.model import Bar, Cut, Placement, PlanOptions, Sheet
from cadder.cutplan.on_hand import Boards, OnHand, by_priority
from cadder.cutplan.request import Order
from cadder.cutplan.spec import BarLength, BarSpec
from cadder.miters import Miter, joint_saving, kerf_at, orientations


@dataclass(frozen=True)
class _Entry:
    """A piece in a bar: its length (units of 0.01 mm), its ends as it lies there, and how it was turned."""

    label: int
    part: str
    length: int
    start: Miter
    end: Miter
    orientation: str = ""


def _plain_entries(labels_and_lengths: Sequence[tuple[int, int]], by_label: Mapping[int, CutRow]) -> list[_Entry]:
    """Pieces as modeled, longest first."""
    ordered = sorted(labels_and_lengths, key=lambda piece: (-piece[1], piece[0]))
    return [
        _Entry(label, by_label[label].part, length, by_label[label].piece.start_miter, by_label[label].piece.end_miter)
        for label, length in ordered
    ]


def _layout(entries: Sequence[_Entry], kerf: int, interlock: bool) -> tuple[list[int], list[bool], int]:
    """Where each piece starts (from the start of the bar), whether it shares its cut with the piece
    before (only if ``interlock`` and their faces are parallel), and where the last one ends."""
    starts: list[int] = []
    joined: list[bool] = []
    position = 0
    for index, entry in enumerate(entries):
        saving = units(joint_saving(entries[index - 1].end, entry.start)) if interlock and index else 0
        if index:
            position += kerf - saving
        starts.append(position)
        joined.append(saving > 0)
        position += entry.length
    return starts, joined, position


def plan_bars(
    spec: BarSpec,
    for_sale: Sequence[BarLength],
    by_label: Mapping[int, CutRow],
    options: PlanOptions,
    on_hand: Sequence[OnHand] = (),
) -> Boards:
    """The bars of one stock: the ones ``on_hand`` are filled first, by priority, and what is left is
    packed into bars ``for_sale``. Of the ways to fill the bars on hand, the one that leaves the least
    uncut, then the least to buy, then the most cut from the first priority wins."""
    pieces_of = [row.piece for row in by_label.values()]
    angles = [m.angle_deg for piece in pieces_of for m in (piece.start_miter, piece.end_miter)]
    kerf, trim = math.ceil(kerf_at(spec.kerf_mm, angles) * UNIT), units(spec.trim_mm)
    pieces = [(label, units(row.piece.length_mm)) for label, row in by_label.items() for _ in range(row.count)]
    longest = max((units(size.length_mm) - 2 * trim for size in for_sale), default=0)
    tiers = by_priority(on_hand)
    ready = [item for tier in tiers for item in tier]
    ways = fill_on_hand(
        [length + kerf for _, length in pieces],
        [[units(item.stock.length_mm) - 2 * trim + kerf for item in tier] for tier in tiers],
        longest + kerf if for_sale else 0,
    )
    interlock = spec.interlock and any(piece.start_miter.mitered or piece.end_miter.mitered for piece in pieces_of)
    best: tuple[_FilledBars, list[int], list[tuple[BarLength, list[_Entry]]]] | None = None
    best_key: tuple[object, ...] | None = None
    for filled, left_over in ways:
        uncut = [index for index in left_over if pieces[index][1] > longest or not for_sale]
        rest = [pieces[index] for index in left_over if index not in set(uncut)]
        bought = _buy(spec, for_sale, rest, by_label, options, kerf, trim, interlock)
        cut = [sum(pieces[index][1] for index in indices) for indices in filled]
        used = [item.stock.length_mm for item, indices in zip(ready, filled, strict=True) if indices]
        key = (
            sum(pieces[index][1] for index in uncut),
            _bar_cost_key(spec, bought)[0],
            tuple(-total for total in _by_tier(cut, tiers)),
            len(used) + len(bought),
            sum(used),
        )
        if best_key is None or key < best_key:
            best, best_key = (filled, uncut, bought), key
    assert best is not None
    filled, uncut, bought = best
    middle_out = options.cutting.order is Order.MIDDLE_OUT
    built = [
        _build_bar(
            BarLength(item.stock.length_mm),
            _plain_entries([pieces[index] for index in indices], by_label),
            spec,
            kerf,
            trim,
            from_stock=True,
            middle_out=middle_out,
        )
        for item, indices in zip(ready, filled, strict=True)
        if indices
    ]
    built += [
        _build_bar(size, entries, spec, kerf, trim, interlock=interlock, middle_out=middle_out)
        for size, entries in bought
    ]
    problem = ""
    if uncut and for_sale:
        rows = [by_label[label] for label in sorted({pieces[index][0] for index in uncut})]
        names = ", ".join(f"{row.part} ({row.piece.length_mm:g} mm)" for row in rows)
        problem = f"{names} longer than the longest bar ({longest / UNIT:g} mm usable)"
    used_up = tuple(item for item, indices in zip(ready, filled, strict=True) if indices)
    return Boards(_collapse_bars(built), used_up, problem)


_FilledBars = list[list[int]]


def _by_tier(amounts: Sequence[int], tiers: Sequence[Sequence[OnHand]]) -> list[int]:
    """The ``amounts`` of all bars on hand, added up for each tier."""
    left = iter(amounts)
    return [sum(next(left) for _ in tier) for tier in tiers]


def _buy(
    spec: BarSpec,
    for_sale: Sequence[BarLength],
    pieces: Sequence[tuple[int, int]],
    by_label: Mapping[int, CutRow],
    options: PlanOptions,
    kerf: int,
    trim: int,
    interlock: bool,
) -> list[tuple[BarLength, list[_Entry]]]:
    """The cheapest bars found that hold the ``pieces`` (label and length), and what is cut from each."""
    best: list[tuple[BarLength, list[_Entry]]] = []
    best_key: tuple[float, int, float] | None = None
    for candidate in sorted(for_sale, key=lambda size: size.length_mm):
        capacity = units(candidate.length_mm) - 2 * trim
        if not pieces or capacity < max(length for _, length in pieces):
            continue
        if interlock:
            chains = interlock_pack(
                [
                    (length, by_label[label].piece.start_miter, by_label[label].piece.end_miter)
                    for label, length in pieces
                ],
                capacity,
                kerf,
                options.effort,
                options.seed,
            )
            groups = [_oriented(chain, pieces, by_label) for chain in chains]
        else:
            bins = pack([length + kerf for _, length in pieces], capacity + kerf, options.effort, options.seed)
            groups = [_plain_entries([pieces[index] for index in indices], by_label) for indices in bins]
        bars = [(_smallest_holding(spec, entries, kerf, trim, interlock), entries) for entries in groups]
        key = _bar_cost_key(spec, bars)
        if best_key is None or key < best_key:
            best, best_key = bars, key
    return best


def _oriented(
    chain: Sequence[tuple[int, int]], rest: Sequence[tuple[int, int]], by_label: Mapping[int, CutRow]
) -> list[_Entry]:
    """The pieces of a chain from the interlocking packer, each turned as it says."""
    entries = []
    for index, turn in chain:
        label, length = rest[index]
        piece = by_label[label].piece
        name, start, end = orientations(piece.start_miter, piece.end_miter)[turn]
        entries.append(_Entry(label, by_label[label].part, length, start, end, name))
    return entries


def _smallest_holding(spec: BarSpec, entries: Sequence[_Entry], kerf: int, trim: int, interlock: bool) -> BarLength:
    """The cheapest bar (the shortest if there are no prices) that holds the pieces."""
    needed = _layout(entries, kerf, interlock)[2] + 2 * trim
    holding = [size for size in spec.lengths if units(size.length_mm) >= needed]
    return min(holding, key=lambda size: _bar_price(spec, size))


def _bar_price(spec: BarSpec, size: BarLength) -> float:
    """What a bar costs: its price, or its length if some bar has none (so the plan then goes by
    the length bought)."""
    if size.price is not None and all(other.price is not None for other in spec.lengths):
        return size.price
    return size.length_mm


def _bar_cost_key(spec: BarSpec, bars: Sequence[tuple[BarLength, list[_Entry]]]) -> tuple[float, int, float]:
    """Smaller is better: the cost, then the number of bars, then the length bought."""
    return sum(_bar_price(spec, size) for size, _ in bars), len(bars), sum(size.length_mm for size, _ in bars)


def _build_bar(
    size: BarLength,
    entries: Sequence[_Entry],
    spec: BarSpec,
    kerf: int,
    trim: int,
    from_stock: bool = False,
    interlock: bool = False,
    middle_out: bool = False,
) -> Bar:
    """A bar with its pieces in order: where each starts, and the cuts to make them."""
    usable = units(size.length_mm) - 2 * trim
    starts, joined, total = _layout(entries, kerf, interlock)
    placements: list[Placement] = []
    marks: list[_Mark] = []
    for index, entry in enumerate(entries):
        last = index == len(entries) - 1
        placements.append(
            Placement(
                entry.label,
                entry.part,
                (trim + starts[index]) / UNIT,
                entry.length / UNIT,
                entry.start,
                entry.end,
                joined[index],
                entry.orientation,
            )
        )
        # a square end after a square end is one cut, made at the end of the piece before; a mitered
        # end needs a cut of its own at its own angle (at the long point), also at an end of the bar,
        # unless the next piece shares it
        if entry.start.mitered and not joined[index]:
            marks.append(_Mark(starts[index], entry.start.angle_deg, False, starts[index] - kerf, starts[index]))
        end_at = starts[index] + entry.length
        if not last or total < usable or entry.end.mitered:
            shared = not last and joined[index + 1]
            marks.append(
                _Mark(end_at, entry.end.angle_deg, shared, end_at, starts[index + 1] if shared else end_at + kerf)
            )
    leftover = usable - total
    position = total + (min(kerf, leftover) if leftover > 0 else 0)
    offcut = max(0, usable - position)
    return Bar(
        size,
        trim / UNIT,
        kerf / UNIT,
        tuple(placements),
        _in_order(marks, usable, trim, middle_out),
        offcut / UNIT,
        offcut / UNIT > spec.min_offcut_mm,
        from_stock,
    )


@dataclass(frozen=True)
class _Mark:
    """A cut to make (units, from the start of the usable bar): where the part of the bar before it
    then ends, and where the one after it starts."""

    at: int
    angle: float
    shared: bool
    before_ends: int
    after_starts: int


def _in_order(marks: Sequence[_Mark], usable: int, trim: int, middle_out: bool) -> tuple[Cut, ...]:
    """The cuts in the order to make them: from the left end, or ``middle_out`` the one nearest the
    middle of the bar, then the same in each half."""
    cuts: list[Cut] = []
    queue = deque([(0, usable, list(marks))])
    while queue:
        start, end, inside = queue.popleft()
        if not inside:
            continue
        distances = [abs(2 * mark.at - start - end) for mark in inside]
        chosen = distances.index(min(distances)) if middle_out else 0
        mark = inside[chosen]
        cuts.append(
            Cut(
                len(cuts) + 1,
                (trim + mark.at) / UNIT,
                mark.angle,
                mark.shared,
                (trim + start) / UNIT,
                (end - start) / UNIT,
            )
        )
        queue.append((start, mark.before_ends, inside[:chosen]))
        queue.append((mark.after_starts, end, inside[chosen + 1 :]))
    return tuple(cuts)


_BarKey = tuple[bool, float, tuple[tuple[int, str], ...]]


def _collapse_bars(bars: Sequence[Bar]) -> tuple[tuple[Bar | Sheet, int], ...]:
    """Identical bars (the same length, the same pieces in the same order and turned the same way) as
    one with a count."""
    counts: Counter[_BarKey] = Counter()
    first: dict[_BarKey, Bar] = {}
    for bar in bars:
        key = (bar.from_stock, bar.size.length_mm, tuple((p.label, p.orientation) for p in bar.placements))
        counts[key] += 1
        first.setdefault(key, bar)
    keys = sorted(counts, key=lambda key: (not key[0], -key[1], key[2]))  # from stock first
    return tuple((first[key], counts[key]) for key in keys)
