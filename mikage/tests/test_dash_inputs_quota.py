"""手元用ダッシュボードの入力の部品「年間撮像上限」 (core/dash_inputs/quota.py): the bars and the teams' rows, 移す・設定, who may."""
from __future__ import annotations

from datetime import datetime

import pytest

from mikage.core.config import parse_config
from mikage.core.dash_inputs import quota as part
from mikage.core.dash_inputs.common import InputError
from mikage.core.esri import EsriClient
from mikage.core.request.model import JST
from mikage.core.request.shares import load_log, load_shares
from mikage.tests.fake_input_env import FakeInputEnv
from mikage.tests.test_request import HISTORY, LEDGER
from mikage.tests.test_request_quota import QUOTAS, SHOTS, _services, _shot_row
from mikage.tests.test_request_quota_shares import GROUPS, LOG, SHARES, _tables

#: 2026-12-19 12:00 JST.
NOW = datetime(2026, 12, 19, 12, tzinfo=JST).timestamp() * 1000


class Setup:
    def __init__(self, features=(part.FEATURE,), shares=True, log=True):
        self.fake, _store = _services()
        _tables(self.fake)
        store = {"label": "依頼", "url": LEDGER, "history": HISTORY, "shots": SHOTS, "quotas": QUOTAS, "groups": GROUPS}
        if shares:
            store["quotaShares"] = SHARES
        if log:
            store["quotaShareLog"] = LOG
        config, problems = parse_config({"requestStores": [store]})
        assert problems == []
        self.store = config.request_stores[0]
        self.env = FakeInputEnv(config, EsriClient(self.fake), features=set(features))
        q = self.fake.layers[QUOTAS]
        q.add({"SENSOR": "SAR-Y", "SENSOR_MODE": "スポットライト", "ANNUAL_LIMIT": 400, "YEAR_START_MONTH": 4})
        q.add({"SENSOR": "OPT-X1", "NOTE": "数えるだけ"})
        g = self.fake.layers[GROUPS]
        g.add({"GROUP_NAME": "第1班", "SORT_ORDER": 1, "ACTIVE": 1})
        g.add({"GROUP_NAME": "第1班の1", "PARENT_GROUP": "第1班", "SORT_ORDER": 2, "ACTIVE": 1})
        g.add({"GROUP_NAME": "第2班", "SORT_ORDER": 3, "ACTIVE": 1})
        g.add({"GROUP_NAME": "旧体制", "SORT_ORDER": 9, "ACTIVE": 0})
        for sid, day, n, captured, team in (("a", "2026-05-01", 140, "撮像済み", "第1班"), ("b", "2026-12-18", 5, "未判定", "第1班の1"),
                                            ("c", "2026-06-01", 126, "撮像済み", "第2班"), ("d", "2026-07-01", 10, "撮像済み", ""),
                                            ("e", "2026-03-01", 9, "撮像済み", "第1班")):
            _shot_row(self.fake, sid, day, n, captured, SENSOR="SAR-Y", SENSOR_MODE="スポットライト", REQUEST_GROUP=team or None)
        # The open shot's request row (handed out, not settled).
        self.fake.layers[HISTORY].add({"RUN_ID": "RUN", "REQ_ID": "R-B", "TARGET_DAY": "2026-12-18", "RESULT": "採用", "CAPTURED": "未判定",
                                       "SHOT_ID": "b"})

    def ask(self):
        return self.env.ask(NOW)


def _list(setup, **body):
    return part.ROUTES[("POST", "/list")](setup.ask(), body)


def _spot(out):
    return next(q for q in out["quotas"] if q["sensor"] == "SAR-Y")


def test_state_and_the_list_before_any_share():
    setup = Setup()
    assert part.state(setup.ask()) == {"canMove": True, "years": [-1, 0, 1], "stores": [{"label": "依頼", "shares": True, "log": True}]}
    out = _list(setup)
    assert out["day"] == "2026-12-19" and out["sensors"] == ["OPT-X1", "SAR-Y"] and out["editable"] and out["problems"] == []
    opt, spot = out["quotas"]
    assert (spot["label"], spot["period"], spot["limit"], spot["consumed"], spot["pending"], spot["remaining"]) == (
        "SAR-Y（スポットライト）", "2026/4/1〜2027/3/31", 400, 276, 5, 119)
    assert spot["pace"] == 0.975 and not spot["ahead"] and spot["paceText"].startswith("年の 72% が過ぎて")
    # No shares yet: one pool, 未配分, and each active team with what it used itself.
    assert spot["pools"] == [{"team": "", "word": "未配分", "share": 400, "used": 276, "pending": 5, "remaining": 119}]
    assert [(t["team"], t["depth"], t["share"], t["ownUsed"], t["ownPending"]) for t in spot["teams"]] == [
        ("第1班", 0, None, 140, 0), ("第1班の1", 1, None, 0, 5), ("第2班", 0, None, 126, 0)]
    assert spot["noTeam"] == {"used": 10, "pending": 0}
    assert opt["limit"] is None and opt["pools"] == [] and opt["teams"] == []
    assert [q["label"] for q in _list(setup, sensor="sar y")["quotas"]] == ["SAR-Y（スポットライト）"]
    # Last year: shown, not changed.
    last = _list(setup, year=-1)
    assert last["day"] == "2025-12-19" and not last["editable"] and _spot(last)["consumed"] == 9


def test_set_then_move_and_the_log():
    setup = Setup()
    ask, env = setup.ask(), setup.env
    body = {"store": "依頼", "sensor": "SAR-Y", "mode": "スポットライト"}
    done = part.ROUTES[("POST", "/set")](ask, {**body, "shares": {"第1班": 150, "第2班": 150}, "reason": "年度の初め"})
    assert done["text"] == "年の配分を設定（SAR-Y（スポットライト） 第1班 150・第2班 150）" and done["wrote"] == [SHARES, LOG]
    assert env.changes == [("quota", ["SAR-Y（スポットライト）"])]
    spot = _spot(_list(setup))
    assert spot["pools"] == [
        {"team": "第1班", "word": "第1班の配分", "share": 150, "used": 140, "pending": 5, "remaining": 5},
        {"team": "第2班", "word": "第2班の配分", "share": 150, "used": 126, "pending": 0, "remaining": 24},
        {"team": "", "word": "未配分", "share": 100, "used": 10, "pending": 0, "remaining": 90}]
    assert [(t["team"], t["share"], t["pool"], t.get("remaining")) for t in spot["teams"]] == [
        ("第1班", 150, "第1班", 5), ("第1班の1", None, "第1班", None), ("第2班", 150, "第2班", 24)]
    moved = part.ROUTES[("POST", "/move")](ask, {**body, "from": "第2班", "to": "第1班", "scenes": 10, "reason": "撮像の集中"})
    assert moved["ok"] and moved["text"] == "第2班 → 第1班 10 枚（SAR-Y（スポットライト））" and moved["shares"] == {"第2班": 140, "第1班": 160}
    # From 未配分 to a team without a share: it gets one.
    part.ROUTES[("POST", "/move")](ask, {**body, "from": "", "to": "第1班の1", "scenes": "20"})
    assert sorted((s.team, s.share) for s in load_shares(ask.client(), setup.store, None)) == [("第1班", 160), ("第1班の1", 20), ("第2班", 140)]
    out = _list(setup)
    assert [e["text"] for e in out["log"]] == [
        "未配分 → 第1班の1 20 枚（SAR-Y スポットライト）", "第2班 → 第1班 10 枚（SAR-Y スポットライト）理由: 撮像の集中",
        "年の配分を設定（SAR-Y スポットライト 第1班 150・第2班 150）理由: 年度の初め"]
    assert out["log"][0]["actor"] == "tester" and out["log"][0]["at"] == NOW
    for b, why in [({"from": "第2班", "to": "第1班", "scenes": 15}, "移動できるのは「第2班」の残り 14 枚まで"),
                   ({"from": "第2班", "to": "第9班", "scenes": 1}, "チーム「第9班」なし"),
                   ({"from": "第2班", "to": "第1班", "scenes": 1, "year": -1}, "去年の配分は変更不可"),
                   ({"from": "第2班", "to": "第1班", "scenes": 1, "mode": "なし"}, "年間撮像上限「SAR-Y（なし）」なし")]:
        with pytest.raises(InputError, match=why):
            part.ROUTES[("POST", "/move")](ask, {**body, **b})
    with pytest.raises(InputError, match="配分の合計 401 枚が配分できる 400 枚"):
        part.ROUTES[("POST", "/set")](ask, {**body, "shares": {"第2班": 221}})
    assert part.ROUTES[("POST", "/set")](ask, {**body, "shares": {"第2班": 140}})["text"] == "変更なし"
    # Next year: its own shares (nothing used yet).
    part.ROUTES[("POST", "/set")](ask, {**body, "year": 1, "shares": {"第1班": 200}})
    nxt = _spot(_list(setup, year=1))
    assert nxt["period"] == "2027/4/1〜2028/3/31" and [(p["team"], p["remaining"]) for p in nxt["pools"]] == [("第1班", 200), ("", 200)]
    assert len(load_log(ask.client(), setup.store, None)) == 4


def test_who_may_and_without_the_tables():
    setup = Setup(features=())
    assert part.state(setup.ask())["canMove"] is False
    with pytest.raises(InputError, match="年間撮像上限は担当"):
        _list(setup)
    with pytest.raises(InputError, match="配分の移動は担当"):
        part.ROUTES[("POST", "/move")](setup.ask(), {"sensor": "SAR-Y", "mode": "スポットライト", "from": "", "to": "第1班", "scenes": 1})
    plain = Setup(shares=False, log=False)
    assert not _list(plain)["editable"]
    with pytest.raises(InputError, match="チームの配分の表なし"):
        part.ROUTES[("POST", "/move")](plain.ask(), {"sensor": "SAR-Y", "mode": "スポットライト", "from": "", "to": "第1班", "scenes": 1})
    # Without a log the shares are still saved.
    nolog = Setup(log=False)
    out = part.ROUTES[("POST", "/move")](nolog.ask(), {"sensor": "SAR-Y", "mode": "スポットライト", "from": "", "to": "第1班", "scenes": 5})
    assert out["ok"] and out["wrote"] == [SHARES] and _list(nolog)["log"] == []
    none, _p = parse_config({})
    with pytest.raises(InputError, match="quotas なし"):
        part.state(FakeInputEnv(none, None).ask(NOW))
