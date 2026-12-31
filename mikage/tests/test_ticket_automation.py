"""
自動化 of チケット管理 that move a ticket on by itself (tsudo 2026-12-27: 「イベントトリガー的に様々な操作から状態を自動で遷移
させられたらいいな」): by what people do to it and to the tickets around it, at once; by the clock and by what happens to the
MIKAGE's data it is linked to, by the tool of the Task Scheduler (scheduled_tickets.py: 「外部ツールで」).
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys

import pytest

from mikage.core import edit_stamp
from mikage.core.config import parse_config
from mikage.core.dash_inputs import tickets as addresses
from mikage.core.tickets import facts, rules, ticket_job
from mikage.core.tickets.api import TicketError
from mikage.core.tickets.rules import DAY, HOUR, MINUTE
from mikage.tests.test_tickets import World, at, setting, world  # noqa: F401 (world: the fixture)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def to(state: str) -> dict:
    return {"do": "set", "field": "state", "value": state}


def when(world: World, project: str, on: str, go: str, name: str = "", **body) -> dict:  # noqa: F811
    return setting(world, project, "RULE", {"on": on, "then": [to(go)], **body}, name or on)


def now_of(world: World, ticket: dict) -> dict:  # noqa: F811
    return world.desk().ticket({"id": ticket["id"]})


def state_of(world: World, ticket: dict, states: dict) -> str:  # noqa: F811
    i = now_of(world, ticket)["ticket"]["state"]
    return next(n for n, s in states.items() if s == i)


# ---- the rules alone ---------------------------------------------------------------------------------


GATE = rules.Gate({"A": {"name": "新規", "stateClass": "TODO"}, "B": {"name": "作業中", "stateClass": "DOING"}, "C": {"name": "完了", "stateClass": "DONE"},
                   "X": {"name": "昔の状態", "active": False}}, {"moves": {"A": ["B"]}}, {"required": {"C": ["assignee"]}}, {"states": ["C"], "kinds": ["K1"]})


def ran(ticket: dict, *bodies: dict, on: str = "COMMENT", gate=GATE) -> rules.Effects:
    return rules.effects([(f"決まり{k}", b) for k, b in enumerate(bodies, 1)], [on], {"state": "A", "stateClass": "TODO", **ticket}, gate)


def test_a_state_is_entered_only_as_the_project_allows():
    step = {"on": "COMMENT", "then": [to("B")]}
    assert ran({}, step).set == {"state": "B"}
    # Not by 進める順番: the state stays, the rest of the 自動化 is done, and why is told.
    end = {"on": "COMMENT", "then": [to("C"), {"do": "label", "value": "済"}]}
    out = ran({}, end)
    assert out.set == {"labels": ["済"]} and out.note() == "自動化: 決まり1。「決まり1」の状態の変更は中止: 「新規」から「完了」への変更は不可（プロジェクトの「進める順番」）"
    assert "入力が必要: 担当" in ran({"state": "B"}, end).note()
    assert "承認が必要" in ran({"state": "B", "assignee": "sato", "kind": "K1"}, end).note()
    assert ran({"state": "B", "assignee": "sato", "kind": "K1", "approval": "APPROVED"}, end).set["state"] == "C"
    assert "使用中でない" in ran({"state": "B"}, {"on": "COMMENT", "then": [to("X")]}).note()
    # What the same 自動化 fills in counts, wherever it stands in the list.
    assert ran({"state": "B"}, {"on": "COMMENT", "then": [to("C"), {"do": "set", "field": "assignee", "value": "sato"}]}).set == {"assignee": "sato", "state": "C"}


def test_the_next_one_sees_the_ticket_as_the_one_before_left_it():
    begun = {"on": "COMMENT", "if": [{"field": "stateClass", "op": "is", "value": "DOING"}], "then": [{"do": "label", "value": "着手"}]}
    assert ran({}, begun).names == []
    assert ran({}, {"on": "COMMENT", "then": [to("B")]}, begun).set == {"state": "B", "labels": ["着手"]}
    # Already there: nothing to do, and nothing refused.
    assert ran({"state": "B"}, {"on": "COMMENT", "then": [to("B")]}).note() == "自動化: 決まり1"


def test_what_starts_it_is_told_apart():
    shot = {"on": "DATA", "data": "SHOT", "then": [to("B")]}
    assert ran({}, shot, on="DATA:SHOT").names and not ran({}, shot, on="DATA:READ").names and not ran({}, shot, on="DATA").names


# ---- by what people do -------------------------------------------------------------------------------


def test_approved_and_returned(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    setting(world, p, "APPROVAL", {"kinds": [], "states": [s["完了"]], "users": ["boss", "chief"], "count": 2})
    when(world, p, "APPROVED", s["完了"], "承認で完了")
    when(world, p, "RETURNED", s["対応中"], "差し戻しで対応中")
    t = world.make(p)
    world.desk().approval({"ticket": t["id"], "action": "request"})
    answer = world.desk("boss").approval({"ticket": t["id"], "action": "return", "note": "説明を足す"})
    assert answer["ticket"]["state"] == s["対応中"] and answer["ticket"]["approval"] == "RETURNED"
    world.desk().approval({"ticket": t["id"], "action": "request"})
    # The first of two: not approved yet.
    assert world.desk("boss").approval({"ticket": t["id"], "action": "approve"})["ticket"]["state"] == s["対応中"]
    done = world.desk("chief").approval({"ticket": t["id"], "action": "approve"})["ticket"]
    assert (done["state"], done["stateClass"]) == (s["完了"], "DONE") and done["closedAt"]
    last = now_of(world, t)["changes"][-1]
    assert (last["action"], last["note"], last["changes"][0]["to"]) == ("AUTO", "自動化: 承認で完了", "完了")


def test_the_reporter_answers(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    held = next(n for n in s if n not in ("新規", "対応中", "完了"))
    when(world, p, "REPLY", s["対応中"], "返信で対応中", **{"if": [{"field": "state", "op": "is", "value": s[held]}]})
    t = world.make(p, "tanaka", state=s[held])
    world.desk("suzuki").comment({"ticket": t["id"], "body": "画面を送ってください"})
    assert state_of(world, t, s) == held
    world.desk("tanaka").comment({"ticket": t["id"], "body": "付けました"})
    assert state_of(world, t, s) == "対応中"
    # In another state nothing is moved, nor told.
    count = len(now_of(world, t)["changes"])
    world.desk("tanaka").comment({"ticket": t["id"], "body": "もう一つ"})
    assert len(now_of(world, t)["changes"]) == count


def test_files_and_hours(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    when(world, p, "ATTACH", s["対応中"])
    when(world, p, "WORK", s["対応中"])
    file = {"name": "画面.png", "type": "image/png", "data": base64.b64encode(b"x").decode()}
    t = world.make(p, "tanaka")
    # The files sent with the report are the report's; another's file, or one later, is something done.
    world.desk("tanaka").attach({"ticket": t["id"], **file})
    assert state_of(world, t, s) == "新規"
    world.desk("suzuki").attach({"ticket": t["id"], **file})
    assert state_of(world, t, s) == "対応中"
    u = world.make(p, "tanaka")
    world.time += 11 * MINUTE
    world.desk("tanaka").attach({"ticket": u["id"], **file})
    assert state_of(world, u, s) == "対応中"
    v = world.make(p, "tanaka")
    world.desk("suzuki").work({"ticket": v["id"], "hours": 1.5, "at": world.time})
    assert state_of(world, v, s) == "対応中" and now_of(world, v)["ticket"]["spent"] == 1.5


def test_the_tickets_that_waited(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    when(world, p, "CHILDREN", s["確認待ち"], "子がすべて完了")
    when(world, p, "UNBLOCKED", s["対応中"], "着手可")
    top, after = world.make(p, title="親"), world.make(p, title="あと")
    one, two = world.make(p, title="子 1", parent=top["id"]), world.make(p, title="子 2", parent=top["id"])
    for first in (one, two):
        world.desk().link({"ticket": first["id"], "type": "BLOCKS", "to": after["id"]})
    answer = world.desk().save({"id": one["id"], "set": {"state": s["完了"]}})
    assert "note" not in answer and state_of(world, top, s) == state_of(world, after, s) == "新規"
    answer = world.desk().save({"id": two["id"], "set": {"state": s["完了"]}})
    assert answer["note"] == f"{top['no']} を「確認待ち」に変更（自動化）。{after['no']} を「対応中」に変更（自動化）"
    assert state_of(world, top, s) == "確認待ち" and state_of(world, after, s) == "対応中"
    # Both at once, as from the board or the list.
    top = world.make(p, title="親")
    children = [world.make(p, title=f"子 {k}", parent=top["id"]) for k in range(3)]
    world.desk().bulk({"ids": [c["id"] for c in children], "set": {"state": s["完了"]}})
    assert state_of(world, top, s) == "確認待ち"
    assert sum(c["action"] == "AUTO" for c in now_of(world, top)["changes"]) == 1


def test_what_was_done_by_itself_starts_nothing_more(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    when(world, p, "CHILDREN", s["確認待ち"])
    when(world, p, "WORK", s["完了"])
    when(world, p, "STATE", s["対応中"], state=s["確認待ち"])
    top = world.make(p, title="親")
    child = world.make(p, title="子", parent=top["id"])
    world.desk().work({"ticket": child["id"], "hours": 1})
    assert state_of(world, child, s) == "完了" and state_of(world, top, s) == "新規"
    # And the parent moved by CHILDREN does not start STATE.
    other = world.make(p, title="子 2", parent=top["id"])
    world.desk().save({"id": other["id"], "set": {"state": s["完了"]}})
    assert state_of(world, top, s) == "確認待ち"


def test_a_change_is_saved_though_its_automation_may_not_go_on(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    setting(world, p, "FIELD", {"fields": [], "required": {s["完了"]: ["fixedVersion"]}, "hidden": []})
    when(world, p, "STATE", s["完了"], "すぐ完了", state=s["確認待ち"])
    t = world.make(p)
    answer = world.desk().save({"id": t["id"], "set": {"state": s["確認待ち"]}})
    assert answer["ticket"]["state"] == s["確認待ち"] and answer["note"] == "「すぐ完了」の状態の変更は中止: 「完了」に進むには入力が必要: 修正バージョン"
    assert answer["note"] in now_of(world, t)["changes"][-1]["note"]
    assert world.desk().save({"id": t["id"], "set": {"state": s["対応中"]}})["ticket"]["state"] == s["対応中"]
    world.desk().save({"id": t["id"], "set": {"fixedVersion": "0.4.1"}})
    assert world.desk().save({"id": t["id"], "set": {"state": s["確認待ち"]}})["ticket"]["state"] == s["完了"]


# ---- by the tool ---------------------------------------------------------------------------------------


@pytest.fixture
def data(world, monkeypatch):  # noqa: F811
    """Rows written to MIKAGE's tables by hand, at the world's time."""
    monkeypatch.setattr(edit_stamp, "now_ms", lambda: world.time)
    urls = {"history": world.config["requestStores"][0]["history"], "obs": world.config["observationStores"][0]["url"], "done": world.config["imageDone"],
            "alert": parse_config(world.config)[0].alert_reports.table.url, "detection": world.config["detectionOutputs"][0]["url"]}

    def put(key: str, oid=None, **row) -> int:
        client, info = world.env.client(), world.env.client().layer(urls[key])
        geometry = {"geometry": {"x": 139.7, "y": 35.6, "spatialReference": {"wkid": 4326}}} if key == "obs" else {}
        if oid is None:
            done = client.apply_edits(urls[key], adds=[{"attributes": row, **geometry}])
        else:
            done = client.apply_edits(urls[key], updates=[{"attributes": {info.object_id_field: oid, **row}}])
        assert not done.failures(), done.failures()
        return client.query_all(urls[key], "1=1", out_fields=info.object_id_field, geometry=False)[-1]["attributes"][info.object_id_field]

    return put


def linked(world: World, project: str, kind: str, i: str, **values) -> dict:  # noqa: F811
    t = world.make(project, **values)
    world.desk().link({"ticket": t["id"], "type": "ITEM", "item": {"kind": kind, "id": i, "name": f"名前 {i}"}})
    return t


def tool(world: World) -> dict:  # noqa: F811
    world.time += 5 * MINUTE
    return world.desk("定期処理", developer=True).tick()


def test_a_request_taken_and_its_image_read(world, data):  # noqa: F811
    p = world.project()
    s = world.states(p)
    when(world, p, "DATA", s["対応中"], "撮れたら判読", data="SHOT")
    when(world, p, "DATA", s["完了"], "読めたら完了", data="READ")
    row = {"REQ_ID": "R-1", "TARGET_DAY": "2026-12-26", "RESULT": "採用"}
    data("history", **row, CAPTURED="撮像済み", IMAGE_ID="OLD")
    data("done", IMAGE_ID="OLD", DONE_USER="sato", DONE_AT=world.time)
    t = linked(world, p, "REQUEST", "R-1")
    waiting = data("history", **{**row, "TARGET_DAY": "2026-12-27"}, CAPTURED="未判定")
    # What was there before it was linked is not news; nor is a day still waited for.
    assert (tool(world)["moved"], state_of(world, t, s)) == (0, "新規")
    data("history", waiting, CAPTURED="撮像済み", IMAGE_ID="IMG-1")
    answer = tool(world)
    assert (answer["moved"], answer["failed"], state_of(world, t, s)) == (1, [], "対応中")
    last = now_of(world, t)["changes"][-1]
    assert (last["action"], last["actor"], last["note"]) == ("AUTO", "定期処理", "自動化: 撮れたら判読")
    assert [(c["label"], c["to"]) for c in last["changes"]] == [("撮像済み", "名前 R-1（2026-12-27）"), ("状態", "対応中")]
    # Once for a day: put back by hand, it stays.
    world.desk().save({"id": t["id"], "set": {"state": s["新規"]}})
    assert tool(world)["moved"] == 0
    # The image it was taken in, gone through by anyone.
    data("done", IMAGE_ID="IMG-1", DONE_USER="sato", DONE_AT=world.time)
    assert (tool(world)["moved"], state_of(world, t, s)) == (1, "完了")
    assert tool(world)["moved"] == 0


def test_a_request_not_taken(world, data):  # noqa: F811
    p = world.project()
    s = world.states(p)
    when(world, p, "DATA", s["確認待ち"], data="MISSED")
    t = linked(world, p, "REQUEST", "R-2")
    row = {"REQ_ID": "R-2", "TARGET_DAY": "2026-12-28", "RESULT": "採用"}
    data("history", **row, CAPTURED="未撮像", SYSTEM="A")
    other = data("history", **row, CAPTURED="未判定", SYSTEM="B")
    assert tool(world)["moved"] == 0
    data("history", other, CAPTURED="未撮像")
    assert (tool(world)["moved"], state_of(world, t, s)) == (1, "確認待ち")


def test_records_of_an_image_and_a_record_itself(world, data):  # noqa: F811
    p = world.project()
    s = world.states(p)
    for what in ("OBSERVED", "DETECTED", "EDITED", "REPORTED"):
        setting(world, p, "RULE", {"on": "DATA", "data": what, "then": [{"do": "label", "value": what}]}, what)
    image, record = linked(world, p, "IMAGE", "IMG-7"), linked(world, p, "OBSERVATION", "OBS-7")
    data("obs", OBS_ID="OBS-1", IMAGE_ID="IMG-7", KIND="船舶", CREATED_AT=world.time)
    data("obs", OBS_ID="OBS-2", IMAGE_ID="IMG-7", KIND="船舶", CREATED_AT=world.time)
    oid = data("obs", OBS_ID="OBS-7", IMAGE_ID="IMG-8", KIND="船舶", CREATED_AT=world.time - DAY, UPDATED_AT=world.time - DAY)
    assert tool(world)["moved"] == 1 and now_of(world, image)["ticket"]["labels"] == ["OBSERVED"]
    data("detection", IMAGE_ID="IMG-7", CLASS="ship", REGISTERED_AT=world.time)
    data("obs", oid, KIND="航空機", UPDATED_AT=world.time)
    data("alert", OBS_ID="OBS-7", REPORT_NAME="既定", TEXT="通報", REPORTED_AT=world.time)
    assert tool(world)["moved"] == 3
    assert now_of(world, image)["ticket"]["labels"] == ["OBSERVED", "DETECTED"] and set(now_of(world, record)["ticket"]["labels"]) == {"EDITED", "REPORTED"}
    # Corrected again: told again.
    data("obs", oid, KIND="車両", UPDATED_AT=world.time)
    assert tool(world)["moved"] == 1 and tool(world)["moved"] == 0


def test_a_rule_made_later_starts_with_what_happens_then(world, data):  # noqa: F811
    p = world.project()
    s = world.states(p)
    t = linked(world, p, "IMAGE", "IMG-3")
    data("done", IMAGE_ID="IMG-3", DONE_USER="sato", DONE_AT=world.time)
    world.time += HOUR
    rule = when(world, p, "DATA", s["完了"], data="READ")
    assert rule["body"]["since"] and tool(world)["moved"] == 0
    # Its name or what it does changed: the time stays; what it is about changed: from then on.
    body = {k: v for k, v in rule["body"].items() if k != "since"}
    kept = world.desk("owner").setting_save({"id": rule["id"], "set": {"body": {**body, "if": []}, "name": "別の名前"}})["setting"]
    assert kept["body"]["since"] == rule["body"]["since"]
    assert world.desk("owner").setting_save({"id": rule["id"], "set": {"body": {**body, "data": "SHOT"}}})["setting"]["body"]["since"] > rule["body"]["since"]
    assert state_of(world, t, s) == "新規"


def test_a_table_that_cannot_be_read_stops_the_others_not(world, data, monkeypatch):  # noqa: F811
    p = world.project()
    s = world.states(p)
    when(world, p, "DATA", s["対応中"], data="OBSERVED")
    when(world, p, "DATA", s["完了"], data="READ")
    t = linked(world, p, "IMAGE", "IMG-5")
    data("done", IMAGE_ID="IMG-5", DONE_USER="sato", DONE_AT=world.time)
    monkeypatch.setitem(world.config["observationStores"][0], "url", world.config["observationStores"][0]["url"].replace("/Observations/", "/Nowhere/"))
    answer = tool(world)
    assert answer["moved"] == 1 and "「観測記録の登録」の確認に失敗" in answer["note"] and state_of(world, t, s) == "完了"


def test_the_run_is_told_by_the_hour_only(world):  # noqa: F811
    p = world.project()
    rule = when(world, p, "OVERDUE", world.states(p)["対応中"])
    first = tool(world)
    assert first["wrote"] == [world.config["tickets"]["settings"]] and tool(world)["wrote"] == []
    world.time += HOUR
    assert tool(world)["wrote"] == first["wrote"]
    ran_at = next(s["ranAt"] for s in world.desk().home()["settings"] if s["id"] == rule["id"])
    assert world.time - ran_at < MINUTE


def test_training_done_for_a_ticket(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    rule = when(world, p, "DATA", s["確認待ち"], "学習が終わったら確認", data="TRAINED")
    t = world.make(p)
    answer = world.desk("sato").trained({"ticket": t["no"], "name": "ship.onnx", "text": "mAP50 0.712"})
    assert answer["ticket"]["state"] == s["確認待ち"]
    assert [(c["label"], c["to"]) for c in now_of(world, t)["changes"][-1]["changes"]] == [("AI の学習の終了", "ship.onnx mAP50 0.712"), ("状態", "確認待ち")]
    # Without a 自動化 it is told all the same.
    world.desk("owner").setting_delete({"id": rule["id"]})
    world.desk("sato").trained({"ticket": t["no"], "name": "plane.onnx"})
    assert now_of(world, t)["changes"][-1]["changes"][0]["to"] == "plane.onnx"
    with pytest.raises(TicketError, match="チケットなし"):
        world.desk().trained({"ticket": "TKT-999999", "name": "x.onnx"})


def test_nothing_of_it_is_an_address():
    """A page (one a person) cannot make the server look for what has come (tsudo: 外部ツールで)."""
    assert not {"tick", "trained"} & {*addresses.READS, *addresses.WRITES}
    assert set(facts.NAMES) == {*facts.KINDS, facts.TRAINED}


# ---- the tool itself -----------------------------------------------------------------------------------


@pytest.fixture
def settings_file(world, tmp_path):  # noqa: F811
    path = tmp_path / "config.json"
    path.write_text(json.dumps(world.config, ensure_ascii=False), encoding="utf-8")
    return str(path)


def logged(folder) -> str:
    return "".join(f.read_text(encoding="utf-8") for f in sorted(folder.glob("tickets-*.log")))


def test_the_tool_runs_without_qgis(world, settings_file, tmp_path):  # noqa: F811
    import time

    world.time = int(time.time() * 1000)
    p = world.project()
    setting(world, p, "REPEAT", {"every": "DAY", "n": 1, "at": "00:00", "from": world.time - 2 * DAY, "set": {"title": "日の点検"}}, "点検")
    folder = tmp_path / "log"
    script = os.path.join(ROOT, "mikage", "scheduled_tickets.py")
    done = subprocess.run([sys.executable, script, "--config", settings_file, "--folder", str(folder), "--editor", "定期処理"], capture_output=True, text=True,
                          encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    rows = [r for r in world.desk().list()["rows"] if r["title"] == "日の点検"]
    assert rows and rows[0]["reporter"] == "owner" and f"繰り返し {len(rows)} 件を作成" in done.stderr and "終了（" in logged(folder)
    # Again at once: nothing more.
    assert ticket_job.main(["--config", settings_file, "--folder", str(folder), "--quiet"]) == 0
    assert len([r for r in world.desk().list()["rows"] if r["title"] == "日の点検"]) == len(rows)


def test_the_tool_says_what_is_wrong(world, tmp_path):  # noqa: F811
    path = tmp_path / "none.json"
    path.write_text(json.dumps({k: v for k, v in world.config.items() if k != "tickets"}, ensure_ascii=False), encoding="utf-8")
    assert ticket_job.main(["--config", str(path), "--folder", str(tmp_path / "a"), "--quiet"]) == 2
    assert "tickets）なし" in logged(tmp_path / "a")
    away = {**world.config, "tickets": {k: v.replace("/Tickets/", "/Nowhere/") if "/" in v else v for k, v in world.config["tickets"].items()}}
    path.write_text(json.dumps(away, ensure_ascii=False), encoding="utf-8")
    assert ticket_job.main(["--config", str(path), "--folder", str(tmp_path / "b"), "--quiet"]) == 1
    assert "失敗: " in logged(tmp_path / "b")
