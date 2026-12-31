"""
データの点検 (core/data_manage/checks.py, 設計方針の段階 3) through its addresses against the Esri stand-in: what is found in each table, put right,
gone on with after a break, and taken back; what someone changed in between is left.
"""
from __future__ import annotations

import sqlite3

import pytest

from mikage.core import config_links, name_links
from mikage.core.data_manage import fix as fix_module
from mikage.core.data_manage import job
from mikage.core.data_manage.registry import registry_of
from mikage.core.data_manage.records import Managed
from mikage.core.obs.candidates import KindCandidate
from mikage.core.obs.taxonomy import kind_of
from mikage.tests.test_data_manage import CARGO, IDS, SUPPORT, World, record, world

RECORDS = "records:Observations/0"


class Checked:
    """The page's 「データの点検」 on a World."""

    def __init__(self, world: World):
        self.world = world
        config_links.use(world.parsed)
        c = world.parsed
        world.urls.update({
            "requests": c.request_stores[0].url, "teams": c.request_stores[0].groups, "shares": c.request_stores[0].quota_shares, "orgTable": c.organizations.table.url,
            "satellites": c.satellite_catalogs[0].url, "aliases": c.satellite_aliases[0].url, "areas": c.alert_reports.named_areas.url,
            "events": c.events.layer.url, "eventLinks": c.events.links.url, "areaItems": c.named_areas.lists.items.url if c.named_areas and c.named_areas.lists else ""})
        self.asked: dict = {}

    def raw(self, name: str, *, edits: dict = None, where: str = "1=1") -> list[dict]:
        """A table's rows as they are written (`edits`: written so first)."""
        with name_links.as_written():
            if edits:
                self.world.client.apply_edits(self.world.urls[name], **edits, stamp=False)
            return [f["attributes"] for f in self.world.client.query_all(self.world.urls[name], where, geometry=False)]

    def set(self, name: str, key: str, value: str, **attributes) -> None:
        row = next(r for r in self.raw(name) if r[key] == value)
        self.raw(name, edits={"updates": [{"attributes": {"OBJECTID": row["OBJECTID"], **attributes}}]})

    def add(self, name: str, *rows: dict) -> None:
        self.raw(name, edits={"adds": [{"attributes": r} for r in rows]})

    def look(self) -> dict[str, dict]:
        """Looked over: {check: its value with its lines}."""
        self.world.post("check")
        self.rest()
        return self.found()

    def rest(self) -> None:
        """Until what a fix bears on is looked over again."""
        self.world.inputs.kept["data_manage"]["check"].thread.join(60)

    def found(self) -> dict[str, dict]:
        value = self.world.get("check")["check"]
        assert not value["running"] and value["problem"] == "" and value["done"] == value["total"] and value["endedAt"]
        checks = {c["key"]: {**c, "group": g["id"]} for g in value["groups"] for c in g["checks"]}
        assert [c["key"] for c in checks.values() if c["why"]] == []
        for key, c in checks.items():
            c["found"] = self.world.get("check_rows", key=key)["rows"] if c["lines"] else []
            assert len(c["found"]) == c["lines"]
        return checks

    def fix(self, key: str, how: str, **more) -> dict:
        change = self.world.post("fix", key=key, how=how, **more)["change"]
        assert self.world.wait() == ""
        self.rest()
        return self.world.get("change", id=change["id"])["change"]

    def undo(self, change: dict) -> dict:
        self.world.post("undo", id=change["id"])
        assert self.world.wait() == ""
        self.rest()
        return self.world.get("change", id=change["id"])["change"]

    def everything(self) -> dict:
        return {name: sorted(({k: v for k, v in r.items() if k not in ("OBJECTID", "GLOBALID") and not k.startswith(("UPDATED_", "CREATED_"))}
                              for r in self.raw(name)), key=str) for name in self.world.urls if self.world.urls[name]}


@pytest.fixture
def page(world):
    yield Checked(world)
    name_links.use([])


def said(check: dict) -> list[tuple]:
    return [(r["what"], r["note"], r["count"]) for r in check["found"]]


def test_nothing_is_known_until_it_is_looked_over(world, page):
    assert world.get("check") == {"check": None}
    assert "先に点検" in world.refused("fix", key=f"gone:{RECORDS}:kind", how="point")
    checks = page.look()
    assert [c["key"] for c in checks.values() if c["group"] == "gone" and c["lines"]] == [
        "gone:areaListItems:areaId", "gone:organizationLinks:org", "gone:knowledgeLinks:article", "gone:knowledgeFigures:article"]
    # (The sample lists a 地域 that is not there on purpose; the others are what World adds to an article and an organisation of its own.)
    assert said(checks["gone:areaListItems:areaId"]) == [("NA-999999", "自分の確認用", 1)]
    assert "点検の結果なし" in world.inputs.handle("GET", "/data_manage/check_rows", {"key": ["gone:nothing"]}, None)[1]["error"]["message"]


def test_records_of_a_class_that_is_none_are_given_one_and_taken_back(world, page):
    world.store.save([record("x1", ["船舶", "旧分類"], read_kind="船舶 > 旧分類"), record("x2", ["船舶", "旧分類"], "class-gone", read_kind="船舶"),
                      record("x3", ["船舶", "旧分類"], deleted_at=5), record("x4", ["航空機", "?"])])
    check = page.look()[f"gone:{RECORDS}:kind"]
    assert said(check) == [("船舶 > 旧分類", "旧分類", 2), ("航空機 > ?", "?", 1)]
    assert check["fixes"] == [{"how": "point", "label": "付け替え", "pick": "class", "undo": True}] and check["rows"] == 3
    before = page.everything()
    line, support = check["found"][0]["id"], world.ids[kind_of(SUPPORT)]
    assert "付け替え先を選択" in world.refused("fix", key=check["key"], how="point", rows=[line])
    assert "使用不可" in world.refused("fix", key=check["key"], how="clear", rows=[line])
    assert "変更済み" in world.refused("fix", key=check["key"], how="point", rows=["none"], to=support)

    change = page.fix(check["key"], "point", rows=[line], to=support, reason="古い分類")
    assert (change["kind"], change["state"], change["before"], change["after"], change["rows"], change["total"], change["reason"], change["left"]) == (
        "DATA_FIX", "DONE", ["観測記録: 分類体系にない種別"], "「船舶 > 支援船」に付け替え", 2, 2, "古い分類", [])
    assert change["fix"] == {"key": check["key"], "how": "point", "lines": ["船舶 > 旧分類"], "count": 1, "to": {"id": support, "name": "船舶 > 支援船", "note": ""}}
    assert change["can"] == {"resume": False, "undo": True}
    now = {o.id: o for o in world.store.load()}
    assert [(now[i].kind, now[i].class_id, now[i].read_kind, now[i].updated_at) for i in ("x1", "x2", "x3")] == [
        ("船舶 > 支援船", support, "船舶 > 支援船", 1), ("船舶 > 支援船", support, "船舶", 1), ("船舶 > 旧分類", "", "", 1)]
    # The line is off the list without another look; the other stays.
    assert [r["what"] for r in page.found()[check["key"]]["found"]] == ["航空機 > ?"]

    change = page.undo(change)
    assert (change["state"], change["left"], change["can"]["undo"]) == ("UNDONE", [], False)
    assert page.everything() == before


def test_records_whose_name_and_ids_do_not_agree_are_made_to(world, page):
    ship, support = world.ids["船舶 > 貨物船"], world.ids[kind_of(SUPPORT)]
    world.store.save([record("y1", ["船舶", "貨物船"], support), record("y2", ["船舶", "貨物船"], ship, object_name="第一丸", member_id="member-1"),
                      record("y3", ["船舶", "貨物船"], ship, object_name="第一丸"), record("y4", ["船舶", "貨物船"], ship, object_name="別の船", member_id="member-gone"),
                      record("y5", ["船舶", "貨物船"], ship, building_id="BLD-NONE"),
                      record("y6", ["船舶"], world.ids["船舶"], candidates=(KindCandidate("船舶 > 貨物船", ""), KindCandidate("船舶 > 支援船", support)))])
    checks = page.look()
    assert ("船舶 > 貨物船（分類 ID が不一致）", "貨物船", 1) in said(checks[f"apart:{RECORDS}:class"])
    assert said(checks[f"apart:{RECORDS}:member"]) == [("第一丸（船舶 > 貨物船、個体 ID なし）", "第一丸", 1)]
    assert [r["count"] for r in checks[f"apart:{RECORDS}:candidates"]["found"]] == [1]
    assert said(checks[f"gone:{RECORDS}:memberId"]) == [("member-gone", "別の船", 1)]
    assert said(checks[f"gone:{RECORDS}:buildingId"]) == [("BLD-NONE", "貨物船", 1)]
    before = page.everything()
    changes = [page.fix(f"apart:{RECORDS}:{what}", "align") for what in ("class", "member", "candidates")]
    changes += [page.fix(f"gone:{RECORDS}:{what}", "clear") for what in ("memberId", "buildingId")]
    now = {o.id: o for o in world.store.load()}
    assert (now["y1"].class_id, now["y3"].member_id, now["y2"].member_id, now["y4"].member_id, now["y5"].building_id) == (ship, "member-ship", "member-1", "", "")
    assert now["y6"].candidates[0].class_id == ship and {o.updated_at for o in now.values() if o.id.startswith("y")} == {1}
    after = page.look()
    assert not any(after[k]["lines"] for k in after if k.startswith((f"apart:{RECORDS}", f"gone:{RECORDS}")))
    for change in reversed(changes):
        page.undo(change)
    assert page.everything() == before


def test_a_team_kept_by_its_name_and_its_id_is_read_as_it_is_written(world, page):
    page.set("requests", "REQ_NAME", "横須賀 定点", REQUEST_GROUP="旧第1班")
    rows = {r["REQ_NAME"]: r for r in page.raw("requests")}
    others = [n for n in rows if n != "横須賀 定点"]
    page.set("requests", "REQ_NAME", others[0], REQUEST_GROUP="第2班", TEAM_ID=None)
    page.set("requests", "REQ_NAME", others[1], REQUEST_GROUP="なくなった班", TEAM_ID=None)
    page.set("teams", "GROUP_NAME", "第2班", PARENT_GROUP="第1班", PARENT_TEAM_ID="TEAM-999999")
    # (MIKAGE itself reads the name its ID has now.)
    assert next(r for r in world.rows("requests") if r["REQ_NAME"] == "横須賀 定点")["REQUEST_GROUP"] == "第1班"
    checks = page.look()
    assert sorted(said(checks["apart:requests:TEAM_ID"])) == sorted([("旧第1班 → 第1班", "横須賀 定点", 1), ("第2班（ID なし）", others[0], 1)])
    assert said(checks["gone:requests:TEAM_ID"]) == [("なくなった班", others[1], 1)]
    assert said(checks["apart:teams:PARENT_TEAM_ID"]) == [("第1班（ID が不一致）", "第2班", 1)]
    before = page.everything()
    one = page.fix("apart:requests:TEAM_ID", "align")
    listed = world.get("choices", key="gone:requests:TEAM_ID", text="第2")
    assert listed == {"total": 1, "choices": [{"id": "TEAM-000002", "name": "第2班", "note": ""}]}
    two = page.fix("gone:requests:TEAM_ID", "point", to="TEAM-000002")
    three = page.fix("apart:teams:PARENT_TEAM_ID", "align")
    rows = {r["REQ_NAME"]: (r["REQUEST_GROUP"], r["TEAM_ID"]) for r in page.raw("requests")}
    assert rows == {"横須賀 定点": ("第1班", "TEAM-000001"), others[0]: ("第2班", "TEAM-000002"), others[1]: ("第2班", "TEAM-000002")}
    for change in (three, two, one):
        page.undo(change)
    # Names with no ID beside them, and with another's, are back as they were.
    assert page.everything() == before


def test_a_name_two_rows_have_is_for_a_person_to_give_an_id(world, page):
    names = [r["REQ_NAME"] for r in page.raw("requests")][:2]
    page.add("teams", {"GROUP_NAME": "第2班", "TEAM_ID": "TEAM-000077"})
    page.set("requests", "REQ_NAME", names[0], REQUEST_GROUP="第2班", TEAM_ID=None)
    page.set("requests", "REQ_NAME", names[1], REQUEST_GROUP="第1班", TEAM_ID=None)
    key, unsure = "apart:requests:TEAM_ID", ("第2班（同じ名前の登録が 2 つ以上。ArcGIS Pro で ID を入力）", names[0], 1)
    assert said(page.look()[key]) == [("第1班（ID なし）", names[1], 1), unsure]
    page.fix(key, "align")
    assert {r["REQ_NAME"]: r["TEAM_ID"] for r in page.raw("requests") if r["REQ_NAME"] in names} == {names[0]: None, names[1]: "TEAM-000001"}
    assert said(page.found()[key]) == [unsure] and "修正する行なし" in world.refused("fix", key=key, how="align")


def test_a_name_of_no_row_is_told_only_where_it_should_be_one(world, page):
    world.add("rules", KIND="船舶", GEOFENCE_NAME="どこか", ACTIVITIES="*", ACTIVE=1)
    page.add("aliases", {"SAT_NAME": "OPT-X", "ALIAS": "OX"}, {"SAT_NAME": "OPT-X9", "SAT_ID": "SAT-999999", "ALIAS": "OX9"})
    checks = page.look()
    assert said(checks["gone:rules:GEOFENCE_ID"]) == [("どこか", "船舶", 1)] and [f["how"] for f in checks["gone:rules:GEOFENCE_ID"]["fixes"]] == ["point"]
    # (A series, which has no ID, is said on purpose; an ID of no 衛星 is not.)
    links = next(k for k in checks if k.startswith("gone:links:") and k.endswith(":SAT_ID") and checks[k]["lines"])
    assert [r[0] for r in said(checks[links])] == ["OPT-X9"]


def test_classes_said_by_their_names_in_other_tables(world, page):
    world.add("rules", KIND="船舶 > なし", ACTIVITIES="*", ACTIVE=1)
    world.add("exercises", EXERCISE_ID="TX-2", TITLE="二つ", TARGET_KINDS="船舶 > なし; 船舶 > 貨物船; 車両 > なし")
    page.raw("members", edits={"adds": [{"attributes": {"MEMBER_ID": "member-lost", "CLASS_PATH": "船舶 > なし", "MEMBER_NAME": "迷子丸"}}]})
    checks = page.look()
    assert said(checks["gone:rules:kind"]) == [("船舶 > なし", "船舶 > なし", 1)] and said(checks["gone:individuals:path"]) == [("船舶 > なし", "迷子丸", 1)]
    assert said(checks["gone:exercises:kinds"]) == [("船舶 > なし", "二つ", 1), ("車両 > なし", "二つ", 1)]
    before = page.everything()
    cargo = world.ids["船舶 > 貨物船"]
    # Both of a row's classes at once: written once, with both.
    first = page.fix("gone:exercises:kinds", "point", to=cargo)
    assert [r["TARGET_KINDS"] for r in world.rows("exercises") if r["EXERCISE_ID"] == "TX-2"] == ["船舶 > 貨物船"]
    page.undo(first)
    page.look()
    line = next(r["id"] for r in page.found()["gone:exercises:kinds"]["found"] if r["what"] == "車両 > なし")
    second = page.fix("gone:exercises:kinds", "clear", rows=[line])
    assert [r["TARGET_KINDS"] for r in world.rows("exercises") if r["EXERCISE_ID"] == "TX-2"] == ["船舶 > なし; 船舶 > 貨物船"]
    third = page.fix("gone:individuals:path", "point", to=cargo)
    assert "迷子丸" in world.taxa()["船舶 > 貨物船"].members
    page.undo(third)
    page.undo(second)
    assert page.everything() == before


def test_a_former_name_is_written_as_the_class_it_became(world, page):
    world.merge()
    assert world.wait() == ""
    world.add("rules", KIND="船舶 > 貨物", ACTIVITIES="*", ACTIVE=1)
    world.add("exercises", EXERCISE_ID="TX-3", TITLE="前の名前", TARGET_KINDS="船舶 > 貨物; 航空機")
    world.add("orgs", LINK_ID="OL-9", ORG_ID="ORG-SAMPLE01", ITEM_TYPE="class", ITEM_ID=IDS["船舶 > 貨物"], ITEM_LABEL="船舶 > 貨物")
    world.store.save([record("late", CARGO, IDS["船舶 > 貨物"])])
    checks = page.look()
    assert not checks["gone:rules:kind"]["lines"] and not checks["gone:organizationLinks:item:class"]["lines"] and not checks[f"gone:{RECORDS}:kind"]["lines"]
    assert said(checks["apart:rules:kind"]) == [("船舶 > 貨物 → 船舶 > 貨物船", "船舶 > 貨物", 1)]
    assert ("船舶 > 貨物 → 船舶 > 貨物船", "貨物", 1) in said(checks[f"apart:{RECORDS}:class"])
    for key in ("apart:rules:kind", "apart:exercises:kinds", "apart:organizationLinks:item:class", f"apart:{RECORDS}:class"):
        assert page.fix(key, "align")["state"] == "DONE"
    ship = world.ids["船舶 > 貨物船"]
    assert [r["KIND"] for r in world.rows("rules")][-1] == "船舶 > 貨物船" and world.rows("exercises")[-1]["TARGET_KINDS"] == "船舶 > 貨物船; 航空機"
    assert [(r["ITEM_ID"], r["ITEM_LABEL"]) for r in world.rows("orgs") if r["LINK_ID"] == "OL-9"] == [(ship, "船舶 > 貨物船")]
    assert not any(c["lines"] for k, c in page.look().items() if k.startswith("apart:"))


def test_what_came_as_a_merged_individual_is_written_as_the_kept_one(world, page):
    ship, cargo = world.ids["船舶 > 貨物船"], world.ids[kind_of(CARGO)]
    world.store.save([record("k1", ["船舶", "貨物船"], ship, object_name="第一丸", member_id="member-ship", object_id="first"),
                      record("k2", CARGO, cargo, object_name="第二丸", member_id="member-2", object_id="second", image_id="IMG-2")])
    ask = {"kind": "MEMBER_MERGE", "sources": ["member-2"], "target": "member-ship"}
    for asked in (ask, {"kind": "ACTIVITY_MERGE", "sources": ["入航"], "target": "入港", "root": ""}):
        world.post("merge", **asked, expect=world.post("preview", **asked)["preview"]["expect"])
        assert world.wait() == ""
    world.store.save([record("k3", CARGO, cargo, object_name="第二丸", member_id="member-2", object_id="second", image_id="IMG-3", activity="入航", read_kind="船舶 > 貨物")])
    world.add("orgs", LINK_ID="OL-8", ORG_ID="ORG-1", ITEM_TYPE="member", ITEM_ID="member-2", ITEM_LABEL="第二丸")
    world.add("orgs", LINK_ID="OL-9", ORG_ID="ORG-1", ITEM_TYPE="thing", ITEM_ID="second", ITEM_LABEL="第二丸")
    checks = page.look()
    assert said(checks[f"apart:{RECORDS}:member"]) == [("第二丸 → 第一丸（船舶 > 貨物、統合した個体）", "第二丸", 1)]
    assert said(checks[f"apart:{RECORDS}:activity"]) == [("入航 → 入港", "第二丸", 1)]
    assert "member-2" not in [r["what"] for r in checks[f"gone:{RECORDS}:memberId"]["found"]]
    links = {k: said(c) for k, c in checks.items() if k.startswith("apart:organizationLinks:") and c["lines"]}
    assert sorted(x[0] for lines in links.values() for x in lines) == ["第二丸 → 第一丸"] * 2
    before = page.everything()
    changes = [page.fix(key, "align") for key in (f"apart:{RECORDS}:member", f"apart:{RECORDS}:activity", *links)]
    now = next(o for o in world.store.load() if o.id == "k3")
    assert (now.kind, now.class_id, now.read_kind, now.object_id, now.object_name, now.member_id, now.activity, now.updated_at) == (
        "船舶 > 貨物船", ship, "船舶 > 貨物", "first", "第一丸", "member-ship", "入港", 1)
    assert {(r["ITEM_ID"], r["ITEM_LABEL"]) for r in world.rows("orgs") if r["LINK_ID"] in ("OL-8", "OL-9")} == {("member-ship", "第一丸"), ("first", "第一丸")}
    for change in reversed(changes):
        page.undo(change)
    assert page.everything() == before


def test_a_link_to_what_is_gone_is_taken_off_and_put_back(world, page):
    page.add("eventLinks", {"EVENT_ID": "00000000-0000-0000-0000-000000002328", "ITEM_TYPE": "observation", "ITEM_ID": "nothing", "ITEM_LABEL": "消えた記録", "NOTE": "メモ"},
             {"EVENT_ID": "00000000-0000-0000-0000-000000002328", "ITEM_TYPE": "observation", "ITEM_ID": "a7", "ITEM_LABEL": "削除済み"},
             {"EVENT_ID": "00000000-0000-0000-0000-000000002328", "ITEM_TYPE": "image", "ITEM_ID": "old", "ITEM_LABEL": "画像"})
    page.set("areas", "NAMED_AREA_ID", "NA-000101", PARENT_ID="NA-777777", CATEGORY_ID="GONE")
    checks = page.look()
    key = "gone:eventLinks:item:observation"
    # (A record deleted is still there, to be restored; an 画像 is not looked for.)
    assert said(checks[key]) == [("消えた記録", "東京湾 船舶事故（サンプル）", 1)] and [f["how"] for f in checks[key]["fixes"]] == ["remove"]
    assert "この PC のみ" in checks[key]["note"]
    assert said(checks["gone:areas:parent"]) == [("NA-777777", "横須賀港", 1)]
    before = page.everything()
    changes = [page.fix(key, "remove"), page.fix("gone:areas:parent", "point", to="na-000001"), page.fix("gone:areas:category", "clear")]
    assert len(page.raw("eventLinks")) == 2
    area = next(r for r in page.raw("areas") if r["NAMED_AREA_ID"] == "NA-000101")
    assert (area["PARENT_ID"], area["CATEGORY_ID"]) == ("NA-000001", None)
    for change in changes:
        assert page.undo(change)["left"] == []
    assert page.everything() == before


def test_rows_without_an_id_are_given_one(world, page, tmp_path):
    page.add("teams", {"GROUP_NAME": "第9班"}, {"GROUP_NAME": "第10班"})
    with sqlite3.connect(tmp_path / "mock.sqlite", timeout=10) as db:  # (Written before the table had its rule, which numbers a row when it is written.)
        table = next(t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if "TEAM_ID" in {c[1] for c in db.execute(f'PRAGMA table_info("{t}")')}
                     and "GROUP_NAME" in {c[1] for c in db.execute(f'PRAGMA table_info("{t}")')})
        db.execute(f"UPDATE \"{table}\" SET TEAM_ID = NULL WHERE GROUP_NAME IN ('第9班', '第10班')")
    page.add("satellites", {"SAT_NAME": "OPT-X1", "NORAD_ID": "99001"}, {"SAT_NAME": "NEW-1", "NORAD_ID": "99100"}, {"SAT_NAME": "NEW-1", "NORAD_ID": "99100"},
             {"SAT_NAME": "NEW-2", "NORAD_ID": "99101", "STATUS": "RETIRED"})
    page.add("orgTable", {"ORG_NAME": "番号なし"})
    page.add("eventLinks", {"EVENT_ID": "E", "ITEM_TYPE": "image", "ITEM_ID": "1"})
    page.set("requests", "REQ_NAME", "横須賀 定点", REQUEST_GROUP="第9班", TEAM_ID=None)
    checks = page.look()
    assert said(checks["gone:requests:TEAM_ID"]) == [("第9班", "横須賀 定点", 1)]
    assert [r[0] for r in said(checks["codes:teams:empty"])] == ["第9班", "第10班"]
    assert checks["codes:teams:empty"]["fixes"] == [{"how": "number", "label": "ID を付与", "pick": "", "undo": False}]
    for key in ("teams", "satellites", "organizations", "taxonomy"):
        change = page.fix(f"codes:{key}:empty", "number")
        assert (change["kind"], change["state"], change["can"]["undo"]) == ("DATA_NUMBER", "DONE", False)
    # The rows that say the name of what has an ID now: looked over again, they can be given it.
    assert said(page.found()["apart:requests:TEAM_ID"]) == [("第9班（ID なし）", "横須賀 定点", 1)] and not page.found()["gone:requests:TEAM_ID"]["lines"]
    teams = {r["GROUP_NAME"]: r["TEAM_ID"] for r in page.raw("teams")}
    assert (teams["第9班"], teams["第10班"]) == ("TEAM-000004", "TEAM-000005")
    satellites = [(r["SAT_NAME"], r["SAT_ID"]) for r in page.raw("satellites")][-4:]
    # (A 衛星 with a row for each mode has one ID.)
    assert satellites == [("OPT-X1", "SAT-000001"), ("NEW-1", "SAT-000005"), ("NEW-1", "SAT-000005"), ("NEW-2", "SAT-000006")]
    assert next(r["ORG_ID"] for r in page.raw("orgTable") if r["ORG_NAME"] == "番号なし").startswith("ORG-")
    # The classes are given the ID they were read with.
    assert {r["PATH"]: r["CLASS_ID"] for r in page.raw("classes") if not r["PATH"].startswith("#")} == {k: v for k, v in world.ids.items()}
    assert "そのまま使用" in world.refused("undo", id=change["id"])
    assert not any(c["lines"] for k, c in page.look().items() if k.startswith("codes:"))


def test_an_id_two_rows_have_is_told(world, page):
    page.add("orgTable", {"ORG_ID": "ORG-SAMPLE01", "ORG_NAME": "同じ番号"})
    page.add("satellites", {"SAT_NAME": "OPT-X1", "NORAD_ID": "99001", "SAT_ID": "SAT-000001"}, {"SAT_NAME": "OTHER", "NORAD_ID": "99200", "SAT_ID": "SAT-000002"})
    checks = page.look()
    assert said(checks["codes:organizations:twice"]) == [("ORG-SAMPLE01", "サンプル海軍、同じ番号", 2)] and checks["codes:organizations:twice"]["fixes"] == []
    assert said(checks["codes:satellites:twice"]) == [("SAT-000002", "OPT-X2、OTHER", 2)]


def test_a_thing_of_two_large_classes_is_made_one(world, page):
    ship, plane = world.ids["船舶 > 貨物船"], world.ids["航空機"]
    world.store.save([record(f"s{n}", ["船舶", "貨物船"], ship, object_id="T", object_name="港の船", image_time=n) for n in (1, 2)]
                     + [record("s3", ["航空機"], plane, object_id="T", object_name="港の船", image_time=3, read_kind="航空機")])
    check = page.look()[f"split:{RECORDS}"]
    assert said(check) == [("港の船", "船舶 > 貨物船 2 件・航空機 1 件", 3)]
    assert [(c["name"], c["note"]) for c in check["found"][0]["choices"]] == [("船舶 > 貨物船", "2 件"), ("航空機", "1 件")]
    before = page.everything()
    change = page.fix(check["key"], "align")
    assert change["rows"] == 1 and {(o.kind, o.class_id, o.read_kind) for o in world.store.load() if o.object_id == "T"} == {
        ("船舶 > 貨物船", ship, ""), ("船舶 > 貨物船", ship, "航空機")}
    page.undo(change)
    assert page.everything() == before
    check = page.look()[f"split:{RECORDS}"]
    page.fix(check["key"], "point", rows=[check["found"][0]["id"]], to=plane)
    assert {o.kind for o in world.store.load() if o.object_id == "T"} == {"航空機"}


def test_what_a_fix_bears_on_is_looked_over_again(world, page):
    world.store.save([record("t1", ["船舶", "支援船"], world.ids[kind_of(SUPPORT)], object_id="thing-two"),
                      record("t2", ["航空機"], "", object_id="thing-two"), record("t3", ["船舶", "旧分類"])])
    classes, split, gone = f"apart:{RECORDS}:class", f"split:{RECORDS}", f"gone:{RECORDS}:kind"
    looked = page.look()
    assert looked[classes]["lines"] and looked[split]["lines"] == 1
    # The record given its 分類 ID by one fix is no 「changed by someone」 to the next.
    page.fix(classes, "align")
    assert page.found()[classes]["lines"] == 0
    line = page.found()[split]["found"][0]
    change = page.fix(split, "point", rows=[line["id"]], to=world.ids[kind_of(SUPPORT)])
    assert (change["rows"], change["left"]) == (1, []) and page.found()[split]["lines"] == 0
    # What is taken back is listed again; the rest is as it was looked over.
    page.undo(change)
    assert [r["id"] for r in page.found()[split]["found"]] == [line["id"]] and page.found()[gone]["lines"] == 1


def test_the_same_name_twice_is_counted(world, page):
    page.add("areas", {"NAME": "ＴＯＫＹＯ 湾", "NAMED_AREA_ID": "NA-1", "COUNTRY_CODE": "JP"}, {"NAME": "Tokyo 湾", "NAMED_AREA_ID": "NA-2", "COUNTRY_CODE": "US"})
    checks = page.look()
    assert said(checks["same:areas"]) == [("ＴＯＫＹＯ 湾", "JP、US", 2)] and checks["same:areas"]["fixes"] == []
    # The 個体 are those 「個体の統合」 lists.
    assert [r["ids"] for r in checks["same:individuals"]["found"]] == world.get("individuals")["alike"] == [["member-ship", "member-1"]]
    assert said(checks["same:individuals"]) == [("第一丸", "船舶 > 貨物船、船舶 > 貨物", 2)]


def test_a_row_changed_since_the_check_is_left(world, page):
    world.store.save([record("z1", ["船舶", "旧分類"]), record("z2", ["船舶", "旧分類"])])
    check = page.look()[f"gone:{RECORDS}:kind"]
    page.set("records", "OBS_ID", "z2", KIND="航空機")
    change = page.fix(check["key"], "point", to=world.ids[kind_of(SUPPORT)])
    assert (change["rows"], change["leftCount"], [x["what"] for x in change["left"]]) == (1, 1, ["旧分類（今: 航空機）"])
    assert next(o.kind for o in world.store.load() if o.id == "z2") == "航空機"
    # Changed after it was put right: 元に戻す leaves it too.
    page.set("records", "OBS_ID", "z1", KIND="車両")
    change = page.undo(change)
    assert (change["state"], change["leftCount"]) == ("UNDONE", 2) and next(o.kind for o in world.store.load() if o.id == "z1") == "車両"


@pytest.mark.parametrize("at", ["keep", RECORDS, "undo"])
def test_a_break_is_gone_on_with(world, page, monkeypatch, at):
    monkeypatch.setattr(fix_module, "ROWS", 2)
    world.store.save([record(f"w{n}", ["船舶", "旧分類"]) for n in range(5)])
    before = page.everything()
    check = page.look()[f"gone:{RECORDS}:kind"]
    seen = []

    def step(self, name):
        seen.append(name)
        if (name, seen.count(name)) in ((at, 1 if at == "keep" else 2),) or (at == "undo" and seen.count(RECORDS) == 5):
            raise job.Stopped()

    monkeypatch.setattr(job.Work, "at", step)
    ask = dict(key=check["key"], how="point", to=world.ids[kind_of(SUPPORT)])
    change = world.post("fix", **ask)["change"]
    stopped = world.wait()
    if at == "undo":
        assert stopped == ""
        world.post("undo", id=change["id"])
        stopped = world.wait()
    assert stopped == "QGIS の終了で中断"
    now = world.get("change", id=change["id"])["change"]
    assert now["can"]["resume"] and "途中の変更あり" in world.refused("fix", **ask)
    monkeypatch.setattr(job.Work, "at", lambda self, name: None)
    now = world.post("resume", id=change["id"])["change"]
    if at == "keep":
        # Nothing was written: it is ended, and may be begun again.
        assert now["state"] == "UNDONE" and page.everything() == before
        return
    assert world.wait() == ""
    now = world.get("change", id=change["id"])["change"]
    if at == "undo":
        assert now["state"] == "UNDONE" and page.everything() == before
    else:
        assert (now["state"], now["rows"], now["leftCount"]) == ("DONE", 5, 0)
        assert {o.kind for o in world.store.load() if o.id.startswith("w")} == {"船舶 > 支援船"}


def test_a_table_that_cannot_be_edited_or_read_is_told(world, page, monkeypatch):
    world.add("rules", KIND="船舶 > なし", ACTIVITIES="*", ACTIVE=1)
    from mikage.core.data_manage.references import Reference

    monkeypatch.setattr(Reference, "writable", staticmethod(lambda table: "Alerts" not in table.source.url))
    check = page.look()["gone:rules:kind"]
    assert (check["lines"], check["fixes"], check["locked"]) == (1, [], "編集不可の表（ArcGIS Pro で修正）")
    assert "編集不可" in world.refused("fix", key=check["key"], how="point", to="x")
    layer = world.client.layer

    def refused(url, *given, **more):
        if url == world.urls["rules"]:
            from mikage.core.esri import EsriError
            raise EsriError(code="E101")
        return layer(url, *given, **more)

    monkeypatch.setattr(type(world.client), "layer", lambda self, url, *a, **k: refused(url, *a, **k))
    world.post("check")
    world.inputs.kept["data_manage"]["check"].thread.join(60)
    value = world.get("check")["check"]
    whys = {c["key"]: c["why"] for g in value["groups"] for c in g["checks"] if c["why"]}
    assert value["problem"] == "" and "E101" in whys["gone:rules:kind"] and set(k.split(":")[1] for k in whys) == {"rules"}


def test_only_the_role_is_answered(world, page, monkeypatch):
    monkeypatch.setattr(world.env, "allows", lambda feature: feature != "data.manage", raising=False)
    assert world.inputs.handle("GET", "/data_manage/check", {}, None)[0] == 403 or "担当" in str(world.inputs.handle("GET", "/data_manage/check", {}, None)[1])


def test_every_table_with_an_id_of_its_own_is_looked_over(world):
    """A table of the settings that is pointed at by an ID: its place, and its 識別符号's attribute as the schema has it."""
    managed = Managed.of(world.parsed, world.client)
    registry = registry_of(world.parsed, managed)
    assert {p.key for p in registry.places.values() if p.called} >= {"areas", "organizations", "teams", "individuals", "areaCategories"}
    for p in registry.pointers:
        assert p.role in registry.places[p.place].source.fields, p
    assert all(len(k) <= 64 for k in registry.places)
