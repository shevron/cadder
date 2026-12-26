"""The bars of one stock: pieces packed by :mod:`cadder.cutplan.bars` (or :mod:`cadder.cutplan.interlock`),
then laid out with their cuts as :class:`~cadder.cutplan.model.Bar`."""

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from cadder.cutlist import CutRow
from cadder.cutplan.bars import UNIT, fill_on_hand, pack, units
from cadder.cutplan.interlock import pack as interlock_pack
from cadder.cutplan.inventory import Leftover, used_once
from cadder.cutplan.model import Bar, Cut, GroupPlan, Placement, PlanOptions, Sheet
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
    stock: str,
    material: str,
    spec: BarSpec,
    by_label: Mapping[int, CutRow],
    options: PlanOptions,
    leftovers: Sequence[Leftover] = (),
) -> GroupPlan | str:
    """The bars of one stock, or what is wrong with it. Bars on hand are filled first (they cost
    nothing); what does not fit them is packed into bars to buy."""
    pieces_of = [row.piece for row in by_label.values()]
    angles = [m.angle_deg for piece in pieces_of for m in (piece.start_miter, piece.end_miter)]
    kerf, trim = math.ceil(kerf_at(spec.kerf_mm, angles) * UNIT), units(spec.trim_mm)
    pieces = [(label, units(row.piece.length_mm)) for label, row in by_label.items() for _ in range(row.count)]
    longest_usable = max(units(size.length_mm) - 2 * trim for size in spec.lengths)
    too_long = sorted({label for label, length in pieces if length > longest_usable})
    if too_long:
        names = ", ".join(f"{by_label[label].part} ({by_label[label].piece.length_mm:g} mm)" for label in too_long)
        return f"{names} longer than the longest bar ({longest_usable / UNIT:g} mm usable)"
    on_hand: list[tuple[BarLength, Leftover | None]] = [
        (size, None) for size in spec.lengths for _ in range(size.on_hand)
    ]
    on_hand += [(BarLength(item.length_mm), item) for item in leftovers for _ in range(item.count)]
    on_hand.sort(key=lambda pair: pair[0].length_mm)
    filled, left_over = fill_on_hand(
        [length + kerf for _, length in pieces], [units(size.length_mm) - 2 * trim + kerf for size, _ in on_hand]
    )
    built = [
        _build_bar(size, _plain_entries([pieces[i] for i in indices], by_label), spec, kerf, trim, from_stock=True)
        for (size, _), indices in zip(on_hand, filled, strict=True)
        if indices
    ]
    used = used_once(
        [item for (_, item), indices in zip(on_hand, filled, strict=True) if indices and item is not None]
    )
    rest = [pieces[i] for i in left_over]
    interlock = spec.interlock and any(piece.start_miter.mitered or piece.end_miter.mitered for piece in pieces_of)
    best: list[tuple[BarLength, list[_Entry]]] = []
    best_key: tuple[float, int, float] | None = None
    for candidate in sorted(spec.lengths, key=lambda size: size.length_mm):
        capacity = units(candidate.length_mm) - 2 * trim
        if not rest or capacity < max(length for _, length in rest):
            continue
        if interlock:
            chains = interlock_pack(
                [
                    (length, by_label[label].piece.start_miter, by_label[label].piece.end_miter)
                    for label, length in rest
                ],
                capacity,
                kerf,
                options.effort,
                options.seed,
            )
            groups = [_oriented(chain, rest, by_label) for chain in chains]
        else:
            bins = pack([length + kerf for _, length in rest], capacity + kerf, options.effort, options.seed)
            groups = [_plain_entries([rest[i] for i in indices], by_label) for indices in bins]
        bars = [(_smallest_holding(spec, entries, kerf, trim, interlock), entries) for entries in groups]
        key = _bar_cost_key(spec, bars)
        if best_key is None or key < best_key:
            best, best_key = bars, key
    built += [_build_bar(size, entries, spec, kerf, trim, interlock=interlock) for size, entries in best]
    return GroupPlan(stock, material, spec, _collapse_bars(built), used)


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
) -> Bar:
    """A bar with its pieces in order: where each starts, and the cuts to make them."""
    usable = units(size.length_mm) - 2 * trim
    starts, joined, total = _layout(entries, kerf, interlock)
    placements: list[Placement] = []
    cuts: list[Cut] = []

    def cut(at: int, angle: float, shared: bool = False) -> None:
        cuts.append(Cut(len(cuts) + 1, (trim + at) / UNIT, angle, shared))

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
            cut(starts[index], entry.start.angle_deg)
        end_at = starts[index] + entry.length
        if not last or total < usable or entry.end.mitered:
            cut(end_at, entry.end.angle_deg, not last and joined[index + 1])
    leftover = usable - total
    position = total + (min(kerf, leftover) if leftover > 0 else 0)
    offcut = max(0, usable - position)
    return Bar(
        size,
        trim / UNIT,
        kerf / UNIT,
        tuple(placements),
        tuple(cuts),
        offcut / UNIT,
        offcut / UNIT > spec.min_offcut_mm,
        from_stock,
    )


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
