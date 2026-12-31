"""
年間撮像上限のチームの配分 (tsudo 2026-12-19, 案 7 「年間上限の調整: チームごとの残りを
見ながら配分を移す」, 確認カード「この方針で作る」): the teams' pools of a quota's year
(their shares, the teams above, 未配分), the day's fitting held to them, まとめ counted
to the first request's team, the simulation over the days, the rules of moving and
setting shares, and the two tables read and written.
"""
from __future__ import annotations

from datetime import date

import pytest

from mikage.core.esri import EsriClient
from mikage.core.request.daily import QUOTA_OVER, TAKEN, TEAM_QUOTA, allocate, gather, team_of
from mikage.core.request.model import ImagingRequest
from mikage.core.request.passes import day_passes
from mikage.core.request.quota import Quota, QuotaData, plan_move, plan_set, pool_team, read_quota_data, usage_of, window_of
from mikage.core.request.shares import (
    MOVE, SET, ShareError, ShareLog, TeamShare, add_log, load_log, load_shares, save_shares, shares_of, shares_text,
)
from mikage.core.request.simulate import simulate
from mikage.core.request.store import DEFAULT_QUOTA_LOG_FIELDS, DEFAULT_QUOTA_SHARE_FIELDS, ShotRow, request_store_of
from mikage.core.request.workflow import plan_day, shots_of
from mikage.tests.fake_esri import FakeLayer
from mikage.tests.test_plan import BELOW
from mikage.tests.test_request import DAY as REQ_DAY, HISTORY, LEDGER, LAST, D, request, sat
from mikage.tests.test_request_passes import DAY, SAT, along, point, system
from mikage.tests.test_request_quota import QUOTAS, SHOTS, _services, _shot_row

SHARES = "https://gis.example/rest/services/R/FeatureServer/63"
LOG = "https://gis.example/rest/services/R/FeatureServer/64"
GROUPS = "https://gis.example/rest/services/R/FeatureServer/21"
YEAR = date(2026, 1, 1)


def _shot(shot_id, day, scenes=1, captured="未判定", team="", **kw) -> ShotRow:
    return ShotRow(shot_id, "RUN", 0, day, system="SYS", satellite=kw.pop("satellite", "OPT 1"), scenes=scenes, captured=captured,
                   team=team, **kw)


def _share(team, n, sensor="OPT 1", mode="", year=YEAR) -> TeamShare:
    return TeamShare(sensor, mode, year, team, n)


# ---------------------------------------------------------------- the pools of a year

def test_the_pool_of_a_team_is_its_share_the_team_above_or_unshared():
    shared = {"第1班": "第1班", "部a": "部A"}
    parents = {"第1班の1": "第1班", "第3班": "部A", "部a": "", "孤立": "孤立"}
    assert [pool_team(t, shared, parents) for t in ("第1班", " 第1班 ", "第1班の1", "第3班", "第2班", "", "孤立")] == [
        "第1班", "第1班", "第1班", "部A", "", "", ""]


def test_the_year_used_per_team_with_unshared_the_rest():
    q = Quota("OPT 1", limit=400, initial_used=40, count_from=date(2026, 2, 1))
    shots = [_shot("a", "2026-03-01", 10, "撮像済み", "第1班"), _shot("b", "2026-03-02", 5, team="第1班の1"),
             _shot("c", "2026-03-03", 7, "撮像済み", "第2班"), _shot("d", "2026-03-04", 3, "撮像済み"),
             _shot("e", "2026-03-05", 2, "撮像済み", request_id="R-OLD"), _shot("f", "2026-03-06", 4, "未撮像", "第1班")]
    u = usage_of(q, window_of(date(2026, 6, 1)), shots, looked=False, shares={"第1班": 150, "第2班": 150}, parents={"第1班の1": "第1班"},
                 order={"第2班": 0, "第1班": 1}, teams_of={"R-OLD": "第2班"})
    assert [(p.team, p.share, p.used, p.pending, p.remaining) for p in u.teams] == [
        ("第2班", 150, 9, 0, 141), ("第1班", 150, 10, 5, 135), ("", 400 - 40 - 300, 3, 0, 57)]
    # The pools add up to the quota's own remaining.
    assert sum(p.remaining for p in u.teams) == u.remaining == 400 - 40 - 22 - 5
    assert [(s.shot.shot_id, s.team, s.pool) for s in u.shots] == [
        ("a", "第1班", "第1班"), ("b", "第1班の1", "第1班"), ("c", "第2班", "第2班"), ("d", "", ""), ("e", "第2班", "第2班"), ("f", "第1班", "第1班")]
    assert [p.word for p in u.teams] == ["第2班の配分", "第1班の配分", "未配分"]
    # No shares, or no limit: no pools (the quota is the teams' together).
    assert usage_of(q, window_of(date(2026, 6, 1)), shots).teams == []
    assert usage_of(Quota("OPT 1"), window_of(date(2026, 6, 1)), shots, shares={"第1班": 5}).teams == []


def test_the_book_holds_a_team_to_its_pool_and_says_so():
    data = QuotaData(quotas=[Quota("OPT 1", limit=10)], shares=[_share("第1班", 4), _share("第1班", 9, year=date(2025, 1, 1))],
                     shots=[_shot("a", "2026-11-01", 3, "撮像済み", "第1班")])
    book = data.book(date(2026, 11, 8))
    [u] = book.usages
    first, rest = u.teams
    opt = sat("OPT 1", "OPT")
    assert (first.remaining, rest.share, rest.remaining) == (1, 6, 6)
    assert book.over(opt, 2, "第1班") is first and book.over(opt, 1, "第1班") is None
    assert book.over(opt, 2) is None and book.over(opt, 6, "第2班") is None and book.over(opt, 7, "") is rest
    assert book.over(opt, 8) is u
    book.take(opt, 1, "第1班")
    book.take(opt, 5, "")
    assert (book.left(u), book.left(first), book.left(rest)) == (1, 0, 1)
    assert book.over_text(first) == f"{QUOTA_OVER}OPT 1（全モード） 第1班の配分 残り 0 枚・手動で採用）"
    assert book.texts([opt])[0][0].endswith("残り 1（2026/1/1〜2026/12/31）。チームの配分の残り: 第1班 0・未配分 1")
    handed: dict = {}
    book.hand_out(handed)
    assert handed == {(0, YEAR): 6, (0, YEAR, "第1班"): 1, (0, YEAR, ""): 5}
    again = data.book(date(2026, 11, 9), extra=handed)
    assert [p.remaining for p in again.usages[0].teams] == [0, 1]


# ---------------------------------------------------------------- the day's fitting

def _fit(reqs, book, cands=None):
    passes = day_passes(reqs, DAY, [SAT])
    cands = cands if cands is not None else gather(reqs, DAY, [SAT], {}, set())
    return allocate(cands, [system()], [SAT], passes, DAY, book)


def test_the_fitting_holds_a_team_to_its_share_but_not_the_others():
    a, b, c = point(1, BELOW, 300, group="第1班"), point(4, along(120), 400, group="第1班"), point(5, along(240), 500, group="第2班")
    data = QuotaData(quotas=[Quota("ISS", limit=10)], shares=[_share("第1班", 1, "ISS")])
    book = data.book(DAY)
    out = {x.request.id: x for x in _fit([a, b, c], book)}
    assert out["R1"].result == TAKEN and out["R5"].result == TAKEN
    assert out["R4"].result != TAKEN and out["R4"].reason == TEAM_QUOTA
    # Taken by hand: it goes past its team's share, warned.
    out["R4"].manual = TAKEN
    out = {x.request.id: x for x in _fit([a, b, c], book, cands=list(out.values()))}
    assert out["R4"].result == TAKEN and any(w.startswith(f"{QUOTA_OVER}ISS（全モード） 第1班の配分") for w in out["R4"].warnings)
    # plan_day passes the book on; no shares: all go.
    plan = plan_day([a, b, c], DAY, [system()], [SAT], {}, passes=day_passes([a, b, c], DAY, [SAT]), quotas=data.book(DAY))
    assert [x.reason for x in plan.candidates if x.result != TAKEN] == [TEAM_QUOTA]
    assert all(x.result == TAKEN for x in _fit([a, b, c], QuotaData(quotas=[Quota("ISS", limit=10)]).book(DAY)))


def test_a_shot_put_together_counts_to_its_first_requests_team():
    a, b = point(1, BELOW, 300, group="第1班"), point(2, BELOW, 400, group="第2班")
    data = QuotaData(quotas=[Quota("ISS", limit=10)], shares=[_share("第1班", 5, "ISS"), _share("第2班", 0, "ISS")])
    book = data.book(DAY)
    out = {x.request.id: x for x in _fit([a, b], book)}
    # 第2班 has nothing left, but its request goes into 第1班's shot.
    assert out["R2"].result == TAKEN and out["R2"].member and out["R2"].lead.request.id == "R1"
    assert team_of(out["R2"]) == "第2班"
    [u] = book.usages
    assert [book.left(p) for p in u.teams][:2] == [5 - out["R1"].scenes, 0]
    # The shot row names the first request's team.
    plan = plan_day([a, b], DAY, [system()], [SAT], {}, passes=day_passes([a, b], DAY, [SAT]), quotas=data.book(DAY))
    rows = shots_of(plan, 0, {"SYS": "f.csv"}, "RUN")
    assert [(r.request_ids, r.team) for r in rows] == [(["R1", "R2"], "第1班")]


def test_the_simulation_keeps_a_teams_share_over_the_days():
    from mikage.core.request.systems import export_systems_of
    [sys_a] = export_systems_of([{"system": "SYS-A", "label": "A", "kind": "光学", "series": ["OPT-X"], "limit": {"count": 5},
                                  "format": "csv", "columns": [{"key": "ID", "source": "id"}]}], [])
    sats = [sat("OPT-X 1", "OPT-X", resolution=0.5)]
    reqs = [request("R-1", category="定点", achieve="毎回", priority=300, end=LAST + 5 * D, group="第1班")]
    data = QuotaData(quotas=[Quota("OPT-X 1", limit=50)], shares=[_share("第1班", 5, "OPT-X 1", year=date(REQ_DAY.year, 1, 1))])
    run = simulate(reqs, REQ_DAY, 3, [sys_a], sats, quotas=data)
    assert [d.taken for d in run.days] == [1, 1, 0] and [d.quota for d in run.days] == [0, 0, 1]


# ---------------------------------------------------------------- moving and setting shares

def _usage():
    q = Quota("OPT 1", limit=400, initial_used=40, count_from=date(2026, 2, 1))
    shots = [_shot("a", "2026-03-01", 145, "撮像済み", "第1班"), _shot("b", "2026-03-02", 126, "撮像済み", "第2班"),
             _shot("c", "2026-03-03", 10, team="第3班")]
    return usage_of(q, window_of(date(2026, 6, 1)), shots, looked=False, shares={"第1班": 150, "第2班": 150})


def test_moving_what_a_team_has_left():
    u = _usage()
    assert plan_move(u, "第2班", "第1班", 10) == {"第2班": 140, "第1班": 160}
    assert plan_move(u, "第2班", "第3班", "24", teams=["第3班"]) == {"第2班": 126, "第3班": 24}
    assert plan_move(u, "第1班", "", 5) == {"第1班": 145}
    assert plan_move(u, "", "第1班", 50) == {"第1班": 200}
    for args, why in [(("第2班", "第1班", 25), "移動できるのは「第2班」の残り 24 枚まで"), (("", "第1班", 51), "移動できるのは「未配分」の残り 50 枚まで"),
                      (("第2班", "第2班", 1), "移動先は別のチームを指定"), (("第2班", "第1班", 0), "1 以上の整数"),
                      (("第2班", "第1班", 1.5), "1 以上の整数"), (("第3班", "第1班", 1), "「第3班」に配分なし（未配分から使用）"),
                      (("第2班", "第9班", 1), "チーム「第9班」なし")]:
        with pytest.raises(ShareError, match=why):
            plan_move(u, *args, teams=["第3班"])
    with pytest.raises(ShareError, match="上限なし"):
        plan_move(usage_of(Quota("OPT 1"), window_of(date(2026, 6, 1)), []), "", "第1班", 1, teams=["第1班"])


def test_setting_the_shares_of_a_year():
    u = _usage()
    assert plan_set(u, {"第1班": 150, "第2班": 140, "第3班": 60}, teams=["第3班"]) == {"第2班": 140, "第3班": 60}
    assert plan_set(u, {"第1班": None, "第2班": ""}) == {"第1班": None, "第2班": None}
    with pytest.raises(ShareError, match=r"配分の合計 370 枚が配分できる 360 枚（上限 400 枚・当初 40 枚）を超える"):
        plan_set(u, {"第3班": 70}, teams=["第3班"])
    with pytest.raises(ShareError, match="「第1班」の配分は 0 以上の整数"):
        plan_set(u, {"第1班": -1})


# ---------------------------------------------------------------- the tables

def _tables(fake):
    f, g = DEFAULT_QUOTA_SHARE_FIELDS, DEFAULT_QUOTA_LOG_FIELDS
    fake.add_layer(SHARES, FakeLayer({**{n: "esriFieldTypeString" for n in f.values()}, f["share"]: "esriFieldTypeInteger"}, "esriGeometryNone"))
    fake.add_layer(LOG, FakeLayer({**{n: "esriFieldTypeString" for n in g.values()}, g["scenes"]: "esriFieldTypeInteger",
                                   g["at"]: "esriFieldTypeDate"}, "esriGeometryNone"))
    fake.add_layer(GROUPS, FakeLayer({n: "esriFieldTypeString" for n in ("GROUP_NAME", "MEMBERS", "PARENT_GROUP", "NOTE")}
                                     | {"SORT_ORDER": "esriFieldTypeInteger", "ACTIVE": "esriFieldTypeSmallInteger"}, "esriGeometryNone"))


def test_the_store_reads_the_share_tables():
    problems = []
    store = request_store_of({"url": LEDGER, "shots": SHOTS, "quotas": QUOTAS, "quotaShares": SHARES, "quotaShareLog": LOG}, problems, 0)
    assert problems == [] and (store.quota_shares, store.quota_log) == (SHARES, LOG)
    problems = []
    request_store_of({"url": LEDGER, "quotaShares": "nowhere", "quotaShareLog": 3}, problems, 0)
    assert problems == ["requestStores[0] の quotaShares はチームの配分のテーブルの URL（…/FeatureServer/58 など）で指定",
                        "requestStores[0] の quotaShareLog は配分の記録のテーブルの URL（…/FeatureServer/59 など）で指定"]
    problems = []
    request_store_of({"url": LEDGER, "quotaShares": SHARES}, problems, 0)
    assert problems == ["requestStores[0] の quotaShares（チームの配分）は quotas（年間撮像上限）も指定"]
    f = DEFAULT_QUOTA_SHARE_FIELDS
    problems = []
    rows = [{f["sensor"]: "OPT 1", f["yearStart"]: "2026-01-01", f["team"]: "第1班", f["share"]: 5, "OBJECTID": 2},
            {f["sensor"]: "opt-1", f["yearStart"]: "2026/01/01", f["team"]: "第1班 ", f["share"]: 9, "OBJECTID": 7},
            {f["sensor"]: "OPT 1", f["yearStart"]: "", f["team"]: "第2班", f["share"]: 1}]
    assert [(s.team, s.share) for s in shares_of(rows, f, problems)] == [("第1班", 5)]
    assert problems == ["チームの配分「opt-1（全モード）第1班」の行が 2 つ以上（先の行を使用）"]


def test_shares_and_the_log_written_and_read_again():
    fake, store = _services()
    _tables(fake)
    store = request_store_of({"label": "依頼", "url": LEDGER, "history": HISTORY, "shots": SHOTS, "quotas": QUOTAS, "groups": GROUPS,
                              "quotaShares": SHARES, "quotaShareLog": LOG}, [], 0)
    client = EsriClient(fake)
    assert save_shares(client, store, None, "OPT 1", "", YEAR, {"第1班": 130, "第2班": 170}) == 2
    assert save_shares(client, store, None, "OPT 1", "", YEAR, {"第1班": 150, "第2班": None, "第3班": 0}) == 3
    assert sorted((s.team, s.share) for s in load_shares(client, store, None)) == [("第1班", 150), ("第3班", 0)]
    assert save_shares(client, store, None, "OPT 1", "", YEAR, {}) == 0
    add_log(client, store, None, [ShareLog(SET, "OPT 1", "", YEAR, shares=shares_text({"第1班": 150, "第3班": 0}), actor="suzuki", at=1000.0),
                                  ShareLog(MOVE, "OPT 1", "", YEAR, "第1班", "第3班", 20, reason="臨時の増加", actor="suzuki", at=2000.0)])
    log = load_log(client, store, None, YEAR)
    # The stored words (docs/admin/esri-tables.md): the rows already in the table have them, whatever the screens say.
    assert {e.action for e in log} == {"設定", "移す"}
    assert [e.text() for e in log] == ["第1班 → 第3班 20 枚（OPT 1）理由: 臨時の増加", "年の配分を設定（OPT 1 第1班 150・第3班 0）"]
    assert load_log(client, store, None, date(2027, 1, 1)) == []
    with pytest.raises(ShareError, match="quotaShares"):
        save_shares(client, request_store_of({"url": LEDGER}, [], 0), None, "OPT 1", "", YEAR, {"第1班": 1})


def test_reading_the_quota_data_with_the_teams():
    fake, store = _services()
    _tables(fake)
    store = request_store_of({"label": "依頼", "url": LEDGER, "history": HISTORY, "shots": SHOTS, "quotas": QUOTAS, "groups": GROUPS,
                              "quotaShares": SHARES}, [], 0)
    client = EsriClient(fake)
    fake.layers[QUOTAS].add({"SENSOR": "OPT 1", "ANNUAL_LIMIT": 100})
    fake.layers[GROUPS].add({"GROUP_NAME": "部A", "SORT_ORDER": 1, "ACTIVE": 1})
    fake.layers[GROUPS].add({"GROUP_NAME": "第1班", "PARENT_GROUP": "部A", "SORT_ORDER": 2, "ACTIVE": 1})
    fake.layers[GROUPS].add({"GROUP_NAME": "第2班", "SORT_ORDER": 3, "ACTIVE": 1})
    save_shares(client, store, None, "OPT 1", "", YEAR, {"第2班": 20, "部A": 30})
    _shot_row(fake, "new", "2026-11-01", 4, "撮像済み", REQUEST_GROUP="第1班")
    _shot_row(fake, "old", "2026-11-02", 3, "撮像済み", REQ_ID="R-OLD")
    fake.layers[LEDGER].add({"REQ_ID": "R-OLD", "REQ_NAME": "前の依頼", "REQUEST_GROUP": "第2班", "STATUS": "有効"})
    data = read_quota_data(client, store, None, [date(2026, 11, 10)])
    assert data.problems == [] and data.request_teams == {"R-OLD": "第2班"} and data.parents == {"第1班": "部A"}
    [u] = data.usages(date(2026, 11, 10))
    assert [(p.team, p.share, p.used) for p in u.teams] == [("部A", 30, 4), ("第2班", 20, 3), ("", 50, 0)]
    # A shares table that cannot be read: the quota still holds, without the teams (said so).
    broken = request_store_of({"label": "依頼", "url": LEDGER, "history": HISTORY, "shots": SHOTS, "quotas": QUOTAS,
                               "quotaShares": SHARES.replace("/63", "/99")}, [], 0)
    data = read_quota_data(client, broken, None, [date(2026, 11, 10)])
    assert data.shares == [] and data.problems[0].startswith("チームの配分の取得に失敗（チームごとの上限は使用しない）")
