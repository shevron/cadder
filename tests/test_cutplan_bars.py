"""The one-dimensional packer: what holds for any packing, and optimal on small sets."""

import math
import random

import pytest

from cadder.cutplan.bars import EXACT_LIMIT, pack, units


def _check_packing(bins: list[list[int]], sizes: list[int], capacity: int) -> None:
    assert sorted(index for bin_ in bins for index in bin_) == list(range(len(sizes)))  # every piece, once
    assert all(sum(sizes[i] for i in bin_) <= capacity for bin_ in bins)
    assert all(bin_ for bin_ in bins)


def _fewest_bins(sizes: list[int], capacity: int) -> int:
    """The optimum by dynamic programming over subsets (an oracle for few pieces)."""
    best: dict[int, tuple[int, int]] = {0: (1, 0)}  # subset -> (bins, load of the last)
    for subset in range(1, 1 << len(sizes)):
        options = []
        for index, size in enumerate(sizes):
            if subset >> index & 1:
                bins, load = best[subset ^ (1 << index)]
                options.append((bins, load + size) if load + size <= capacity else (bins + 1, size))
        best[subset] = min(options)
    return best[(1 << len(sizes)) - 1][0]


def test_units_are_hundredths_of_a_millimeter():
    assert units(410.37) == 41037 and units(599.99999) == 60000


def test_four_pieces_of_450_go_two_to_a_bar():
    assert len(pack([450] * 4, 1000)) == 2


def test_a_piece_larger_than_a_bin_is_refused():
    with pytest.raises(ValueError, match="larger"):
        pack([1001], 1000)
    assert pack([], 1000) == []


@pytest.mark.parametrize("count", [3, 7, 10])
def test_small_sets_get_the_optimal_number_of_bins(count):
    generator = random.Random(count)
    for _ in range(6):
        sizes = [generator.randrange(100, 700) for _ in range(count)]
        bins = pack(sizes, 1000)
        _check_packing(bins, sizes, 1000)
        assert len(bins) == _fewest_bins(sizes, 1000)


@pytest.mark.parametrize("count", [EXACT_LIMIT + 1, 40, 120])
def test_larger_sets_are_valid_and_near_the_lower_bound(count):
    generator = random.Random(count)
    sizes = [generator.randrange(80, 900) for _ in range(count)]
    bins = pack(sizes, 3000, effort=20)
    _check_packing(bins, sizes, 3000)
    assert len(bins) <= math.ceil(sum(sizes) / 3000) + 1  # within one bar of what the total length needs


def test_the_same_seed_gives_the_same_bins_and_another_may_not_break_anything():
    generator = random.Random(1)
    sizes = [generator.randrange(80, 900) for _ in range(30)]
    assert pack(sizes, 3000, 30, seed=5) == pack(sizes, 3000, 30, seed=5)
    _check_packing(pack(sizes, 3000, 30, seed=6), sizes, 3000)


def test_free_space_is_gathered_in_one_bin_where_the_count_is_the_same():
    sizes = [600, 600, 300, 300, 200, 200, *[100] * 9]  # 3 100 in all: three full bins and 100 over
    loads = sorted(sum(sizes[i] for i in bin_) for bin_ in pack(sizes, 1000))
    assert loads == [100, 1000, 1000, 1000]
