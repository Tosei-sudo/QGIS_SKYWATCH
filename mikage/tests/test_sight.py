"""見通し (core/plan/sight.py): the window through an opening, the passes in it, their sunlight and the request's conditions."""
import math
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from mikage.core.plan.access import PlanTarget, plan_access
from mikage.core.plan.sight import (
    SIGHT_TEMPLATES, SUN_IN, SUN_NONE, SUN_OPENING, SightBox, ask_of, azimuth_runs, box_text, compass, depth_text, elevation_range,
    near_edge, note_of, reach, sees, sight_pass, sunlight, window_profile, window_text,
)
from mikage.core.request.from_plan import requests_of_plan, with_fill
from mikage.tests.test_plan import BELOW, T, around, east, iss

ASIDE = east(BELOW, 300)

WALL = SIGHT_TEMPLATES[0][1]
EAVES = SIGHT_TEMPLATES[1][1]
TOKYO = (139.0, 35.0)
NOON = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc).timestamp() * 1000  # 12:00 JST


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
    assert box_text(EAVES) == "東向き（90°）の口（幅 30 m・高さ 0〜5 m）、口から奥 3 m・高さ 0 m の点、口から 8 m 先に高さ 10 m の遮蔽物"
    assert box_text(WALL) == "西向き（270°）の口（幅 6 m・高さ 0〜4 m）、口から奥 2 m・高さ 0 m の点"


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


def picked(azimuth, elevation, ascending=False, side="right", when=NOON, name="SAR-1"):
    op = SimpleNamespace(azimuth=azimuth, elevation=elevation, incidence=90 - elevation, ascending=ascending, side=side, time=when,
                         satellite=0, target=0)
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
    assert ask.note.startswith("見通し（倉庫の軒下）: 東向き（90°）の口")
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
