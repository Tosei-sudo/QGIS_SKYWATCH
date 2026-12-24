"""
輪郭を自分で描く (2026-12-24; core/obs/outline.py): a line drawn by hand made an outline's corners, without QGIS.
"""
import math
import random

import pytest

from mikage.core.obs.outline import MOST_CORNERS, aligned, area, box, circle, corners_of, simplified, tidy
from mikage.core.obs.parts import PLAN_LIMIT, Plan, plan_json, plan_of


def along(corners, step=1.0, shake=0.0, seed=1):
    """The points a hand leaves going round `corners`, `shake` off to each side."""
    rnd = random.Random(seed)
    out = []
    for a, b in zip(corners, [*corners[1:], corners[0]]):
        n = max(1, int(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * i / n + rnd.uniform(-shake, shake), a[1] + (b[1] - a[1]) * i / n + rnd.uniform(-shake, shake))
                for i in range(n)]
    return out


@pytest.mark.parametrize("begun", [0, 37, 150])
def test_a_shaky_box_is_its_four_corners_wherever_it_was_begun(begun):
    line = along([(0, 0), (200, 0), (200, 80), (0, 80)], shake=0.6)
    out = corners_of(line[begun:] + line[:begun], 2.0)
    assert len(out) == 4
    assert all(min(math.dist(p, c) for p in out) < 3 for c in ((0, 0), (200, 0), (200, 80), (0, 80)))


def test_few_enough_corners_for_the_table_whatever_was_drawn():
    star = [((150 + (140 if i % 2 else 90) * math.cos(i * math.pi / 60)), 150 + (140 if i % 2 else 90) * math.sin(i * math.pi / 60)) for i in range(120)]
    assert len(tidy(star)) == 120
    out = corners_of(along(star), 0.5)
    assert 3 <= len(out) <= MOST_CORNERS
    plan = Plan(tuple(out), ())
    assert len(plan_json(plan)) < PLAN_LIMIT / 4 and plan_of(plan_json(plan)) == plan


def test_a_curve_stays_near_its_line():
    ring = circle(100, 100, 80, 400)
    out = corners_of(ring, 1.0)
    assert 8 <= len(out) <= 40
    assert area(out) == pytest.approx(math.pi * 80 * 80, rel=0.03)


def test_tidy():
    # On the straight line, twice, there and back (a spike), across the line's beginning.
    assert tidy([(50, 0), (100, 0), (100, 0.2), (100, 50), (120, 50), (100, 50), (100, 100), (0, 100), (0, 0)]) == [
        (100, 0), (100, 100), (0, 100), (0, 0)]
    assert tidy([(0, 0), (10, 0), (20, 0)]) == [] and tidy([(0, 0), (5, 5)]) == [] and tidy([]) == []
    assert corners_of([], 1.0) == [] and simplified([(0, 0), (1, 1)], 1.0) == [(0, 0), (1, 1)]


def test_the_shapes_and_a_corner_put_in_line():
    assert box((30, 40), (10, 5)) == [(10, 5), (30, 5), (30, 40), (10, 40)]
    assert len(circle(0, 0, 10)) == 24 and all(math.hypot(*p) == pytest.approx(10) for p in circle(0, 0, 10))
    corners = [(0, 0), (200, 0), (200, 140)]
    assert aligned((2, 137), corners, 3) == (0, 140) and aligned((50, 60), corners, 3) == (50, 60) and aligned((5, 5), [], 3) == (5, 5)
