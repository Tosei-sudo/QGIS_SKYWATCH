"""
チケット管理's desk (core/tickets, tsudo 2026-12-27 「世のエンタープライズ級のチケット管理ツールぐらいの機能は欲しい」) against the Esri
stand-in with the settings file it writes, several people at once, and its addresses (mikage/input/tickets/…) as
`python3 -m mikage.core.analysis_server` serves them.
"""
from __future__ import annotations

import base64
import json
import threading
from datetime import datetime
from http.server import ThreadingHTTPServer

import pytest

from mikage.core.analysis_server import PlainRowFiles, _ask_directly
from mikage.core.config import load_jsonc, parse_config
from mikage.core.dash_inputs import Inputs
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.tickets import rules
from mikage.core.tickets.api import TicketDesk, TicketError
from mikage.core.tickets.rules import DAY, HOUR, JST, MINUTE
from mikage.core.training import sample
from mikage.core.training import server as mock_esri

FEEDBACK = "TP-FEEDBACK"


def at(text: str) -> int:
    """A time in Japan ('2026-12-28 09:00') in ms."""
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=JST).timestamp() * 1000)


class World:
    """The stand-in, a clock that moves by hand, and the desks of the people."""

    def __init__(self, config: dict):
        self.config = config
        self.env = PlainInputEnv(lambda: {"config": config}, _ask_directly, None, row_files=PlainRowFiles())
        self.time = at("2026-12-28 09:00")
        self.kept: dict[str, dict] = {}

    def now(self) -> int:
        self.time += 1000
        return self.time

    def desk(self, user: str = "tester", developer: bool = False) -> TicketDesk:
        # (A request each: what was read together is kept in the window's, thrown away here so that others' writes are seen.)
        return TicketDesk(self.env.client(), parse_config(self.config)[0], user, developer, PlainRowFiles(), {}, self.now)

    def states(self, project: str) -> dict[str, str]:
        return {o["name"]: o["id"] for o in self.desk().home()["options"] if o["project"] == project and o["type"] == "STATE" and o["active"]}

    def project(self, user: str = "owner", template: str = "DEV", **values) -> str:
        return self.desk(user).project_save({"set": {"name": "開発", **values}, "template": template})["project"]["id"]

    def make(self, project: str, user: str = "tester", **values) -> dict:
        return self.desk(user).save({"project": project, "set": {"title": "題名", **values}})["ticket"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "tester")
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path), quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    with open(path, encoding="utf-8") as f:
        config = load_jsonc(f.read())
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield World(config)
    httpd.shutdown()
    httpd.server_close()


# ---- projects ----------------------------------------------------------------------------------------


def test_anyone_makes_a_project_and_is_its_first_manager(world):
    home = world.desk("suzuki").home()
    assert home["feedbackProject"] == FEEDBACK and home["attachments"] and [t["id"] for t in home["templates"]] == ["DEV", "WORK", "AI", "EMPTY"]
    answer = world.desk("suzuki").project_save({"newId": "TP-ABCDEFGH", "set": {"name": "業務"}, "template": "WORK"})
    p = answer["project"]
    assert (p["id"], p["owner"], p["managers"], p["createAll"], p["workAll"], p["can"]) == (
        "TP-ABCDEFGH", "suzuki", ["suzuki"], True, True, {"create": True, "work": True, "manage": True})
    assert {o["stateClass"] for o in answer["options"] if o["type"] == "STATE"} == {"TODO", "DOING", "DONE"}
    assert len(answer["wrote"]) == 2
    # The same request again (its answer was lost) makes nothing more; another person is not its 管理者.
    again = world.desk("suzuki").project_save({"newId": "TP-ABCDEFGH", "set": {"name": "業務"}, "template": "WORK"})
    assert again["options"] == answer["options"] and again["wrote"] == []
    with pytest.raises(TicketError, match="管理者だけ"):
        world.desk("sato").project_save({"id": p["id"], "set": {"name": "別の名前"}})
    assert world.desk("sato", developer=True).project_save({"id": p["id"], "set": {"name": "別の名前"}})["project"]["name"] == "別の名前"
    with pytest.raises(TicketError, match="ほかの人が"):
        world.desk("suzuki").project_save({"id": p["id"], "revision": 1, "set": {"name": "三つ目"}})


def test_only_the_teams_chosen_make_and_work(world):
    teams = {t["name"]: t["id"] for t in world.desk().home()["teams"]}
    team = teams["第1班"]
    inside = next(u for u in ("tester", "suzuki", "yamada", "sato", "tanaka") if any(t["id"] == team and t["mine"] for t in world.desk(u).home()["teams"]))
    with pytest.raises(TicketError, match="チームを選ぶ"):
        world.project(createAll=False)
    p = world.project(createAll=False, createTeams=[team], workAll=False, workTeams=[team], viewMode="MEMBERS")
    with pytest.raises(TicketError, match="作れる人"):
        world.make(p, "outsider")
    made = world.make(p, inside)
    assert made["no"].startswith("TKT-")
    # 「見られる人」: the others do not have it in their lists, nor by its number.
    assert made["id"] in {r["id"] for r in world.desk(inside).list()["rows"]}
    listed = world.desk("outsider").list()
    assert made["id"] not in {r["id"] for r in listed["rows"]} and made["id"] in listed["gone"]
    with pytest.raises(TicketError, match="見られる人"):
        world.desk("outsider").ticket({"id": made["no"]})
    # But for one who is its 担当, who may change it too.
    world.desk("owner").save({"id": made["id"], "revision": 1, "set": {"assignee": "outsider"}})
    whole = world.desk("outsider").ticket({"id": made["no"]})
    assert whole["can"]["work"] and not whole["can"]["manage"]
    world.desk("outsider").save({"id": made["id"], "revision": 2, "set": {"priority": "HIGH"}})


def test_a_state_with_tickets_goes_only_with_where_they_move(world):
    p = world.project()
    states = world.states(p)
    names = list(states)
    ticket = world.make(p, state=states[names[1]])
    options = [o for o in world.desk().home()["options"] if o["project"] == p]
    without = [o for o in options if o["id"] != states[names[1]]]
    with pytest.raises(TicketError, match="移す先を選んで"):
        world.desk("owner").project_save({"id": p, "set": {}, "options": without})
    answer = world.desk("owner").project_save({"id": p, "set": {}, "options": [*without, {"type": "STATE", "name": "確認中", "stateClass": "DOING", "color": "teal"}],
                                               "moves": {states[names[1]]: states[names[0]]}})
    assert "確認中" in {o["name"] for o in answer["options"]} and names[1] not in {o["name"] for o in answer["options"] if o["active"]}
    whole = world.desk().ticket({"id": ticket["id"]})
    assert whole["ticket"]["state"] == states[names[0]] and whole["changes"][-1]["note"] == "状態の見直し"
    with pytest.raises(TicketError, match="区分"):
        world.desk("owner").project_save({"id": p, "set": {}, "options": [o for o in answer["options"] if o.get("stateClass") != "DONE"]})


# ---- tickets -----------------------------------------------------------------------------------------


def test_a_ticket_is_made_changed_and_its_changes_told(world):
    p = world.project()
    states = world.states(p)
    first, second = world.make(p, labels=["地図", "急ぎ"]), world.make(p)
    assert (first["no"], second["no"], first["revision"], first["stateClass"], first["reporter"]) == ("TKT-000001", "TKT-000002", 1, "TODO", "tester")
    assert first["watching"] and not first["unread"]
    done = next(i for n, i in states.items() if n == "完了")
    row = world.desk("sato").save({"id": first["id"], "revision": 1, "set": {"state": done, "due": at("2026-12-29 23:59"), "labels": ["地図"]}, "note": "終わり"})["ticket"]
    assert row["stateClass"] == "DONE" and row["closedAt"] and row["respondedAt"] and row["revision"] == 2
    whole = world.desk().ticket({"id": "TKT-000001"})
    change = whole["changes"][-1]
    assert [c["action"] for c in whole["changes"]] == ["CREATE", "UPDATE"] and change["note"] == "終わり"
    assert {c["label"]: (c["from"], c["to"]) for c in change["changes"]} == {"状態": ("新規", "完了"), "期限": ("", "2026-12-29"), "ラベル": ("地図、急ぎ", "地図")}
    assert whole["ticket"]["unread"]
    world.desk().read({"ticket": first["id"]})
    assert not world.desk().ticket({"id": first["id"]})["ticket"]["unread"]
    # Reopened: no longer finished.
    assert world.desk().save({"id": first["id"], "revision": 2, "set": {"state": states["新規"]}})["ticket"]["closedAt"] is None


def test_two_people_changing_one_ticket(world):
    p = world.project()
    t = world.make(p)
    world.desk("sato").save({"id": t["id"], "revision": 1, "set": {"priority": "HIGH"}})
    # Another item: both stay.
    row = world.desk("suzuki").save({"id": t["id"], "revision": 1, "set": {"title": "直した題名"}})["ticket"]
    assert (row["priority"], row["title"], row["revision"]) == ("HIGH", "直した題名", 3)
    # The same item: told, not written; sent again with the answer's revision, written over.
    answer = world.desk("suzuki").save({"id": t["id"], "revision": 1, "set": {"priority": "LOW"}})
    assert [(c["field"], c["mine"], c["theirs"], c["by"]) for c in answer["conflict"]] == [("priority", "低", "高", "sato")]
    assert world.desk().ticket({"id": t["id"]})["ticket"]["priority"] == "HIGH"
    assert world.desk("suzuki").save({"id": t["id"], "revision": answer["ticket"]["revision"], "set": {"priority": "LOW"}})["ticket"]["priority"] == "LOW"
    # The same value from both is no conflict.
    assert "conflict" not in world.desk("sato").save({"id": t["id"], "revision": 1, "set": {"priority": "LOW"}})


def test_a_long_text_changed_leaves_a_record_that_can_be_read(world):
    p = world.project()
    setting(world, p, "FIELD", {"fields": [{"id": f"F{i}", "name": f"欄 {i}", "type": "long"} for i in range(6)]})
    t = world.make(p, body="あ" * 12000)
    world.desk().save({"id": t["id"], "revision": 1, "set": {"body": "い" * 12000, "custom": {f"F{i}": "う" * 3000 for i in range(5)}}})
    whole = world.desk().ticket({"id": t["id"]})
    assert whole["ticket"]["body"] == "い" * 12000 and len(whole["changes"][-1]["changes"]) == 6 and whole["changes"][-1]["changes"][0]["to"].startswith("い")
    with pytest.raises(TicketError, match="長すぎ"):
        world.desk().save({"id": t["id"], "set": {"custom": {f"F{i}": "え" * 4000 for i in range(6)}}})


def test_who_only_reports_puts_right_their_own_words(world):
    p = world.project(workAll=False, workTeams=["TEAM-000099"])
    t = world.make(p, "tester", assignee="sato", body="落ちる")
    assert t["assignee"] == ""  # (the maker's `assignee` is left to those who work)
    whole = world.desk().ticket({"id": t["id"]})
    assert whole["can"] == {"edit": True, "work": False, "manage": False, "approve": False, "request": False} and whole["moves"] == []
    world.desk().save({"id": t["id"], "revision": 1, "set": {"body": "保存すると落ちる", "impact": "STOP"}})
    with pytest.raises(TicketError, match="優先度を変更できるのは"):
        world.desk().save({"id": t["id"], "set": {"priority": "HIGH"}})
    with pytest.raises(TicketError):
        world.desk("suzuki").save({"id": t["id"], "set": {"title": "x"}})


def test_the_list_since_the_last_answer(world):
    p = world.project()
    t = world.make(p)
    before = world.desk().list()
    assert [r["id"] for r in before["rows"]] == [t["id"]] and not before["cut"]
    world.time += HOUR
    other = world.make(p)
    assert [r["id"] for r in world.desk().list({"since": str(before["at"] + HOUR)})["rows"]] == [other["id"]]
    # One finished long ago is left out, one not finished stays.
    world.desk().save({"id": t["id"], "revision": 1, "set": {"state": world.states(p)["完了"]}})
    world.time += 91 * DAY
    assert [r["id"] for r in world.desk().list()["rows"]] == [other["id"]]


def test_links_children_and_what_blocks(world):
    p = world.project()
    a, b, c = world.make(p, title="一"), world.make(p, title="二"), world.make(p, title="三")
    world.desk().link({"ticket": a["id"], "type": "BLOCKS", "to": b["no"]})
    world.desk().link({"ticket": b["id"], "type": "BLOCKS", "to": c["id"]})
    with pytest.raises(TicketError, match="輪"):
        world.desk().link({"ticket": c["id"], "type": "BLOCKS", "to": a["id"]})
    world.desk().link({"ticket": a["id"], "type": "ITEM", "item": {"kind": "IMAGE", "id": "IMG-1", "name": "画像 1"}})
    rows = {r["title"]: r for r in world.desk().list()["rows"]}
    assert rows["二"]["blocked"] and rows["二"]["blockedBy"] == [a["id"]] and not rows["一"]["blocked"]
    whole = world.desk().ticket({"id": a["id"]})
    assert {(x["type"], x["direction"], (x["ticket"] or x["item"])["id"]) for x in whole["links"]} == {("BLOCKS", "out", b["id"]), ("ITEM", "out", "IMG-1")}
    world.desk().save({"id": a["id"], "revision": whole["ticket"]["revision"], "set": {"state": world.states(p)["完了"]}})
    assert not next(r for r in world.desk().list()["rows"] if r["id"] == b["id"])["blocked"]
    link = world.desk().ticket({"id": b["id"]})["links"][0]
    world.desk().unlink({"id": link["id"]})
    # 親: not one of its own children.
    world.desk().save({"id": b["id"], "set": {"parent": a["no"]}})
    assert [x["id"] for x in world.desk().ticket({"id": a["id"]})["children"]] == [b["id"]]
    with pytest.raises(TicketError, match="親にできない"):
        world.desk().save({"id": a["id"], "set": {"parent": b["id"]}})


def test_comments_name_people_and_files_are_attached(world):
    p = world.project(managers=["suzuki"])
    t = world.make(p)
    data = "ログの中身".encode("utf-8")
    file = world.desk().attach({"ticket": t["id"], "name": "log/1.txt", "data": base64.b64encode(data).decode()})["file"]
    assert file["name"] == "log_1.txt" and file["size"] == len(data)
    said = world.desk().comment({"newId": "TC-ABCDEFGH", "ticket": t["id"], "body": "@suzuki 見てください", "files": [file["id"]]})
    assert said["comment"]["mentions"] == ["suzuki"] and said["comment"]["files"] == [file["id"]]
    assert world.desk().comment({"newId": "TC-ABCDEFGH", "ticket": t["id"], "body": "@suzuki 見てください"})["wrote"] == []
    whole = world.desk("suzuki").ticket({"id": t["id"]})
    assert [c["body"] for c in whole["comments"]] == ["@suzuki 見てください"] and whole["files"] == [file]
    assert base64.b64decode(world.desk("suzuki").file({"ticket": t["id"], "id": str(file["id"])})["data"]) == data
    with pytest.raises(TicketError, match="書いた本人だけ"):
        world.desk("suzuki").comment_edit({"id": "TC-ABCDEFGH", "body": "別"})
    world.desk().comment_edit({"id": "TC-ABCDEFGH", "body": "直した"})
    world.desk().detach({"ticket": t["id"], "id": file["id"]})
    whole = world.desk().ticket({"id": t["id"]})
    assert whole["files"] == [] and whole["comments"][0]["editedAt"] and whole["comments"][0]["mentions"] == []
    world.desk("suzuki").comment_delete({"id": "TC-ABCDEFGH"})
    assert world.desk().ticket({"id": t["id"]})["comments"] == []
    with pytest.raises(TicketError, match="空のファイル"):
        world.desk().attach({"ticket": t["id"], "name": "a.txt", "data": ""})


def test_many_tickets_changed_at_once(world):
    p = world.project()
    mine, other = world.make(p, labels=["a"]), world.make(world.project(user="sato", workAll=False, workTeams=["TEAM-1"]), "suzuki")
    answer = world.desk().bulk({"ids": [mine["id"], other["id"], "TK-NONE2222"], "set": {"priority": "URGENT"}, "addLabels": ["b"], "removeLabels": ["a"]})
    assert [(r["id"], r["priority"], r["labels"]) for r in answer["rows"]] == [(mine["id"], "URGENT", ["b"])]
    assert {r["id"] for r in answer["refused"]} == {other["id"], "TK-NONE2222"}


def test_a_ticket_moved_to_another_project(world):
    dev, work = world.project(), world.project(template="WORK")
    t = world.make(dev, state=world.states(dev)["完了"], custom={})
    row = world.desk().save({"id": t["id"], "revision": 1, "set": {"project": work}})["ticket"]
    assert row["project"] == work and row["no"] == t["no"] and row["stateClass"] == "DONE" and row["state"] in world.states(work).values()


# ---- the project's settings -----------------------------------------------------------------------------


def setting(world, project: str, kind: str, body: dict, name: str = "") -> dict:
    return world.desk("owner").setting_save({"project": project, "type": kind, "set": {"body": body, "name": name}})["setting"]


def test_the_order_of_states_and_the_items_needed(world):
    p = world.project()
    s = world.states(p)
    setting(world, p, "FLOW", {"moves": {s["新規"]: [s["完了"]]}})
    setting(world, p, "FIELD", {"fields": [{"id": "F1", "name": "原因", "type": "text"}, {"id": "F2", "name": "再現", "type": "choice", "choices": ["する", "しない"]}],
                                "required": {"*": ["body"], s["完了"]: ["assignee", "custom:F1"]}})
    with pytest.raises(TicketError, match="入力が必要: 内容"):
        world.make(p)
    t = world.make(p, body="x", custom={"F2": "する"})
    assert t["custom"] == {"F2": "する"}
    assert world.desk().ticket({"id": t["id"]})["moves"] == [s["完了"]]
    with pytest.raises(TicketError, match="へは進めない"):
        world.desk().save({"id": t["id"], "set": {"state": next(i for n, i in s.items() if n not in ("新規", "完了"))}})
    with pytest.raises(TicketError, match="担当・原因"):
        world.desk().save({"id": t["id"], "set": {"state": s["完了"]}})
    with pytest.raises(TicketError, match="「再現」"):
        world.desk().save({"id": t["id"], "set": {"custom": {"F2": "ときどき"}}})
    row = world.desk().save({"id": t["id"], "set": {"state": s["完了"], "assignee": "sato", "custom": {"F1": "型の違い"}}})["ticket"]
    assert row["custom"] == {"F1": "型の違い", "F2": "する"}
    # One setting of a type: saved over, not added.
    first = setting(world, p, "FLOW", {"moves": {}})
    assert first["revision"] == 2 and sum(x["type"] == "FLOW" for x in world.desk().home()["settings"]) == 1


def test_goals_in_working_hours(world):
    p = world.project()
    s = world.states(p)
    setting(world, p, "SLA", {"hours": {"from": "09:00", "to": "18:00", "days": [1, 2, 3, 4, 5], "holidays": ["2026-12-29"]}, "targets": {"HIGH": {"response": 60, "resolve": 600}}})
    world.time = at("2026-12-28 16:00")
    t = world.make(p, priority="HIGH")
    # (28 日の 2 時間のあと、29 日は休みで、30 日の 8 時間目)
    assert abs(t["responseDue"] - at("2026-12-28 17:00")) < 2 * MINUTE and abs(t["resolveDue"] - at("2026-12-30 17:00")) < 2 * MINUTE
    waiting = next(o for o in world.desk().home()["options"] if o["project"] == p and o.get("pauses"))
    world.time = at("2026-12-30 09:00")
    world.desk().save({"id": t["id"], "set": {"state": waiting["id"]}})
    world.time = at("2026-12-30 11:00")
    row = world.desk().save({"id": t["id"], "set": {"state": s["新規"]}})["ticket"]
    assert abs(row["resolveDue"] - at("2026-12-31 10:00")) < 3 * MINUTE and row["pausedAt"] is None
    assert world.desk().save({"id": t["id"], "set": {"priority": "LOW"}})["ticket"]["resolveDue"] is None


def test_approval_before_a_state(world):
    p = world.project()
    s = world.states(p)
    setting(world, p, "APPROVAL", {"kinds": [], "states": [s["完了"]], "users": ["boss", "chief"], "teams": [], "count": 2})
    t = world.make(p)
    assert t["approval"] == "NEEDED"
    with pytest.raises(TicketError, match="承認が必要"):
        world.desk().save({"id": t["id"], "set": {"state": s["完了"]}})
    assert world.desk().ticket({"id": t["id"]})["can"]["request"]
    assert world.desk().approval({"ticket": t["id"], "action": "request", "note": "お願いします"})["ticket"]["approval"] == "WAITING"
    with pytest.raises(TicketError, match="承認する人"):
        world.desk().approval({"ticket": t["id"], "action": "approve"})
    assert [n["kind"] for n in world.desk("boss").notices()["items"]] == ["APPROVAL"]
    with pytest.raises(TicketError, match="理由"):
        world.desk("boss").approval({"ticket": t["id"], "action": "return"})
    world.desk("boss").approval({"ticket": t["id"], "action": "return", "note": "説明を足す"})
    world.desk().approval({"ticket": t["id"], "action": "request"})
    assert world.desk("boss").approval({"ticket": t["id"], "action": "approve"})["ticket"]["approval"] == "WAITING"
    whole = world.desk("chief").ticket({"id": t["id"]})
    assert whole["can"]["approve"] and [a["user"] for a in whole["approvals"]] == ["boss"]
    assert world.desk("chief").approval({"ticket": t["id"], "action": "approve"})["ticket"]["approval"] == "APPROVED"
    assert world.desk().save({"id": t["id"], "set": {"state": s["完了"]}})["ticket"]["stateClass"] == "DONE"


def test_what_is_done_by_itself(world):
    p = world.project()
    s = world.states(p)
    setting(world, p, "RULE", {"on": "CREATE", "if": [{"field": "title", "op": "has", "value": "地図"}], "then": [
        {"do": "set", "field": "priority", "value": "HIGH"}, {"do": "label", "value": "地図"}, {"do": "comment", "text": "担当を決めます"}, {"do": "watch", "users": ["suzuki"]}]}, "地図の分")
    rule = setting(world, p, "RULE", {"on": "OVERDUE", "then": [{"do": "set", "field": "priority", "value": "URGENT"}]}, "期限切れ")
    assert world.make(p, title="一覧")["priority"] == "MIDDLE"
    t = world.make(p, title="地図が出ない", due=at("2026-12-28 23:59"))
    assert t["priority"] == "HIGH" and t["labels"] == ["地図"]
    whole = world.desk().ticket({"id": t["id"]})
    assert [c["body"] for c in whole["comments"]] == ["担当を決めます"] and "suzuki" in whole["watchers"] and whole["changes"][0]["note"] == "自動化: 地図の分"
    # 期限切れ: once, by the first MIKAGE that is open after it.
    assert world.desk().tick() == {"made": 0, "changed": 0, "wrote": [world.config["tickets"]["settings"]]}
    world.time = at("2026-12-29 09:00")
    assert world.desk("sato").tick()["changed"] == 1
    world.time += HOUR
    assert world.desk().tick()["changed"] == 0
    whole = world.desk().ticket({"id": t["id"]})
    assert whole["ticket"]["priority"] == "URGENT" and whole["changes"][-1]["action"] == "AUTO"
    world.desk("owner").setting_delete({"id": rule["id"]})
    assert s


def test_repeated_tickets_are_made_once(world):
    p = world.project()
    world.time = at("2026-12-28 08:00")
    setting(world, p, "REPEAT", {"every": "WEEK", "n": 1, "days": [1, 3], "at": "09:00", "from": at("2026-12-28 00:00"), "dueDays": 1, "set": {"title": "週の点検"},
                                 "children": [{"title": "地図"}, {"title": "一覧"}]}, "点検")
    assert world.desk().tick()["made"] == 0
    world.time = at("2026-12-28 09:30")
    assert world.desk().tick()["made"] == 3
    world.time = at("2026-12-28 09:45")
    assert world.desk("sato").tick()["made"] == 0
    rows = {r["title"]: r for r in world.desk().list()["rows"]}
    assert set(rows) == {"週の点検", "地図", "一覧"} and rows["地図"]["parent"] == rows["週の点検"]["id"]
    assert rows["週の点検"]["due"] == at("2026-12-29 23:59") + 59_000
    world.time = at("2026-12-30 09:01")
    assert world.desk().tick()["made"] == 3


def test_a_template_with_its_children(world):
    p = world.project()
    form = setting(world, p, "TEMPLATE", {"set": {"title": "リリース作業", "priority": "HIGH"}, "children": [{"title": "確認"}, {"title": "配布"}]}, "リリース")
    t = world.desk().save({"project": p, "template": form["id"], "set": {"title": "12 月のリリース"}})["ticket"]
    assert t["priority"] == "HIGH" and {c["title"] for c in world.desk().ticket({"id": t["id"]})["children"]} == {"確認", "配布"}


# ---- plans, hours, reports ---------------------------------------------------------------------------------


def test_a_sprint_from_plan_to_finish(world):
    p = world.project()
    s = world.states(p)
    plan = world.desk().plan_save({"project": p, "set": {"type": "SPRINT", "name": "1 週目", "start": at("2026-12-28 00:00"), "end": at("2027-01-01 23:59"), "status": "ACTIVE"}})["plan"]
    then = world.desk().plan_save({"project": p, "set": {"type": "SPRINT", "name": "2 週目"}})["plan"]
    one, two = (world.make(p, title=n, sprint="", estimate=3) for n in ("一", "二"))
    for t in (one, two):
        world.desk().save({"id": t["id"], "set": {"sprint": plan["id"]}})
    world.time = at("2026-12-29 12:00")
    assert world.desk().work({"ticket": one["id"], "hours": 1.5, "at": world.time, "note": "調査"})["spent"] == 1.5
    world.desk().save({"id": one["id"], "set": {"state": s["完了"]}})
    down = world.desk().burndown({"plan": plan["id"]})
    assert (down["total"], down["done"], [d["open"] for d in down["days"]]) == (2, 1, [2, 1, None, None, None])
    world.time = at("2027-01-01 18:00")
    answer = world.desk().plan_finish({"id": plan["id"], "to": then["id"]})
    assert answer["moved"] == 1 and answer["plan"]["status"] == "DONE"
    assert world.desk().ticket({"id": two["id"]})["ticket"]["sprint"] == then["id"]
    figures = world.desk().report({"project": p})
    assert figures["velocity"] == [{"plan": plan["id"], "name": "1 週目", "done": 1, "hours": 3}] and figures["hours"] == [{"user": "tester", "hours": 1.5}]
    world.desk().plan_delete({"id": then["id"]})
    assert world.desk().ticket({"id": two["id"]})["ticket"]["sprint"] == ""


def test_the_figures_of_a_project(world):
    p = world.project()
    s = world.states(p)
    doing = next(o["id"] for o in world.desk().home()["options"] if o["project"] == p and o.get("stateClass") == "DOING")
    world.time = at("2026-12-20 09:00")
    a, b = world.make(p, assignee="sato", due=at("2026-12-21 23:59")), world.make(p)
    world.time = at("2026-12-21 09:00")
    world.desk().save({"id": a["id"], "set": {"state": doing}})
    world.time = at("2026-12-22 09:00")
    world.desk().save({"id": b["id"], "set": {"state": s["完了"]}})
    world.time = at("2026-12-23 09:00")
    r = world.desk().report({"project": p, "from": str(at("2026-12-20 00:00")), "to": str(world.time)})
    assert [(d["created"], d["closed"], d["todo"], d["doing"], d["done"]) for d in r["days"]] == [(2, 0, 2, 0, 0), (0, 0, 1, 1, 0), (0, 1, 0, 1, 1), (0, 0, 0, 1, 1)]
    assert (r["open"], r["created"], r["closed"], r["overdue"], r["reopened"], r["leadHours"]["median"]) == (1, 2, 1, 1, 0, 48.0)
    assert {x["name"]: (x["open"], x["closed"]) for x in r["by"]["assignee"]} == {"sato": (1, 0), "なし": (0, 1)}
    json.dumps(r)


def test_the_texts_to_hand_on(world):
    p = world.project()
    release = world.desk().plan_save({"project": p, "set": {"type": "RELEASE", "name": "12 月", "goal": "年内"}})["plan"]
    t = world.make(p, title="保存で落ちる", body="手順", context={"version": "0.4.0", "error": "E704 値が不正"}, errorCode="E704")
    world.desk().save({"id": t["id"], "set": {"release": release["id"], "state": world.states(p)["完了"]}})
    brief = world.desk().brief({"ticket": t["id"]})
    assert brief["name"] == "TKT-000001_保存で落ちる.md" and "E704 値が不正" in brief["text"] and "- 起きたバージョン: 0.4.0" in brief["text"]
    assert f"- 保存で落ちる（{t['no']}）" in world.desk().release_notes({"plan": release["id"]})["text"]
    then = world.make(p, title="配る")
    world.desk().link({"ticket": t["id"], "type": "BLOCKS", "to": then["id"]})
    assert f"- このあとに進める: {then['no']} 配る" in world.desk().brief({"ticket": t["id"]})["text"]
    assert f"- 先に終わらせる: {t['no']} 保存で落ちる" in world.desk().brief({"ticket": then["id"]})["text"]


# ---- notices, search, 不具合・要望の連絡 -----------------------------------------------------------------------


def test_notices_of_what_others_did(world):
    p = world.project()
    t = world.make(p)
    assert world.desk().notices()["items"] == []
    assert [n["kind"] for n in world.desk("owner").notices()["items"]] == ["CREATE"]
    world.desk("sato").save({"id": t["id"], "set": {"assignee": "suzuki", "state": next(i for n, i in world.states(p).items() if n != "新規")}})
    world.desk("sato").comment({"ticket": t["id"], "body": "確認中 @tester"})
    got = world.desk().notices()
    assert [n["kind"] for n in got["items"]] == ["MENTION", "STATE"] and got["unread"] == 2 and got["items"][0]["text"] == "確認中 @tester"
    assert "ASSIGN" in {n["kind"] for n in world.desk("suzuki").notices()["items"]}
    world.desk().notices_read({"at": got["at"]})
    assert world.desk().notices()["unread"] == 0
    world.desk().watch({"ticket": t["id"], "on": False})
    world.desk("sato").comment({"ticket": t["id"], "body": "もう一つ"})
    assert world.desk().notices()["unread"] == 0
    # What one did something to oneself is read up to then, in another MIKAGE too (each desk here starts anew).
    u = world.make(p, "sato", assignee="tester")
    assert world.desk().notices()["unread"] == 1 and world.desk().ticket({"id": u["id"]})["ticket"]["unread"]
    world.desk().save({"id": u["id"], "set": {"priority": "HIGH"}})
    assert world.desk().notices()["unread"] == 0 and not world.desk().ticket({"id": u["id"]})["ticket"]["unread"]


def test_search_by_words(world):
    p = world.project()
    a, b = world.make(p, title="地図のラベル", body="海の名前が重なる"), world.make(p, title="一覧の並び")
    world.desk().comment({"ticket": b["id"], "body": "海の名前とは別"})
    got = world.desk().search({"q": "海の名前"})
    assert {(h["id"], h["where"]) for h in got["hits"]} == {(a["id"], "body"), (b["id"], "comment")} and len(got["rows"]) == 2
    assert [r["id"] for r in world.desk().search({"q": a["no"]})["rows"]] == [a["id"]]
    assert world.desk().search({"q": "地図 重なる"})["rows"] == [] and world.desk().search({"q": " "})["rows"] == []


def test_an_error_reported_twice_is_one_ticket(world):
    assert world.desk("owner", developer=True).project_save({"id": FEEDBACK, "set": {"viewMode": "MEMBERS", "workAll": False, "workTeams": ["TEAM-1"], "createAll": False,
                                                                                    "createTeams": ["TEAM-1"]}})
    made = world.desk("sato").save({"newId": "TK-ABCDEFGH", "project": FEEDBACK, "set": {"title": "保存できない", "errorCode": "E704", "errorKey": "k1", "context": {"qgis": "3.34"}}})["ticket"]
    found = world.desk("suzuki").similar({"project": FEEDBACK, "key": "k1"})["rows"]
    assert [r["id"] for r in found] == [made["id"]] and made["sameCount"] == 1
    assert world.desk("suzuki").same({"ticket": made["id"]})["count"] == 2 and world.desk("suzuki").same({"ticket": made["id"]})["count"] == 2
    # Who said so follows it: in their own list, readable, told of what happens.
    mine = world.desk("suzuki").mine({"project": FEEDBACK})["rows"]
    assert [(r["id"], r["sameCount"]) for r in mine] == [(made["id"], 2)] and world.desk("suzuki").ticket({"id": made["id"]})["same"]
    world.desk("tester", developer=True).save({"id": made["id"], "set": {"assignee": "tester"}})
    assert world.desk("suzuki").notices()["unread"] == 1
    assert world.desk("tanaka").mine({"project": FEEDBACK})["rows"] == []


# ---- the addresses ---------------------------------------------------------------------------------------------


def test_the_addresses(world):
    inputs = Inputs(world.env)

    def call(path: str, body=None, query=None):
        return inputs.handle("GET" if body is None else "POST", f"/tickets/{path}", query or {}, body)

    status, home = call("home")
    assert status == 200 and home["user"] == "tester" and home["developer"]
    status, made = call("save", {"project": FEEDBACK, "set": {"title": "窓口から"}})
    assert status == 200 and made["wrote"] and world.env.changes[-1][0] == "tickets"
    status, whole = call("ticket", query={"id": made["ticket"]["no"]})
    assert status == 200 and whole["ticket"]["title"] == "窓口から"
    status, refused = call("save", {"project": FEEDBACK, "set": {"title": " "}})
    assert status == 400 and refused["error"]["message"] == "題名を入力"
    assert "tickets" not in inputs.state()["parts"]
    without = {k: v for k, v in world.config.items() if k != "tickets"}
    status, refused = Inputs(PlainInputEnv(lambda: {"config": without}, _ask_directly)).handle("GET", "/tickets/home", {}, None)
    assert status == 400 and "tickets" in refused["error"]["message"]
    # The settings before the tables (デプロイの途中): why is told, nothing else fails.
    early = {**world.config, "tickets": {k: v.replace("/Tickets/", "/NoTickets/") for k, v in world.config["tickets"].items()}}
    status, refused = Inputs(PlainInputEnv(lambda: {"config": early}, _ask_directly)).handle("GET", "/tickets/home", {}, None)
    assert status == 400 and refused["error"]["message"].startswith("チケット管理の表の取得に失敗")


def test_times_a_repeat_falls_on():
    month = {"every": "MONTH", "n": 1, "day": -1, "at": "10:00", "from": at("2026-12-01 00:00")}
    assert rules.occurrences(month, at("2026-12-01 00:00"), at("2027-03-01 00:00")) == [at("2026-12-31 10:00"), at("2027-01-31 10:00"), at("2027-02-28 10:00")]
    assert rules.repeat_id("TS-1", 1) == rules.repeat_id("TS-1", 1) != rules.repeat_id("TS-1", 2)
