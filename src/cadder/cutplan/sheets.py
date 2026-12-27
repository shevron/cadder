"""Two-dimensional packing: rectangles cut from sheets by guillotine cuts.

Lengths are whole units of 0.01 mm (:func:`cadder.cutplan.bars.units`). The kerf is built in the
usual exact way: every piece, and the sheet's usable area, is made larger by one kerf, so that
the pieces tile the sheet with no gap and the kerf of a cut is the strip at the end of the piece
before it. (A piece's real size is its box minus a kerf; the sheet's edge needs no cut there.)

:func:`pack_sheets` packs boxes into as few sheets as its search finds, by free-rectangle
guillotine placement: where a piece goes, and which way the free space is split after it, are
tried in all combinations and in seeded random ones. Every split is a full-length cut, so the
result can be cut on a table saw or a panel saw; :func:`cut_tree` reads those cuts back from the
placements, in the order to make them: a piece that is cut off is cut up before the next cut of the
rest, and of cuts that are as good, the ones along the sheet's length (rips) come before the crosscuts.
"""

import random
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

Rect = tuple[int, int, int, int]  #: x, y, width (along x), height (along y)
Item = tuple[int, int, bool]  #: the extents along x and y it is cut in, and whether it may be turned 90°


@dataclass(frozen=True)
class Box:
    """A packed item: its box (the item and a kerf) at ``x``, ``y``; ``turned``: 90° from its item's extents."""

    index: int
    x: int
    y: int
    width: int
    height: int
    turned: bool

    @property
    def rect(self) -> Rect:
        """The box as a rectangle."""
        return self.x, self.y, self.width, self.height


@dataclass(frozen=True)
class CutNode:
    """A guillotine cut: along the line ``x = at`` (``axis`` "x": across the length, a crosscut) or
    ``y = at`` (``axis`` "y": along the length, a rip) through the whole of ``region``, which it
    divides. ``at`` is the far edge of the box of what lies before it (the kerf is just before)."""

    number: int
    axis: str
    at: int
    region: Rect


@dataclass(frozen=True)
class CutRules:
    """Which cuts a sheet may be cut by."""

    #: ``""``: any; ``"yxy"``: rips across the whole sheet, crosscuts of each strip, trims to width
    #: (a table saw with a crosscut sled); ``"xyx"``: the same with the axes swapped
    stages: str = ""
    longest: int | None = None  #: the longest side of a region (a kerf included) to cut along, where that is possible
    middle_out: bool = False  #: of the cuts that are possible, the one nearest the middle is made first

    def breaks(self, axis: str, region: Rect) -> bool:
        """A cut across ``axis`` of ``region`` is longer than it should be."""
        return self.longest is not None and (region[3] if axis == "x" else region[2]) > self.longest

    def long_cuts(self, cuts: Sequence[CutNode]) -> int:
        """How many of the ``cuts`` are longer than they should be."""
        return sum(1 for cut in cuts if self.breaks(cut.axis, cut.region))

    def handled(self, cuts: Sequence[CutNode]) -> int:
        """The area on the saw, added up over the ``cuts``: smaller, the sooner large pieces are divided
        (0 if that doesn't matter: the cuts are made from the edge)."""
        return sum(cut.region[2] * cut.region[3] for cut in cuts) if self.middle_out else 0


ANY_CUTS = CutRules()


@dataclass(frozen=True)
class Packed:
    """A sheet of the packing: its boxes, its ``region`` (width, height) and, if it is one of the
    sheets given as ``ready``, which (an index into them)."""

    boxes: list[Box]
    region: tuple[int, int]
    ready: int | None = None


def pack_sheets(
    items: Sequence[Item],
    region: tuple[int, int],
    effort: int = 100,
    seed: int = 0,
    ready: Sequence[tuple[int, int]] = (),
    rules: CutRules = ANY_CUTS,
    shuffled: bool = True,
) -> list[Packed]:
    """The items packed into as few new ``region`` (width, height) sheets as the search finds, then with
    the fewest cuts (rips first), then with the free space gathered on few sheets. ``ready`` are sheets
    already there (regions of their own): they are filled first and cost nothing, and the ones left empty
    are not returned. ``rules`` limit the cuts; the fewest cuts longer than they allow come before
    everything else. Of layouts that are equal in all this, the one with the most alike cuts is taken.
    ``effort`` is the number of seeded random placements of nearly sorted orders tried after the fixed
    ones; with ``shuffled``, half as many of fully shuffled orders are tried too, which find rows and
    blocks that are alike."""
    for item_width, item_height, may_turn in items:
        if not any(_fits(item_width, item_height, may_turn, *where) for where in (region, *ready)):
            raise ValueError("an item is larger than the sheet")
    if not items:
        return []
    decreasing = [_decreasing(items, measure) for measure in _MEASURES]
    generator = random.Random(seed)
    orders = list(decreasing)
    for _ in range(effort):
        order = list(generator.choice(decreasing))
        for _ in range(max(1, len(order) // 6)):
            first = generator.randrange(len(order))
            second = min(len(order) - 1, first + generator.randrange(1, 4))
            order[first], order[second] = order[second], order[first]
        orders.append(order)
    best: list[Packed] | None = None
    best_key: _Key | None = None
    trees: _Trees = {}
    for found in _candidates(
        items, region, ready, orders, len(decreasing), (effort + 1) // 2 if shuffled else 0, seed, rules, generator
    ):
        key = _key(found, best_key, rules, trees)
        if key is not None and (best_key is None or key < best_key):
            best, best_key = found, key
    assert best is not None
    return best


def _candidates(
    items: Sequence[Item],
    region: tuple[int, int],
    ready: Sequence[tuple[int, int]],
    orders: Sequence[Sequence[int]],
    fixed: int,
    shuffles: int,
    seed: int,
    rules: CutRules,
    generator: random.Random,
) -> Iterator[list[Packed]]:
    """The layouts to choose from: every placement and split rule on the first ``fixed`` ``orders``,
    one of them on the others, and on ``shuffles`` fully shuffled orders. Those have a generator of
    their own, so that the other layouts don't depend on them."""
    for position, order in enumerate(orders):
        yield from _passes(items, region, ready, order, rules, None if position < fixed else generator)
    shuffler = random.Random(f"shuffled {seed}")
    shuffled = list(range(len(items)))
    for _ in range(shuffles):
        shuffler.shuffle(shuffled)
        yield from _passes(items, region, ready, shuffled, rules, shuffler)


@dataclass(frozen=True)
class Filling:
    """Sheets already there with what is cut from them (``Packed.ready`` numbers them through all
    tiers), and the items that are left."""

    sheets: tuple[Packed, ...]
    rest: tuple[int, ...]


def fill_sheets(
    items: Sequence[Item],
    tiers: Sequence[Sequence[tuple[int, int]]],
    effort: int = 100,
    seed: int = 0,
    rules: CutRules = ANY_CUTS,
    first: Sequence[int] = (),
    keep: int = 4,
) -> list[Filling]:
    """Ways to fill sheets that are already there: ``tiers`` of regions, each filled as far as the search
    finds before the next is used. It returns some ways that leave different items (the ``keep`` fullest
    ones without long cuts, and a few with), as what is left decides how many sheets must be bought.
    The items ``first`` are placed before the others (they fit no other sheet).
    ``effort``: as in :func:`pack_sheets`."""
    generator = random.Random(seed)
    ways: list[tuple[tuple[int, ...], Filling]] = [((0,), Filling((), tuple(range(len(items)))))]
    start = 0
    trees: _Trees = {}
    for tier in tiers:
        found: dict[tuple[Item, ...], tuple[tuple[int, ...], Filling]] = {}
        for score, way in ways:
            for sheets in _fill_runs(items, tier, way.rest, first, effort, generator, rules):
                placed = {box.index for sheet in sheets for box in sheet.boxes}
                numbered = tuple(replace(sheet, ready=start + (sheet.ready or 0)) for sheet in sheets)
                filling = Filling((*way.sheets, *numbered), tuple(index for index in way.rest if index not in placed))
                space = sum(sheet.region[0] * sheet.region[1] for sheet in sheets)
                area = sum(_area(items[index]) for index in placed)
                long = 0
                if rules.longest is not None:
                    long = sum(rules.long_cuts(_cuts_of(sheet, rules, trees)) for sheet in sheets)
                key = (score[0] + long, *score[1:], -area, len(sheets), space)
                left = tuple(sorted(items[index] for index in filling.rest))
                if left not in found or key < found[left][0]:
                    found[left] = key, filling
        ways = sorted(found.values(), key=lambda way: way[0])
        fullest = sorted(ways, key=lambda way: way[0][1:])  # maybe by a long cut, which some pieces need
        ways = ways[:keep] + [way for way in fullest[: keep // 2] if way not in ways[:keep]]
        start += len(tier)
    return [filling for _, filling in ways]


def _fill_runs(
    items: Sequence[Item],
    tier: Sequence[tuple[int, int]],
    indices: Sequence[int],
    first: Sequence[int],
    effort: int,
    generator: random.Random,
    rules: CutRules,
) -> Iterator[list[Packed]]:
    """The items ``indices`` placed on the sheets of ``tier`` as far as they fit, in many orders: which
    ones are chosen matters more here than where they go, so the random orders are fully shuffled."""
    fitting = [index for index in indices if any(_fits(*items[index], *region) for region in tier)]
    if not fitting:
        yield []
        return
    urgent = set(first)
    decreasing = [
        sorted(fitting, key=lambda index: (index not in urgent, -measure(items[index]), index))
        for measure in _MEASURES
    ]
    for order in decreasing:
        yield from _passes(items, None, tier, order, rules)
    for _ in range(effort):
        shuffled = list(fitting)
        generator.shuffle(shuffled)
        shuffled.sort(key=lambda index: index not in urgent)
        yield from _passes(items, None, tier, shuffled, rules, generator)


def _passes(
    items: Sequence[Item],
    region: tuple[int, int] | None,
    ready: Sequence[tuple[int, int]],
    order: Sequence[int],
    rules: CutRules,
    generator: random.Random | None = None,
) -> Iterator[list[Packed]]:
    """The items placed in ``order`` as ``rules`` allow: by every placement and split rule, or with a
    ``generator`` by one it picks. If long cuts are to be avoided, also in stages, which does it best."""
    if not rules.stages:
        if generator is None:
            yield from (_run(items, region, ready, order, place, split) for place in _PLACES for split in _SPLITS)
        else:
            yield _run(items, region, ready, order, generator.choice(_PLACES), generator.choice(_SPLITS))
    if rules.stages == "yxy" or (not rules.stages and rules.longest is not None):
        yield _run_strips(items, region, ready, order)
    if rules.stages == "xyx" or (not rules.stages and rules.longest is not None):
        yield _run_sections(items, region, ready, order)


def _fits(item_width: int, item_height: int, may_turn: bool, width: int, height: int) -> bool:
    return (item_width <= width and item_height <= height) or (
        may_turn and item_height <= width and item_width <= height
    )


_Key = tuple[int, int, int, int, int, int, int, int, int]
_Trees = dict[tuple[tuple[int, int], tuple[Rect, ...]], list[CutNode]]  #: the cuts of the layouts seen


def _key(sheets: Sequence[Packed], bound: _Key | None, rules: CutRules, trees: _Trees) -> _Key | None:
    """Smaller is better: the cuts that are too long, the sheets that are new, the sheets, the cuts, the
    material handled (only middle-out), the sheets that start with a crosscut instead of a rip, the
    free space gathered on few sheets (the sum of the squares of what is used), then how unlike the
    cuts are (:func:`repetition`). ``None`` if it cannot beat ``bound``, which spares the cuts."""
    new = sum(1 for sheet in sheets if sheet.ready is None)
    least = [_least_cuts((0, 0, *sheet.region), sheet.boxes) for sheet in sheets]
    rest, long, count = sum(least), 0, 0
    found: list[list[CutNode]] = []
    for sheet, fewest in zip(sheets, least, strict=True):
        if bound is not None and (long, new, len(sheets), count + rest) > bound[:4]:
            return None
        cuts = _cuts_of(sheet, rules, trees)
        found.append(cuts)
        rest -= fewest
        long += rules.long_cuts(cuts)
        count += len(cuts)
    crosscut_first = sum(1 for cuts in found if cuts and cuts[0].axis == "x")
    used = sum(sum(box.width * box.height for box in sheet.boxes) ** 2 for sheet in sheets)
    handled = sum(rules.handled(cuts) for cuts in found)
    return long, new, len(sheets), count, handled, crosscut_first, -used, *repetition(found)


def _cuts_of(sheet: Packed, rules: CutRules, trees: _Trees) -> list[CutNode]:
    """The cuts of a sheet, worked out once for every way its boxes lie."""
    key = sheet.region, tuple(sorted(box.rect for box in sheet.boxes))
    if key not in trees:
        trees[key] = cut_tree((0, 0, *sheet.region), sheet.boxes, rules)[0]
    return trees[key]


# --- how pieces are placed -------------------------------------------------------------------


def _decreasing(items: Sequence[Item], measure: Callable[[Item], int]) -> list[int]:
    """The items' indices, the largest by ``measure`` first."""
    return sorted(range(len(items)), key=lambda index: (-measure(items[index]), index))


def _area(item: Item) -> int:
    return item[0] * item[1]


def _longer_side(item: Item) -> int:
    return max(item[0], item[1])


def _shorter_side(item: Item) -> int:
    return min(item[0], item[1])


def _perimeter(item: Item) -> int:
    return item[0] + item[1]


_MEASURES: tuple[Callable[[Item], int], ...] = (_area, _longer_side, _shorter_side, _perimeter)

Score = Callable[[int, int, int, int], tuple[int, int]]


def _best_short_side(free_width: int, free_height: int, width: int, height: int) -> tuple[int, int]:
    left = sorted((free_width - width, free_height - height))
    return left[0], left[1]


def _best_long_side(free_width: int, free_height: int, width: int, height: int) -> tuple[int, int]:
    left = sorted((free_width - width, free_height - height))
    return left[1], left[0]


def _best_area(free_width: int, free_height: int, width: int, height: int) -> tuple[int, int]:
    return free_width * free_height - width * height, min(free_width - width, free_height - height)


_PLACES: tuple[Score, ...] = (_best_short_side, _best_long_side, _best_area)
#: how the free rectangle is split around a placed box: always by a cut across (H: the box's top
#: edge, a rip), always by a cut up (V), by the shorter or the longer leftover axis, or so that
#: the larger of the two new rectangles is as large as possible
_SPLITS = ("H", "V", "SLAS", "LLAS", "MAXAS")


def _split(free: Rect, width: int, height: int, rule: str) -> list[Rect]:
    """The free rectangle around a box of ``width`` × ``height`` in its lower left corner: two
    rectangles (the ones that are not empty) divided by a full-length cut."""
    free_x, free_y, free_width, free_height = free
    left_width, left_height = free_width - width, free_height - height
    across = [(free_x + width, free_y, left_width, height), (free_x, free_y + height, free_width, left_height)]
    up = [(free_x + width, free_y, left_width, free_height), (free_x, free_y + height, width, left_height)]
    if rule == "H":
        chosen = across
    elif rule == "V":
        chosen = up
    elif rule == "SLAS":
        chosen = across if left_width < left_height else up
    elif rule == "LLAS":
        chosen = across if left_width >= left_height else up
    else:  # MAXAS
        chosen = across if max(r[2] * r[3] for r in across) >= max(r[2] * r[3] for r in up) else up
    return [rect for rect in chosen if rect[2] > 0 and rect[3] > 0]


@dataclass
class _Open:
    """A sheet being filled: its free rectangles and the boxes on it."""

    free: list[Rect]
    boxes: list[Box]
    region: tuple[int, int]
    ready: int | None


def _run(
    items: Sequence[Item],
    region: tuple[int, int] | None,
    ready: Sequence[tuple[int, int]],
    order: Sequence[int],
    place: Score,
    rule: str,
) -> list[Packed]:
    """One pass: the items in ``order``, each in the best free rectangle of any open sheet (the
    ``ready`` sheets are open from the start; a new sheet if none holds it, or if there is no
    ``region`` for one, the item is left out)."""
    sheets = [_Open([(0, 0, *where)], [], where, number) for number, where in enumerate(ready)]
    for index in order:
        item_width, item_height, may_turn = items[index]
        turns = [(item_width, item_height, False)]
        if may_turn and item_width != item_height:
            turns.append((item_height, item_width, True))
        found = _best_spot(sheets, turns, place)
        if found is None:
            if region is None:
                continue
            sheets.append(_Open([(0, 0, *region)], [], region, None))
            found = _best_spot(sheets[-1:], turns, place, offset=len(sheets) - 1)
        assert found is not None  # the item fits an empty sheet
        _, sheet_index, free_index, box_width, box_height, turned = found
        sheet = sheets[sheet_index]
        free = sheet.free.pop(free_index)
        sheet.boxes.append(Box(index, free[0], free[1], box_width, box_height, turned))
        sheet.free.extend(_split(free, box_width, box_height, rule))
    return [Packed(sheet.boxes, sheet.region, sheet.ready) for sheet in sheets if sheet.boxes]


def _best_spot(
    sheets: Sequence[_Open], turns: Sequence[tuple[int, int, bool]], place: Score, offset: int = 0
) -> tuple[tuple[int, ...], int, int, int, int, bool] | None:
    best = None
    for sheet_number, sheet in enumerate(sheets, offset):
        for free_index, (free_x, free_y, free_width, free_height) in enumerate(sheet.free):
            for box_width, box_height, turned in turns:
                if box_width <= free_width and box_height <= free_height:
                    score = (*place(free_width, free_height, box_width, box_height), sheet_number, free_y, free_x)
                    if best is None or score < best[0]:
                        best = (score, sheet_number, free_index, box_width, box_height, turned)
    return best


@dataclass
class _Strips:
    """A sheet being filled in strips: each strip is ``[y, height, used width]``."""

    region: tuple[int, int]
    ready: int | None
    strips: list[list[int]]
    boxes: list[Box]

    @property
    def top(self) -> int:
        """Where the next strip starts."""
        return sum(strip[1] for strip in self.strips)


def _run_strips(
    items: Sequence[Item], region: tuple[int, int] | None, ready: Sequence[tuple[int, int]], order: Sequence[int]
) -> list[Packed]:
    """One pass in strips: each item goes in the strip it fits best (the least space left across
    and along), or starts a strip the height of its own side; a piece shorter than its strip is
    trimmed to width after it is cut to length (the third stage). Without a ``region`` for new
    sheets, the items that fit no ``ready`` one are left out."""
    sheets = [_Strips(where, number, [], []) for number, where in enumerate(ready)]
    for index in order:
        item_width, item_height, may_turn = items[index]
        turns = [(item_width, item_height, False)]
        if may_turn and item_width != item_height:
            turns.append((item_height, item_width, True))
        found = _best_strip(sheets, turns)
        if found is None:
            if region is None:
                continue
            sheets.append(_Strips(region, None, [], []))
            found = _best_strip(sheets[-1:], turns, offset=len(sheets) - 1)
        assert found is not None  # the item fits an empty sheet
        _, sheet_number, strip_number, box_width, box_height, turned = found
        sheet = sheets[sheet_number]
        if strip_number < 0:
            sheet.strips.append([sheet.top, box_height, 0])
            strip_number = len(sheet.strips) - 1
        strip = sheet.strips[strip_number]
        sheet.boxes.append(Box(index, strip[2], strip[0], box_width, box_height, turned))
        strip[2] += box_width
    return [Packed(sheet.boxes, sheet.region, sheet.ready) for sheet in sheets if sheet.boxes]


def _run_sections(
    items: Sequence[Item], region: tuple[int, int] | None, ready: Sequence[tuple[int, int]], order: Sequence[int]
) -> list[Packed]:
    """One pass in sections, cut across the whole sheet and then ripped: strips, with the axes swapped."""
    swapped = _run_strips(
        [(height, width, may_turn) for width, height, may_turn in items],
        None if region is None else (region[1], region[0]),
        [(height, width) for width, height in ready],
        order,
    )
    return [
        Packed(
            [Box(box.index, box.y, box.x, box.height, box.width, box.turned) for box in sheet.boxes],
            (sheet.region[1], sheet.region[0]),
            sheet.ready,
        )
        for sheet in swapped
    ]


def _best_strip(
    sheets: Sequence[_Strips], turns: Sequence[tuple[int, int, bool]], offset: int = 0
) -> tuple[tuple[int, ...], int, int, int, int, bool] | None:
    """The best strip of any sheet for an item (``strip_number`` -1: a new strip), or ``None``."""
    best = None
    for sheet_number, sheet in enumerate(sheets, offset):
        width, height = sheet.region
        for strip_number, (_, strip_height, used) in enumerate(sheet.strips):
            for box_width, box_height, turned in turns:
                if box_height <= strip_height and box_width <= width - used:
                    score = (0, strip_height - box_height, width - used - box_width, sheet_number, strip_number)
                    if best is None or score < best[0]:
                        best = (score, sheet_number, strip_number, box_width, box_height, turned)
        for box_width, box_height, turned in turns:
            if box_width <= width and box_height <= height - sheet.top:
                score = (1, sheet_number, box_height, 0, 0)
                if best is None or score < best[0]:
                    best = (score, sheet_number, -1, box_width, box_height, turned)
    return best


# --- the cuts --------------------------------------------------------------------------------


def cut_tree(region: Rect, boxes: Sequence[Box], rules: CutRules = ANY_CUTS) -> tuple[list[CutNode], list[Rect]]:
    """The cuts that separate the boxes of a sheet and the free rectangles that are left, from the
    guillotine placement: as few cuts that are too long for the ``rules`` as possible, then as few cuts.
    Numbered in the order to make them: of the two pieces a cut leaves, the smaller is cut up entirely
    before the larger, so one piece at a time is in work and pieces cut alike follow each other. Of cuts
    that are as good, the one that trims all the pieces on a piece of sheet at once comes first, else a
    piece is cut along the length (rips, cuts ``y = at``) before across it after a crosscut, and the
    other way round after a rip. With stages in the ``rules``, the cuts are in those only, one after the
    other. Middle-out, the cut that comes first is the one nearest the middle, across either side if there
    are no stages, even if that takes more cuts. Raises ``ValueError`` if the boxes cannot be separated by
    full cuts (no packer here makes that), or, with stages, in those."""
    search = _CutSearch(rules)
    bench: list[tuple[Rect, list[Box], int]] = [(region, list(boxes), 0)]  # the next to cut is last
    cuts: list[CutNode] = []
    free: list[Rect] = []
    while bench:
        rect, inside, depth = bench.pop()
        if not inside:
            free.append(rect)
            continue
        if len(inside) == 1 and inside[0].rect == rect:
            continue
        possible = search.possible(rect, inside, depth)
        if not possible:
            raise ValueError("the boxes cannot be separated by cuts through the whole sheet")
        if rules.middle_out:
            axis, next_depth, at = _most_central(rect, possible, rules)
        else:
            axis, next_depth, at = search.fewest(rect, inside, possible)[1]
        cuts.append(CutNode(len(cuts) + 1, axis, at, rect))
        low, high = _halves(rect, inside, axis, at)
        parts = [(*low, next_depth), (*high, next_depth)]
        parts.sort(key=lambda part: part[0][2] * part[0][3])  # the smaller first; of equals, the low one
        bench.extend(reversed(parts))
    return cuts, free


def repetition(trees: Sequence[Sequence[CutNode]]) -> tuple[int, int]:
    """How unlike each other the cuts of the sheets' ``trees`` are: how many different cuts there are
    (the direction, the piece's size, where it is cut), which is fewer when pieces lie in identical rows
    and blocks, and how often the saw is set anew from one cut to the next."""
    kinds: set[tuple[str, int, int, int]] = set()
    changes = 0
    for cuts in trees:
        settings = [cut.at - cut.region[0 if cut.axis == "x" else 1] for cut in cuts]
        kinds.update((cut.axis, cut.region[2], cut.region[3], at) for cut, at in zip(cuts, settings, strict=True))
        changes += sum(1 for before, after in pairwise(settings) if before != after)
    return len(kinds), changes


_Cut = tuple[str, int, int]  #: the axis, the depth (or stage) of what it leaves, the position
_Cost = tuple[int, int]  #: cuts that are too long, cuts
_Half = tuple[Rect, list[Box]]

_CANNOT: _Cost = (1 << 30, 1 << 30)


class _CutSearch:
    """Finds the fewest cuts of one sheet, remembering what each part of it takes."""

    def __init__(self, rules: CutRules) -> None:
        self.rules = rules
        self.known: dict[tuple[Rect, int], _Cost] = {}

    def possible(self, rect: Rect, inside: Sequence[Box], depth: int) -> list[_Cut]:
        """The cuts that can be made of ``rect``, the preferred ones first."""
        if self.rules.stages:  # the depth is the stage's; a stage may be skipped
            choices = [(axis, stage) for stage, axis in enumerate(self.rules.stages) if stage >= depth]
        else:
            choices = [
                (axis, depth + 1) for axis in (("y", "x") if depth % 2 == 0 else ("x", "y"))
            ]  # alternate by depth
            choices.sort(key=lambda choice: self.rules.breaks(choice[0], rect))
        possible = [(axis, stage, at) for axis, stage in choices for at in _cut_positions(rect, inside, axis)]
        if self.rules.stages:  # the stages keep their order, even if skipping one would save a cut
            return [cut for cut in possible if cut[1] == possible[0][1]]
        if self.rules.middle_out or len(inside) < 2:
            return possible
        for axis, stage, at in possible:
            ends = {box.y + box.height if axis == "y" else box.x + box.width for box in inside}
            # a trim that is too long is not preferred to a cut that isn't
            if ends == {at} and self.rules.breaks(axis, rect) <= self.rules.breaks(
                possible[0][0], rect
            ):  # trims all at once, so that they are not trimmed one by one
                return [(axis, stage, at), *(cut for cut in possible if cut != (axis, stage, at))]
        return possible

    def fewest(self, rect: Rect, inside: Sequence[Box], possible: Sequence[_Cut]) -> tuple[_Cost, _Cut]:
        """A cut of ``rect`` that leads to the fewest cuts, and how many that is: the first of the
        ``possible`` ones if it does, else one that is sure to (:meth:`_free_cut`), else the first that
        does."""
        free = self._free_cut(rect, inside, possible)
        if free is not None:
            best = self._after(rect, inside, free)
            if free != possible[0] and self._after(rect, inside, possible[0]) <= best:
                return best, possible[0]
            return best, free
        best, chosen = _CANNOT, possible[0]
        enough = (0, _least_cuts(rect, inside))
        for cut in possible:
            axis, _, at = cut
            low, high = _halves(rect, inside, axis, at)
            if (int(self.rules.breaks(axis, rect)), 1 + _least_cuts(*low) + _least_cuts(*high)) >= best:
                continue
            cost = self._after(rect, inside, cut)
            if cost < best:
                best, chosen = cost, cut
            if best <= enough:
                break
        return best, chosen

    def cost(self, rect: Rect, inside: Sequence[Box], depth: int) -> _Cost:
        """What it takes to cut up ``rect``."""
        if not inside or (len(inside) == 1 and inside[0].rect == rect):
            return 0, 0
        key = rect, depth if self.rules.stages else 0
        found = self.known.get(key)
        if found is None:
            possible = self.possible(rect, inside, depth)
            if not possible:
                found = _CANNOT
            elif (free := self._free_cut(rect, inside, possible)) is not None:
                found = self._after(rect, inside, free)
            else:
                found = self.fewest(rect, inside, possible)[0]
            self.known[key] = found
        return found

    def _after(self, rect: Rect, inside: Sequence[Box], cut: _Cut) -> _Cost:
        """What it takes to cut up ``rect`` if ``cut`` is made first."""
        axis, depth, at = cut
        x, y, width, height = rect
        if axis == "y":
            low, high = (x, y, width, at - y), (x, at, width, y + height - at)
        else:
            low, high = (x, y, at - x, height), (at, y, x + width - at, height)
        stage = depth if self.rules.stages else 0
        first, second = self.known.get((low, stage)), self.known.get((high, stage))
        if first is None or second is None:  # the boxes are only sorted out for a part not seen before
            (_, low_boxes), (_, high_boxes) = _halves(rect, inside, axis, at)
            first = first or self.cost(low, low_boxes, depth)
            second = second or self.cost(high, high_boxes, depth)
        return int(self.rules.breaks(axis, rect)) + first[0] + second[0], 1 + first[1] + second[1]

    def _free_cut(self, rect: Rect, inside: Sequence[Box], possible: Sequence[_Cut]) -> _Cut | None:
        """A cut that is surely as good as any, if there is one: all along it a box reaches it from one
        side or the other, so no offcut lies across it, and making it first costs no cut. With stages
        that fix the order it need not be, and neither if a cut it divides could be too long on both
        sides of it."""
        if self.rules.stages:
            return None
        longest = self.rules.longest
        for axis, depth, at in possible:
            across = rect[3 if axis == "y" else 2]
            if longest is not None and (self.rules.breaks(axis, rect) or across > 2 * longest):
                continue
            if _reached(rect, inside, axis, at):
                return axis, depth, at
        return None


def _reached(rect: Rect, inside: Sequence[Box], axis: str, at: int) -> bool:
    """A box touches the cut at every point of it."""
    x, y, width, height = rect
    if axis == "y":
        spans = [(b.x, b.x + b.width) for b in inside if at in (b.y, b.y + b.height)]
        start, end = x, x + width
    else:
        spans = [(b.y, b.y + b.height) for b in inside if at in (b.x, b.x + b.width)]
        start, end = y, y + height
    if sum(high - low for low, high in spans) < end - start:
        return False
    spans.sort()
    for low, high in spans:
        if low > start:
            return False
        start = max(start, high)
    return start >= end


def _least_cuts(rect: Rect, inside: Sequence[Box]) -> int:
    """No fewer cuts can separate the boxes in ``rect``: a cut for every part but one, the offcuts
    counted as one part."""
    if not inside:
        return 0
    filled = 0
    for box in inside:
        filled += box.width * box.height
    return len(inside) - 1 if filled == rect[2] * rect[3] else len(inside)


def _halves(rect: Rect, inside: Sequence[Box], axis: str, at: int) -> tuple[_Half, _Half]:
    """The two parts a cut leaves of ``rect``, the low one first, each with the boxes on it."""
    x, y, width, height = rect
    if axis == "y":
        low = (x, y, width, at - y), [box for box in inside if box.y + box.height <= at]
        high = (x, at, width, y + height - at), [box for box in inside if box.y >= at]
    else:
        low = (x, y, at - x, height), [box for box in inside if box.x + box.width <= at]
        high = (at, y, x + width - at, height), [box for box in inside if box.x >= at]
    return low, high


def _most_central(rect: Rect, possible: Sequence[tuple[str, int, int]], rules: CutRules) -> tuple[str, int, int]:
    """The cut (axis, stage, position) that leaves the smaller larger half, then the shorter one. It is
    chosen from the first stage that is possible, and from the cuts that are not too long, if there are any."""
    if rules.stages:
        choices = [cut for cut in possible if cut[1] == possible[0][1]]
    else:
        choices = [cut for cut in possible if not rules.breaks(cut[0], rect)] or list(possible)

    def larger_half(cut: tuple[str, int, int]) -> tuple[int, int]:
        axis, _, at = cut
        start, side, other = (rect[1], rect[3], rect[2]) if axis == "y" else (rect[0], rect[2], rect[3])
        return max(at - start, start + side - at) * other, other

    return min(choices, key=larger_half)


def _cut_positions(rect: Rect, inside: Sequence[Box], axis: str) -> list[int]:
    """The lines inside ``rect`` that are the edge of a box and cross none, the lowest first."""
    x, y, width, height = rect
    if axis == "y":
        spans, start, end = sorted((b.y, b.y + b.height) for b in inside), y, y + height
    else:
        spans, start, end = sorted((b.x, b.x + b.width) for b in inside), x, x + width
    found = []
    reached = start
    for low, high in spans:
        if low >= reached:  # nothing before crosses the gap from there to this box
            if start < reached < end:
                found.append(reached)
            if low > reached and start < low < end:
                found.append(low)
        reached = max(reached, high)
    if start < reached < end:
        found.append(reached)
    return found
