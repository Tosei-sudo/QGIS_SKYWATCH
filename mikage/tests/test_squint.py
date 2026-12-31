"""
前後の傾き（SAR のスクイント角, tsudo 2026-11-29: 「SARのスクイントをシュミレーション、計画で対応してほしい」):
a satellite (`MAX_SQUINT` of the satellite catalog, role `maxSquint`) or a sensor mode may look forward or back from
across its track, up to an angle. The imaging plan then takes a point at the moment of the pass with the least squint
that suits its conditions (視線の方位, the incidence, a caller's own `look`) when the closest moment does not; the
day's work slides a shot its satellite's interval leaves no room for; the pass dock draws what it reaches then.
"""
from __future__ import annotations

import math
from dataclasses import replace

from mikage.core.config import parse_config
from mikage.core.plan.access import in_azimuths, least_squint, look_once, plan_access, satrec_of, squint_span
from mikage.core.plan.modes import SensorMode, sensor_catalog_of, sensor_mode_of, with_modes
from mikage.core.plan.output import plan_csv, plan_features, sorted_ops, squint_text, squint_title
from mikage.core.plan.satellites import MAX_SQUINT, satellite_catalog_of, satellite_of, squint_of
from mikage.core.plan.scene import pass_shapes
from mikage.core.plan.track import satellite_track
from mikage.core.request.daily import BUSY, TAKEN
from mikage.core.request.export import Context, raw_value
from mikage.tests.test_plan import BELOW, LINE1, LINE2, T, around, east, iss, near, point
from mikage.tests.test_request_passes import DAY, fit, point as request_at

#: About 30° off the nadir to the east of the pass at T.
TARGET = east(BELOW, 250)
CATALOG = {"url": "https://gis.example/arcgis/rest/services/S/FeatureServer/0",
           "fields": {"name": "SAT_NAME", "tle1": "TLE_LINE1", "tle2": "TLE_LINE2", "sensor": "SENSOR", "maxSquint": "MAX_SQUINT"}}
SAR = iss(sar=True, swath=12, length=10, scenesPerPass=1)


def ops(sat, options, target=TARGET):
    return near(plan_access([sat], [point("p", target)], options).opportunities, T, 600000)


# --- The settings ------------------------------------------------------------------------------


def test_read_from_the_satellite_catalog_and_kept_within_range():
    problems: list[str] = []
    catalog = satellite_catalog_of(CATALOG, problems, 0)
    assert problems == [] and catalog.fields["maxSquint"] == "MAX_SQUINT"

    def read(value):
        return satellite_of({"SAT_NAME": "X", "TLE_LINE1": LINE1, "TLE_LINE2": LINE2, "MAX_SQUINT": value}, catalog)

    assert read(20).maxSquint == 20
    assert read("12.5").maxSquint == 12.5
    # Empty: the catalog's default (0 unless `defaults.maxSquint`), i.e. across the track only, as before.
    assert read(None).maxSquint == 0 and read("").maxSquint == 0
    assert read(95).maxSquint == MAX_SQUINT and read(-5).maxSquint == 0
    assert squint_of(None) is None and squint_of(True) is None and squint_of(30) == 30
    wide = satellite_catalog_of({**CATALOG, "defaults": {"maxSquint": 15}}, problems, 0)
    assert satellite_of({"SAT_NAME": "X", "TLE_LINE1": LINE1, "TLE_LINE2": LINE2}, wide).maxSquint == 15


def test_a_mode_says_its_own_else_the_satellite_s():
    problems: list[str] = []
    table = sensor_catalog_of({"url": "https://gis.example/arcgis/rest/services/S/FeatureServer/1",
                               "fields": {"sensor": "SENSOR", "mode": "SENSOR_MODE", "maxSquint": "MAX_SQUINT"}}, problems, 0)
    assert problems == []
    spot = sensor_mode_of({"SENSOR": "SAR-X", "SENSOR_MODE": "SPOT", "MAX_SQUINT": 30}, table)
    strip = sensor_mode_of({"SENSOR": "SAR-X", "SENSOR_MODE": "STRIP", "MAX_SQUINT": None}, table)
    sat = replace(SAR, sensor="SAR-X", maxSquint=10)
    got = {s.mode: s.maxSquint for s in with_modes([sat], [spot, strip])}
    assert got == {"SPOT": 30, "STRIP": 10}
    # Written in the settings file too.
    config, problems = parse_config({"sensorCatalogs": [{"sensors": [{"sensor": "SAR-X", "maxSquint": 5, "modes": [
        {"mode": "SPOT", "maxSquint": 25}, {"mode": "STRIP"}]}]}]})
    modes = config.sensor_catalogs[0].modes
    assert [m.maxSquint for m in modes] == [25, 5]
    assert SensorMode("S").maxSquint is None


# --- The imaging plan --------------------------------------------------------------------------


def test_across_the_track_when_nothing_asks_otherwise():
    plain = ops(SAR, around(T))
    able = ops(replace(SAR, maxSquint=25), around(T))
    assert len(plain) == len(able) == 1
    a, b = plain[0], able[0]
    assert (a.time, a.offNadir, a.azimuth) == (b.time, b.offNadir, b.azimuth)
    assert b.squint == 0 and b.shift == 0
    assert 20 < a.offNadir < 35


def test_looks_forward_or_back_to_be_seen_from_an_azimuth():
    [broadside] = ops(SAR, around(T))
    az = broadside.azimuth
    for wanted, nearest in ((((az - 30) % 360, (az - 20) % 360), (az - 20) % 360), (((az + 20) % 360, (az + 30) % 360), (az + 20) % 360)):
        options = replace(around(T), azimuth=wanted)
        # Across the track only: it is not seen from there.
        assert ops(SAR, options) == []
        [op] = ops(replace(SAR, maxSquint=40), options)
        assert in_azimuths(op.azimuth, wanted) and 0 < abs(op.squint) <= 40
        # The least squint: the edge of the span nearest across the track.
        assert abs((op.azimuth - nearest + 540) % 360 - 180) < 0.5
        # Forward (positive) before the closest moment, back after it; its angles are those then.
        assert (op.squint > 0) == (op.shift < 0) and abs(op.time - op.shift - broadside.time) < 1000
        assert op.offNadir > broadside.offNadir and op.incidence > broadside.incidence
    # Too far round for its limit.
    assert ops(replace(SAR, maxSquint=5), replace(around(T), azimuth=((az + 20) % 360, (az + 30) % 360))) == []


def test_the_limits_are_those_of_the_line_of_sight_then():
    [broadside] = ops(SAR, around(T))
    # A larger incidence than across the track: looking forward or back gives it.
    higher = replace(around(T), minIncidence=broadside.incidence + 2)
    assert ops(SAR, higher) == []
    [op] = ops(replace(SAR, maxSquint=40), higher)
    assert op.incidence >= broadside.incidence + 2 - 1e-6 and op.squint != 0
    # It does not bring a point closer to the nadir than across the track, nor turn it further than its off-nadir limit.
    assert ops(replace(SAR, maxSquint=40, minOffNadir=broadside.offNadir + 3), around(T)) == []
    assert ops(replace(SAR, maxSquint=40, maxOffNadir=broadside.offNadir + 1), higher) == []


def test_a_caller_s_own_condition_on_the_line_of_sight():
    seen = []

    [broadside] = ops(SAR, around(T))

    def later(target, ms, azimuth, elevation):
        seen.append((target, ms, azimuth, elevation))
        return ms > broadside.time + 20000

    [op] = ops(replace(SAR, maxSquint=40), replace(around(T), look=later))
    assert op.time > broadside.time + 20000 and op.squint < 0
    assert seen and all(t == 0 and 0 <= a < 360 and 0 < e <= 90 for t, _, a, e in seen)


def test_least_squint_finds_the_moment_nearest_across_the_track():
    orbit = satrec_of(SAR)
    [broadside] = ops(SAR, around(T))
    found = least_squint(orbit, TARGET, broadside.time, 30, lambda l: abs(l.squint) >= 10)
    assert found is not None and 10 <= abs(found.squint) < 10.3
    assert least_squint(orbit, TARGET, broadside.time, 5, lambda l: abs(l.squint) >= 10) is None
    one = look_once(orbit, TARGET, broadside.time)
    assert abs(one.squint) < 0.5 and abs(one.offNadir - broadside.offNadir) < 0.01 and abs(one.across - one.offNadir) < 0.1


def test_the_span_it_could_take_the_point_in():
    sat = replace(SAR, maxSquint=20)
    [op] = ops(sat, replace(around(T), squintSpans=True))
    first, last, a, b = op.squintSpan
    assert first < op.time < last and 20000 < op.time - first < 120000
    assert abs((a - b + 540) % 360 - 180) > 20
    assert squint_span(SAR, satrec_of(SAR), TARGET, op.time) is None
    assert "前後に傾けると" in squint_title(op, sat) and squint_title(op, SAR).startswith("この衛星は前後の傾けなし")


def test_list_csv_and_layer_show_it_only_for_satellites_that_can():
    sat = replace(SAR, maxSquint=40)
    [broadside] = ops(SAR, around(T))
    [op] = ops(sat, replace(around(T), azimuth=((broadside.azimuth + 10) % 360, (broadside.azimuth + 20) % 360)))
    assert squint_text(op, sat) == f"後 {math.floor(abs(op.squint) * 10 + 0.5) / 10:g}°" and squint_text(broadside, SAR) == "—"
    assert squint_text(replace(op, squint=0.02), sat) == "0°"
    head = plan_csv([op], [sat], [point("p", TARGET)]).splitlines()[0]
    assert "前後の傾き（前が正）" in head and "視線の方位" in head
    assert "前後の傾き" not in plan_csv([broadside], [SAR], [point("p", TARGET)]).splitlines()[0]
    layer = plan_features([op], [sat], [point("p", TARGET)], False)
    assert {"squint", "azimuth"} <= {f.name for f in layer.fields} and layer.features[0][1]["squint"] == round(op.squint, 2)
    assert sorted_ops([op, broadside], "squint", False, [sat], [point("p", TARGET)])[0] is op
    # On the map: the line of sight from the target to where the satellite is over then.
    shapes = pass_shapes(sat, point("p", TARGET), op)
    assert shapes.sight == [TARGET, shapes.position]
    assert pass_shapes(SAR, point("p", TARGET), broadside).sight is None


def test_squinted_points_take_a_scene_of_their_own_when_combined():
    from mikage.core.plan.cover import shared_scene

    sat = replace(SAR, maxSquint=40)
    [broadside] = ops(SAR, around(T))
    [op] = ops(sat, replace(around(T), azimuth=((broadside.azimuth + 10) % 360, (broadside.azimuth + 20) % 360)))
    members, window = shared_scene(op, [broadside], sat)
    assert members == [op] and window == op.window


# --- The day's work ----------------------------------------------------------------------------


def test_a_shot_the_interval_leaves_no_room_for_slides_looking_back():
    # 20 s on along the track, the same distance across: within half a minute of the first.
    first = request_at(1, TARGET, 300)
    second = request_at(2, east(_along(20), 250))
    tight = replace(SAR, minInterval=0.5)
    c = {x.request.id: x for x in fit([first, second], sats=[tight])[0]}
    assert c["R1"].result == TAKEN and (c["R2"].result, c["R2"].reason) == ("見送り", BUSY)
    able = replace(tight, maxSquint=25)
    out, systems = fit([first, second], sats=[able])
    c = {x.request.id: x for x in out}
    assert c["R1"].result == c["R2"].result == TAKEN and not c["R2"].merged
    one, two = c["R1"].shots[0], c["R2"].shots[0]
    assert one.shift == 0 and one.squint == 0
    assert two.shift > 0 and two.squint < 0 and abs(two.squint) <= 25
    assert two.start >= one.end + 30000 - 1
    ctx = Context(systems[0], DAY, T)
    assert raw_value(c["R2"], "passSquint", ctx) == round(two.squint, 2) and raw_value(c["R1"], "passSquint", ctx) == 0
    assert raw_value(c["R2"], "passTime", ctx) == two.middle
    assert raw_value(c["R2"], "passIncidence", ctx) > raw_value(c["R1"], "passIncidence", ctx)
    # Too little to clear it: held back as before.
    small = {x.request.id: x for x in fit([first, second], sats=[replace(tight, maxSquint=2)])[0]}
    assert (small["R2"].result, small["R2"].reason) == ("見送り", BUSY)


def test_a_shot_looking_forward_or_back_takes_no_other_request():
    from mikage.core.request.daily import gather
    from mikage.core.request.model import jst_day
    from mikage.core.request.passes import day_passes
    from mikage.core.request.shots import Book

    able = replace(SAR, minInterval=0.5, maxSquint=25, scenesPerPass=4)
    reqs = [request_at(1, TARGET, 300), request_at(2, east(_along(20), 250))]
    day = jst_day(T)
    passes = day_passes(reqs, day, [able])
    book = Book([able], passes)
    cands = gather(reqs, day, [able], {}, set())
    for c in cands:
        [placed] = book.new_shots(c, 0, passes.of(c.request, day, 0))
        book.take(c, placed)
    slid = [s for s in book.shots if s.shift]
    assert len(slid) == 1
    near_it = request_at(3, east(_along(21), 250))
    [c3] = gather([near_it], day, [able], {}, set())
    passes3 = day_passes([near_it], day, [able])
    assert all(p.into is not slid[0] for p in book.joins(c3, 0, passes3.of(near_it, day, 0), True))


def _along(seconds: float):
    from mikage.core.plan.scene import sub_satellite_point

    return sub_satellite_point(SAR, T + seconds * 1000)


# --- The pass dock -----------------------------------------------------------------------------


def test_the_pass_dock_draws_what_it_reaches_looking_forward_or_back():
    sat = replace(SAR, maxSquint=20, lookSide="right", minOffNadir=15)
    track = satellite_track(sat, T - 900000, T + 900000, 10, at=T)
    assert len(track.squint) == 1 and len(track.squint[0]) > 10 and track.squint[0][0] == track.squint[0][-1]
    assert satellite_track(SAR, T - 900000, T + 900000, 10, at=T).squint == []
    assert satellite_track(sat, T - 900000, T + 900000, 10).squint == []
    both = satellite_track(replace(sat, lookSide="both", minOffNadir=0), T - 900000, T + 900000, 10, at=T)
    assert len(both.squint) == 1
    # The reach then spans the track forward and back of where the satellite is.
    lats = [p[1] for p in both.squint[0]]
    here = track.track[[i for i, t in enumerate(track.times) if t == T][0]][1]
    assert min(lats) < here < max(lats)


def test_a_request_made_from_a_squinted_opportunity_says_so_in_its_note():
    from mikage.core.request.from_plan import shot_note

    sat = replace(SAR, maxSquint=40)
    [broadside] = ops(SAR, around(T))
    [op] = ops(sat, replace(around(T), azimuth=((broadside.azimuth + 10) % 360, (broadside.azimuth + 20) % 360)))
    assert f"・後 {abs(op.squint):.1f}°・方位 {op.azimuth:.0f}°）" in shot_note([op], [sat])
    assert "方位" not in shot_note([broadside], [SAR])
