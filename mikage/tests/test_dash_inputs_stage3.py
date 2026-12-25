"""
ダッシュボードの入力の 3 段目 (core/dash_inputs: 観測記録の直し・通報・撮像依頼（簡易）・衛星の障害情報,
tsudo 2026-12-19) against the Esri stand-in (mock_esri) with the settings file it writes, through the
window's addresses as `python3 -m mikage.core.analysis_server` serves them (PlainInputEnv).
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from mikage.core.dash_inputs import PARTS
from mikage.core.named_areas import settings_for
from mikage.core.obs.alerts import reported_ids
from mikage.core.plan.outages import load_outages
from mikage.core.request.repository import RequestRepository
from mikage.tests.test_dash_inputs import call, inputs_of, mock  # noqa: F401 (the fixture)

SQUARE = [[[139.60, 35.30], [139.70, 35.30], [139.70, 35.40], [139.60, 35.40]]]


def records_of(env, n: int = 2) -> list:
    """Records of the mock's observation store (present, of different things)."""
    book = env.book()
    rows = env.client().query_all(book.store.config.url, "PRESENT = 1", None, geometry=False, limit=200, cut=True)
    out, things = [], set()
    for r in rows:
        a = r["attributes"]
        if a.get("OBJECT_ID") not in things:
            things.add(a.get("OBJECT_ID"))
            out.append(a["OBS_ID"])
        if len(out) == n:
            break
    assert len(out) == n
    return out


def test_the_parts_offered(mock):
    _base, config = mock
    inputs, _env = inputs_of(config)
    status, value = call(inputs, "/state")
    assert status == 200 and {"obs_edit", "alert", "request", "outage"} <= set(PARTS)
    parts = value["parts"]
    assert [parts[p]["label"] for p in ("obs_edit", "alert", "request", "outage")] == ["観測記録の直し", "通報", "撮像依頼（簡易）", "衛星の障害情報"]
    assert all(parts[p]["ok"] for p in ("obs_edit", "alert", "request", "outage"))
    assert parts["obs_edit"]["confidences"] == ["確定", "推定", "不明"] and "船舶" in parts["obs_edit"]["kinds"]
    assert parts["alert"]["default"] == "速報" and parts["alert"]["log"] is True
    request = parts["request"]
    assert request["store"] == "モック撮像依頼" and request["groups"] == ["第1班", "第2班"] and request["level"] == "中"
    assert [k["name"] for k in request["satellites"]] == ["光学", "SAR"] and request["areas"] is True
    outage = parts["outage"]
    assert outage["canSave"] and "SAR-Y1" in outage["satellites"] and outage["outages"] == []
    # Without the roles: not offered, why told (the plain env's roles are codes, core/roles.py).
    _status, value = call(inputs_of(config, roles=["REQUESTER"])[0], "/state")
    assert not value["parts"]["obs_edit"]["ok"] and "観測記録の担当" in value["parts"]["obs_edit"]["why"]
    assert value["parts"]["request"]["ok"] and not value["parts"]["outage"]["canSave"]


def test_putting_records_right(mock):
    _base, config = mock
    inputs, env = inputs_of(config)
    a, b = records_of(env)
    status, got = call(inputs, "/obs_edit/records", {"ids": [a, b, "nothing"]})
    assert status == 200 and [r["id"] for r in got["records"]] == [a, b] and got["missing"] == 1 and got["things"] == 2
    status, out = call(inputs, "/obs_edit/save", {"ids": [a, b], "set": {"confidence": "推定", "note": "ダッシュボードで直した"}})
    assert status == 200 and out["saved"] == 2 and out["wrote"] == [env.book().store.config.url], out
    rows = {r["attributes"]["OBS_ID"]: r["attributes"] for r in env.client().query_all(
        env.book().store.config.url, f"OBS_ID IN ('{a}','{b}')", None, geometry=False)}
    assert {r["CONFIDENCE"] for r in rows.values()} == {"推定"} and {r["NOTE"] for r in rows.values()} == {"ダッシュボードで直した"}
    assert env.changes[-1][0] == "obs_edit"
    # The 個体 of one thing only; a wrong value said, nothing written.
    status, value = call(inputs, "/obs_edit/save", {"ids": [a, b], "set": {"name": "いずも"}})
    assert status == 400 and "1 つの対象物" in value["error"]["message"]
    status, value = call(inputs, "/obs_edit/save", {"ids": [a], "set": {"quantity": 0}})
    assert status == 400 and "1 以上の整数" in value["error"]["message"]


def test_reporting_records(mock):
    _base, config = mock
    inputs, env = inputs_of(config)
    a, b = records_of(env)
    status, got = call(inputs, "/alert/lines", {"ids": [a, b]})
    assert status == 200 and got["format"] == "速報" and len(got["items"]) == 2 and got["text"].startswith("【注目】")
    status, out = call(inputs, "/alert/send", {"ids": [a, b]})
    assert status == 200 and out["said"].startswith("2 件を通報: 通報の表に 2 件・クリップボードへコピー"), out
    s = env.config().alert_reports
    assert reported_ids(env.client(), s) >= {a, b} and out["wrote"] == [s.table.url]
    assert ("copy", {"text": out["text"]}) in env.commands and ("alert", [a, b]) in env.changes
    status, again = call(inputs, "/alert/lines", {"ids": [a]})
    assert again["items"][0]["reported"] is True
    # Without the mail settings: no mail, said so.
    status, out = call(inputs, "/alert/send", {"ids": [a], "record": False, "mail": True})
    assert status == 200 and "記録せず" in out["said"]


def test_asking_for_pictures(mock):
    _base, config = mock
    inputs, env = inputs_of(config)
    store = env.config().request_stores[0]
    _status, state = call(inputs, "/state")
    leaf = state["parts"]["request"]["satellites"][0]["children"][0]["children"][0]
    # From today on: a period over is refused, whatever day this runs.
    today = date.today()
    body = {"name": "港の様子", "start": today.isoformat(), "end": (today + timedelta(days=5)).isoformat(), "kind": "光学", "level": "高", "group": "第1班",
            "satellites": [leaf["key"]], "area": {"rings": SQUARE}, "note": "ダッシュボードから"}
    status, out = call(inputs, "/request/save", body)
    assert status == 200 and out["status"] == "有効" and out["said"] == "「港の様子」を保存（有効）" and out["wrote"] == [store.url], out
    repo = RequestRepository(env.client(), store, None)
    saved = next(r for r in repo.load_requests() if r.id == out["id"])
    assert (saved.name, saved.group, saved.category, saved.achieve, saved.kind, saved.note, saved.requester) == \
        ("港の様子", "第1班", "臨時", "期間内1回", "光学", "ダッシュボードから", "tester")
    assert saved.satellites == [leaf["name"]] and saved.rings and env.changes[-1] == ("request", [out["id"]])
    # A team with まとめ役 (撮像依頼の承認制): 申請中, the 申請 logged.
    groups = repo.load_groups()
    first = next(g for g in groups if g.name == "第1班")
    repo.save_group(replace(first, coordinators=("boss",)))
    status, out = call(inputs, "/request/save", {**body, "name": "申請する依頼"})
    assert status == 200 and out["status"] == "申請中" and out["said"] == "「申請する依頼」を申請（まとめ役の承認待ち）"
    assert out["wrote"] == [store.url, store.approvals]
    # From a 共有の関心地域: its name and shape.
    named = settings_for(env.config())
    row = env.client().query_all(named.areas.url, "1=1", None, geometry=False, limit=1, cut=True)[0]["attributes"]
    area_id = row[named.areas.fields["id"]]
    status, out = call(inputs, "/request/save", {**body, "name": "", "group": "第2班", "area": {"namedAreaId": area_id}})
    assert status == 200, out
    saved = next(r for r in repo.load_requests() if r.id == out["id"])
    assert saved.named_area_id == area_id and saved.name == row[named.areas.fields["name"]] and saved.rings
    # What the person can put right: said.
    status, value = call(inputs, "/request/save", {**body, "area": {}})
    assert status == 400 and "地図のパネルで描く" in value["error"]["message"]
    status, value = call(inputs, "/request/save", {**body, "area": {"namedAreaId": "NONE-9"}})
    assert status == 400 and "見つからない" in value["error"]["message"]


def test_satellite_outages(mock):
    _base, config = mock
    inputs, env = inputs_of(config)
    status, out = call(inputs, "/outage/save", {"outage": {"satellite": "SAR-Y1", "sensor": "SAR-Y", "mode": "スポットライト",
                                                           "start": 1_797_000_000_000, "reason": "姿勢制御", "closed": ["noAscRight"]}})
    assert status == 200 and out["said"] == "「SAR-Y1（SAR-Y スポットライト）」の障害を登録" and out["wrote"] == [env.config().satellite_outages.url], out
    oid = out["outage"]["id"]
    kept = load_outages(env.client(), env.config().satellite_outages)
    assert [(o.satellite, o.mode, o.reason) for o in kept] == [("SAR-Y1", "スポットライト", "姿勢制御")]
    assert env.commands[-1][0] == "outages" and [o.id for o in env.commands[-1][1]["outages"]] == [oid]
    status, listed = call(inputs, "/outage/list", {})
    assert [o["id"] for o in listed["outages"]] == [oid] and listed["outages"][0]["status"] in ("発生中", "見込み超過")
    status, out = call(inputs, "/outage/recover", {"ids": [oid]})
    assert status == 200 and out["said"] == "1 件を復旧に"
    status, out = call(inputs, "/outage/delete", {"ids": [oid]})
    assert status == 200 and out["said"] == "1 件を削除" and load_outages(env.client(), env.config().satellite_outages) == []
    # Those who do not plan see the list only.
    inputs, _env = inputs_of(config, roles=["REQUESTER"])
    status, value = call(inputs, "/outage/save", {"outage": {"satellite": "SAR-Y1", "start": 1_797_000_000_000}})
    assert status == 400 and "撮像計画の担当" in value["error"]["message"]
