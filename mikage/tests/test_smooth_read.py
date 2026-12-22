"""縮小・拡大した画像をなめらかに描く (`rasterSpeed.smooth`): the arithmetic of core/smooth_read.py."""
import numpy as np
import pytest

from mikage.core import smooth_read as sm

LEVELS = (1.0, 2.0, 4.0, 8.0)
SCREEN = 1700 * 1073
LARGE = 3840 * 2160


@pytest.mark.parametrize("d, read", [
    (0.5, 1), (1, 1), (1.5, 1), (1.6, 1), (1.7, 2), (2, 2), (3, 2), (3.4, 4), (4, 4), (6, 4), (8, 8), (20, 8)])
def test_the_level_that_fits_is_read(d, read):
    """The coarsest level at most 1.2 times as coarse as a map pixel (hardly any detail lost)."""
    assert LEVELS[sm.level(LEVELS, d, SCREEN)] == read


def test_a_coarser_level_for_a_large_map_and_none_far_out():
    # A 4K map at 1/1.5 would take 18.7 million pixels of the image itself, a band.
    assert LEVELS[sm.level(LEVELS, 1.5, LARGE)] == 2 and LEVELS[sm.level(LEVELS, 1.2, LARGE)] == 1
    assert LEVELS[sm.level(LEVELS, 1.5, SCREEN, at_once=1_000_000)] == 2
    # Without a pyramid (or far past the last level): too many pixels to a map pixel, read as before.
    assert sm.level((1.0,), 3.5, SCREEN) == 0 and sm.level((1.0,), 3.6, SCREEN) is None
    assert sm.level(LEVELS, 8 * 3.6, SCREEN) is None
    # Levels in any order.
    assert sm.level((1.0, 8.0, 2.0, 4.0), 4, SCREEN) == 3


def test_the_pixels_of_a_scale_like_the_image_are_shown_as_they_are():
    assert sm.same_scale(1.0, 1.0, 1700, 1073) and sm.same_scale(1.0002, 0.9999, 1700, 1073)
    assert not sm.same_scale(1.0005, 1.0, 1700, 1073) and not sm.same_scale(1.0, 1.001, 1700, 1073)
    a = sm.axis(10.3, 1.0, 100, 1000, True)
    assert (a.first, a.last, a.low, a.high) == (0, 100, 10, 110) and list(a.picks()[:2]) == [0, 1]
    # Over the image's start and end: the map pixels whose centre is on it.
    a = sm.axis(-20.6, 1.0, 100, 50, True)
    assert (a.first, a.last, a.low, a.high) == (21, 71, 0, 50)
    assert sm.axis(60, 1.0, 100, 50, True) is None and sm.axis(-200, 1.0, 100, 50, True) is None


@pytest.mark.parametrize("start, step", [(0, 1.3), (12.7, 2.6), (-40.2, 1.7), (300.4, 0.8), (-3, 3.1), (390, 1.45)])
def test_every_map_pixel_on_the_image_is_made_from_what_it_covers(start, step):
    size, count = 500, 200
    a = sm.axis(start, step, count, size, False)
    centres = start + (np.arange(count) + 0.5) * step
    on = np.flatnonzero((centres >= 0) & (centres < size))
    assert (a.first, a.last) == (on[0], on[-1] + 1)
    assert list(a.picks() + a.low) == list(np.floor(centres[on]).astype(int))
    # Read with what the cubic takes on each side, never past the image.
    assert a.low >= 0 and a.high <= size
    assert a.low == 0 or a.low <= start + a.first * step - 2 * max(1, step)
    assert a.high == size or a.high >= start + a.last * step + 2 * max(1, step)
    begin, end = sm.inside(a)
    edges = start + (a.first + np.array([begin, end])) * step
    assert edges[0] >= -1e-3 and edges[1] <= size + 1e-3 and begin <= 1 and a.count - end <= 1
    at, wide = sm.box(a, begin, end)
    assert a.low + at == pytest.approx(edges[0], abs=1e-6) and wide == pytest.approx(edges[1] - edges[0], abs=1e-6)
    assert at + wide <= a.high - a.low + 1e-9
    # The threads' parts lie side by side.
    cuts = sm.cuts(end - begin, 2000, 4)
    assert cuts[0] == 0 and cuts[-1] == end - begin and cuts == sorted(set(cuts)) and len(cuts) <= 5
    middle = begin + cuts[1]
    assert sum(sm.box(a, begin, middle)) == pytest.approx(sm.box(a, middle, end)[0], abs=1e-6)


def test_a_part_ending_with_the_image_from_half_a_pixel():
    """(GDAL takes both numbers rounded for its check of the window: 188 + 188 rows of 375.)"""
    a = sm.axis(0, 1.5, 250, 375, False)
    at, wide = sm.box(a, 125, 250)
    assert at == pytest.approx(187.5, abs=1e-5) and wide == 187.5 and int(at + 0.5) + int(wide + 0.5) == 375


def test_a_small_drawing_is_made_by_one_thread():
    assert sm.cuts(100, 100, 4) == [0, 100]
    assert sm.cuts(1073, 1700, 4) == [0, 268, 536, 805, 1073]
