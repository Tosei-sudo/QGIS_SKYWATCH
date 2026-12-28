"""
撮像計画ファイル出力 on a day already begun (tsudo 2026-12-28, from the test by people who know nothing of it: 「対象日を
今日にすると、もう過ぎたパスも採用され、ファイルに出る」 → 「過ぎたパスは採用せず、『撮像時刻を超過』と出す」): a pass gone by
is not planned for, by hand neither, and is in no file; what was handed out for one before it went by stays as it was
handed out (its row, its room in the day), and is not handed out again.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from mikage.core.request import day_tool
from mikage.core.request.daily import HANDED_PAST, HELD, NO_PASS, OFF_CLOCK, OVER, PASSED, TAKEN, allocate, gather, past_text, room_text
from mikage.core.request.day_files import build_files, changed_text, day_text
from mikage.core.request.day_view import apply_change, card_json
from mikage.core.request.export import files_of, render
from mikage.core.request.passes import day_passes
from mikage.core.request.store import HistoryRow
from mikage.core.request.workflow import gone_since, history_of, keep_answers, plan_day, shots_of
from mikage.tests.test_request_passes import DAY, H, SAT, point, sub_satellite_point, system
from mikage.tests.test_plan import T

#: A satellite looking 55° aside passes this place twice on the day: about 18.7 hours and 2 hours before T.
WIDE = replace(SAT, maxOffNadir=55)
TWICE = sub_satellite_point(WIDE, T - 1120 * 60000)
MORNING, EVENING = T - 18.67 * H, T - 1.97 * H
#: Between them.
NOON = T - 10 * H


def request(i=1, **kw):
    return replace(point(i, TWICE), start=T - 21.9 * H, end=T + 1.9 * H, **kw)


def plan_of(reqs, now, sats=(WIDE,), systems=None, history=(), times=None, target=None):
    passes = day_passes(reqs, DAY, list(sats), now).leave_gone(now)
    return plan_day(reqs, DAY, systems or [system()], list(sats), {}, history, target, passes, times=times)


def handed(i=1, shot="S1", oid=11, **kw):
    return HistoryRow(run_id="RUN", run_date=T - 30 * H, day=DAY.isoformat(), request_id=f"R{i}", system="SYS", satellite="ISS", scenes=1,
                      file="old.csv", adoption=kw.pop("adoption", "不明"), shot_id=shot, object_id=oid, **kw)


def near(ms, at):
    return abs(ms - at) < 5 * 60000


def test_a_pass_gone_by_is_not_planned_for():
    before = plan_of([request()], MORNING - H).candidates[0]
    assert before.result == TAKEN and near(before.planned, MORNING)
    # At noon the morning's is gone: the evening's.
    noon = plan_of([request()], NOON).candidates[0]
    assert noon.result == TAKEN and near(noon.planned, EVENING)
    # At night none is left: held back, in no file, said in the history.
    plan = plan_of([request()], T)
    [c] = plan.candidates
    assert (c.result, c.reason) == (HELD, PASSED) and PASSED == "撮像時刻を超過"
    assert render(plan.candidates, plan.systems, DAY, T) == []
    [row] = history_of(plan, T, {})
    assert (row.result, row.reason, row.system) == (HELD, PASSED, "")


def test_nor_by_hand():
    plan = plan_of([request()], T)
    apply_change(plan, {"op": "take", "keys": ["R1"]})
    [c] = plan.candidates
    assert (c.result, c.reason) == (HELD, PASSED)
    # One of its passes left: by hand on it, past the day's limit as ever.
    plan = plan_of([request()], NOON, systems=[system(limit={"count": 0})])
    assert plan.candidates[0].reason == OVER
    apply_change(plan, {"op": "take", "keys": ["R1"]})
    [c] = plan.candidates
    assert c.result == TAKEN and near(c.planned, EVENING) and c.warnings == ["枠超過（手動で採用）"]


def test_the_other_reasons_stay():
    # A satellite ordered 6 hours ahead: the evening's pass is too soon at 18:00 before it, the morning's gone by.
    slow = replace(WIDE, leadTime=6)
    assert plan_of([request()], EVENING - 5 * H, sats=[slow]).candidates[0].reason == PASSED
    # (By hand it still goes: a pass is left that day.)
    plan = plan_of([request()], EVENING - 5 * H, sats=[slow])
    apply_change(plan, {"op": "take", "keys": ["R1"]})
    assert plan.candidates[0].result == TAKEN and plan.candidates[0].warnings == [f"{NO_PASS}（手動で採用）"]
    late = replace(request(), start=T - 12 * H)
    assert plan_of([late], EVENING - 5 * H, sats=[slow]).candidates[0].reason == NO_PASS
    # Asked at a time of day without a pass: said as before, whether the day has begun or not.
    clock = replace(request(), time_of_day="時刻", time_from="12:00", time_to="13:00")
    assert {plan_of([clock], now).candidates[0].reason for now in (MORNING - H, NOON, T)} == {OFF_CLOCK}


def test_the_passes_themselves_are_kept_apart():
    [r] = reqs = [request()]
    passes = day_passes(reqs, DAY, [WIDE], NOON)
    # Not planned here (the limit simulation, the request form): every pass.
    assert len(passes.of(r, DAY)) == 2 and passes.gone_on(r, DAY, 0) == [] and not passes.over_on(r, DAY, 0)
    passes.leave_gone(NOON)
    assert [near(o.time, EVENING) for o in passes.of(r, DAY)] == [True]
    assert [near(o.time, MORNING) for o in passes.gone_on(r, DAY, 0)] == [True] and not passes.over_on(r, DAY, 0)
    assert passes.leave_gone(T).over_on(r, DAY, 0) and passes.of(r, DAY) == []


@pytest.mark.parametrize("times", [{"S1": MORNING}, None], ids=["its shot kept", "no shot layer"])
def test_handed_out_before_it_went_by_it_stays_as_it_was(times):
    """R1 went out for the morning (its only pass left out of the evening by its period); written again at noon with R2."""
    r1, r2 = replace(request(1), end=NOON), request(2)
    plan = plan_of([r1, r2], NOON, systems=[system(limit={"count": 2})], history=[handed()], times=times)
    c = {x.request.id: x for x in plan.candidates}
    # It keeps its place in the day, on its own pass, and says so.
    assert c["R1"].result == TAKEN and near(c["R1"].planned, MORNING) and past_text(c["R1"]) == HANDED_PAST == "書き出し済み（撮像時刻を超過）"
    assert HANDED_PAST in card_json(c["R1"], NOON)["notes"] and not card_json(c["R2"], NOON)["notes"]
    assert room_text(plan.candidates, plan.systems) == {"SYS": "2/2 件・2 枚"}
    assert "（うち 書き出し済みで撮像時刻を超過 1 件: もう書き出さず、前の行を残す）" in day_text(plan, [])
    # Only the new one is written, and its row alone saved; the earlier row stays when the day is written over.
    [written] = render(plan.candidates, plan.systems, DAY, NOON)
    assert written.ids == ("R2",)
    files = files_of([written])
    rows = history_of(plan, NOON, files, "NEW")
    assert [r.request_id for r in rows] == ["R2"] and [s.request_id for s in shots_of(plan, NOON, files, "NEW")] == ["R2"]
    rewrite = keep_answers([handed(), handed(2, "S2", 12)], rows, plan.gone)
    assert rewrite.gone == [12] and rewrite.past == 1 and rewrite.rows == rows
    # Taken off or moved by hand, it stays (it is out already).
    apply_change(plan, {"op": "hold", "keys": ["R1"]})
    assert next(x for x in plan.candidates if x.request.id == "R1").result == TAKEN


def test_what_it_was_handed_out_for_takes_the_days_room():
    r1, r2 = replace(request(1), end=NOON, priority=900), request(2)
    plan = plan_of([r1, r2], NOON, systems=[system(limit={"count": 1})], history=[handed()], times={"S1": MORNING})
    c = {x.request.id: x for x in plan.candidates}
    assert c["R1"].result == TAKEN and (c["R2"].result, c["R2"].reason) == (HELD, OVER)


def test_not_handed_out_twice():
    """Handed out for the morning, with a pass left in the evening: it is out already, and does not go for that one too."""
    plan = plan_of([request()], NOON, history=[handed()], times={"S1": MORNING})
    [c] = plan.candidates
    assert c.past and near(c.planned, MORNING) and render(plan.candidates, plan.systems, DAY, NOON) == []
    # Handed out for the evening: planned (and its row replaced) as ever.
    plan = plan_of([request()], NOON, history=[handed()], times={"S1": EVENING})
    [c] = plan.candidates
    assert c.past is None and near(c.planned, EVENING) and plan.gone == frozenset()
    # The system turned the morning's down: the evening's is a new chance.
    plan = plan_of([request()], NOON, history=[handed(adoption="不採用")], times={"S1": MORNING})
    assert plan.candidates[0].past is None and near(plan.candidates[0].planned, EVENING)


def test_twice_a_day_each_time_on_its_own():
    twice = replace(request(), times_min=2, times_max=2)
    first = plan_of([twice], MORNING - H)
    assert sorted(round((c.planned - T) / H) for c in first.candidates) == [-19, -2]
    rows = [handed(occurrence=c.occurrence, shot=f"S{c.occurrence}", oid=10 + c.occurrence) for c in first.candidates]
    times = {f"S{c.occurrence}": c.planned for c in first.candidates}
    plan = plan_of([twice], NOON, history=rows, times=times)
    gone = next(c for c in plan.candidates if near(c.planned, MORNING))
    left = next(c for c in plan.candidates if near(c.planned, EVENING))
    assert gone.past and left.past is None and not gone.warnings and not left.warnings
    assert [w.ids for w in render(plan.candidates, plan.systems, DAY, NOON)] == [(left.key,)]


def test_a_part_gone_by_keeps_its_row():
    """分担: the part taken in the morning keeps its row, the parts planned anew are new rows (not given its answer)."""
    parts = [handed(shot="S1", oid=1, part=1, adoption="採用"), handed(shot="S2", oid=2, part=2)]
    plan = plan_of([request()], NOON, history=parts, times={"S1": MORNING, "S2": EVENING})
    assert plan.gone == {("R1", 1, 1, "SYS")} and plan.candidates[0].past is None
    new = replace(parts[0], object_id=None, adoption="不明")
    out = keep_answers(parts, [new], plan.gone)
    assert out.gone == [2] and out.rows == [new] and (out.past, out.kept, out.carried) == (1, 0, 0)


def test_gone_by_between_the_calculation_and_the_writing():
    plan = plan_of([request()], NOON)
    assert gone_since(plan, NOON + H) == [] and gone_since(plan, T) == ["点1"]
    built = build_files(plan, None, T, None)
    assert built.files is None and built.gone == ["点1"]
    assert changed_text(plan, built.changed, built.gone) == (
        "計算のあとに撮像時刻を超過した依頼 1 件（点1）のため書き出しを取りやめ。「計算」し直してから書き出し")
    # Held back by hand, it stops nothing.
    apply_change(plan, {"op": "hold", "keys": ["R1"]})
    assert gone_since(plan, T) == []


def test_the_fitting_without_the_time_is_as_before():
    reqs = [request()]
    cands = allocate(gather(reqs, DAY, [WIDE], {}, set()), [system()], [WIDE], day_passes(reqs, DAY, [WIDE], T), DAY)
    assert cands[0].result == TAKEN


def test_the_rows_kept_go_with_the_web_tools_result():
    from mikage.core.request.day_files import Rows

    rows = Rows([], [], [], [], "RUN", [("R1", 1, 0, "SYS")])
    assert day_tool.rows_of_json(day_tool.rows_json(rows)).gone == [("R1", 1, 0, "SYS")]
