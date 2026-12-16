"""見通し (core/plan/sight.py): the window through an opening, the passes in it, their sunlight and the request's conditions."""
import math
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from mikage.core.plan.access import PlanTarget, plan_access
from mikage.core.plan.sight import (
    JST, SIGHT_TEMPLATES, SUN_IN, SUN_NONE, SUN_OPENING, SightBox, ask_of, asks_of, azimuth_runs, box_text, clock_span, compass,
    depth_text, elevation_range, near_edge, note_of, reach, sees, sight_pass, sight_search, squint_word, sunlight, swung, window_profile,
    window_text,
)
from mikage.core.request.from_plan import requests_of_plan, with_fill
from mikage.tests.test_plan import BELOW, T, around, east, iss

ASIDE = east(BELOW, 300)

WALL = SIGHT_TEMPLATES[0][1]
EAVES = SIGHT_TEMPLATES[1][1]
TOKYO = (139.0, 35.0)
NOON = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc).timestamp() * 1000  # 12:00 JST
#: A SAR across the track only, and the same looking forward or back up to 30° (前後の傾き, maxSquint).
ACROSS = iss(sar=True, swath=12, length=10, scenesPerPass=1)
SWING = replace(ACROSS, maxSquint=30)


def test_an_obstacle_against_the_opening_of_a_point_in_it():
    """
    The point in the opening (奥行き 0) and the obstacle against it (距離 0, as ticked with the boxes at 0): higher than
    the point it hides the whole sky, lower it hides nothing (it divided by zero; sequence audit 2026-12-16).
    """
    hidden = SightBox(0, 4, 0, 4, 0, 1, 0, 3)
    assert elevation_range(hidden, 0) is None and window_profile(hidden) == []
    assert not sees(hidden, 0, 45)
    low = SightBox(0, 4, 0, 4, 0, 1, 0, 0.5)
    open_ = SightBox(0, 4, 0, 4, 0, 1)
    assert elevation_range(low, 0) == elevation_range(open_, 0) == (0.0, 90.0)
    assert window_profile(low) == window_profile(open_)


def test_the_window_along_an_azimuth():
    # Under the eaves (5 m) 3 m deep, the next building 8 m on and 10 m high: from 42° (over it) to 59° (under the eaves).
    low, high = elevation_range(EAVES, 90)
    assert low == pytest.approx(math.degrees(math.atan(10 / 11)))
    assert high == pytest.approx(math.degrees(math.atan(5 / 3)))
    assert 90 - high == pytest.approx(31.0, abs=0.1) and 90 - low == pytest.approx(47.7, abs=0.1)
    # Further off the facing both come down (the lines run longer to the wall and to the next building).
    oblique = elevation_range(EAVES, 140)
    assert oblique[0] < low and oblique[1] < high
    # Behind the opening, or past the width the depth allows: nothing.
    assert elevation_range(EAVES, 270) is None and elevation_range(EAVES, 91 + 88) is None
    narrow = SightBox(0, 1, 0, 10, 5)
    assert elevation_range(narrow, 5) is not None and elevation_range(narrow, 6) is None
    # A wall door with nothing in front: down to the horizon.
    assert elevation_range(WALL, 270)[0] == 0


def test_a_point_in_the_opening_and_one_never_seen():
    # In the opening's plane: everything in front, up to the zenith, when the point is between its bottom and top.
    assert elevation_range(SightBox(180, 2, 0, 3, 0, 1), 180) == (0.0, 90.0)
    assert elevation_range(SightBox(180, 2, 0, 3, 0, 4), 180) is None
    # The point above the opening's top and behind it: no line leaves through it.
    never = SightBox(90, 4, 0, 2, 3, 5)
    assert window_profile(never) == [] and window_text(never) == "なし"


def test_the_window_over_the_sky():
    assert window_text(EAVES) == "方位 12〜168°・入射角 31〜79°"
    assert window_text(WALL) == "方位 214〜326°・入射角 27〜90°"
    rows = window_profile(EAVES)
    assert rows[0][0] == 12 and rows[-1][0] == 168 and all(low <= high for _a, low, high in rows)
    # A window across north is one run.
    assert window_text(SightBox(0, 6, 0, 4, 2)) == "方位 304〜56°・入射角 27〜90°"
    assert azimuth_runs([350, 359, 0, 1]) == [(359, 1), (350, 350)]
    assert azimuth_runs([float(a) for a in range(355, 360)] + [0.0, 1.0, 2.0]) == [(355.0, 2.0)]
    assert azimuth_runs([float(a) for a in range(360)]) == [(0.0, 360.0)]


def test_seen_near_the_edge_and_how_deep():
    assert sees(EAVES, 90, 50) and not sees(EAVES, 90, 40) and not sees(EAVES, 90, 60) and not sees(EAVES, 90, 0)
    assert near_edge(EAVES, 90, 42.5) and near_edge(EAVES, 90, 58.5) and not near_edge(EAVES, 90, 50)
    assert near_edge(EAVES, 13, 30) is True
    # At 50° straight out: from 0.4 m (over the next building) to 4.2 m (under the eaves) deep.
    near, far = reach(EAVES, 90, 50)
    assert near == pytest.approx(10 / math.tan(math.radians(50)) - 8)
    assert far == pytest.approx(5 / math.tan(math.radians(50)))
    assert depth_text((near, far)) == "0.4〜4.2 m" and depth_text(None) == "—"
    # Off the facing, the width stops it too.
    assert reach(SightBox(0, 2, 0, 10, 5), 10, 30)[1] == pytest.approx(1 / math.tan(math.radians(10)))
    assert reach(EAVES, 270, 50) is None


def test_the_sunlight_of_an_optical_pass():
    from mikage.core.plan.orbit import sun_angles

    elevation, azimuth = sun_angles(TOKYO, NOON)
    assert 25 < elevation < 40 and 170 < azimuth < 190
    south = SightBox(180, 10, 0, 4, 2)
    assert sunlight(south, TOKYO, NOON) == SUN_IN
    # A low opening: the sun on it but not as deep as the point.
    assert sunlight(SightBox(180, 10, 0, 1, 2), TOKYO, NOON) == SUN_OPENING
    # Facing away, or behind a tall building close by: in the shade.
    assert sunlight(SightBox(0, 10, 0, 4, 2), TOKYO, NOON) == SUN_NONE
    assert sunlight(SightBox(180, 10, 0, 1, 2, 0, 3, 20), TOKYO, NOON) == SUN_NONE
    # At night.
    assert sunlight(south, TOKYO, NOON + 12 * 3600000) == SUN_NONE


def test_texts():
    assert compass(0) == "北" and compass(90) == "東" and compass(200) == "南南西" and compass(359) == "北"
    assert box_text(EAVES) == "東向き（90°）の開口部（幅 30 m・高さ 0〜5 m）、開口部から奥 3 m・高さ 0 m の点、開口部から 8 m 先に高さ 10 m の遮蔽物"
    assert box_text(WALL) == "西向き（270°）の開口部（幅 6 m・高さ 0〜4 m）、開口部から奥 2 m・高さ 0 m の点"


def test_real_passes_in_and_out_of_the_window():
    sat = iss()
    # 300 km off the track: seen from some 50° up.
    ops = plan_access([sat], [PlanTarget("p", ASIDE, [])], around(T, 120)).opportunities
    assert ops
    op = ops[0]
    assert 20 < op.elevation < 80
    toward = SightBox(op.azimuth, 50, 0, 100, 1)
    away = SightBox((op.azimuth + 180) % 360, 50, 0, 100, 1)
    seen = sight_pass(toward, op, sat, ASIDE)
    assert seen.inside and seen.depth is not None and seen.sun in (SUN_IN, SUN_OPENING, SUN_NONE)
    assert not sight_pass(away, op, sat, ASIDE).inside
    # A satellite that images in any light has no sunlight to tell.
    sar = iss(sar=True, daylight_given=False)
    assert sight_pass(toward, op, sar, ASIDE).sun is None


def picked(azimuth, elevation, ascending=False, side="right", when=NOON, name="SAR-1", squint=0.0, shift=0.0):
    op = SimpleNamespace(azimuth=azimuth, elevation=elevation, incidence=90 - elevation, ascending=ascending, side=side, time=when,
                         satellite=0, target=0, squint=squint, shift=shift)
    sat = SimpleNamespace(name=name, mode="", daylight=False)
    return sight_pass(EAVES, op, sat, TOKYO)


def test_the_request_s_conditions():
    one = picked(100, 50)
    two = picked(80, 45, when=NOON + 86400000)
    assert one.inside and two.inside
    ask = ask_of(EAVES, "倉庫の軒下", [one, two])
    assert (ask.orbit_dir, ask.look_side) == ("降交", "右") and not ask.warnings
    # The window along both lines of sight, rounded inwards, each pass chosen inside.
    spans = [elevation_range(EAVES, a) for a in (100, 80)]
    assert ask.incidence_min == math.ceil(max(90 - s[1] for s in spans))
    assert ask.incidence_max == math.floor(min(90 - s[0] for s in spans))
    assert ask.incidence_min <= 40 and ask.incidence_max >= 45
    assert ask.note.startswith("見通し（倉庫の軒下）: 東向き（90°）の開口部")
    assert "窓は方位 12〜168°・入射角 31〜79°。" in ask.note
    assert "\n見通しから: 12/01 12:00 SAR-1（入射角 40.0°）、12/02 12:00 SAR-1（入射角 45.0°）" in ask.note
    assert set(ask.fill()) == {"orbit_dir", "look_side", "incidence_min", "incidence_max", "note"}
    # Both ways: the direction left to any, the incidence as wide as either, and the person told.
    mixed = ask_of(EAVES, "", [one, picked(80, 45, ascending=True, side="left")])
    assert (mixed.orbit_dir, mixed.look_side) == ("任意", "任意") and mixed.warnings
    assert mixed.note.startswith("見通し: ")
    # A pass on the window's edge stays inside the range.
    edge = picked(90, math.degrees(math.atan(5 / 3)) - 0.2)
    assert edge.edge
    assert ask_of(EAVES, "", [edge]).incidence_min <= edge.op.incidence
    # Nothing chosen in the window: no conditions.
    assert ask_of(EAVES, "", [picked(270, 50)]).incidence_min is None


def test_many_passes_in_the_note():
    picks = [picked(90, 50, when=NOON + i * 86400000) for i in range(7)]
    assert note_of(EAVES, "x", picks).endswith(" ほか 2 回")


def test_the_request_takes_the_conditions():
    sat = iss()
    ops = plan_access([sat], [PlanTarget("倉庫", BELOW, [])], around(T, 120)).opportunities[:1]
    fill = {"orbit_dir": "降交", "look_side": "右", "incidence_min": 31.0, "incidence_max": 48.0, "note": "見通し: …"}
    ids = iter(["R1"])
    made = requests_of_plan(ops, [sat], [PlanTarget("倉庫", BELOW, [])], lambda: next(ids), fill=fill)
    assert len(made) == 1
    req = made[0]
    assert (req.orbit_dir, req.look_side, req.incidence_min, req.incidence_max, req.note) == ("降交", "右", 31.0, 48.0, "見通し: …")
    assert req.category == "臨時" and req.shape_kind == "点"
    with pytest.raises(ValueError):
        with_fill(req, {"no_such": 1})


# --- Looking forward or back (前後の傾き) ------------------------------------------------------


def test_a_satellite_looking_forward_or_back_sees_through_the_window():
    target = PlanTarget("p", ASIDE, [])
    options = around(T, 120)
    across = plan_access([ACROSS], [target], options).opportunities[0]
    # A narrow opening 25° off the pass's line of sight: missed across the track.
    box = SightBox((across.azimuth + 25) % 360, 2, 0, 100, 4)
    assert not sees(box, across.azimuth, across.elevation)
    ops, problems = sight_search([ACROSS, SWING], target, options, box)
    assert problems == [] and len(ops) == 2
    by = {op.satellite: op for op in ops}
    assert not swung(by[0]) and not sees(box, by[0].azimuth, by[0].elevation)
    turned = by[1]
    # The same pass a few seconds off its closest approach, its line of sight in the window.
    assert swung(turned) and sees(box, turned.azimuth, turned.elevation)
    assert abs(turned.time - turned.shift - across.time) < 1000 and 0 < abs(turned.squint) <= 30
    assert squint_word(turned) == f"{'前' if turned.squint > 0 else '後'} {abs(turned.squint):.1f}°"
    assert squint_word(across) == ""
    # The other way round: looking the other way.
    back = sight_search([SWING], target, options, SightBox((across.azimuth - 25) % 360, 2, 0, 100, 4))[0]
    assert len(back) == 1 and swung(back[0]) and back[0].squint * turned.squint < 0
    # Seen across the track already: that pass, not turned.
    same = sight_search([SWING], target, options, SightBox(across.azimuth, 2, 0, 100, 4))[0]
    assert len(same) == 1 and not swung(same[0]) and same[0].time == across.time
    # What is done to each plan's result (the outages) is done to both, with their own satellites.
    told = []
    sight_search([ACROSS, SWING], target, options, box, after=lambda _result, sats: told.append(len(sats)))
    assert told == [2, 1]


def test_passes_looking_forward_or_back_ask_for_their_clock():
    one = picked(100, 50)
    late = picked(80, 45, when=NOON + 86400000 + 120000, squint=8.2, shift=-30000)  # 12:02 the next day
    across, turned = asks_of(EAVES, "倉庫の軒下", [one, late])
    assert not across.swung and across.incidence_min is not None and "前 8.2°" not in across.note
    assert set(across.fill()) == {"orbit_dir", "look_side", "incidence_min", "incidence_max", "note"}
    # Their closest approach is outside the window: no angles, their clock 5 minutes either side.
    assert turned.swung and (turned.time_of_day, turned.time_from, turned.time_to) == ("時刻", "11:57", "12:07")
    assert turned.incidence_min is None and turned.incidence_max is None
    assert (turned.orbit_dir, turned.look_side) == ("降交", "右")
    assert "見通しから: 12/02 12:02 SAR-1（入射角 45.0°、前 8.2°）" in turned.note
    assert turned.fill()["time_of_day"] == "時刻" and turned.fill()["time_to"] == "12:07"
    # One kind chosen: one request.
    assert len(asks_of(EAVES, "", [one])) == 1 and asks_of(EAVES, "", [late])[0].swung
    assert asks_of(EAVES, "", [picked(270, 50)]) == []


def test_the_clock_of_passes():
    def at(h, m, s=0):
        return datetime(2026, 12, 1, h, m, s, tzinfo=JST).timestamp() * 1000

    assert clock_span([at(10, 30), at(10, 41, 30)]) == ("10:25", "10:47")
    # Round midnight: the short way.
    assert clock_span([at(23, 58), at(0, 3)]) == ("23:53", "00:08")
    assert clock_span([at(0, 2)]) == ("23:57", "00:07")
    assert clock_span([]) == ("", "")
    # All day round: any time.
    assert clock_span([at(0, 0) + m * 60000 for m in range(0, 1440, 10)]) == ("00:00", "23:59")
