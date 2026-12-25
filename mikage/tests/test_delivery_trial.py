"""
入手時間の試算 (tsudo, 2026-12-25; core/plan/delivery_trial.py): each satellite's way, the pictures of the days looked at with
stations left out, the time in the middle of them, and what is told of each.
"""
import csv
import io
from dataclasses import replace

import pytest

from mikage.core.plan.access import PlanOptions, PlanTarget, plan_access
from mikage.core.plan.delivery import routes_of
from mikage.core.plan.delivery_trial import (
    OFF_HOURS, RECEIVE, STEP, WAIT, Shot, assumed_shots, day_clock, deliver_shots, flows_of, minutes_text, path_parts, receive_text,
    shots_of, step_names, stretches, taken_ms, trial_csv, typical, wait_text,
)
from mikage.core.plan.satellites import sample_satellites
from mikage.core.plan.stations import DownlinkNetwork, GroundStation, ProcessStep, StationLink
from mikage.tests.test_plan import EPOCH

MIN, HOUR, DAY = 60_000, 3_600_000, 86_400_000
#: 2026-12-29 (Tuesday) 0:00 in Japan.
DAY0 = 1_798_470_000_000

KATSUURA = GroundStation("GS-000001", "勝浦局", 140.3, 35.15)
HOKKAIDO = GroundStation("GS-000002", "北海道局", 143.2, 42.6)
IMAGING = ProcessStep("画像化処理", 20, 45, order=1)
QUARANTINE = ProcessStep("検疫", 40, 90, order=2, hours=(480, 1200))
ABROAD = ProcessStep("海外からの転送", 30, 30, order=1.5, station="GS-000002")

NETWORK = DownlinkNetwork(
    (KATSUURA, HOKKAIDO),
    (StationLink("GS-000001", system="A", receive=5), StationLink("GS-000002", system="A", receive=6),
     StationLink("GS-000002", satellite="SAT-000003", receive=10, wait=180, wait_long=240),
     StationLink("GS-000001", satellite="SAT-000004", receive=10)),
    (IMAGING, QUARANTINE, ABROAD))


def satellites():
    """One with an orbit (two modes), one of a system without a station, and two without a TLE (one's wait not given)."""
    opt, sar = sample_satellites()[:2]
    opt = replace(opt, name="OPT-1", satId="SAT-000001")
    none = replace(opt, name="委託-1", satId="SAT-000003", tle1="", tle2="")
    return [replace(opt, mode="広域"), replace(opt, mode="精密", primary=False), replace(sar, name="SAR-1", satId="SAT-000002"), none,
            replace(none, name="委託-2", satId="SAT-000004")]


def system_of(sat):
    return "A" if sat.name == "OPT-1" else ""


@pytest.fixture(scope="module")
def trial():
    sats = satellites()
    flows, of = flows_of(sats, NETWORK, system_of)
    options = PlanOptions(start=EPOCH, end=EPOCH + 7 * DAY, maxOffNadir=45, daylight="none")
    targets = [PlanTarget("東京", (139.7, 35.68))]
    ops = plan_access(sats[:3], targets, options).opportunities
    shots = [*shots_of(ops, targets, of), *assumed_shots(flows, DAY0 + 10 * HOUR)]
    contacts = {}
    deliver_shots(shots, flows, contacts=contacts)
    return sats, flows, of, ops, shots, contacts


def test_a_satellite_is_one_way_whatever_its_modes(trial):
    _sats, flows, of, ops, shots, _contacts = trial
    assert [f.name for f in flows] == ["OPT-1", "SAR-1", "委託-1", "委託-2"] and of == [0, 0, 1, 2, 3]
    assert [r.station.name for r in flows[0].routes] == ["勝浦局", "北海道局"] and flows[1].routes == ()
    # Each pass once, though both modes can take it.
    mine = [op for op in ops if of[op.satellite] == 0]
    own = [s for s in shots if s.flow == 0]
    assert own and len(mine) == 2 * len(own)
    assert [s.imaged for s in shots if not s.assumed] == sorted(s.imaged for s in shots if not s.assumed)
    # The steps of the two stations differ: a line each.
    assert [(["画像化処理", "検疫"], ["勝浦局"]), (["画像化処理", "海外からの転送", "検疫"], ["北海道局"])] == [
        ([s.name for s in steps], [r.station.name for r in routes]) for steps, routes in flows[0].lines()]
    assert step_names(flows) == ["画像化処理", "海外からの転送", "検疫"]


def test_the_two_kinds_of_a_satellite_are_two_ways():
    sat = sample_satellites()[0]
    both = [replace(sat, name="K-3A", satId="SAT-000009", kind_given="光学"), replace(sat, name="K-3A", satId="SAT-000009", kind_given="IR")]
    flows, of = flows_of(both, NETWORK, lambda _s: "A")
    assert [f.name for f in flows] == ["K-3A（光学）", "K-3A（IR）"] and of == [0, 1]


def test_a_station_left_out(trial):
    _sats, flows, _of, _ops, shots, contacts = trial
    first = [s.delivery for s in shots if s.flow == 0]
    assert {d.station.name for d in first if d} == {"勝浦局", "北海道局"} or {d.station.name for d in first if d} == {"勝浦局"}
    again = [replace(s) for s in shots]
    deliver_shots(again, flows, {(flows[0].key, "GS-000001")}, contacts)
    others = [s.delivery for s in again if s.flow == 0]
    assert {d.station.name for d in others if d} == {"北海道局"}
    # Never sooner without a station than with it.
    assert all(b is None or a is not None and a.registered <= b.registered for a, b in zip(first, others))
    # The other satellite keeps the same station.
    assert [s.delivery.station.name for s in again if s.flow == 2] == ["北海道局"]
    deliver_shots(again, flows, {(flows[0].key, "GS-000001"), (flows[0].key, "GS-000002")}, contacts)
    assert all(s.delivery is None for s in again if s.flow == 0)
    assert typical(again, 0).text() == ("", "24 時間以内に受信できる回なし")
    # As the plan's own: the satellite's stations.
    assert tuple(routes_of(NETWORK, satellites()[0], "A")) == flows[0].routes


def test_the_time_in_the_middle(trial):
    _sats, flows, _of, _ops, shots, _contacts = trial
    own = sorted(taken_ms(s.delivery) for s in shots if s.flow == 0 and s.delivery)
    found = typical(shots, 0)
    assert found.middle == pytest.approx((own[(len(own) - 1) // 2] + own[len(own) // 2]) / 2)
    assert found.text()[0] == "撮像から登録まで（中央値）"
    assert typical([], 0).text() == ("", "撮像機会なし")
    # 10:00 + 180 + 10 + 20 + 30（海外）+ 40.
    assert typical(shots, 2).text() == ("撮像から登録まで", "4 時間 40 分")
    # The wait not given: from the reception on.
    assert typical(shots, 3).text() == ("受信から登録まで", "1 時間 10 分")


def test_a_picture_in_words(trial):
    _sats, flows, _of, _ops, shots, _contacts = trial
    shot = next(s for s in shots if s.flow == 2)
    assert path_parts(shot, "委託-1") == [
        "12/29 10:00 委託-1 撮像", "北海道局 13:00", "受信の終わり 13:10", "画像化処理 13:30", "海外からの転送 14:00", "検疫 14:40", "登録 14:40"]
    late = Shot(2, DAY0 + 16 * HOUR + 30 * MIN, assumed=True)
    deliver_shots([late], flows)
    assert path_parts(late, "委託-1")[-4:] == ["海外からの転送 20:30", "検疫は稼働時間の 翌 08:00 まで待つ", "検疫 翌 08:40", "登録 翌 08:40"]
    kinds = [(kind, step, round((end - start) / MIN)) for kind, step, start, end in stretches(late.delivery)]
    assert kinds == [(WAIT, "", 180), (RECEIVE, "", 10), (STEP, "画像化処理", 20), (STEP, "海外からの転送", 30), (OFF_HOURS, "検疫", 690),
                     (STEP, "検疫", 40)]
    assert path_parts(next(s for s in shots if s.flow == 3), "委託-2")[0] == "12/29 10:00 委託-2 勝浦局で受信開始"
    assert path_parts(Shot(0, DAY0), "OPT-1") == ["12/29 00:00 OPT-1 撮像", "24 時間以内に受信できる地上局なし"]
    assert [day_clock(DAY0 + h * HOUR, DAY0) for h in (23, 24, 49)] == ["23:00", "翌 00:00", "12/31 01:00"]
    assert minutes_text(QUARANTINE) == "40 分（長め 90 分）" and minutes_text(ABROAD) == "30 分"
    assert receive_text(flows[0].routes) == "5〜6 分"
    assert [wait_text(flows[i].routes[0]) for i in (2, 3)] == ["撮像から 180 分（長め 240 分）", "撮像から受信までの時間は未登録"]


def test_the_csv_file(trial):
    _sats, flows, _of, _ops, shots, _contacts = trial
    text = trial_csv(shots, flows, lambda code: f"システム {code}")
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    assert text.startswith("﻿") and "\r\n" in text and len(rows) == len(shots)
    assert {r["システム"] for r in rows if r["衛星"] == "OPT-1"} == {"システム A"}
    assert "海外からの転送の終わり（ローカル）" in rows[0]
    last = {r["衛星"]: r for r in rows}
    assert (last["委託-1"]["撮像の時刻"], last["委託-1"]["撮像から登録まで（分）"]) == ("仮定", "280")
    assert (last["委託-2"]["撮像の時刻"], last["委託-2"]["撮像から登録まで（分）"]) == ("仮定（受信開始）", "70")
