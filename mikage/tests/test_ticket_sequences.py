"""
チケット管理 when things come in an order nobody planned (tsudo 2026-12-28 「開発側からは思いつかないようなありえない操作」): the answer
of a write lost on its way and the same button pressed again with something put right, and the settings of a project
changed under its tickets. Found by people-like agents and a random clicker on the page.
"""
from __future__ import annotations

import pytest

from mikage.core.esri import UnreachableError
from mikage.core.tickets.api import TicketError
from mikage.tests.test_tickets import at, setting, world  # noqa: F401 (world: the fixture)


def lost(desk, table: str, nth: int = 1):
    """The desk whose `nth` write to a table reaches the server, but its answer not the desk."""
    write, count = desk.tables.write, [0]

    def cut(key, **edits):
        write(key, **edits)
        if key == table:
            count[0] += 1
            if count[0] == nth:
                raise UnreachableError("応答なし")

    desk.tables.write = cut
    return desk


def options_of(world, project: str) -> list[dict]:  # noqa: F811
    return [o for o in world.desk().home()["options"] if o["project"] == project]


# ---- the answer lost, and the button pressed again ---------------------------------------------------------


@pytest.mark.parametrize("nth", (1, 2, 3))
def test_a_ticket_is_made_whole_as_it_was_sent_last(world, nth):  # noqa: F811
    p = world.project()
    setting(world, p, "RULE", {"on": "CREATE", "then": [{"do": "label", "value": "受付"}, {"do": "comment", "text": "受け付けた"}]}, "受付")
    form = setting(world, p, "TEMPLATE", {"set": {}, "children": [{"title": "確認"}, {"title": "配布"}]}, "リリース")
    ask = {"newId": "TK-ABCDEFGH", "project": p, "template": form["id"], "set": {"title": "はじめの題名"}}
    with pytest.raises(UnreachableError):
        lost(world.desk(), "url", nth).save(ask)
    made = world.desk().save({**ask, "set": {"title": "直した題名", "body": "くわしい内容"}})["ticket"]
    assert (made["title"], made["labels"], bool(made["no"])) == ("直した題名", ["受付"], True)
    for _again in range(2):
        whole = world.desk().ticket({"id": made["id"]})
        assert (whole["ticket"]["title"], whole["ticket"]["body"]) == ("直した題名", "くわしい内容")
        assert sorted(c["title"] for c in whole["children"]) == ["確認", "配布"] and [c["body"] for c in whole["comments"]] == ["受け付けた"]
        assert [c["action"] for c in whole["changes"]].count("CREATE") == 1
        assert len(world.desk().list()["rows"]) == 3
        assert world.desk().save({**ask, "set": {"title": "直した題名", "body": "くわしい内容"}})["wrote"] == []


def test_a_ticket_sent_again_leaves_what_others_did(world):  # noqa: F811
    p = world.project()
    ask = {"newId": "TK-ABCDEFGH", "project": p, "set": {"title": "題名", "priority": "HIGH"}}
    made = world.desk().save(ask)["ticket"]
    world.desk("sato").save({"id": made["id"], "revision": 1, "set": {"title": "佐藤の題名", "priority": "LOW"}})
    answer = world.desk().save({**ask, "set": {"title": "直した題名", "priority": "HIGH", "body": "足した"}})
    assert (answer["ticket"]["title"], answer["ticket"]["priority"]) == ("佐藤の題名", "LOW") and "変更なし" in answer["note"]
    # Another's id is not a way to their ticket.
    team = world.desk("owner").home()["teams"][0]["id"]
    p2 = world.project(viewMode="MEMBERS", createAll=False, createTeams=[team], workAll=False, workTeams=[team])
    hidden = world.desk("owner").save({"newId": "TK-HHHHHHHH", "project": p2, "set": {"title": "見えない"}})["ticket"]
    with pytest.raises(TicketError, match="閲覧できる人"):
        world.desk("outsider").save({"newId": hidden["id"], "project": p, "set": {"title": "のっとり"}})
    assert world.desk("owner").ticket({"id": hidden["id"]})["ticket"]["title"] == "見えない"


def test_a_comment_sent_again_is_told(world):  # noqa: F811
    p = world.project()
    setting(world, p, "RULE", {"on": "COMMENT", "then": [{"do": "label", "value": "返事あり"}]}, "返事")
    t = world.make(p)
    ask = {"newId": "TC-ABCDEFGH", "ticket": t["id"], "body": "見ました"}
    with pytest.raises(UnreachableError):
        lost(world.desk("sato"), "comments").comment(ask)
    for text in ("見ました。直します", "見ました。直します"):
        world.desk("sato").comment({**ask, "body": text})
    whole = world.desk().ticket({"id": t["id"]})
    assert [c["body"] for c in whole["comments"]] == ["見ました。直します"]
    assert whole["ticket"]["unread"] and whole["ticket"]["respondedAt"] and whole["ticket"]["labels"] == ["返事あり"] and "sato" in whole["watchers"]
    with pytest.raises(TicketError, match="本人のみ"):
        world.desk("tanaka").comment({**ask, "body": "別の人"})


def test_hours_sent_again(world):  # noqa: F811
    t = world.make(world.project())
    ask = {"newId": "TT-ABCDEFGH", "ticket": t["id"], "hours": 1.5, "note": "調査"}
    with pytest.raises(UnreachableError):
        lost(world.desk(), "works").work(ask)
    assert world.desk().work({**ask, "hours": 2})["spent"] == 2
    assert [(w["hours"], w["note"]) for w in world.desk().ticket({"id": t["id"]})["works"]] == [(2, "調査")]


@pytest.mark.parametrize("table", ("projects", "options"))
def test_a_project_sent_again_has_its_states(world, table):  # noqa: F811
    ask = {"newId": "TP-ABCDEFGH", "set": {"name": "業務"}, "template": "WORK"}
    with pytest.raises(UnreachableError):
        lost(world.desk("owner"), table).project_save(ask)
    answer = world.desk("owner").project_save({**ask, "set": {"name": "業務の改善"}})
    assert (answer["project"]["name"], answer["project"]["managers"]) == ("業務の改善", ["owner"])
    want = next(t for t in world.desk().home()["templates"] if t["id"] == "WORK")["options"]
    assert [(o["type"], o["name"]) for o in options_of(world, "TP-ABCDEFGH")] == [(o["type"], o["name"]) for o in want]
    assert world.make("TP-ABCDEFGH")["stateClass"] == "TODO"
    assert world.desk("owner").project_save({**ask, "set": {"name": "業務の改善"}})["wrote"] == []


def test_settings_sent_again(world):  # noqa: F811
    p = world.project()
    options = options_of(world, p)
    # A project's own: the save that arrived is not someone else's.
    body = {"id": p, "revision": 1, "set": {"description": "説明"}, "options": [{**o, "name": "受付"} if o["name"] == "新規" else o for o in options]}
    with pytest.raises(UnreachableError):
        lost(world.desk("owner"), "projects").project_save(body)
    assert world.desk("owner").project_save(body)["project"]["revision"] == 2
    with pytest.raises(TicketError, match="他の人が"):
        world.desk("owner").project_save({**body, "set": {"description": "別の説明"}})
    # A 自動化, a new one and one changed.
    rule = {"newId": "TS-ABCDEFGH", "project": p, "type": "RULE", "set": {"name": "はじめ", "body": {"on": "COMMENT", "then": []}}}
    with pytest.raises(UnreachableError):
        lost(world.desk("owner"), "settings").setting_save(rule)
    made = world.desk("owner").setting_save({**rule, "set": {**rule["set"], "name": "直した"}})["setting"]
    assert made["name"] == "直した" and len([s for s in world.desk("owner").home()["settings"] if s["type"] == "RULE" and s["project"] == p]) == 1
    change = {"id": made["id"], "revision": made["revision"], "set": {"name": "三つ目"}}
    with pytest.raises(UnreachableError):
        lost(world.desk("owner"), "settings").setting_save(change)
    assert world.desk("owner").setting_save(change)["setting"]["name"] == "三つ目"
    with pytest.raises(TicketError, match="他の人が"):
        world.desk("owner").setting_save({**change, "set": {"name": "四つ目"}})
    # A スプリント.
    plan = {"newId": "TN-ABCDEFGH", "project": p, "set": {"type": "SPRINT", "name": "1 週目"}}
    with pytest.raises(UnreachableError):
        lost(world.desk(), "plans").plan_save(plan)
    assert world.desk().plan_save({**plan, "set": {"type": "SPRINT", "name": "直した週", "goal": "目標"}})["plan"]["name"] == "直した週"


# ---- the settings changed under the tickets --------------------------------------------------------------


def test_the_tickets_follow_the_class_of_their_state(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    setting(world, p, "SLA", {"targets": {"MIDDLE": {"response": 60, "resolve": 600}}})
    waiting, new, done = (world.make(p, title=n) for n in ("確認中のもの", "新しいもの", "終わったもの"))
    world.desk().save({"id": waiting["id"], "set": {"state": s["確認待ち"]}})
    world.desk().save({"id": done["id"], "set": {"state": s["完了"]}})

    def classes(**to) -> dict:
        given = [{**o, **to.get(o["name"], {})} for o in options_of(world, p)]
        world.desk("owner").project_save({"id": p, "set": {}, "options": given})
        return {t["title"]: world.desk().ticket({"id": t["id"]}) for t in (waiting, new, done)}

    now = classes(確認待ち={"stateClass": "DONE"}, 新規={"stateClass": "DOING"}, 保留={"stateClass": "TODO"})
    assert {n: (w["ticket"]["stateClass"], bool(w["ticket"]["closedAt"])) for n, w in now.items()} == {
        "確認中のもの": ("DONE", True), "新しいもの": ("DOING", False), "終わったもの": ("DONE", True)}
    assert now["確認中のもの"]["changes"][-1]["note"] == "状態の区分の見直し: 進行中 → 完了"
    assert now["終わったもの"]["ticket"]["revision"] == 2  # (as it was: nothing written)
    now = classes(確認待ち={"stateClass": "DOING", "pauses": True})
    assert (now["確認中のもの"]["ticket"]["stateClass"], now["確認中のもの"]["ticket"]["closedAt"]) == ("DOING", None) and now["確認中のもの"]["ticket"]["pausedAt"]
    before = now["確認中のもの"]["ticket"]
    world.time = at("2026-12-28 15:00")
    after = classes(確認待ち={"pauses": False})["確認中のもの"]["ticket"]
    assert after["pausedAt"] is None and after["resolveDue"] > before["resolveDue"]


def test_the_class_put_right_though_the_save_failed_half_way(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    t = world.make(p, state=s["確認待ち"])
    body = {"id": p, "revision": 1, "set": {}, "options": [{**o, "stateClass": "DONE"} if o["name"] == "確認待ち" else o for o in options_of(world, p)]}
    for table in ("url", "options"):
        with pytest.raises(UnreachableError):
            lost(world.desk("owner"), table).project_save(body)
    world.desk("owner").project_save(body)
    whole = world.desk().ticket({"id": t["id"]})
    assert (whole["ticket"]["stateClass"], whole["ticket"]["revision"]) == ("DONE", 2)
    assert next(o for o in options_of(world, p) if o["name"] == "確認待ち")["stateClass"] == "DONE"


def test_a_state_moved_to_one_whose_class_changes_with_it(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    t = world.make(p, state=s["対応中"])
    given = [{**o, "stateClass": "DONE"} if o["name"] == "確認待ち" else o for o in options_of(world, p) if o["name"] != "対応中"]
    world.desk("owner").project_save({"id": p, "set": {}, "options": given, "moves": {s["対応中"]: s["確認待ち"]}})
    row = world.desk().ticket({"id": t["id"]})["ticket"]
    assert (row["state"], row["stateClass"], bool(row["closedAt"])) == (s["確認待ち"], "DONE", True)


def test_what_a_setting_names_may_be_gone(world):  # noqa: F811
    p = world.project()
    s = world.states(p)
    part = next(o for o in world.desk("owner").project_save({"id": p, "set": {}, "options": [*options_of(world, p), {"type": "PART", "name": "地図"}]})["options"]
                if o["name"] == "地図")
    fill = [{"do": "set", "field": "part", "value": part["id"]}, {"do": "set", "field": "priority", "value": "HIGH"}]
    setting(world, p, "RULE", {"on": "CREATE", "then": fill}, "受付")
    setting(world, p, "RULE", {"on": "STATE", "state": s["対応中"], "then": fill[:1]}, "着手")
    setting(world, p, "RULE", {"on": "COMMENT", "then": [*fill[:1], {"do": "label", "value": "返事"}]}, "返事")
    form = setting(world, p, "TEMPLATE", {"set": {"part": part["id"], "impact": "HARD"}, "children": [{"title": "確認", "part": part["id"]}]}, "点検")
    assert world.make(p)["part"] == part["id"]
    world.desk("owner").project_save({"id": p, "set": {}, "options": [o for o in options_of(world, p) if o["id"] != part["id"]]})
    # A ticket can still be made, moved on and commented: the rest is done, and what was not is told.
    t = world.make(p)
    assert (t["part"], t["priority"]) == ("", "HIGH")
    assert "自動化の「部品」の変更は中止: 部品がこのプロジェクトになし" in world.desk().ticket({"id": t["id"]})["changes"][0]["note"]
    answer = world.desk().save({"id": t["id"], "set": {"state": s["対応中"]}})
    assert answer["ticket"]["state"] == s["対応中"] and answer["note"] == "自動化の「部品」の変更は中止: 部品がこのプロジェクトになし"
    world.desk("sato").comment({"ticket": t["id"], "body": "見ました"})
    assert world.desk().ticket({"id": t["id"]})["ticket"]["labels"] == ["返事"]
    answer = world.desk().save({"project": p, "template": form["id"], "set": {"title": "年末の点検"}})
    assert answer["ticket"]["impact"] == "HARD" and "テンプレート「点検」の「部品」は未入力のまま作成" in answer["note"]
    assert [c["title"] for c in world.desk().ticket({"id": answer["ticket"]["id"]})["children"]] == ["確認"]
