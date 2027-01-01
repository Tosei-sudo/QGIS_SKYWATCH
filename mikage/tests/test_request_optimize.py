"""撮像計画の最適化 (core/request/optimize.py): better than 「計算」, never past a limit, the same each time, kept through the hand's changes."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from mikage.core.request.daily import BUSY, HELD, OVER, TAKEN
from mikage.core.request.optimize import Dice, Kept, Wishes, outcome_of, places, rows_of, score
from mikage.tests.plan_world import broken, world

STEPS = 250


@pytest.fixture(scope="module")
def worlds():
    made: dict = {}

    def of(seed, **more):
        key = (seed, *sorted(more.items()))
        if key not in made:
            made[key] = world(seed, **more)
        return made[key]
    return of


def better(plan, steps=STEPS, **more):
    from mikage.core.request.optimize import improved
    return improved(plan._whole_day(), steps, **more)


def worth_of(plan):
    day = plan._whole_day().copied()
    return score(day.arranged(Kept(rows_of(plan.candidates, plan.sats))), Wishes(), {})


CASES = [(1, {}), (2, {}), (3, {"squint": 20.0}), (4, {"counted": True}), (5, {"n": 90, "sats": 8})]


@pytest.mark.parametrize("seed, more", CASES)
def test_it_is_better_and_past_no_limit(worlds, seed, more):
    w = worlds(seed, **more)
    plan = w.plan()
    assert broken(w, plan) == []
    before, was = worth_of(plan), outcome_of(plan.candidates)
    kept = better(plan)
    # Worked out beside the screen: the plan shown stays as it is until it is taken.
    assert outcome_of(plan.candidates) == was
    plan.keep(kept)
    assert broken(w, plan) == []
    assert worth_of(plan) > before
    assert plan.settled and kept.whole
    taken = places(plan.candidates)
    assert kept.after == len(taken) == kept.before + len(kept.added) - len(kept.removed)
    assert set(kept.added) <= set(taken) and not set(kept.removed) & set(taken)


@pytest.mark.parametrize("seed, more", CASES)
def test_the_plan_of_the_calculation_is_put_back_as_it_was(worlds, seed, more):
    plan = worlds(seed, **more).plan()
    was = outcome_of(plan.candidates)
    plan.keep(Kept(rows_of(plan.candidates, plan.sats)))
    assert outcome_of(plan.candidates) == was


def test_the_same_day_gives_the_same_plan_and_it_goes_through_json(worlds):
    w = worlds(1)
    a, b = better(w.plan()), better(w.plan())
    assert a.data() == b.data()
    plan = w.plan()
    plan.keep(Kept.of(json.loads(json.dumps(a.data()))))
    assert plan.settled


def test_dice_are_the_same_everywhere():
    dice = Dice(1)
    assert [round(dice.roll(), 6) for _ in range(4)] == [0.588394, 0.073189, 0.590311, 0.475308]
    assert sorted(Dice(3).some(range(5), 9)) == [0, 1, 2, 3, 4]


def test_back_to_the_plan_of_the_calculation(worlds):
    plan = worlds(1).plan()
    was = outcome_of(plan.candidates)
    plan.keep(better(plan))
    assert outcome_of(plan.candidates) != was
    plan.keep(None)
    assert outcome_of(plan.candidates) == was and not plan.settled


@pytest.mark.parametrize("seed", [1, 2, 5])
def test_the_hands_changes_move_only_what_is_in_the_way(worlds, seed):
    w = worlds(seed)
    plan = w.plan()
    plan.keep(better(plan))
    was = places(plan.candidates)
    # Left out by hand: it goes, the others stay where they are (some left out may take its place).
    out = next(c for c in plan.candidates if c.result == TAKEN and c.main is None)
    out.manual = HELD
    plan.refit()
    now = places(plan.candidates)
    assert out.result == HELD and broken(w, plan) == [] and not plan.settled
    assert all(now.get(k) == v for k, v in was.items() if k != out.key)
    # Not any more: the plan is the one it was.
    out.manual = None
    plan.refit()
    assert places(plan.candidates) == was and plan.settled
    # Taken by hand: it goes in, past no limit, and few others make room for it.
    for c in [c for c in plan.candidates if c.result == HELD and not c.held and c.reason in (BUSY, OVER) and c.main is None][:4]:
        c.manual = TAKEN
        plan.refit()
        now = places(plan.candidates)
        assert c.result == TAKEN and broken(w, plan) == []
        # A shot may hold several requests put together, and a shot or two are in the way.
        assert sum(now.get(k) != v for k, v in was.items()) <= 7
        c.manual = None
    plan.refit()
    assert plan.settled


def test_what_is_taken_or_left_out_by_hand_stays_so(worlds):
    w = worlds(2)
    plan = w.plan()
    own = [c for c in plan.candidates if c.main is None and not c.held]
    wanted = [c for c in own if c.result == HELD and c.reason in (BUSY, OVER) and c.request.times[1] == 1][:3]
    unwanted = [c for c in own if c.result == TAKEN][:3]
    assert wanted and unwanted
    for c in wanted:
        c.manual = TAKEN
    for c in unwanted:
        c.manual = HELD
    plan.refit()
    plan.keep(better(plan))
    # 「計算」 takes them past the limits, with a warning; here the others make room.
    assert all(c.result == TAKEN for c in wanted) and all(c.result == HELD for c in unwanted)
    assert broken(w, plan) == []
    assert plan.settled


def test_what_was_handed_out_already_is_not_moved(worlds):
    w = worlds(5)
    plan = w.plan(target="SAR-B")
    other = [c for c in plan.candidates if c.result == TAKEN and c.system.system == "光学A" and c.main is None and c.part == 0][:3]
    assert other
    plan.written = {c.key: ("光学A", c.satellite.name) for c in other}
    plan.refit()
    was = {c.key: (c.satellite.name, c.planned) for c in other}
    plan.keep(better(plan))
    now = {c.key: c for c in plan.candidates}
    assert {k: (now[k].satellite.name, now[k].planned) for k in was} == was
    assert all(now[k].pinned for k in was)


def test_a_day_written_out_keeps_to_what_was_written(worlds):
    w = worlds(5)
    few = [r for r in w.requests if r.id not in ("R004", "R011", "R023")]
    plan = w.plan(requests=few)
    plan.keep(better(plan))
    was = places(plan.candidates)
    written = {c.key: (c.satellite.name, c.planned) for c in plan.candidates if c.result == TAKEN and c.main is None}

    def moved(written_at):
        again = w.plan()
        again.written_at = written_at
        again.keep(better(again))
        now = places(again.candidates)
        return sum(now.get(k) != v for k, v in was.items())
    assert moved(written) < moved({})


def test_stopped_it_gives_the_plan_so_far(worlds):
    w = worlds(1)
    plan = w.plan()
    told: list = []
    kept = better(plan, 2000, progress=lambda n, of: told.append((n, of)), stopped=lambda: len(told) >= 3)
    assert told == [(10, 2000), (20, 2000), (30, 2000)] and not kept.whole
    plan.keep(kept)
    assert broken(w, plan) == [] and not plan.settled


def test_one_left_out_says_what_is_in_its_way(worlds):
    plan = worlds(5).plan()
    assert not any(c.rivals for c in plan.candidates)
    plan.keep(better(plan))
    held = [c for c in plan.candidates if c.result == HELD and c.reason == BUSY]
    assert held and sum(bool(c.rivals) for c in held) >= 0.8 * len(held)
    taken = {c.request.name for c in plan.candidates if c.result == TAKEN}
    assert all(set(c.rivals) <= taken - {c.request.name} for c in plan.candidates)


def test_rows_from_outside_that_are_no_plan_are_left_out(worlds):
    assert Kept.of(None) is None and Kept.of({"shots": 3}) is None
    good = {"s": "OPT-1||", "t": 5, "m": ["R001"]}
    kept = Kept.of({"shots": [good, {}, 7, {"s": "x", "m": []}, dict(good, t="9"), dict(good, w=[0, 1]), dict(good, q=[1, 2])], "added": ["R001", 4]})
    assert kept.shots == [{"s": "OPT-1||", "t": 5.0, "m": ["R001"]}] and kept.added == ["R001"]
    # Shots that are on no pass, of no satellite or for no request change nothing.
    plan = worlds(1).plan()
    was = outcome_of(plan.candidates)
    plan.keep(Kept([{"s": "OPT-1||", "t": 5.0, "m": ["R001"]}, {"s": "なし", "t": 5.0, "m": ["R001"]}, {"s": "OPT-1||", "t": 5.0, "m": ["なし"]}]))
    assert outcome_of(plan.candidates) == was


def test_a_plan_kept_is_cut_to_what_still_fits(worlds):
    """The day read again with fewer satellites: no shot of one that is gone, and no limit overstepped."""
    w = worlds(1)
    plan = w.plan()
    kept = better(plan)
    less = replace(w, systems=[replace(s, limit={"count": 3}) for s in w.systems])
    again = less.plan()
    again.keep(kept)
    assert broken(less, again) == []
