"""
汎用通知 (TBL_NOTICE, core/notice_table.py; tsudo 2026-12-28 「チケット切られたら通知とかほしい」): who is told of a ticket made, the 自動化
「知らせる」, and that without the setting or the table everything is told as it was before. Against the Esri stand-in, as
several people.
"""
from __future__ import annotations

import pytest

from mikage.core.config import parse_config
from mikage.core.esri import EsriError
from mikage.core.notice_table import DEFAULT_NOTICE_FIELDS, KEPT_DAYS, NoticeTable, Target, notices_settings_of, targets_of
from mikage.core.tickets import rules
from mikage.core.tickets.rules import DAY
from mikage.tests.test_tickets import FEEDBACK, World, levels, setting, world  # noqa: F401 (levels, world: fixtures)

GROUP = "0123456789abcdef"


@pytest.fixture
def told(world):  # noqa: F811
    """The world with 「開発者グループ」 in its settings file (`tester` is the 管理者 of 「不具合・要望の連絡」's project)."""
    world.config["configItem"] = {"group": GROUP, "portal": "https://gis.example/portal"}
    return world


def rows(world: World) -> list[dict]:  # noqa: F811
    config = parse_config(world.config)[0]
    return NoticeTable(world.env.client(), config.notices).rows("1=1")


def heard(world: World, user: str, developer: bool = False) -> list[tuple[str, str, str]]:  # noqa: F811
    """(kind, who, text) of the notices a person has, the newest first."""
    return [(n["kind"], n["by"], n["text"]) for n in world.desk(user, developer).notices()["items"]]


# ---- the setting and those told -----------------------------------------------------------------------


def test_the_setting():
    problems: list[str] = []
    url = "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/78"
    assert notices_settings_of(url, problems).table.fields == DEFAULT_NOTICE_FIELDS and not problems
    assert notices_settings_of({"url": url, "fields": {"title": "SUBJECT"}, "to": 1}, problems).table.fields["title"] == "SUBJECT"
    assert problems == ["notices.to は使用不可のキー（url・fields・where・mail）"]
    assert notices_settings_of("https://gis.example/arcgis/rest/services/MIKAGE/MapServer/78", problems) is None and len(problems) == 2


def test_each_is_told_once_and_not_the_one_who_did_it():
    assert targets_of(["sato", "SATO", "", "tester"], ["TEAM-1", "TEAM-1"], [GROUP, ""], but="Tester") == [
        Target("USER", "sato"), Target("TEAM", "TEAM-1"), Target("GROUP", GROUP)]


# ---- a ticket made --------------------------------------------------------------------------------------


def test_a_report_is_told_to_the_managers_and_the_developers(told):
    t = told.make(FEEDBACK, "sato", title="保存できない")
    new = ("CREATE", "sato", "新しいチケット")
    kept = rows(told)
    assert {(r["targetKind"], r["target"]) for r in kept} == {("USER", "tester"), ("GROUP", GROUP)}
    assert {(r["event"], r["kind"], r["title"], r["itemKind"], r["item"], r["by"], r["mailedAt"]) for r in kept} == {
        (f"TICKET:{t['id']}:CREATE", "TICKET_CREATE", f"{t['no']} 保存できない", "TICKET", t["id"], "sato", None)}
    assert heard(told, "tester") == heard(told, "suzuki", developer=True) == [new]
    # A 管理者 in the group too is told once; the others, and who reported it, are not.
    assert heard(told, "tester", developer=True) == [new]
    assert heard(told, "suzuki") == heard(told, "sato") == heard(told, "sato", developer=True) == []
    # Read as the other notices are: by opening the ticket, or 「すべて既読」.
    assert told.desk("suzuki", True).notices()["unread"] == 1
    told.desk("suzuki", True).read({"ticket": t["id"], "told": True})
    assert told.desk("suzuki", True).notices()["unread"] == 0 and not told.desk("suzuki", True).ticket({"id": t["id"]})["ticket"]["watching"]
    # (Its notices come once they are in charge of it: having read one is not 「ウォッチをやめる」.)
    told.desk("tester").save({"id": t["id"], "set": {"assignee": "suzuki"}})
    assert ("ASSIGN", "tester", "あなたを担当に指定") in heard(told, "suzuki") and told.desk("suzuki").notices()["unread"] == 1


def test_the_developers_are_told_of_no_other_project(told):
    p = told.project()
    told.make(p, "sato")
    assert [(r["targetKind"], r["target"]) for r in rows(told)] == [("USER", "owner")]
    assert heard(told, "owner") == [("CREATE", "sato", "新しいチケット")] and heard(told, "suzuki", developer=True) == []
    # One's own ticket: nobody to tell.
    told.make(p, "owner")
    assert len(rows(told)) == 1


def test_the_automation_tells_more(told):
    teams = {t["name"]: t["id"] for t in told.desk().home()["teams"]}
    team = teams["第1班"]
    people = ("tester", "suzuki", "yamada", "sato", "tanaka")
    inside = {u for u in people if any(t["id"] == team and t["mine"] for t in told.desk(u).home()["teams"])}
    p, reporter = told.project(), "outsider"
    states = told.states(p)
    setting(told, p, "RULE", {"on": "CREATE", "then": [{"do": "notify", "teams": [team], "users": ["kato", "owner"]}]}, "作成を班へ")
    setting(told, p, "RULE", {"on": "STATE", "state": states["確認待ち"] if "確認待ち" in states else list(states.values())[2],
                              "then": [{"do": "notify", "users": ["kato", "sato"], "developers": True}]}, "確認の依頼")
    t = told.make(p, reporter)
    # The 管理者, the team and the person: one event, each once.
    new = ("CREATE", reporter, "新しいチケット")
    assert inside and all((heard(told, u) == [new]) is (u in inside) for u in people)
    assert heard(told, "kato") == heard(told, "owner") == [new] and len({r["event"] for r in rows(told)}) == 1
    told.desk("sato").save({"id": t["id"], "set": {"state": states["確認待ち"] if "確認待ち" in states else list(states.values())[2]}})
    assert heard(told, "kato") == [("RULE", "sato", "確認の依頼"), new]
    # Not to who did it, by name; the group's members are told.
    assert "RULE" not in {k for k, _b, _t in heard(told, "sato")} and heard(told, "suzuki", developer=True)[0] == ("RULE", "sato", "確認の依頼")


def test_a_kind_of_later_is_left_alone(told):
    """A row of a kind this version does not show (a later one writes it): neither shown as another, nor in the way."""
    t = told.make(FEEDBACK, "sato")
    table = NoticeTable(told.env.client(), parse_config(told.config)[0].notices)
    table.post([(Target("USER", "tester"), {"event": f"TICKET:{t['id']}:NEW", "kind": "TICKET_LATER", "itemKind": "TICKET", "item": t["id"], "by": "sato",
                                            "at": told.now()})])
    assert heard(told, "tester") == [("CREATE", "sato", "新しいチケット")]


def test_who_may_not_see_the_ticket_is_not_told(told):
    p = told.project(viewMode="MEMBERS", workAll=False, workTeams=["TEAM-NONE"], createAll=True)
    setting(told, p, "RULE", {"on": "CREATE", "then": [{"do": "notify", "users": ["kato"]}]})
    told.make(p, "sato")
    assert {r["target"] for r in rows(told)} == {"owner", "kato"} and heard(told, "kato") == [] and len(heard(told, "owner")) == 1


def test_what_the_tool_does_is_nobodys_doing(told):
    p = told.project()
    t = told.make(p, "owner", due=told.now() + DAY)
    setting(told, p, "RULE", {"on": "OVERDUE", "then": [{"do": "notify", "users": ["runner"]}]}, "期限切れ")
    told.desk("runner", developer=True).tick()
    told.time += 2 * DAY
    told.desk("runner", developer=True).tick()
    # Told to the account the tool runs as too.
    assert heard(told, "runner") == [("RULE", "", "期限切れ")] and rows(told)[0]["item"] == t["id"]


def test_tickets_made_under_another_are_not_told_one_by_one(told):
    p = told.project()
    template = setting(told, p, "TEMPLATE", {"set": {"title": "点検"}, "children": [{"title": "一"}, {"title": "二"}]})
    told.desk("sato").save({"project": p, "template": template["id"], "set": {}})
    assert [r["title"].split(" ", 1)[1] for r in rows(told)] == ["点検"]


def test_the_level_goes_with_it(told, levels):  # noqa: F811
    t = told.make(told.project(), "sato", level="極秘")
    assert t["level"] and [r["level"] for r in rows(told)] == [t["level"]]


def test_old_ones_are_cleared_by_the_tool(told):
    p = told.project()
    told.make(p, "sato")
    told.time += KEPT_DAYS * DAY - 3_600_000
    told.make(p, "sato")
    told.desk("runner", developer=True).tick()
    assert len(rows(told)) == 2
    told.time += 7_200_000
    assert told.desk("runner", developer=True).tick()["failed"] == [] and len(rows(told)) == 1


# ---- as before, without it --------------------------------------------------------------------------------


def everything(world: World) -> tuple[list, dict]:  # noqa: F811
    """What the 管理者, the one in charge and the reporter are told of a ticket over its life; and a change's answer."""
    p = world.project()
    t = world.make(p, "tester", assignee="suzuki", due=world.now() + DAY // 2)
    states = [i for n, i in world.states(p).items() if n != "新規"]
    answer = world.desk("sato").save({"id": t["id"], "set": {"state": states[0]}})
    world.desk("sato").comment({"ticket": t["id"], "body": "確認中 @tester"})
    return [[(n["kind"], n["by"], n["text"]) for n in world.desk(u).notices()["items"] if n["ticket"] == t["id"]] for u in ("owner", "suzuki", "tester")], answer


@pytest.mark.parametrize("without", ["setting", "table"])
def test_the_notices_there_were_are_told_without_it(told, without):
    with_it, _answer = everything(told)
    assert [{k for k, _b, _t in one} for one in with_it] == [{"CREATE"}, {"ASSIGN", "STATE", "COMMENT", "DUE"}, {"MENTION", "STATE"}]
    if without == "setting":
        del told.config["notices"]
    else:  # (the settings name it, and the service has none yet)
        told.config["notices"] = told.config["notices"].replace("/Notices/", "/NoNotices/")
    again, answer = everything(told)
    assert again == with_it and "note" not in answer
    made = told.desk("sato").save({"project": FEEDBACK, "set": {"title": "保存できない"}})
    assert made["ticket"]["no"] and heard(told, "tester")[0] == ("CREATE", "sato", "新しいチケット")
    got = told.desk("suzuki", developer=True)
    if without == "setting":
        assert "note" not in made and "problem" not in got.notices() and got.tick()["failed"] == []
    else:
        assert made["note"].startswith("保存済み。通知のみ書き込みに失敗: ") and got.notices()["problem"].startswith("通知の表の読み込みに失敗: ")
        assert len(got.tick()["failed"]) == 1


def test_a_table_without_what_it_needs(told):
    table = NoticeTable(told.env.client(), notices_settings_of(told.config["users"] if isinstance(told.config.get("users"), str) else told.config["tickets"]["url"], []))
    with pytest.raises(EsriError, match="通知の表に必要な項目なし"):
        table.rows("1=1")


def test_a_rule_that_tells_nobody_tells_nothing():
    ran = rules.effects([("空", {"on": "COMMENT", "then": [{"do": "notify", "users": [], "developers": "yes"}]})], ["COMMENT"], {"state": "A"})
    assert ran.told == [] and ran.names == ["空"]
