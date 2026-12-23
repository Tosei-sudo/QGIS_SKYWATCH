"""
個体ごとの平面図 (tsudo 2026-12-23: 「個体ごとに平面図が少し異なるときに対応したいので、個体ごとに平面図を変えられるように」;
card: 「分類の写しを丸ごと持つ」). A known individual may have a plan of its own, a whole copy of its class's changed: the
class's changed after does not reach it, the parts' ids stay (its records are counted with the class's), and everything
that asks a record's parts takes the individual's first. Kept with what the individual says of itself
(TBL_TAXONOMY_MEMBER.PART_PLAN, or the local GeoPackage's MEMBER_INFO).
"""
import json
from dataclasses import replace

import pytest

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.class_ids import MemberPlans
from mikage.core.obs.model import ObservationVocabulary
from mikage.core.obs.part_stats import UNSAID, classes_with_parts, now_table, part_board, part_changes
from mikage.core.obs.parts import PartValue, Plan, PlanDiff, joined_parts, plan_at, plan_diff, plan_json, plan_of, state_sets, values_json
from mikage.core.obs.stores import EsriTaxonomyStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore
from mikage.core.obs.taxonomy import find, flatten, move_member, nest, rename_member, taxonomy_of, taxonomy_table_of, update_member
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_obs_parts import BOOM, HATCH, HOUSE, PLAN, day, obs

CLASSES, MEMBERS = "https://x/FeatureServer/3", "https://x/FeatureServer/8"
CRANE_SHIP = ["船舶", "クレーン船"]
KIND = "船舶 > クレーン船"
#: 第一's own: no hatch, the boom elsewhere with a state more, a side ramp.
SIDE = {"id": "side", "name": "サイドランプ", "states": ["開", "閉"], "shape": "rect", "at": [120, 0, 30, 10]}
OWN = {"outline": PLAN["outline"], "parts": [{**BOOM, "at": [240, 50, 70], "states": ["起立", "伏せ", "格納", "点検中"]}, SIDE, HOUSE]}
TREE = [{"name": "船舶", "children": [{"name": "クレーン船", "nameLabel": "船名", "plan": PLAN, "children": [{"name": "大型"}], "members": [
    {"name": "第一", "plan": OWN, "specs": {"別名": "KS-1"}, "id": "m1"}, "第二"]}]}, {"name": "車両"}]


def classes():
    return taxonomy_of(TREE, [])


def names(defs):
    return [d.name for d in defs]


# ---- kept ------------------------------------------------------------------------------------------------------


def test_it_is_written_and_read_with_the_individual():
    taxa = classes()
    ship = find(taxa, CRANE_SHIP)
    assert ship.member("第一").plan == plan_of(OWN) and ship.member("第二").plan is None and ship.member("第一").says()
    assert find(flatten(nest(taxa)), CRANE_SHIP).member("第一").plan == plan_of(OWN)
    assert nest(taxa)[0]["children"][0]["members"][0]["plan"] == json.loads(plan_json(plan_of(OWN)))
    # Renamed, moved, its other things changed: kept. The states it alone has are offered to other plans.
    assert find(rename_member(taxa, CRANE_SHIP, "第一", "第壱"), CRANE_SHIP).member("第壱").plan == plan_of(OWN)
    assert find(move_member(taxa, CRANE_SHIP, "第一", [*CRANE_SHIP, "大型"]), [*CRANE_SHIP, "大型"]).member("第一").plan == plan_of(OWN)
    assert find(update_member(taxa, CRANE_SHIP, "第一", note="改修中"), CRANE_SHIP).member("第一").plan == plan_of(OWN)
    assert any("点検中" in states for _name, states in state_sets(taxa))
    # Cleared with an empty plan: the class's again.
    cleared = update_member(taxa, CRANE_SHIP, "第一", plan=Plan())
    assert find(cleared, CRANE_SHIP).member("第一").plan is None


def test_the_plan_of_a_thing_is_the_individuals_first():
    taxa = classes()
    assert plan_at(taxa, CRANE_SHIP, "第一") == (plan_of(OWN), [*CRANE_SHIP, "第一"])
    assert plan_at(taxa, CRANE_SHIP, "第二") == plan_at(taxa, CRANE_SHIP) == (plan_of(PLAN), CRANE_SHIP)
    plans = MemberPlans(taxa)
    # By its name, another name of it, or its id when the name is not known any more.
    for name, member_id in (("第一", ""), ("ＫＳ－１", ""), ("前の名前", "m1")):
        assert plans.find(name, KIND, member_id).member == "第一", name
    assert plans.find("第二", KIND) is None and plans.find("第一", "車両") is None and plans.find("", KIND) is None


def test_a_class_changed_after_does_not_reach_it():
    taxa = classes()
    find(taxa, CRANE_SHIP).plan = plan_of({"outline": PLAN["outline"], "parts": [HATCH]})
    assert names(plan_at(taxa, CRANE_SHIP, "第一")[0].parts) == ["ブーム", "サイドランプ", "居住区"]
    assert names(plan_at(taxa, CRANE_SHIP, "第二")[0].parts) == ["ハッチ 1"]


# ---- how it differs --------------------------------------------------------------------------------------------


def test_how_it_differs_from_its_class():
    d = plan_diff(plan_of(OWN), plan_of(PLAN))
    assert names(d.added) == ["サイドランプ"] and names(d.gone) == ["ハッチ 1"] and not d.outline
    [(boom, what)] = d.changed
    assert boom.id == "boom" and set(what) == {"状態", "位置・大きさ"}
    assert d.text() == "追加 サイドランプ／変更 ブーム／なし ハッチ 1"
    assert not plan_diff(plan_of(PLAN), plan_of(PLAN)) and PlanDiff().text() == ""
    # A name changed is the same part changed (joined by the id); the outline by itself.
    renamed = plan_of({"outline": [[0, 0], [100, 0], [100, 50]], "parts": [{**BOOM, "name": "大ブーム"}, HATCH, HOUSE]})
    d = plan_diff(renamed, plan_of(PLAN))
    assert [(p.name, w) for p, w in d.changed] == [("大ブーム", ("名前",))] and d.outline and d.text() == "変更 大ブーム／輪郭"


def test_a_moving_part_differs_by_its_rail():
    rail = {"id": "gantry", "name": "門型クレーン", "shape": "rail", "at": [10, 20, 90, 20], "stand": 50}
    own = {**rail, "at": [10, 20, 90, 20, 90, 40], "arm": 20, "ends": ["陸側", "海側"], "length": 200, "stops": [["格納位置", 0]]}
    [(_, what)] = plan_diff(plan_of({"parts": [own]}), plan_of({"parts": [rail]})).changed
    assert what == ("位置・大きさ", "腕", "端の名前", "全長", "定位置")


def test_parts_of_several_plans_together():
    joined = joined_parts([plan_of(PLAN).recorded(), plan_of(OWN).recorded()])
    assert names(joined) == ["ブーム", "ハッチ 1", "サイドランプ"]
    assert joined[0].states == ("起立", "伏せ", "格納", "点検中") and joined[0].at == plan_of(PLAN).part("boom").at


# ---- the shared table ------------------------------------------------------------------------------------------


def shared(columns=("PART_PLAN",)):
    text = "esriFieldTypeString"
    fake = FakeEsri()
    fake.add_layer(CLASSES, FakeLayer({n: text for n in ("PATH", "MEMBERS", "SPECS", "PART_PLAN", "SORT_ORDER")}, ""))
    table = fake.add_layer(MEMBERS, FakeLayer({n: text for n in ("MEMBER_ID", "CLASS_PATH", "MEMBER_NAME", "ALIASES", "SPECS", "PHOTOS",
                                                                 "NOTE", "SORT_ORDER", *columns)}, ""))
    return table, EsriTaxonomyStore(taxonomy_table_of({"url": CLASSES, "members": MEMBERS}, [], "t"), EsriClient(fake), "分類")


def test_a_shared_classification_keeps_it_in_part_plan():
    table, store = shared()
    store.save(classes())
    rows = {r["attributes"]["MEMBER_NAME"]: r["attributes"] for r in table.rows}
    assert plan_of(rows["第一"]["PART_PLAN"]) == plan_of(OWN) and not rows["第二"].get("PART_PLAN")
    read = store.load()
    assert find(read, CRANE_SHIP).member("第一").plan == plan_of(OWN) and store.lacks_member("plan") is None
    # Cleared there too.
    store.save(update_member(read, CRANE_SHIP, "第一", plan=Plan()))
    assert not next(r["attributes"] for r in table.rows if r["attributes"]["MEMBER_NAME"] == "第一").get("PART_PLAN")
    assert find(store.load(), CRANE_SHIP).member("第一").plan is None


def test_a_table_of_individuals_without_the_column_says_so():
    table, store = shared(columns=())
    store.save(classes())
    assert find(store.load(), CRANE_SHIP).member("第一").plan is None and store.lacks_member("plan") == "PART_PLAN"


# ---- the records -----------------------------------------------------------------------------------------------


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), ObservationVocabulary(),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.said = said
    b.reload()
    assert b.set_taxonomy(TREE)
    b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.6, 35.5, 139.8, 35.7], "L1"),
                       ObservedImage("d2", "d2.tif", day(2), [139.6, 35.5, 139.8, 35.7], "L2")], "L1")
    yield b
    db.close()


def test_a_record_takes_the_parts_of_the_individual_it_names(book):
    assert book.plan_of(KIND, "第一").member == "第一" and names(book.parts_for(KIND, "KS-1")) == ["ブーム", "サイドランプ"]
    assert book.plan_of(KIND, "第二") == book.plan_of(KIND) and book.plan_of(KIND).path == tuple(CRANE_SHIP)
    assert names(book.parts_for(KIND, "第二")) == ["ブーム", "ハッチ 1"] and book.plan_of("", "第一").plan is None
    side = PartValue("side", "サイドランプ", "開")
    rec = book.submit(139.7, 35.6, FormValues(object="第一", kind=KIND, parts=values_json([side])))
    assert rec.parts == (side,) and names(book.parts_of(rec)) == ["ブーム", "サイドランプ"]
    # Of the class's plan again: the value of the part it does not show stays with the record.
    assert book.update_member(CRANE_SHIP, "第一", plan=Plan()) == "第一"
    assert names(book.parts_of(book.record(rec.id))) == ["ブーム", "ハッチ 1"]
    changed = book.submit(rec.lon, rec.lat, FormValues(object="第一", kind=KIND, parts=values_json([PartValue("hatch1", "ハッチ 1", "閉")])),
                          editing=book.record(rec.id))
    assert {v.name: v.state for v in changed.parts} == {"サイドランプ": "開", "ハッチ 1": "閉"}


def test_many_records_changed_at_once_each_by_its_own_plan(book):
    a = book.submit(139.70, 35.6, FormValues(object="第一", kind=KIND, parts=""))
    b = book.submit(139.71, 35.6, FormValues(object="第二", kind=KIND, parts=""))
    out = book.update_many([a.id, b.id], parts={"hatch1": "開"})
    assert out.partless == 1 and not book.record(a.id).parts and names(book.record(b.id).parts) == ["ハッチ 1"]


def test_the_import_goes_by_the_individuals_plan(book):
    from mikage.core.obs import record_import as ri
    from mikage.core.obs.record_import import SourceRow

    mapping = ri.guess_mapping(["画像ID", "対象物", "種別", "経度", "緯度", "PARTS"])
    row = {"画像ID": "d1", "対象物": "第一", "種別": KIND, "経度": "139.7", "緯度": "35.6",
           "PARTS": json.dumps([{"name": "サイドランプ", "state": "開"}, {"name": "ハッチ 1", "state": "閉"}, {"name": "ブーム", "state": "折れ"}])}
    [p] = ri.plan([SourceRow(1, row)], mapping, book.records, taxonomy=book.kept_taxonomy())
    assert names(p.record.parts) == ["サイドランプ", "ブーム"]
    assert p.warnings == ["可動部「ハッチ 1」は「第一」の平面図になし（取り込まない）", "ブームの状態「折れ」は「第一」の平面図の状態（起立・伏せ・格納・点検中）になし"]
    [p] = ri.plan([SourceRow(1, dict(row, 対象物="第二"))], mapping, book.records, taxonomy=book.kept_taxonomy())
    assert names(p.record.parts) == ["ハッチ 1", "ブーム"]


# ---- 可動部の状態 ----------------------------------------------------------------------------------------------


def test_the_board_counts_shared_parts_together_and_not_those_a_thing_does_not_have(book):
    assert names(book.class_parts(CRANE_SHIP)) == ["ブーム", "ハッチ 1", "サイドランプ"]
    boom = lambda s: PartValue("boom", "ブーム", s)  # noqa: E731
    records = [
        obs(id="a", object_id="A", object_name="第一", image_time=day(1), parts=(boom("起立"),)),
        obs(id="b", object_id="B", object_name="第二", image_time=day(1), parts=(boom("起立"),)),
        obs(id="c", object_id="C", object_name="", image_time=day(1)),
    ]
    defs = book.class_parts(CRANE_SHIP)
    boom_def, hatch, side = defs
    assert part_board(records, boom_def, "day", own=book.parts_of).counts == {"起立": [2], "伏せ": [0], "格納": [0], "点検中": [0], UNSAID: [1]}
    # 第一 has no hatch: not 記録なし, not counted; the side ramp is only its.
    assert part_board(records, hatch, "day", own=book.parts_of).counts[UNSAID] == [2]
    assert part_board(records, side, "day", own=book.parts_of).counts == {"開": [0], "閉": [0], UNSAID: [1]}
    lacks = {r.record.id: r.lacks for r in now_table(records, defs, own=book.parts_of)}
    assert lacks == {"a": {"hatch1"}, "b": {"side"}, "c": {"side"}}
    # A value said of a part it does not have any more is still counted.
    said = [replace(records[0], parts=(PartValue("hatch1", "ハッチ 1", "開"),))]
    assert part_board(said, hatch, "day", own=book.parts_of).counts["開"] == [1] and not now_table(said, [hatch], own=book.parts_of)[0].lacks


def test_what_a_thing_says_is_read_by_its_own_part():
    """The rail of the individual is longer, with a 定位置 the class's does not have: its position is said by them."""
    rail = {"id": "gantry", "name": "門型クレーン", "shape": "rail", "at": [10, 20, 90, 20], "length": 200}
    defs = plan_of({"parts": [rail]}).recorded()
    mine = plan_of({"parts": [{**rail, "length": 300, "stops": [["格納位置", 10]]}]}).recorded()
    at = lambda x: PartValue("gantry", "門型クレーン", pos=float(x))  # noqa: E731
    records = [obs(id=f"{k}{i}", object_id=k, object_name=k, image_time=day(i), parts=(at(x),)) for k in "AB" for i, x in ((1, 50), (2, 10))]
    own = lambda o: mine if o.object_name == "A" else defs  # noqa: E731
    assert {c.record.object_name: (c.what, c.defined.length_m) for c in part_changes(records, defs, own=own)} == {
        "A": ("位置 50%（150 m）→格納位置（10%）", 300), "B": ("位置 50%（100 m）→10%（20 m）", 200)}
    rows = {r.name: r for r in now_table(records, defs, own=own)}
    assert rows["A"].parts["gantry"].length_m == 300 and "格納位置" in rows["A"].changes["gantry"]
    assert part_changes(records, defs)[0].defined.length_m == 200


def test_a_class_without_a_plan_is_listed_when_one_of_its_individuals_has_one():
    taxa = classes()
    assert classes_with_parts(taxa) == [CRANE_SHIP]
    find(taxa, CRANE_SHIP).plan = None
    assert classes_with_parts(taxa) == [CRANE_SHIP]
    assert classes_with_parts(update_member(taxa, CRANE_SHIP, "第一", plan=Plan())) == []


def test_a_store_that_keeps_names_only_says_the_plan_is_not_saved(tmp_path):
    fake = FakeEsri()
    fake.add_layer(CLASSES, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "MEMBERS", "SPECS", "PART_PLAN", "SORT_ORDER")}, ""))
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"),
                        EsriTaxonomyStore(taxonomy_table_of(CLASSES, [], "t"), EsriClient(fake), "分類"), ObservationVocabulary(),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.reload()
    assert b.set_taxonomy([{"name": "船舶", "members": ["第一"]}])
    b.update_member(["船舶"], "第一", plan=plan_of(OWN))
    assert "平面図などは未保存" in said[-1] and b.plan_lacking(member=True) == "分類に個体の表"
    db.close()
