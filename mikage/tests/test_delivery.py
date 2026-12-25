"""
入手時間の試算 (tsudo, 2026-12-25): the ground stations' tables (`groundStations`), which stations a satellite uses, the
steps its pictures go through, and when they are registered.
"""
from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, EsriError
from mikage.core.plan.access import plan_access
from mikage.core.plan.delivery import (
    Contacts, add_deliveries, deliver, next_open, routes_of, run_steps, span_text, way_lines,
)
from mikage.core.plan.orbit import Orbit, dot, ecef_of, norm, sub, up_of
from mikage.core.plan.output import plan_csv, plan_features, sorted_ops
from mikage.core.plan.satellites import sample_satellites, satellite_catalog_of, satellite_of
from mikage.core.plan.stations import DownlinkNetwork, GroundStation, ProcessStep, StationLink, load_network
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_plan import DAY, EPOCH, LINE1, LINE2, around, iss, point

JST = timezone(timedelta(hours=9))
MIN = 60_000
BASE = "https://x/arcgis/rest/services/MIKAGE/FeatureServer"
S, D, I = "esriFieldTypeString", "esriFieldTypeDouble", "esriFieldTypeInteger"
KATSUURA = GroundStation("GS-000001", "勝浦局", 140.3, 35.15)
HOKKAIDO = GroundStation("GS-000002", "北海道局", 143.2, 42.6)
SVALBARD = GroundStation("GS-000003", "北欧局", 15.4, 78.2)


def jst(*a) -> float:
    return datetime(*a, tzinfo=JST).timestamp() * 1000


def network(links=(), steps=(), stations=(KATSUURA, HOKKAIDO, SVALBARD)) -> DownlinkNetwork:
    return DownlinkNetwork(tuple(stations), tuple(links), tuple(steps))


def step(name, typical, long=None, **kw) -> ProcessStep:
    return ProcessStep(name, typical, typical if long is None else long, **kw)


# --- The settings and the tables -----------------------------------------------------------------


def test_the_settings_name_the_three_tables():
    config, problems = parse_config({"groundStations": {"url": f"{BASE}/65", "links": f"{BASE}/66",
                                                        "steps": {"url": f"{BASE}/67", "fields": {"typical": "MEDIAN_MIN"}}}})
    s = config.ground_stations
    assert problems == [] and s.table.url == f"{BASE}/65" and s.links.fields["receive"] == "RECEIVE_MIN"
    assert s.steps.fields["typical"] == "MEDIAN_MIN" and s.steps.fields["name"] == "STEP_NAME"
    assert parse_config({})[0].ground_stations is None


def test_settings_that_cannot_be_used_say_why():
    # The coordinates once written in the settings file: into the table now.
    config, problems = parse_config({"groundStations": [{"name": "勝浦", "lon": 140.3, "lat": 35.15}]})
    assert config.ground_stations is None and len(problems) == 1 and "座標の配列は使用不可" in problems[0]
    config, problems = parse_config({"groundStations": f"{BASE}/65"})
    assert config.ground_stations.links is None and "groundStations.links" in problems[0]
    assert "groundStations.station は使用不可のキー" in parse_config({"groundStations": {"url": f"{BASE}/65", "links": f"{BASE}/66", "station": 1}})[1][0]


def _tables():
    fake = FakeEsri()
    fake.layers[f"{BASE}/65"] = stations = FakeLayer({"STATION_ID": S, "STATION_NAME": S, "OPERATOR_NAME": S, "MIN_ELEVATION": D, "NOTE": S})
    fake.layers[f"{BASE}/66"] = links = FakeLayer({"LINK_ID": S, "STATION_ID": S, "SAT_ID": S, "SYSTEM_NAME": S, "RECEIVE_MIN": D, "WAIT_MIN": D,
                                                   "WAIT_LONG_MIN": D, "NOTE": S}, geometry=None)
    fake.layers[f"{BASE}/67"] = steps = FakeLayer({"STEP_ID": S, "STEP_NAME": S, "STEP_ORDER": I, "SAT_ID": S, "SYSTEM_NAME": S, "STATION_ID": S,
                                                   "SENSOR_TYPE": S, "TYPICAL_MIN": D, "LONG_MIN": D, "TIME_FROM": S, "TIME_TO": S,
                                                   "WEEKDAYS_ONLY": I, "SOURCE": S, "NOTE": S}, geometry=None)
    settings = parse_config({"groundStations": {"url": f"{BASE}/65", "links": f"{BASE}/66", "steps": f"{BASE}/67"}})[0].ground_stations
    return fake, stations, links, steps, settings


def test_the_tables_are_read_with_what_cannot_be_used_of_them():
    fake, stations, links, steps, settings = _tables()
    stations.add({"STATION_ID": "GS-000001", "STATION_NAME": "勝浦局", "OPERATOR_NAME": "A 社", "MIN_ELEVATION": 7}, {"x": 140.3, "y": 35.15})
    stations.add({"STATION_ID": "GS-000002", "STATION_NAME": "北海道局", "MIN_ELEVATION": 95}, {"x": 143.2, "y": 42.6})
    stations.add({"STATION_ID": "GS-000002", "STATION_NAME": "二重"}, {"x": 1, "y": 2})
    stations.add({"STATION_ID": "GS-000004", "STATION_NAME": "位置なし"}, None)
    links.add({"LINK_ID": "a", "STATION_ID": "GS-000001", "SYSTEM_NAME": "SYS-A", "RECEIVE_MIN": 6})
    links.add({"LINK_ID": "b", "STATION_ID": "GS-000002", "SAT_ID": "SAT-000009", "WAIT_MIN": 120})
    links.add({"LINK_ID": "c", "STATION_ID": "GS-000009", "SYSTEM_NAME": "SYS-A"})
    links.add({"LINK_ID": "d", "STATION_ID": "GS-000001"})
    steps.add({"STEP_ID": "STEP-000002", "STEP_NAME": "検疫", "STEP_ORDER": 2, "TYPICAL_MIN": 40, "LONG_MIN": 90, "TIME_FROM": "8:00", "TIME_TO": "20:00",
               "WEEKDAYS_ONLY": 1, "SOURCE": "2026 年 9〜11 月 312 件"})
    steps.add({"STEP_ID": "STEP-000001", "STEP_NAME": "画像化処理", "STEP_ORDER": 1, "TYPICAL_MIN": 20, "LONG_MIN": 10})
    steps.add({"STEP_ID": "STEP-000003", "STEP_NAME": "転送", "STEP_ORDER": 3})
    steps.add({"STEP_ID": "STEP-000004", "STEP_NAME": "点検", "STEP_ORDER": 4, "TYPICAL_MIN": 5, "TIME_FROM": "朝"})
    found = load_network(EsriClient(fake), settings)
    assert [(g.id, g.name, g.min_elevation, g.operator) for g in found.stations] == [("GS-000001", "勝浦局", 7, "A 社"), ("GS-000002", "北海道局", 5, "")]
    assert [(k.id, k.station, k.satellite, k.system, k.receive, k.wait, k.wait_long) for k in found.links] == [
        ("a", "GS-000001", "", "SYS-A", 6, None, None), ("b", "GS-000002", "SAT-000009", "", 0, 120, 120)]
    # (A longer time below the usual one is the usual one.)
    assert [(s.name, s.typical, s.long, s.hours_text()) for s in found.steps] == [
        ("画像化処理", 20, 20, ""), ("検疫", 40, 90, "平日 08:00〜20:00"), ("点検", 5, 5, "")]
    text = "\n".join(found.problems)
    assert len(found.problems) == 7 and "二重" in text and "GS-000009" in text and "「転送」: 標準の分なし" in text and "「朝〜」" in text


def test_a_table_without_its_columns_is_said():
    fake, _stations, _links, steps, settings = _tables()
    del steps.types["TYPICAL_MIN"]
    with pytest.raises(EsriError, match="処理の工程の表に必要な項目なし（管理者に連絡: TYPICAL_MIN）"):
        load_network(EsriClient(fake), settings)


# --- Which stations, which steps -----------------------------------------------------------------


def test_a_satellites_own_stations_stand_for_its_systems():
    """tsudo 2026-12-25: 「同じシステムでも衛星ごとに地上局選べる？」"""
    net = network([StationLink("GS-000001", system="SYS-A"), StationLink("GS-000002", system="sys a"), StationLink("GS-000003", satellite="SAT-000002")])

    def used(sat_id, system):
        return [g.name for g, _link in net.links_of(sat_id, system)]

    assert used("SAT-000001", "SYS-A") == ["勝浦局", "北海道局"]
    assert used("SAT-000002", "SYS-A") == ["北欧局"]
    assert used("SAT-000001", "SYS-B") == [] and used("", "") == []


def test_the_step_that_says_the_most_about_the_picture():
    net = network(steps=[
        step("検疫", 40, order=2, id="1"), step("検疫", 10, order=2, system="SYS-A", id="2"), step("検疫", 0, order=2, satellite="SAT-000001", id="3"),
        step("画像化処理", 20, order=1, kind="光学", id="4"), step("画像化処理", 50, order=1, kind="レーダー", id="5"),
        step("転送", 15, order=3, station="GS-000003", id="6"),
    ])

    def way(sat_id, system, station, kind):
        return [(s.name, s.typical) for s in net.steps_of(sat_id, system, station, kind)]

    assert way("SAT-000009", "SYS-B", "GS-000001", "光学") == [("画像化処理", 20), ("検疫", 40)]
    assert way("SAT-000009", "SYS-A", "GS-000003", "SAR") == [("画像化処理", 50), ("検疫", 10), ("転送", 15)]
    # (0 minutes: it does not go through it. One column each: the satellite's before the system's.)
    assert way("SAT-000001", "SYS-A", "GS-000001", "光学") == [("画像化処理", 20)]


# --- The working hours ---------------------------------------------------------------------------


def test_a_step_waits_for_its_working_hours():
    day = step("検疫", 40, hours=(480, 1200))
    assert next_open(jst(2026, 12, 25, 7, 0), day) == jst(2026, 12, 25, 8, 0)
    assert next_open(jst(2026, 12, 25, 19, 59), day) == jst(2026, 12, 25, 19, 59)
    assert next_open(jst(2026, 12, 25, 20, 0), day) == jst(2026, 12, 26, 8, 0)
    # 平日だけ: from Friday evening to Monday morning.
    assert next_open(jst(2026, 12, 25, 20, 0), replace(day, weekdays=True)) == jst(2026, 12, 28, 8, 0)
    assert next_open(jst(2026, 12, 26, 3, 0), step("点検", 5, weekdays=True)) == jst(2026, 12, 28, 0, 0)
    # Past midnight: 22:00〜02:00.
    night = step("転送", 5, hours=(1320, 120))
    assert next_open(jst(2026, 12, 25, 1, 0), night) == jst(2026, 12, 25, 1, 0)
    assert next_open(jst(2026, 12, 25, 2, 0), night) == jst(2026, 12, 25, 22, 0)


def test_the_steps_one_after_another():
    legs = run_steps(jst(2026, 12, 25, 19, 0), [step("画像化処理", 50, 110), step("検疫", 40, 90, hours=(480, 1200))])
    # Begun within the hours, it runs to its end after them.
    assert [(x.start, x.end) for x in legs] == [(jst(2026, 12, 25, 19, 0), jst(2026, 12, 25, 19, 50)), (jst(2026, 12, 25, 19, 50), jst(2026, 12, 25, 20, 30))]
    long = run_steps(jst(2026, 12, 25, 19, 0), [x.step for x in legs], long=True)
    assert long[1].start == jst(2026, 12, 26, 8, 0) and long[1].waited == (11 * 60 + 10) * MIN and long[1].end == jst(2026, 12, 26, 9, 30)


# --- The passes over a station -------------------------------------------------------------------


def _all_passes(tle, station, start, hours):
    """The passes over a station by looking every five seconds (the check of Contacts' leaps)."""
    orbit, site, up = Orbit(*tle), ecef_of((station.lon, station.lat)), up_of((station.lon, station.lat))
    low, out, on = math.sin(math.radians(station.min_elevation)), [], None
    for t in range(int(start), int(start + hours * 3600_000), 5000):
        d = sub(orbit.state(t).r, site)
        if dot(d, up) / norm(d) >= low:
            on = t if on is None else on
        elif on is not None:
            out.append((on, t))
            on = None
    return out


@pytest.mark.parametrize("station", [KATSUURA, HOKKAIDO, SVALBARD, GroundStation("GS-9", "赤道の高い仰角", 100.0, 1.0, 30)])
@pytest.mark.parametrize("k", [0, 1])
def test_the_first_pass_long_enough(station, k):
    sat = sample_satellites()[k]
    passes = _all_passes((sat.tle1, sat.tle2), station, EPOCH, 48)
    contacts = Contacts(sat.tle1, sat.tle2)
    for after in range(int(EPOCH), int(EPOCH + DAY), 97 * MIN):
        for minutes in (0, 6):
            if any(abs(b - max(a, after) - minutes * MIN) < 10_000 for a, b in passes):
                continue  # (Too near to tell by looking every five seconds.)
            wanted = next((max(a, after) for a, b in passes if b - max(a, after) >= max(minutes * MIN, 5000)), None)
            found = contacts.first(station, after, minutes)
            if wanted is None or wanted > after + DAY:
                assert found is None
            else:
                assert found == pytest.approx(wanted, abs=6000)


def test_a_station_never_seen():
    # The ISS never comes over Svalbard; each question costs little (the leaps over what is out of sight).
    contacts = Contacts(LINE1, LINE2)
    assert contacts.first(SVALBARD, EPOCH, 0) is None and contacts.first(SVALBARD, EPOCH + DAY, 0) is None


# --- The whole way ---------------------------------------------------------------------------------


STEPS = [step("画像化処理", 20, 45, order=1), step("検疫", 40, 90, order=2)]


def test_the_station_whose_picture_is_registered_first():
    sat = replace(sample_satellites()[0], satId="SAT-000001")
    both = network([StationLink("GS-000001", system="A", receive=5), StationLink("GS-000003", system="A", receive=5)],
                   [*STEPS, step("海外からの転送", 3000, station="GS-000003", order=3)])
    contacts = Contacts(sat.tle1, sat.tle2)
    routes = routes_of(both, sat, "A")
    at = EPOCH + 120 * MIN
    alone = {r.station.name: deliver(at, [r], contacts) for r in routes}
    # Svalbard is passed first (a minute later, the other ten hours), but its pictures take longer from there.
    assert alone["北欧局"].usual.contact < alone["勝浦局"].usual.contact
    found = deliver(at, routes, contacts)
    assert found == alone["勝浦局"] and found.registered == found.usual.contact + 65 * MIN
    assert found.registered_long == found.usual.contact + 140 * MIN
    # Unticked in the screen: the other one.
    left = routes_of(both, sat, "A", without=[("SAT-000001", "GS-000001")])
    assert deliver(at, left, contacts).station.name == "北欧局"
    assert deliver(at, [], contacts) is None


def test_a_satellite_without_a_tle_waits_the_minutes_given():
    """tsudo 2026-12-25: 「TLEがないやつもあるんだよ〜」"""
    catalog = satellite_catalog_of({"url": f"{BASE}/1", "fields": {"name": "SAT_NAME", "tle": "TLE", "kind": "KIND", "satId": "SAT_ID"}}, [], 0)
    row = {"SAT_NAME": "委託-1", "SAT_ID": "SAT-000005", "KIND": "SAR"}
    assert satellite_of(row, catalog) == "委託-1: TLE なし"
    sat = satellite_of(row, catalog, orbitless=True)
    assert (sat.name, sat.satId, sat.tle1, sat.kind_name) == ("委託-1", "SAT-000005", "", "SAR")
    at = jst(2026, 12, 25, 9, 0)
    net = network([StationLink("GS-000001", satellite="SAT-000005", receive=10, wait=90, wait_long=180), StationLink("GS-000002", satellite="SAT-000005", receive=10)], STEPS)
    found = deliver(at, routes_of(net, sat, ""), None)
    assert found.waited and found.station.name == "勝浦局"
    assert found.registered == jst(2026, 12, 25, 11, 40) and found.registered_long == jst(2026, 12, 25, 14, 25)
    # Without the minutes to the reception: from the reception on.
    net = network([StationLink("GS-000002", satellite="SAT-000005", receive=10)], STEPS)
    found = deliver(at, routes_of(net, sat, ""), None)
    assert not found.waited and found.registered - at == 70 * MIN
    assert way_lines(found) == ["受信: 北海道局（10 分）", "画像化処理:（20 分）", "検疫:（40 分）", "登録: 受信から 1 時間 10 分"]


def test_the_plans_list_file_and_layer_tell_the_registration():
    sats = [iss(satId="SAT-000001", system="SYS-A"), iss(name="ほか", satId="SAT-000002")]
    targets = [point("東京", (139.7, 35.68))]
    ops = plan_access(sats, targets, around(EPOCH + DAY, 1440)).opportunities
    assert ops and all(op.delivery is None for op in ops)
    net = network([StationLink("GS-000001", system="SYS-A", receive=3)], STEPS)
    assert add_deliveries(ops, sats, net, lambda s: s.system or "") == {0}
    mine, others = [op for op in ops if op.satellite == 0], [op for op in ops if op.satellite == 1]
    assert mine and all(op.delivery.registered >= op.time + 63 * MIN for op in mine) and all(op.delivery is None for op in others)
    ordered = sorted_ops(ops, "registered", False, sats, targets)
    assert ordered[0].delivery.registered == min(op.delivery.registered for op in mine) and ordered[-1].delivery is None
    text = plan_csv(mine, sats, targets, True).split("\r\n")
    assert "受信見込み（ローカル）,地上局,登録見込み（ローカル）,登録見込み・長め（ローカル）,撮像から登録まで（分）" in text[0] and "勝浦局" in text[1]
    assert "登録見込み" not in plan_csv(mine, sats, targets).split("\r\n")[0]
    layer = plan_features(ops, sats, targets, False, True)
    assert [f.name for f in layer.fields if f.kind == "date"] == ["time", "downlink", "registered", "registered_long"]
    values = {a["satellite"]: a["registered"] for _rings, a in layer.features}
    assert values["ほか"] is None and values["ISS"] is not None


def test_in_words():
    assert [span_text(m * MIN) for m in (0, 45, 60, 200, 1440, 1560)] == ["0 分", "45 分", "1 時間", "3 時間 20 分", "1 日", "1 日 2 時間"]
