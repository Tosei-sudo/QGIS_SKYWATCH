"""データ管理's 「新しく増えた項目」 through its addresses against the Esri stand-in (test_data_manage.py's World)."""
from __future__ import annotations

import time

import pytest

from mikage.core.esri import EsriClient
from mikage.core.obs.data_changes import DataChanges
from mikage.core.obs.taxonomy import Member, Taxon, kind_of
from mikage.tests.test_data_manage import CARGO, CARGO_SHIP, IDS, SUPPORT, World, record, world  # noqa: F401 (the fixture)

DAY = 86_400_000
CLASS_ID = IDS["船舶 > 貨物"]


def ago(days: float) -> int:
    return int(time.time() * 1000 - days * DAY)


def dated(world: World, name: str, key: str, days: dict[str, float], by: str = "sato") -> None:  # noqa: F811
    """Rows added so many days ago, by `by`."""
    world.client.apply_edits(world.urls[name], updates=[
        {"attributes": {"OBJECTID": r["OBJECTID"], "CREATED_DATE": ago(days[r[key]]), "CREATED_USER": by}} for r in world.rows(name) if r[key] in days])


@pytest.fixture
def grown(world: World) -> World:  # noqa: F811
    """
    With 船舶 > 貨物 added 5 days ago and what is below it 60 days ago, 第二丸 3 days ago, and 活動 typed by hand: 入航 2 days ago (an old one of 航空機
    beside it), 沖待 80 days ago.
    """
    dated(world, "classes", "PATH", {"船舶 > 貨物": 5, "船舶 > 貨物 > コンテナ船": 60, "船舶 > 貨物 > RORO船": 60})
    dated(world, "members", "MEMBER_ID", {"member-1": 60, "member-ship": 60, "member-2": 3})
    ship = world.ids["船舶 > 貨物船"]
    world.store.save([
        record("n1", CARGO_SHIP, ship, activity="入航", recorded_by="鈴木", created_at=ago(2), image_time=ago(2)),
        record("n2", SUPPORT, world.ids[kind_of(SUPPORT)], activity="入航", recorded_by="佐藤", created_at=ago(1), image_time=ago(1)),
        record("n3", ["航空機"], world.ids["航空機"], activity="入航", recorded_by="佐藤", created_at=ago(200)),
        record("n4", CARGO_SHIP, ship, activity="沖待", recorded_by="佐藤", created_at=ago(80), image_time=ago(9)),
        record("n5", CARGO_SHIP, ship, activity="消した言葉", created_at=ago(1), deleted_at=ago(1))])
    return world


def changes_of(world: World) -> DataChanges:  # noqa: F811
    return DataChanges(world.client, world.parsed.data_changes)


def said(rows: list[dict]) -> list[tuple[str, str]]:
    return [(r["type"], f"{r['kind']} {r['name']}") for r in rows]


NEW = [("word", "船舶 入航"), ("member", "船舶 > 貨物 第二丸"), ("class", "船舶 貨物")]


def key(world: World, name: str) -> dict:  # noqa: F811
    return next({"type": r["type"], "id": r["id"]} for v in [world.get("news")] for r in v["news"] + v["kept"] if r["name"] == name)


def test_it_is_begun_once_and_what_was_there_before_is_known(grown):
    before = grown.get("news")
    assert before["started"] is None and before["news"] == [] and grown.get("news_count") == {"count": None}
    assert {c["days"]: c["count"] for c in before["choices"]} == {0: 0, 30: 3, 90: 8}
    assert "まだ始めていない" in grown.refused("news_keep", items=[{"type": "class", "id": CLASS_ID}])
    assert "いつから" in grown.refused("news_start", days=7)
    v = grown.post("news_start", days=30)
    assert said(v["news"]) == NEW and v["kept"] == [] and v["choices"] == []
    assert (v["started"]["by"], v["started"]["days"]) == ("tester", 30) and grown.get("news_count") == {"count": 3}
    # (Someone else begins it at the same time: what was begun first stays.)
    assert said(grown.post("news_start", days=90)["news"]) == NEW
    # It is not among the changes of the data, and holds up no merge.
    assert grown.get("home")["changes"] == [] and grown.get("changes") == {"changes": [], "open": None}


def test_who_added_each_and_how_it_came(grown):
    by = {r["name"]: r for r in grown.post("news_start", days=30)["news"]}
    assert (by["貨物"]["by"], by["貨物"]["typed"]) == ("sato", False) and abs(by["貨物"]["at"] - ago(5)) < 60_000
    assert (by["入航"]["by"], by["入航"]["typed"]) == ("鈴木", True) and abs(by["入航"]["at"] - ago(2)) < 60_000


def test_a_person_is_named_as_the_table_of_the_people_has_them(grown, monkeypatch):
    from mikage.core.data_manage import news
    from mikage.core.users import UserRow
    grown.config["users"] = grown.urls["records"]  # (The stand-in has no table of the people.)
    monkeypatch.setattr(news, "load_users", lambda _client, _source: [UserRow("SATO", "第2チーム", "佐藤"), UserRow("suzuki", "第1チーム", "鈴木")])
    by = {r["name"]: (r["by"], r["team"]) for r in grown.post("news_start", days=30)["news"]}
    assert by["貨物"] == ("佐藤", "第2チーム") and by["入航"] == ("鈴木", "第1チーム")


def test_left_as_it_is_and_put_back(grown):
    grown.post("news_start", days=30)
    items = [key(grown, "貨物"), key(grown, "入航")]
    told = grown.post("news_keep", items=items)
    assert told["items"] == items and told["by"] == "tester"
    v = grown.get("news")
    assert said(v["news"]) == [("member", "船舶 > 貨物 第二丸")]
    assert sorted((r["name"], r["how"], r["decidedBy"]) for r in v["kept"]) == [("入航", "keep", "tester"), ("貨物", "keep", "tester")]
    grown.post("news_keep", items=items)  # (Pressed twice: written once.)
    rows = [c for c in changes_of(grown).changes() if c["kind"] == "REVIEW_KEEP"]
    assert [(c["before"], c["state"]) for c in rows] == [("船舶 > 貨物", "DONE"), ("入航（船舶）", "DONE")]

    grown.post("news_back", items=items[:1])
    v = grown.get("news")
    assert said(v["news"]) == [NEW[1], NEW[2]] and said(v["kept"]) == [NEW[0]]
    grown.post("news_keep", items=items[:1])
    assert grown.get("news_count") == {"count": 1}
    # One no longer there is left out; nothing chosen is told.
    assert grown.post("news_keep", items=[{"type": "class", "id": "gone"}])["items"] == []
    assert "項目を選択" in grown.refused("news_keep", items=[{"type": "area", "id": "x"}])


def test_a_class_renamed_or_moved_is_not_new_again(grown):
    grown.post("news_start", days=30)
    grown.post("news_keep", items=[key(grown, "貨物"), key(grown, "入航")])
    store = grown.taxonomy()
    store.changes = changes_of(grown)
    taxa = store.load()
    for t in taxa:
        t.path = ["艦船", *t.path[1:]] if t.path[0] == "船舶" else t.path
    store.save(taxa)
    store.keep_former(["船舶"], ["艦船"], 0)
    v = grown.get("news")
    # (The records still say 船舶: the 活動 of a 大分類 go by its 分類 ID.)
    assert said(v["news"]) == [("member", "艦船 > 貨物 第二丸")]
    assert sorted(said(v["kept"])) == [("class", "艦船 貨物"), ("word", "艦船 入航")]


def test_what_a_merge_was_made_into_is_known_until_it_is_taken_back(grown):
    grown.post("news_start", days=30)
    into = {"type": "class", "id": CLASS_ID}
    ask = {"sources": [grown.ids["船舶 > 貨物船"]], "target": CLASS_ID}
    change = grown.post("merge", **ask, reason="", expect=grown.post("preview", **ask)["preview"]["expect"])["change"]["id"]
    assert grown.wait() == ""
    v = grown.get("news")
    assert [(r["name"], r["how"]) for r in v["kept"]] == [("貨物", "merge")] and ("class", "船舶 貨物") not in said(v["news"])
    # Put back all the same, then left again.
    grown.post("news_back", items=[into])
    assert ("class", "船舶 貨物") in said(grown.get("news")["news"])
    grown.post("news_keep", items=[into])
    grown.post("news_back", items=[into])
    assert ("class", "船舶 貨物") in said(grown.get("news")["news"])
    grown.post("undo", id=change)
    assert grown.wait() == ""
    assert said(grown.get("news")["news"]) == NEW


@pytest.mark.parametrize("root", ["船舶", ""])
def test_a_word_put_into_a_new_one(grown, root):
    grown.post("news_start", days=30)
    ask = {"kind": "ACTIVITY_MERGE", "sources": ["沖待"], "target": "入航", "root": root}
    grown.post("merge", **ask, reason="", expect=grown.post("preview", **ask)["preview"]["expect"])
    assert grown.wait() == ""
    v = grown.get("news")
    assert said(v["news"]) == NEW[1:] and [(r["name"], r["kind"], r["how"]) for r in v["kept"]] == [("入航", "船舶", "merge")]


def test_a_word_put_into_another_is_gone(grown):
    grown.post("news_start", days=30)
    ask = {"kind": "ACTIVITY_MERGE", "sources": ["入航"], "target": "入港", "root": "船舶"}
    grown.post("merge", **ask, reason="", expect=grown.post("preview", **ask)["preview"]["expect"])
    assert grown.wait() == ""
    # (Recorded late, still in the former word.)
    grown.store.save([record("late", CARGO_SHIP, grown.ids["船舶 > 貨物船"], activity="入航", created_at=ago(0))])
    v = grown.get("news")
    assert said(v["news"]) == NEW[1:] and v["kept"] == []


def test_a_class_a_change_made_is_known(grown):
    grown.post("news_start", days=30)
    changes = changes_of(grown)
    changes.add({"kind": "DATA_RELABEL", "state": "DONE", "detail": {"made": [CLASS_ID]}})
    assert [(r["name"], r["how"]) for r in grown.get("news")["kept"]] == [("貨物", "made")]


def test_what_is_added_later_is_new(grown):
    grown.post("news_start", days=0)
    assert grown.get("news")["news"] == []
    store = grown.taxonomy()
    taxa = store.load()
    ship = next(t for t in taxa if t.path == CARGO_SHIP)
    ship.members, ship.activities = [*ship.members, "第三丸"], [*ship.activities, "待機"]
    ship.member_info = {**ship.member_info, "第三丸": Member("第三丸", id="member-3")}
    store.save([*taxa, Taxon(["船舶", "測量船"], id="class-9")])
    v = grown.get("news")["news"]
    # (A word no record says yet: nobody is known to have added it.)
    assert [(r["type"], r["name"], r["by"]) for r in v][-1] == ("word", "待機", "") and v[-1]["at"] is None and not v[-1]["typed"]
    assert {(r["type"], r["name"]) for r in v} == {("class", "測量船"), ("member", "第三丸"), ("word", "待機")}


def test_what_an_item_is_used_for(grown):
    grown.post("news_start", days=30)
    word = grown.get("news_item", **key(grown, "入航"))
    assert word["people"] == [{"name": "佐藤", "rows": 1}, {"name": "鈴木", "rows": 1}]
    assert [(r["kind"], r["activity"]) for r in word["latest"]] == [("船舶 > 支援船", "入航"), ("船舶 > 貨物船", "入航")]
    grown.store.save([record("u1", CARGO, recorded_by="佐藤"), record("u2", ["船舶", "貨物", "RORO船"], recorded_by="佐藤")])
    held = grown.get("news_item", **key(grown, "貨物"))
    assert held["latest"] == [] and held["people"][0]["rows"] + held["people"][1]["rows"] == 8
    assert grown.get("news_item", type="member", id="member-2")["latest"][0]["kind"] == "船舶 > 貨物"
    status, answer = grown.inputs.handle("GET", "/data_manage/news_item", {"type": ["class"], "id": ["gone"]}, None)
    assert status == 400 and "その項目なし" in answer["error"]["message"]


def test_where_an_item_was_seen_is_named(grown):
    areas = {a["OBJECTID"]: a["NAME"] for a in (x["attributes"] for x in grown.client.query_all(grown.parsed.alert_reports.named_areas.url, geometry=False))}
    grown.post("news_start", days=30)
    # (The stand-in's attribute rule says which polygon each record is in.)
    placed = {r["OBS_ID"]: areas[r["NAMED_AREA_OBJECTID"]] for r in grown.rows("records") if r["NAMED_AREA_OBJECTID"]}
    assert [r["place"] for r in grown.get("news_item", **key(grown, "入航"))["latest"]] == [placed["n2"], placed["n1"]]


def test_it_is_not_begun_on_half_of_the_records(grown, monkeypatch):
    from mikage.core.esri import EsriError
    ask = EsriClient.ask

    def broken(self, url, params, *rest, **more):
        if "outStatistics" in params and url.startswith(grown.urls["records"]):
            raise EsriError("切断")
        return ask(self, url, params, *rest, **more)

    monkeypatch.setattr(EsriClient, "ask", broken)
    assert "切断" in grown.refused("news_start", days=30)
    monkeypatch.setattr(EsriClient, "ask", ask)
    assert grown.get("news")["started"] is None
