"""
記録の付け直し (core/data_manage, tsudo 2026-12-31: 「この案で作る」, 段階 1 分類) through its addresses against the Esri stand-in: the 対象物 found by
conditions, what giving some of them another class writes, that gone on with after a break at any step, and taken back.
"""
from __future__ import annotations

import json

import pytest

from mikage.core.data_manage import conditions, job, relabel_job
from mikage.core.obs.candidates import KindCandidate
from mikage.core.obs.taxonomy import Member, Taxon, kind_of
from mikage.tests.test_data_manage import CARGO_SHIP, SUPPORT, World, broken_at, record, world  # noqa: F401 (world: the fixture)

SHIP, BOX, AID, CAR = "船舶 > 貨物船", "船舶 > 貨物船 > コンテナ船", "船舶 > 支援船", "車両"
DAY = 86_400_000
T0 = 1_798_000_000_000


@pytest.fixture
def ships(world):  # noqa: F811
    """対象物 of 船舶 > 貨物船: `big` (four records, one read as 船舶 only, one deleted), `small`, `named`, the individual 第一丸 (two 対象物), and two in one."""
    ship, ids = world.ids[SHIP], world.ids
    world.store.save([
        record("p1", CARGO_SHIP, ship, object_id="big", image_time=T0 + DAY, length=280.0, read_kind=SHIP, recorded_by="sato", satellite="OPT-X1", activity="停泊"),
        record("p2", ["船舶"], ids["船舶"], object_id="big", image_time=T0 + 2 * DAY, object_name="貨物船", read_kind="船舶", recorded_by="sato", satellite="SAR-X1"),
        record("p3", CARGO_SHIP, ship, object_id="big", image_time=T0 - 40 * DAY, length=279.0, read_kind=SHIP, recorded_by="kato", confidence="確実"),
        record("p4", CARGO_SHIP, ship, object_id="big", image_time=T0 - 41 * DAY, read_kind=SHIP, deleted_at=5),
        record("q1", CARGO_SHIP, ship, object_id="small", image_time=T0 + DAY, length=90.0, lon=10.0, lat=50.0, note="白い 船体", recorded_by="kato"),
        record("n1", CARGO_SHIP, ship, object_id="named", image_time=T0 + 3 * DAY, object_name="5123", length=200.0, present=False,
               candidates=(KindCandidate(SHIP, ship), KindCandidate(AID, ids[AID]))),
        record("m1", CARGO_SHIP, ship, object_id="maru", image_time=T0 + DAY, object_name="第一丸", member_id="member-ship", review_state="CONFIRMED"),
        record("m2", ["船舶"], ids["船舶"], object_id="maru-2", image_time=T0 - DAY, object_name="第一丸", member_id="member-ship"),
        record("x1", CARGO_SHIP, ship, object_id="two", image_time=T0 + DAY, object_name="第三丸", member_id="member-3"),
        record("x2", CARGO_SHIP, ship, object_id="two", image_time=T0, object_name="第四丸", member_id="member-4"),
    ])
    store = world.taxonomy()
    taxa = store.load()
    t = next(t for t in taxa if kind_of(t.path) == SHIP)
    t.members = [*(t.members or []), "第三丸", "第四丸"]
    t.member_info = {**(t.member_info or {}), "第三丸": Member("第三丸", id="member-3"), "第四丸": Member("第四丸", id="member-4")}
    store.save(taxa)
    return world


def found(world: World, **where) -> dict:
    return world.post("records", kind="CLASS_RELABEL", where=where)["found"]


def names(world: World, **where) -> list[str]:
    """(Those of this test: the stand-in has samples of its own.)"""
    return sorted(t["id"] for t in found(world, **where)["things"] if t["id"] in ("big", "small", "named", "maru", "maru-2", "two"))


def ask_of(world: World, things: list[str], **more) -> dict:
    return {"kind": "CLASS_RELABEL", "where": {"classes": [world.ids[SHIP]]}, "things": things, **more}


def begin(world: World, **ask) -> str:
    shown = world.post("relabel_preview", **ask)["preview"]
    return world.post("relabel", **ask, reason="分ける", expect=shown["expect"])["change"]["id"]


def said(world: World, *ids: str) -> dict[str, tuple]:
    return {m.id: (m.kind, m.read_kind, m.object_name) for m in world.store.class_marks() if m.id in ids}


# ---- what is looked for ------------------------------------------------------------------------------------------

def test_the_things_of_the_conditions_are_found(ships):
    w, ship = ships, ships.ids[SHIP]
    everything = found(w, classes=[ship])
    assert everything["over"] is False and everything["total"] == sum(t["rows"] for t in everything["things"])
    by = {t["id"]: t for t in everything["things"]}
    big = by["big"]
    assert (big["name"], big["kind"], big["classId"], big["member"], big["length"], big["rows"], big["last"]) == ("貨物船", SHIP, ship, False, 280.0, 2, T0 + DAY)
    assert big["record"] == {"id": "p1", "imageId": "IMG-1", "imageName": "IMG-1", "imageFile": "", "pixelX": None, "pixelY": None, "lon": 139.7, "lat": 35.3, "time": T0 + DAY}
    # (Gone from the image: nothing to show of it.)
    assert by["named"]["record"] is None and by["maru"]["member"] is True
    assert [t["last"] for t in everything["things"]] == sorted((t["last"] for t in everything["things"]), reverse=True)

    assert names(w, classes=[ship]) == ["big", "maru", "named", "small", "two"]
    assert names(w, classes=[w.ids["船舶"]]) == ["big", "maru-2"] and "small" in names(w, classes=[w.ids["船舶"]], below=True)
    assert names(w, classes=[ship], activities=["停泊"]) == ["big"] and names(w, classes=[ship], activities=[""]) == ["big", "maru", "named", "small", "two"]
    assert names(w, classes=[ship], length={"min": 90, "max": 200}) == ["named", "small"]
    assert names(w, classes=[ship], satellites=["OPT-X1"]) == ["big"] and names(w, satellites=["SAR-X1", "OPT-X1"], classes=[ship]) == ["big"]
    assert names(w, observers=["kato"]) == ["big", "small"] and names(w, confidences=["確実"]) == ["big"]
    assert names(w, text="船体　白い") == ["small"] and names(w, text="5123") == ["named"] and names(w, text="第一丸 船体") == []
    # From, up to but not with.
    assert names(w, **{"from": T0 + DAY, "to": T0 + 3 * DAY, "classes": [ship]}) == ["big", "maru", "small", "two"]
    assert names(w, **{"from": T0 + 3 * DAY, "classes": [ship]}) == ["named"]


def test_a_class_is_found_by_its_former_name_and_a_place_inside_its_polygon(ships):
    w = ships
    merged = w.merge()
    assert w.wait() == ""
    # A record that comes late, of a PC that was offline when 貨物 was merged into 貨物船.
    w.store.save([record("late", ["船舶", "貨物"], "class-0", object_id="big", lon=139.7, lat=35.3)])
    assert next(t for t in found(w, classes=[w.ids[SHIP]])["things"] if t["id"] == "big")["rows"] == 3
    w.client.apply_edits(w.parsed.alert_reports.named_areas.url, adds=[
        {"attributes": {"NAMED_AREA_ID": "NA-9", "NAME": "三角の地域", "KIND": "港"}, "geometry": {"rings": [[[9, 49], [9, 51], [12, 51], [9, 49]]], "spatialReference": {"wkid": 4326}}},
        {"attributes": {"NAMED_AREA_ID": "NA-8", "NAME": "使っていない", "ACTIVE": 0}, "geometry": {"rings": [[[0, 0], [0, 1], [1, 1], [0, 0]]], "spatialReference": {"wkid": 4326}}}])
    areas = {a["name"]: a for a in w.get("conditions")["areas"]}
    assert areas["三角の地域"]["kind"] == "港" and "使っていない" not in areas
    here = {"classes": [w.ids[SHIP]], "areas": [areas["三角の地域"]["id"]]}
    assert names(w, **here) == ["small"]
    # In its box, not in it.
    w.store.save([record("q2", CARGO_SHIP, w.ids[SHIP], object_id="named", lon=11.9, lat=49.1)])
    assert names(w, **here) == ["small"]
    assert w.get("changes")["changes"][0]["id"] == merged


def test_what_there_is_to_choose_from(ships):
    given = ships.get("conditions")
    assert (given["most"], given["why"]) == (conditions.MOST, "")
    assert {"name": "OPT-X1", "rows": 1} in given["satellites"] and {"name": "kato", "rows": 2} in given["observers"]
    assert {"name": "確実", "rows": 1} in given["confidences"] and given["confidences"][-1]["name"] == ""


def test_too_many_are_counted_and_what_cannot_be_asked_is_refused(ships, monkeypatch):
    w = ships
    n = found(w, classes=[w.ids[SHIP]])["total"]
    monkeypatch.setattr(conditions, "MOST", n - 1)
    assert found(w, classes=[w.ids[SHIP]]) == {"total": n, "over": True, "things": []}
    assert w.refused("records", kind="CLASS_RELABEL", where={}) == "条件を 1 つ以上選択"
    assert w.refused("records", kind="ACTIVITY_RELABEL", where={"text": "あ"}) == "その種類の付け直しは使用不可"
    assert "分類体系にない" in w.refused("records", kind="CLASS_RELABEL", where={"classes": ["gone"]})
    assert "地域がない" in w.refused("records", kind="CLASS_RELABEL", where={"areas": ["99999"]})


# ---- given another class -------------------------------------------------------------------------------------------

def test_the_records_of_a_thing_are_given_the_class_and_what_they_read_stays(ships, monkeypatch):
    w = ships
    monkeypatch.setattr(w.env, "names", lambda: ["津田", "tester"], raising=False)
    ask = ask_of(w, ["big", "named"], target=w.ids[AID])
    shown = w.post("relabel_preview", **ask)["preview"]
    assert (shown["before"], shown["after"], shown["things"], shown["same"], shown["total"], shown["deleted"]) == ([SHIP, "船舶"], AID, 2, 0, 5, 1)
    assert shown["counts"] == [{"key": "records", "label": "観測記録", "rows": 5, "writable": True, "why": ""}]
    # p2 (read as 船舶 only) was not looked for; those deleted that were are not told as such.
    assert shown["rest"] == {"rows": 1, "from": T0 + 2 * DAY, "to": T0 + 2 * DAY, "forced": 0, "left": 0}
    assert (shown["individuals"], shown["mixed"], shown["made"]) == ({"moved": 0, "names": [], "things": 0}, [], None)
    assert w.get("changes")["changes"] == [] and said(w, "p1") == {"p1": (SHIP, SHIP, "貨物船")}
    change = begin(w, **ask)
    assert w.wait() == ""
    assert said(w, "p1", "p2", "p3", "p4", "n1") == {
        "p1": (AID, AID, "支援船"), "p2": (AID, "船舶", "支援船"), "p3": (AID, AID, "支援船"), "p4": (AID, AID, "支援船"), "n1": (AID, "", "5123")}
    rows = {o.id: o for o in w.store.load()}
    assert (rows["p1"].class_id, rows["p1"].updated_by, rows["p1"].recorded_by, rows["n1"].candidates) == (w.ids[AID], "津田", "sato", ())
    assert rows["p1"].updated_at > T0 and rows["p4"].deleted_at == 5 and rows["q1"].updated_at == 1
    done = w.get("change", id=change)["change"]
    assert (done["kind"], done["state"], done["before"], done["after"], done["rows"], done["total"], done["reason"], done["left"]) == (
        "CLASS_RELABEL", "DONE", [SHIP, "船舶"], AID, 5, 5, "分ける", [])
    assert done["relabel"] == {"things": 2, "moved": 0, "made": False} and done["can"] == {"resume": False, "undo": True}
    # They are gone from what was looked for, and nothing is read by a former name.
    assert "big" not in names(w, classes=[w.ids[SHIP]]) and w.env.book().reload() and w.env.book().settled_kind(SHIP) == SHIP


def test_only_what_was_looked_for_is_changed_when_said_so(ships):
    w = ships
    only = {"rest": False, "where": {"classes": [w.ids[SHIP]], "from": T0, "to": T0 + 10 * DAY}}
    shown = w.post("relabel_preview", **ask_of(w, ["big", "maru"], target=w.ids[AID], **only))["preview"]
    # (The individual's all the same, its other 対象物 too.)
    assert (shown["total"], shown["rest"]["left"], shown["rest"]["rows"], shown["rest"]["forced"]) == (3, 3, 1, 0)
    assert shown["individuals"] == {"moved": 1, "names": ["第一丸"], "things": 1}
    # Another 大分類: a 対象物 is of one.
    whole = w.post("relabel_preview", **ask_of(w, ["big"], target=w.ids[CAR], **only))["preview"]
    assert (whole["total"], whole["rest"]["left"], whole["rest"]["forced"]) == (4, 0, 1)
    begin(w, **ask_of(w, ["big"], target=w.ids[AID], **only))
    assert w.wait() == ""
    assert {i: k for i, (k, _r, _n) in said(w, "p1", "p2", "p3", "p4").items()} == {"p1": AID, "p2": "船舶", "p3": SHIP, "p4": SHIP}


def test_a_record_of_another_class_that_did_not_say_what_it_read_says_it(ships):
    w = ships
    w.store.class_marks()
    w.store.relabel({"p1": {"read_kind": ""}, "p2": {"read_kind": ""}})
    begin(w, **ask_of(w, ["big"], target=w.ids[AID]))
    assert w.wait() == ""
    assert said(w, "p1", "p2") == {"p1": (AID, "", "支援船"), "p2": (AID, "船舶", "支援船")}


def test_an_individual_moves_with_all_its_records(ships):
    w = ships
    begin(w, **ask_of(w, ["maru"], target=w.ids[AID]))
    assert w.wait() == ""
    taxa = w.taxa()
    assert "第一丸" not in taxa[SHIP].members and taxa[AID].members == ["第一丸"] and taxa[AID].member("第一丸").id == "member-ship"
    assert said(w, "m1", "m2") == {"m1": (AID, "", "第一丸"), "m2": (AID, "船舶", "第一丸")}
    assert next(o for o in w.store.load() if o.id == "m1").review_state == "CONFIRMED"
    # Not where one of its name is.
    store = w.taxonomy()
    taxa = store.load()
    t = next(t for t in taxa if kind_of(t.path) == SHIP)
    t.members, t.member_info = [*t.members, "第一丸"], {**(t.member_info or {}), "第一丸": Member("第一丸", id="member-9")}
    store.save(taxa)
    w.store.save([record("m9", CARGO_SHIP, w.ids[SHIP], object_id="maru-9", object_name="第一丸", member_id="member-9")])
    assert "2 つになる" in w.refused("relabel_preview", **ask_of(w, ["maru-9"], target=w.ids[AID]))


def test_a_thing_of_two_individuals_and_one_of_the_class_already_are_left(ships):
    w = ships
    w.store.save([record("z1", SUPPORT, w.ids[AID], object_id="there", read_kind=AID)])
    both = {"where": {"classes": [w.ids[SHIP], w.ids[AID]]}}
    shown = w.post("relabel_preview", **ask_of(w, ["two", "there", "small"], target=w.ids[AID], **both))["preview"]
    assert (shown["mixed"], shown["same"], shown["things"], shown["total"]) == (["第三丸"], 1, 1, 1)
    none = w.post("relabel_preview", **ask_of(w, ["two"], target=w.ids[AID]))["preview"]
    assert none["total"] == 0 and w.refused("relabel", **ask_of(w, ["two"], target=w.ids[AID]), expect=none["expect"]) == "付け直す記録なし"


def test_one_that_is_not_what_was_looked_for_any_more_is_left(ships):
    w = ships
    w.store.class_marks()
    w.store.relabel({"q1": {"kind": BOX, "class_id": w.ids[BOX]}})
    shown = w.post("relabel_preview", **ask_of(w, ["small", "named", "nothing"], target=w.ids[AID]))["preview"]
    assert (shown["things"], shown["gone"], shown["total"]) == (1, 2, 1)


def test_a_name_another_thing_of_the_large_class_has_is_refused(ships):
    w = ships
    w.store.save([record("k1", ["車両"], w.ids[CAR], object_id="car", object_name="5123")])
    assert "対象物「5123」が大分類「車両」に 2 つになる" in w.refused("relabel_preview", **ask_of(w, ["named"], target=w.ids[CAR]))
    assert w.post("relabel_preview", **ask_of(w, ["named"], target=w.ids[AID]))["preview"]["total"] == 1


# ---- a class made for them ------------------------------------------------------------------------------------------

def test_a_class_is_made_beside_the_one_they_had_and_goes_when_it_is_taken_back(ships):
    w, before = ships, ships.everything()
    ask = ask_of(w, ["big", "maru"], make={"name": " ばら積み > 船 ", "parent": w.ids["船舶"]})
    shown = w.post("relabel_preview", **ask)["preview"]
    new = "船舶 > ばら積み 船"
    assert shown["after"] == new and shown["made"] == {"name": "ばら積み 船", "from": SHIP, "activities": ["航行", "停泊"], "plan": w.taxa()[SHIP].plan is not None}
    assert new not in w.taxa()
    change = begin(w, **ask)
    assert w.wait() == ""
    taxa, order = w.taxa(), [kind_of(t.path) for t in w.taxonomy().load()]
    assert (taxa[new].activities, taxa[new].members, taxa[new].plan) == (["航行", "停泊"], ["第一丸"], taxa[SHIP].plan)
    beside = [k for k in order if k.startswith("船舶 > ") and k.count(" > ") == 1]
    assert beside[beside.index(SHIP) + 1] == new
    assert said(w, "p1", "p2", "m1") == {"p1": (new, new, "ばら積み 船"), "p2": (new, "船舶", "ばら積み 船"), "m1": (new, "", "第一丸")}
    row = next(r for r in w.client.query_all(w.parsed.data_changes.tables["url"].url, "1=1", geometry=False))["attributes"]
    assert json.loads(row["DETAIL"])["made"] == [taxa[new].id] and not row["NAME_PAIRS"]
    assert w.get("change", id=change)["change"]["relabel"] == {"things": 2, "moved": 1, "made": True}
    assert "もうある" in w.refused("relabel_preview", **ask_of(w, ["small"], make={"name": "ばら積み 船", "parent": w.ids["船舶"]}))
    w.post("undo", id=change)
    assert w.wait() == ""
    assert w.everything() == before
    # Who took it back, and when, is on the records.
    assert next(o for o in w.store.load() if o.id == "p1").updated_at > T0


def test_a_class_made_is_not_one_nobody_has_looked_at(ships):
    w = ships
    w.post("news_start", days=0)
    begin(w, **ask_of(w, ["small"], make={"name": "ばら積み船", "parent": w.ids["船舶"]}))
    assert w.wait() == ""
    news = w.get("news")
    assert news["news"] == [] and [(i["name"], i["how"]) for i in news["kept"]] == [("ばら積み船", "made")]


def test_a_class_made_stays_when_something_else_is_of_it_by_now(ships):
    w = ships
    change = begin(w, **ask_of(w, ["small"], make={"name": "ばら積み船", "parent": w.ids["船舶"]}))
    assert w.wait() == ""
    made = w.taxa()["船舶 > ばら積み船"].id
    w.store.save([record("since", ["船舶", "ばら積み船"], made)])
    w.post("undo", id=change)
    assert w.wait() == ""
    done = w.get("change", id=change)["change"]
    assert (done["state"], done["stay"], done["left"]) == ("UNDONE", ["船舶 > ばら積み船"], []) and "船舶 > ばら積み船" in w.taxa()
    assert said(w, "q1", "since") == {"q1": (SHIP, "", "貨物船"), "since": ("船舶 > ばら積み船", "", "ばら積み船")}


def test_what_the_class_says_goes_to_the_new_one_where_its_place_does_not_say_it(world):  # noqa: F811
    from mikage.core.obs.relabel import made_class, new_path
    from mikage.core.obs.taxonomy import SpecField
    taxa = [Taxon(["船舶"], id="s", name_label="船名", activities=["航行"], fields=[SpecField("排水量")]), Taxon(["船舶", "貨物船"], id="c", activities=["荷役"],
            specs={"別名": "カーゴ", "全長": "200"}, photos=["a"], fields=[SpecField("積載量", "number", "t"), SpecField("排水量", off=True)]), Taxon(["車両"], id="v")]
    beside = made_class(taxa, new_path(taxa, "ばら積み船", "s"), "船舶 > 貨物船").taxon
    assert (beside.activities, beside.name_label, beside.specs, beside.photos, beside.fields) == (
        ["荷役"], None, None, None, [SpecField("積載量", "number", "t"), SpecField("排水量", off=True)])
    below = made_class(taxa, new_path(taxa, "ばら積み船", "c"), "船舶 > 貨物船").taxon
    assert (below.activities, below.name_label, below.fields) == (None, None, None)
    away = made_class(taxa, new_path(taxa, "運搬車", "v"), "船舶 > 貨物船").taxon
    assert (away.activities, away.name_label, away.fields) == (["荷役"], "船名", [SpecField("積載量", "number", "t")])
    with pytest.raises(ValueError, match="名前を入力"):
        new_path(taxa, " ", "s")


# ---- told, gone on with, taken back -----------------------------------------------------------------------------------

def test_the_rules_that_would_meet_them_no_more_are_told(ships):
    w = ships
    w.add("rules", KIND=SHIP, ACTIVITIES="停泊", ACTIVE=1, GEOFENCE_NAME="*", NOTE="毎日")
    w.add("rules", KIND="船舶", ACTIVITIES="*", ACTIVE=1)
    aside = w.post("relabel_preview", **ask_of(w, ["big"], target=w.ids[AID]))["preview"]["rules"]
    assert {(r["kind"], r["activities"], r["area"], r["note"]) for r in aside["list"]} >= {(SHIP, "停泊", "*", "毎日")} and "船舶" not in {r["kind"] for r in aside["list"]}
    assert aside["count"] == len(aside["list"]) and aside["why"] == ""
    assert w.post("relabel_preview", **ask_of(w, ["big"], target=w.ids[BOX]))["preview"]["rules"] == {"count": 0, "list": [], "why": ""}


def test_what_would_be_written_has_changed_since_it_was_shown(ships):
    w = ships
    ask = ask_of(w, ["big"], target=w.ids[AID])
    shown = w.post("relabel_preview", **ask)["preview"]
    w.store.save([record("p5", CARGO_SHIP, w.ids[SHIP], object_id="big")])
    answer = w.post("relabel", **ask, expect=shown["expect"])
    assert answer["changed"] and answer["preview"]["total"] == 5 and w.get("changes")["changes"] == []


def test_one_changed_after_the_button_is_left_and_one_recorded_meanwhile_is_given_it_too(ships, monkeypatch):
    w = ships
    kept, once = relabel_job.keep, []

    def keep(work, items):
        kept(work, items)
        w.store.class_marks()
        w.store.relabel({"p3": {"kind": BOX, "class_id": w.ids[BOX]}})

    def step(work, name, was=job.Work.at):
        was(work, name)
        if name.endswith(":meanwhile") and not once:
            once.append(name)
            w.store.save([record("p6", CARGO_SHIP, w.ids[SHIP], object_id="big", read_kind=SHIP)])

    monkeypatch.setattr(relabel_job, "keep", keep)
    monkeypatch.setattr(job.Work, "at", step)
    change = begin(w, **ask_of(w, ["big"], target=w.ids[AID]))
    assert w.wait() == ""
    assert {i: k for i, (k, _r, _n) in said(w, "p1", "p3", "p6").items()} == {"p1": AID, "p3": BOX, "p6": AID}
    done = w.get("change", id=change)["change"]
    assert ([(x["id"], x["what"], x["kind"]) for x in done["left"]], done["leftCount"], done["rows"], done["total"]) == ([("p3", "貨物船", BOX)], 1, 4, 4)
    # Taken back: the one recorded meanwhile too, not the one somebody changed.
    w.post("undo", id=change)
    assert w.wait() == ""
    assert {i: k for i, (k, _r, _n) in said(w, "p1", "p3", "p6").items()} == {"p1": SHIP, "p3": BOX, "p6": SHIP}


def test_one_whose_class_was_merged_since_is_taken_back_last(ships):
    w = ships
    first = begin(w, **ask_of(w, ["maru"], target=w.ids[AID]))
    assert w.wait() == ""
    ask = {"sources": [w.ids[AID]], "target": w.ids[BOX]}
    second = w.post("merge", **ask, expect=w.post("preview", **ask)["preview"]["expect"])["change"]["id"]
    assert w.wait() == ""
    assert "あとの統合を先に元に戻す" in w.refused("undo", id=first)
    for change in (second, first):
        w.post("undo", id=change)
        assert w.wait() == ""
    assert said(w, "m1") == {"m1": (SHIP, "", "第一丸")} and "第一丸" in w.taxa()[SHIP].members


@pytest.mark.parametrize("n", range(1, 16))
def test_broken_off_at_any_step_it_is_gone_on_with_or_taken_back(ships, monkeypatch, n):
    w, before = ships, ships.everything()
    monkeypatch.setattr(relabel_job, "CHUNK", 3)
    monkeypatch.setattr(job, "CHUNK", 3)
    ask = ask_of(w, ["big", "small", "maru"], make={"name": "ばら積み船", "parent": w.ids["船舶"]})
    with monkeypatch.context() as m:
        steps = broken_at(m, n)
        change = begin(w, **ask)
        why = w.wait()
    if len(steps) < n:
        assert why == "" and n > 9, steps
        return
    half = w.get("changes")
    assert half["open"] == change and half["changes"][0]["can"] == {"resume": True, "undo": True}
    assert "途中の変更あり" in w.refused("relabel", **ask)
    if n % 2:
        w.post("resume", id=change)
        if "keep" in steps[-1:]:  # Nothing was written: ended.
            assert w.get("change", id=change)["change"]["state"] == "UNDONE" and w.everything() == before
            return
        assert w.wait() == ""
        done = w.get("change", id=change)["change"]
        assert (done["state"], done["rows"], done["total"], done["left"]) == ("DONE", 7, 7, [])
        assert {k for k, _r, _n in said(w, "p1", "p2", "p3", "p4", "q1", "m1", "m2").values()} == {"船舶 > ばら積み船"}
    with monkeypatch.context() as m:  # Taken back, that broken off too.
        broken_at(m, 1 + n % 5)
        w.post("undo", id=change)
        why = w.wait()
    if why:
        assert w.get("change", id=change)["change"]["state"] == "UNDOING"
        w.post("resume", id=change)
        assert w.wait() == ""
    assert w.everything() == before
