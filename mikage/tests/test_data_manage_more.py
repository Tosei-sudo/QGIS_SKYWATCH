"""データ管理's 個体の統合 and 活動の統合 (段階 2) through its addresses against the Esri stand-in (test_data_manage.py's World)."""
from __future__ import annotations

import pytest

from mikage.core.data_manage import job
from mikage.core.obs.api import load_rules
from mikage.core.obs.book import FormValues, ObservedImage
from mikage.core.obs.scope import RecordQuery
from mikage.core.obs.taxonomy import kind_of
from mikage.tests.test_data_manage import CARGO, CARGO_SHIP, SUPPORT, World, broken_at, record, world  # noqa: F401 (the fixture)


@pytest.fixture
def ships(world: World) -> World:  # noqa: F811
    """With 活動 written two ways, and 第一丸 of 貨物 (member-1) and of 貨物船 (member-ship) a 対象物 each."""
    store = world.taxonomy()
    taxa = store.load()
    for t in taxa:
        if t.path == CARGO_SHIP:
            t.activities = ["停止: 停泊", "移動: 入港", "航行"]
        if t.path == CARGO:
            t.activities = ["入航", "荷役"]
    store.save(taxa)
    ship, support = world.ids["船舶 > 貨物船"], world.ids[kind_of(SUPPORT)]
    world.store.save([
        record("w1", CARGO_SHIP, ship, activity="入航", review_state="CONFIRMED"), record("w2", CARGO_SHIP, ship, activity="入港"),
        record("w3", SUPPORT, support, activity="入航", deleted_at=2), record("w4", ["航空機"], world.ids["航空機"], activity="入航"),
        record("m1", CARGO_SHIP, ship, object_name="第一丸", member_id="member-ship", object_id="first", image_id="IMG-1"),
        record("m2", CARGO_SHIP, ship, object_name="第一丸", member_id="member-ship", object_id="first", image_id="IMG-2"),
        record("m3", CARGO, world.ids["船舶 > 貨物"], object_name="第一丸", member_id="member-1", object_id="other", image_id="IMG-2")])
    world.add("rules", KIND="船舶", ACTIVITIES="入航,停泊", ACTIVE=1)
    world.add("rules", ACTIVITIES="入航", ACTIVE=1)
    world.add("answers", ANSWER_ID="TA-2", EXERCISE_ID="TX-1", KIND="船舶 > 貨物船", ACTIVITY="入航")
    world.add("orgs", LINK_ID="OL-2", ORG_ID="ORG-1", ITEM_TYPE="member", ITEM_ID="member-1", ITEM_LABEL="第一")
    world.add("orgs", LINK_ID="OL-3", ORG_ID="ORG-1", ITEM_TYPE="thing", ITEM_ID="other", ITEM_LABEL="第一")
    world.urls["links"] = world.parsed.reference_info.links.url
    world.add("links", INFO_ID="RI-1", ITEM_TYPE="thing", ITEM_ID="other", LABEL="第一")
    return world


WORDS = {"kind": "ACTIVITY_MERGE", "sources": ["入航"], "target": "入港", "root": "船舶"}
MEMBERS = {"kind": "MEMBER_MERGE", "sources": ["member-1"], "target": "member-ship"}


def world_ids(world: World) -> tuple[str, str]:  # noqa: F811
    return world.ids["船舶 > 貨物"], world.ids["船舶 > 貨物船"]


def made(world: World, ask: dict) -> str:  # noqa: F811
    shown = world.post("preview", **ask)["preview"]
    return world.post("merge", **ask, expect=shown["expect"], reason="同じ物")["change"]["id"]


def test_the_activities_are_listed_with_their_records(ships):
    listed = ships.get("activities")
    by = {(a["root"], a["word"]): a for a in listed["activities"]}
    assert (by["船舶", "入航"]["classes"], by["船舶", "入航"]["rows"], by["船舶", "入航"]["last"]) == (["船舶 > 貨物"], 1, 1_798_000_000_000)
    assert by["船舶", "入港"]["rows"] == 1 and by["航空機", "入航"]["rows"] == 1 and by["航空機", "入航"]["classes"] == [] and listed["why"] == ""
    assert {a["root"] for a in listed["activities"][-1:]} <= {"", "航空機"}


def test_two_words_are_put_together(ships):
    before = ships.everything()
    shown = ships.post("preview", **WORDS)["preview"]
    assert (shown["before"], shown["after"], shown["classes"], shown["root"], shown["deleted"]) == (["入航"], "入港（船舶）", ["船舶 > 貨物"], "船舶", 1)
    assert {c["key"]: c["rows"] for c in shown["counts"] if c["rows"]} == {"records": 2, "alertRules": 2, "answers": 1} and shown["total"] == 5
    change = made(ships, WORDS)
    assert ships.wait() == ""
    assert {o.id: o.activity for o in ships.store.load() if o.id in ("w1", "w2", "w3", "w4")} == {"w1": "入港", "w2": "入港", "w3": "入港", "w4": "入航"}
    one = next(o for o in ships.store.load() if o.id == "w1")
    assert (one.review_state, one.updated_at) == ("CONFIRMED", 1)
    assert ships.taxa()["船舶 > 貨物"].activities == ["入港", "荷役"]
    assert [r["ACTIVITIES"] for r in ships.rows("rules")][-2:] == ["入港,停泊", "入航,入港"]
    done = ships.get("change", id=change)["change"]
    assert (done["kind"], done["state"], done["rows"], done["total"], done["classes"], done["can"]) == (
        "ACTIVITY_MERGE", "DONE", 5, 5, ["船舶 > 貨物"], {"resume": False, "undo": True})
    # What still comes in the former word is read, and saved, as what it became.
    book = ships.env.book()
    book.reload()
    ships.store.save([record("late", CARGO_SHIP, activity="入航")])
    late = book.fetch(RecordQuery(object_ids=("thing-late",)))
    assert [o.activity for o in late] == ["入港"] and "入港" in book.activity_words("船舶 > 貨物") and "入航" not in book.activity_words("船舶 > 貨物")
    ships.post("undo", id=change)
    assert ships.wait() == ""
    after = ships.everything()
    after["records"].pop("late", None)
    assert after == before


def test_a_condition_left_in_the_former_word_still_holds(ships, monkeypatch):
    monkeypatch.setitem(ships.client.layer(ships.urls["rules"]).raw, "capabilities", "Query")
    made(ships, WORDS)
    assert ships.wait() == ""
    book = ships.env.book()
    book.reload()
    rules = load_rules(ships.client, ships.parsed.alert_reports.rules, None, book.rule_now)
    assert [r.activities for r in rules][-2:] == [["入港", "停泊"], ["入航", "入港"]]


def test_the_individuals_are_listed_with_those_written_alike(ships):
    listed = ships.get("individuals")
    by = {i["id"]: i for i in listed["individuals"]}
    assert (by["member-ship"]["name"], by["member-ship"]["kind"], by["member-ship"]["rows"], by["member-1"]["rows"]) == ("第一丸", "船舶 > 貨物船", 2, 2)
    assert ["member-ship", "member-1"] in [sorted(g, reverse=True) for g in listed["alike"]]


def test_two_individuals_are_made_one(ships):
    before = ships.everything()
    shown = ships.post("preview", **MEMBERS)["preview"]
    assert (shown["before"], shown["after"]) == (["第一丸（船舶 > 貨物）"], "第一丸（船舶 > 貨物船）")
    assert shown["things"] == {"joined": 2, "mixed": []} and shown["twice"]["images"] == 2 and {"image": "IMG-2", "names": ["第一丸"]} in shown["twice"]["list"]
    assert {c["key"]: c["rows"] for c in shown["counts"] if c["rows"]} == {"records": 2, "knowledge": 1, "organizations": 2, "referenceLinks": 1}
    change = made(ships, MEMBERS)
    assert ships.wait() == ""
    said = {m.id: (m.kind, m.object_id, m.object_name, m.member_id) for m in ships.store.class_marks()}
    assert said["m3"] == said["a5"] == said["m1"] == ("船舶 > 貨物船", "first", "第一丸", "member-ship")
    taxa = ships.taxa()
    assert taxa["船舶 > 貨物"].members == ["第二丸"] and taxa["船舶 > 貨物船"].members == ["第一丸"]
    assert [(r["ITEM_ID"], r["ITEM_LABEL"]) for r in ships.rows("orgs") if r["LINK_ID"] in ("OL-2", "OL-3")] == [("member-ship", "第一丸"), ("first", "第一丸")]
    assert [(r["ITEM_ID"], r["LABEL"]) for r in ships.rows("links") if r["INFO_ID"] == "RI-1"] == [("first", "第一丸")]
    assert [r["TARGET_ID"] for r in ships.rows("knowledge") if r["TARGET_KIND"] == "MEMBER" and r["KNOWLEDGE_ID"] == "KN-1"] == ["member-ship"]
    ships.post("undo", id=change)
    assert ships.wait() == ""
    assert ships.everything() == before


def test_what_still_comes_as_the_merged_individual_is_the_kept_ones(ships):
    cargo, ship = world_ids(ships)
    book = ships.env.book()
    book.reload()
    old = record("m4", CARGO, cargo, object_name="第二丸", member_id="member-2", object_id="second", image_id="IMG-3")
    ships.store.save([old])
    before = ships.everything()
    change = made(ships, {**MEMBERS, "sources": ["member-2"]})
    assert ships.wait() == ""
    book.reload()
    # Sent late by one who had not read of it: read as the kept one's, among its records.
    ships.store.save([record("late", CARGO, cargo, object_name="第二丸", member_id="member-2", object_id="second", image_id="IMG-4")])
    found = {o.id: o for o in book.fetch_things(["first"])}
    assert set(found) == {"m1", "m2", "m4", "a6", "late"}
    late = found["late"]
    assert (late.kind, late.read_kind, late.object_id, late.object_name, late.member_id) == ("船舶 > 貨物船", "船舶 > 貨物", "first", "第一丸", "member-ship")
    # From a form open since before: 新規, 継続 of what it showed, and one changed.
    image = ObservedImage("IMG-5", "IMG-5", 1_798_000_000_000)
    values = FormValues(object="第二丸", kind="船舶 > 貨物")
    for editing, source in ((None, None), (None, old), (old, None)):
        made_now = book.record_from(image, 139.7, 35.3, editing, source, values, True)
        assert (made_now.kind, made_now.object_id, made_now.object_name) == ("船舶 > 貨物船", "first", "第一丸")
    # Changed, it is written so.
    assert book.submit(139.8, 35.3, values, editing=late, image=image) is not None
    book.send_held()
    row = next(m for m in ships.store.class_marks() if m.id == "late")
    assert (row.kind, row.class_id, row.object_id, row.object_name, row.member_id) == ("船舶 > 貨物船", ship, "first", "第一丸", "member-ship")
    # Taken back: the late one is its own again as far as it was not written since.
    ships.post("undo", id=change)
    assert ships.wait() == ""
    after = ships.everything()
    after["records"].pop("late")
    assert after == before


@pytest.mark.parametrize("ask", [WORDS, MEMBERS], ids=["words", "members"])
@pytest.mark.parametrize("n", [1, 2, 3, 4, 6, 9])
def test_broken_off_at_any_step_it_is_gone_on_with_and_taken_back(ships, monkeypatch, ask, n):
    before = ships.everything()
    monkeypatch.setattr(job, "CHUNK", 1)
    with monkeypatch.context() as m:
        steps = broken_at(m, n)
        change = made(ships, ask)
        assert ships.wait() and len(steps) == n
    if n % 2:
        ships.post("resume", id=change)
        assert ships.wait() == "" and ships.get("change", id=change)["change"]["state"] == "DONE"
        assert ships.post("preview", **{**WORDS, "sources": ["入航"]})["preview"]["counts"][0]["rows"] == (0 if ask is WORDS else 2)
    with monkeypatch.context() as m:
        broken_at(m, 1 + n % 3)
        ships.post("undo", id=change)
        if ships.wait():
            assert ships.get("change", id=change)["change"]["state"] == "UNDOING"
            m.undo()
            ships.post("resume", id=change)
            assert ships.wait() == ""
    assert ships.everything() == before


def test_what_was_put_on_since_is_taken_back_first(ships):
    first = made(ships, WORDS)
    ships.wait()
    second = made(ships, {**WORDS, "sources": ["入港"], "target": "着岸"})
    ships.wait()
    assert "「入港」はあとで「着岸」に統合" in ships.refused("undo", id=first)
    one = made(ships, MEMBERS)
    ships.wait()
    two = made(ships, {**MEMBERS, "sources": ["member-ship"], "target": "member-2"})
    ships.wait()
    assert "あとの統合を先に元に戻す" in ships.refused("undo", id=one)
    for change in (two, one, second, first):
        ships.post("undo", id=change)
        assert ships.wait() == ""
    assert {o.id: o.activity for o in ships.store.load() if o.id in ("w1", "w2")} == {"w1": "入航", "w2": "入港"}


def test_what_cannot_be_merged_is_told(ships):
    assert "2 つ以上" in ships.refused("preview", kind="ACTIVITY_MERGE", sources=[], target="入港")
    assert "大分類「戦車」" in ships.refused("preview", kind="ACTIVITY_MERGE", sources=["入航"], target="入港", root="戦車")
    assert "個体" in ships.refused("preview", kind="MEMBER_MERGE", sources=["none"], target="member-1")
    assert "使用不可" in ships.refused("preview", kind="AREA_MERGE", sources=["a"], target="b")
