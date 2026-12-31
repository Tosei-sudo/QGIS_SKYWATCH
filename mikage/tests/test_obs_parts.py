"""
可動部 (作り直し 2026-12-01: tsudo 「対象の分類の平面図があって、可動部が選べて、そこがどういう状態かを記録できる」
「地図上に表示できる必要はない」「角度の記録だけじゃなく、例えばドアの開閉とか」; 平面図は 「プラグインで描く」;
継続 「フォームのときだけ引き継ぐ」, データ 「子テーブル（1 可動部 1 行）」). A class has a plan (its outline and its
parts' shapes; the nearest class's above when it has none); a record keeps a state, an angle (a turning part's, from
the thing's front) and a number of each part; a shared store keeps them in TBL_OBS_PART (one row a part, no shape),
the local one in a column of its own.
"""
import json
from dataclasses import asdict, replace
from datetime import datetime, timezone

import pytest

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs, _counted
from mikage.core.obs.flows import carried_into
from mikage.core.obs.model import Observation, observation_store_of
from mikage.core.obs.offline_stores import record_of
from mikage.core.obs.parts import (
    DEFAULT_STATE_COLORS, OTHER_STATE_COLOR, STATE_COLORS, TEMPLATES, PartDef, PartValue, angle_text, change_text, changed,
    copied_part, default_part_id, definitions_at, kept_parts, match, numbered_name, plan_at, plan_json, plan_of, read_angle,
    same_state, state_sets, template_of, value_of, value_text, values_json, values_of, values_text,
)
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore, PartsError
from mikage.core.obs.taxonomy import Taxon, find, normalize, taxa_from_json, taxonomy_of
from mikage.core.offline import Pending
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.obs_classes import vocabulary_with

OBS_URL = "https://x/FeatureServer/0"
PARTS_URL = "https://x/FeatureServer/7"
CRANE_SHIP = ["船舶", "クレーン船"]
BIG = [*CRANE_SHIP, "大型クレーン船"]
BOOM = {"id": "boom", "name": "ブーム", "states": ["起立", "伏せ", "格納"], "shape": "turn", "at": [220, 50, 70],
        "value": {"name": "仰角", "unit": "°"}}
HATCH = {"id": "hatch1", "name": "ハッチ 1", "states": "開、閉、半開", "shape": "rect", "at": [60, 20, 50, 60]}
HOUSE = {"id": "house", "name": "居住区", "shape": "rect", "at": [10, 20, 40, 60]}
PLAN = {"outline": [list(p) for p in TEMPLATES["ship"][1]], "parts": [BOOM, HATCH, HOUSE]}


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


def obs(**o) -> Observation:
    base = dict(id="o1", image_id="d1", image_name="d1.tif", image_time=day(1), object_id="A", object_name="K1", kind="船舶 > クレーン船",
                activity="", present=True, note="", lon=139.7, lat=35.6, created_at=day(20), updated_at=day(20), deleted_at=None)
    base.update(o)
    return Observation(**base)


def classes():
    return normalize([Taxon(["船舶"]), Taxon(CRANE_SHIP, plan=plan_of(PLAN)), Taxon(BIG), Taxon(["車両"])])


# ---- the plan --------------------------------------------------------------------------------------------------


class TestPlan:
    def test_a_plan_as_written_and_back(self):
        problems: list[str] = []
        plan = plan_of(json.dumps(PLAN, ensure_ascii=False), problems)
        assert problems == []
        boom, hatch, house = plan.parts
        assert boom == PartDef("ブーム", "boom", ("起立", "伏せ", "格納"), (), "turn", (220.0, 50.0, 70.0), 0.0, "仰角", "°")
        assert hatch.states == ("開", "閉", "半開") and hatch.shape == "rect" and hatch.at == (60.0, 20.0, 50.0, 60.0)
        assert len(plan.outline) == len(TEMPLATES["ship"][1])
        assert plan_of(plan_json(plan)) == plan
        assert [p.name for p in plan.recorded()] == ["ブーム", "ハッチ 1"]
        assert boom.summary() == "起立・伏せ・格納／角度／仰角（°）" and house.summary() == "目印（記録しない）"
        assert boom.turns and boom.records() and not house.records()

    def test_colours_shapes_and_problems(self):
        hatch = plan_of(PLAN).parts[1]
        # Well-known states have their own colour (開 green, 閉 grey…); others the default of their place.
        assert hatch.color_of("開") == STATE_COLORS["開"] and hatch.color_of("閉") == STATE_COLORS["閉"]
        odd = PartDef("x", "x", ("甲", "乙"))
        assert [odd.color_of(s) for s in odd.states] == list(DEFAULT_STATE_COLORS[:2]) and odd.color_of("丙") == OTHER_STATE_COLOR
        assert plan_of({"parts": [{"name": "a", "colors": ["#000000"], "states": ["開"]}]}).parts[0].color_of("開") == "#000000"
        problems: list[str] = []
        plan = plan_of({"parts": [{"states": ["x"]}, {"name": "a", "shape": "star"}, {"name": "a"}, {"name": "b", "at": [1, 2]}]}, problems)
        assert [p.name for p in plan.parts] == ["a", "b"] and plan.parts[0].shape == "rect" and plan.parts[1].at == ()
        assert problems == ["plan.parts[0] は name のある可動部で指定", "plan.parts[1].shape は rect・circle・turn・rail のどれか"]
        plan_of("{", problems)
        assert problems[-1] == "plan は平面図（JSON）で指定"
        # A list: parts without an outline (written by hand); ids made from their names.
        listed = plan_of([{"name": "ランプ", "states": ["上げ", "下げ"]}])
        assert listed.outline == () and listed.parts[0].id == default_part_id("ランプ")
        assert plan_of(None) is None and plan_of({"outline": [[0, 0], [1, 1]]}) is None

    def test_parts_not_placed_are_laid_out_under_the_outline(self):
        plan = plan_of({"outline": [[0, 0], [100, 0], [100, 40], [0, 40]],
                        "parts": [{"name": "a"}, {"name": "b", "shape": "circle"}, {"name": "c", "shape": "turn"}]})
        laid = plan.laid_out()
        assert all(p.placed() for p in laid.parts)
        assert all(p.box()[1] >= 40 for p in laid.parts)
        x0, y0, x1, y1 = plan.bounds()
        assert (x0, y0) == (0, 0) and y1 > 40

    def test_geometry_of_a_turning_part(self):
        boom = plan_of(PLAN).parts[0]
        # Its front to the right: 0° the front, 90° the thing's right (down on the plan).
        assert boom.tip(0) == (290.0, 50.0)
        x, y = boom.tip(90)
        assert abs(x - 220) < 1e-9 and abs(y - 120) < 1e-9
        assert boom.box() == (150.0, -20.0, 290.0, 120.0)

    def test_the_nearest_plan_is_the_one_used(self):
        taxa = classes()
        plan, at = plan_at(taxa, BIG)
        assert at == CRANE_SHIP and plan == find(taxa, CRANE_SHIP).plan
        assert [p.name for p in definitions_at(taxa, BIG)] == ["ブーム", "ハッチ 1", "居住区"]
        assert plan_at(taxa, ["車両"]) == (None, []) and definitions_at(taxa, ["船舶"]) == []
        # A class's own plan made from the one above keeps the parts' ids.
        own = replace(plan, parts=(*plan.parts, copied_part(plan.parts[1], [p.name for p in plan.parts])))
        taxa = normalize([*taxa[:2], Taxon(BIG, plan=own), *taxa[3:]])
        assert plan_at(taxa, BIG) == (own, BIG)
        assert [p.name for p in own.parts] == ["ブーム", "ハッチ 1", "居住区", "ハッチ 2"]
        assert own.parts[3].id != own.parts[1].id and own.parts[3].states == own.parts[1].states
        assert own.parts[3].at[0] > own.parts[1].at[0]

    def test_names_of_copies_and_state_sets(self):
        assert numbered_name("ハッチ", []) == "ハッチ 2"
        assert numbered_name("ハッチ 1", ["ハッチ 2"]) == "ハッチ 3"
        sets = state_sets(classes())
        assert sets[0] == ("開閉", ("開", "閉", "半開"))
        # One made once is offered again (and the usual ones once).
        taxa = normalize([Taxon(["a"], plan=plan_of({"parts": [{"name": "扉", "states": ["全開", "閉"]}]}))])
        assert state_sets(taxa)[-1] == ("全開・閉", ("全開", "閉"))
        assert template_of(["船舶", "x"]) == "ship" and template_of(["航空機"]) == "aircraft" and template_of(["建物"]) == "building"

    def test_the_classification_keeps_its_plan(self):
        taxa = classes()
        again = taxa_from_json(json.loads(json.dumps([t.to_json() for t in taxa], ensure_ascii=False)))
        assert find(again, CRANE_SHIP).plan == find(taxa, CRANE_SHIP).plan
        problems: list[str] = []
        tree = taxonomy_of([{"name": "船舶", "children": [{"name": "クレーン船", "plan": PLAN}]}], problems)
        assert problems == [] and find(tree, CRANE_SHIP).plan.parts[0].name == "ブーム"

    def test_a_local_classification_keeps_its_plan(self, tmp_path):
        db = open_local(str(tmp_path / "o.gpkg"))
        store = LocalTaxonomyStore(db, "ローカル")
        store.save(classes())
        assert find(store.load(), CRANE_SHIP).plan == find(classes(), CRANE_SHIP).plan
        db.close()

    def test_a_shared_classification_keeps_its_plan_in_part_plan(self):
        from mikage.core.obs.stores import _row_of_taxon, _taxon_of_row
        from mikage.core.obs.taxonomy import DEFAULT_TAXONOMY_FIELDS

        assert DEFAULT_TAXONOMY_FIELDS["plan"] == "PART_PLAN"
        t = find(classes(), CRANE_SHIP)
        row = _row_of_taxon(t, 0, dict(DEFAULT_TAXONOMY_FIELDS))
        assert json.loads(row["PART_PLAN"])["parts"][0]["shape"] == "turn"
        assert _taxon_of_row(row, dict(DEFAULT_TAXONOMY_FIELDS)).plan == t.plan


# ---- what a record says ----------------------------------------------------------------------------------------


class TestValues:
    def test_a_value_as_kept_and_back(self):
        v = value_of({"id": "boom", "name": "ブーム", "state": "起立", "angle": 400, "value": "60"})
        assert v == PartValue("boom", "ブーム", "起立", 40.0, 60.0)
        assert values_of(values_json([v])) == (v,)
        # As a dataclass makes it (a draft, a record kept while offline).
        assert value_of(asdict(v)) == v
        assert value_of({"name": "ブーム"}) is None and values_of("not json") == ()

    def test_a_record_keeps_its_parts_in_one_order(self):
        a = PartValue("h", "ハッチ 1", "開")
        b = PartValue("boom", "ブーム", "起立")
        o = obs(parts=[b, asdict(a)])
        assert o.parts == (a, b)  # by name
        assert Observation(**asdict(o)) == o

    def test_angles(self):
        assert [angle_text(a) for a in (0, 30, 180, 315, 359.6)] == ["前", "右 30°", "後ろ", "左 45°", "前"]
        assert angle_text(30, "船首") == "船首から右 30°" and angle_text(0, "船首") == "船首方向" and angle_text(180, "機首") == "機尾方向"
        assert [read_angle(t) for t in ("30", "右 30°", "左45", "前", "後ろ", "船首から左 90", "-30", "")] == [
            30.0, 30.0, 315.0, 0.0, 180.0, 270.0, 330.0, None]
        with pytest.raises(ValueError):
            read_angle("北")

    def test_texts(self):
        boom = plan_of(PLAN).parts[0]
        v = PartValue("boom", "ブーム", "起立", 30.0, 60.0)
        assert value_text(v, boom) == "ブーム 起立・右 30°・仰角 60°"
        assert value_text(v, boom, with_name=False) == "起立・右 30°・仰角 60°"
        assert values_text([v, PartValue("h", "ハッチ 1", "開")], [boom]) == "ブーム 起立・右 30°・仰角 60°／ハッチ 1 開"

    def test_matching_changes_and_sameness(self):
        defs = plan_of(PLAN).parts
        by_name = PartValue("", "ブーム", "起立")
        assert match([by_name], defs) == {"boom": by_name}
        a, b = PartValue("boom", "ブーム", "伏せ", 0.0), PartValue("boom", "ブーム", "起立", 90.0)
        assert changed(b, a) and change_text(a, b) == "伏せ→起立・角度 前→右 90°"
        # Only what both say: a part not said then (or now) is not a change; a turn under 30° is not one.
        assert not changed(b, PartValue("boom", "ブーム", "", None, 3.0)) and not changed(None, a) and not changed(a, None)
        assert not changed(replace(a, angle=20.0), a) and change_text(a, replace(a, value=5.0)) == ""
        assert changed(replace(a, value=6.0), replace(a, value=5.0))
        assert same_state(a, replace(a, angle=20.0)) and not same_state(a, replace(a, angle=45.0)) and not same_state(a, b)

    def test_none_on_a_gone_record_nor_on_several_things(self):
        v = (PartValue("hatch1", "ハッチ 1", "開"),)
        assert kept_parts(v, True, None) == v
        assert kept_parts(v, False, None) == () and kept_parts(v, True, 3) == ()
        assert _counted([obs(parts=v, present=False)])[0].parts == ()
        assert _counted([obs(parts=v, quantity=2)])[0].parts == ()

    def test_a_thing_carried_over_from_the_list_keeps_them_but_not_when_gone(self):
        # tsudo 2026-12-17 (card): 「可動部も行の継続で引き継ぐ」 (before: only the form's 継続, 2026-12-01).
        img = ObservedImage("d2", "d2.tif", day(2), [139.6, 35.5, 139.8, 35.7], "L1")
        v = (PartValue("hatch1", "ハッチ 1", "開"),)
        assert carried_into(obs(parts=v), img).parts == v
        assert carried_into(obs(parts=v), img, present=False).parts == () and carried_into(obs(parts=v), img, unseen="雲").parts == ()

    def test_a_record_waiting_offline_keeps_them(self):
        o = obs(parts=(PartValue("boom", "ブーム", "起立", 30.0, 40.0),))
        p = Pending("record", "共有", o.id, "save", json.loads(json.dumps({"record": asdict(o)})))
        assert record_of(p) == o


# ---- the form --------------------------------------------------------------------------------------------------


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), vocabulary_with("船舶 > クレーン船 > 大型クレーン船"),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.said = said
    b.reload()
    assert b.set_taxonomy(classes())
    b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.6, 35.5, 139.8, 35.7], "L1")], "L1")
    yield b
    db.close()


def said(*values: PartValue) -> str:
    return values_json(values)


class TestForm:
    def test_a_record_keeps_what_the_form_says(self, book):
        assert book.keeps_parts()
        assert book.plan_for("船舶 > クレーン船 > 大型クレーン船") == find(classes(), CRANE_SHIP).plan
        # The parts recorded (居住区, a 目印, left out).
        assert [p.name for p in book.parts_for("船舶 > クレーン船 > 大型クレーン船")] == ["ブーム", "ハッチ 1"]
        assert book.parts_for("車両") == [] and book.plan_for("") is None
        boom = PartValue("boom", "ブーム", "起立", 30.0, 60.0)
        rec = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(boom)))
        assert rec.parts == (boom,)
        book.reload()
        assert book.record(rec.id).parts == (boom,)

    def test_a_change_without_parts_said_keeps_the_records(self, book):
        hatch = PartValue("hatch1", "ハッチ 1", "開")
        rec = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(hatch)))
        again = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", note="x"), editing=rec)
        assert again.parts == (hatch,)
        cleared = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts="[]"), editing=again)
        assert cleared.parts == ()

    def test_values_of_parts_the_plan_no_longer_has_are_kept(self, book):
        old = PartValue("door", "舷側ドア", "開")
        rec = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(old, PartValue("hatch1", "ハッチ 1", "開"))))
        again = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(PartValue("hatch1", "ハッチ 1", "閉"))),
                            editing=rec)
        assert {p.name: p.state for p in again.parts} == {"舷側ドア": "開", "ハッチ 1": "閉"}

    def test_a_gone_record_and_several_things_have_none(self, book):
        hatch = PartValue("hatch1", "ハッチ 1", "開")
        assert book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(hatch)), present=False).parts == ()
        assert book.submit(139.7, 35.6, FormValues(object="K2", kind="船舶 > クレーン船", quantity="3", parts=said(hatch))).parts == ()

    def test_a_thing_carried_over_from_the_form_has_what_the_form_says(self, book):
        hatch = PartValue("hatch1", "ハッチ 1", "開")
        rec = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(hatch)))
        book.set_open_images([ObservedImage("d2", "d2.tif", day(2), [139.6, 35.5, 139.8, 35.7], "L2")], "L2")
        carried = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(hatch)), source=rec)
        assert carried.object_id == rec.object_id and carried.parts == (hatch,)

    def test_the_plan_is_changed_with_the_class(self, book):
        plan = plan_of({"parts": [HATCH]})
        assert book.update_class(BIG, plan=plan) == BIG
        assert book.plan_for("船舶 > クレーン船 > 大型クレーン船") == plan
        assert book.update_class(BIG, plan=None) == BIG
        assert book.plan_for("船舶 > クレーン船 > 大型クレーン船") == find(classes(), CRANE_SHIP).plan
        with pytest.raises(ValueError):
            book.update_class(BIG, parts=[])


# ---- the shared store (TBL_OBS_PART) ---------------------------------------------------------------------------


def obs_layer(fake):
    names = ["OBS_ID", "IMAGE_ID", "OBJECT_ID", "OBJECT_NAME", "KIND", "PRESENT", "CREATED_AT", "UPDATED_AT", "DELETED_AT"]
    types = {n: "esriFieldTypeDate" if n.endswith("_AT") else "esriFieldTypeSmallInteger" if n == "PRESENT" else "esriFieldTypeString"
             for n in names}
    return fake.add_layer(OBS_URL, FakeLayer(types))


def parts_layer(fake, geometry=""):
    types = {"OBS_ID": "esriFieldTypeString", "PART_ID": "esriFieldTypeString", "PART_NAME": "esriFieldTypeString",
             "PART_STATE": "esriFieldTypeString", "PART_ANGLE": "esriFieldTypeDouble", "PART_VALUE": "esriFieldTypeDouble",
             "PART_POS": "esriFieldTypeDouble"}
    return fake.add_layer(PARTS_URL, FakeLayer(types, geometry))


def store_of(fake, parts=True):
    problems: list[str] = []
    config = observation_store_of({"url": OBS_URL, **({"parts": PARTS_URL} if parts else {})}, problems, 0)
    assert problems == []
    return EsriObservationStore(config, EsriClient(fake))


def rows(layer):
    return sorted(([r["attributes"]["OBS_ID"], r["attributes"]["PART_NAME"], r["attributes"].get("PART_STATE"),
                    r["attributes"].get("PART_ANGLE")] for r in layer.rows), key=lambda r: (r[0], r[1]))


class TestSharedStore:
    def test_settings(self):
        problems: list[str] = []
        config = observation_store_of({"url": OBS_URL, "parts": {"url": PARTS_URL, "fields": {"state": "STATE"}}}, problems, 0)
        assert problems == [] and config.parts.url == PARTS_URL and config.parts.fields["state"] == "STATE"
        assert config.parts.fields["recordId"] == "OBS_ID" and config.parts.fields["angle"] == "PART_ANGLE"
        observation_store_of({"url": OBS_URL, "parts": OBS_URL}, problems, 0)
        assert problems == ["observationStores[0].parts は観測記録とは別のレイヤーで指定"]

    def test_parts_are_rows_of_their_own_without_a_shape(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store = store_of(fake)
        assert store.keeps_parts()
        boom = PartValue("boom", "ブーム", "起立", 90.0, 60.0)
        hatch = PartValue("hatch1", "ハッチ 1", "開")
        store.expect_new(["r1"])
        store.save([obs(id="r1", parts=(boom, hatch)), obs(id="r2", object_id="B")])
        assert rows(layer) == [["r1", "ハッチ 1", "開", None], ["r1", "ブーム", "起立", 90.0]]
        assert all(r.get("geometry") is None for r in layer.rows)
        read = {o.id: o.parts for o in store_of(fake).load()}
        assert read == {"r1": (hatch, boom), "r2": ()}

    def test_a_change_updates_adds_and_removes_rows(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store = store_of(fake)
        store.save([obs(id="r1", parts=(PartValue("boom", "ブーム", "起立", 90.0), PartValue("hatch1", "ハッチ 1", "開")))])
        first = {r["attributes"]["PART_NAME"]: r["attributes"]["OBJECTID"] for r in layer.rows}
        # Read by someone else, then changed: the boom laid down (its angle not seen), the hatch not seen, a door added.
        other = store_of(fake)
        rec = other.load()[0]
        now = (PartValue("boom", "ブーム", "伏せ"), PartValue("door", "舷側ドア", "閉"))
        other.save([replace(rec, updated_at=day(21), parts=now)])
        assert rows(layer) == [["r1", "ブーム", "伏せ", None], ["r1", "舷側ドア", "閉", None]]
        assert first["ブーム"] in {r["attributes"]["OBJECTID"] for r in layer.rows}
        # Saved again unchanged: nothing sent to the table of parts.
        asked = len(fake.asked)
        other.save([replace(rec, updated_at=day(22), parts=now)])
        assert [u for u, _ in fake.asked[asked:] if u.startswith(PARTS_URL)] == []

    def test_a_layer_with_shapes_is_given_none(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake, geometry="esriGeometryPolyline")
        store_of(fake).save([obs(id="r1", parts=(PartValue("boom", "ブーム", "起立", 45.0),))])
        assert layer.rows[0].get("geometry") is None and layer.rows[0]["attributes"]["PART_ANGLE"] == 45.0
        assert store_of(fake).load()[0].parts == (PartValue("boom", "ブーム", "起立", 45.0),)

    def test_without_the_table_no_parts_are_kept(self):
        fake = FakeEsri()
        obs_layer(fake)
        store = store_of(fake, parts=False)
        assert not store.keeps_parts()
        assert store.as_kept([obs(parts=(PartValue("hatch1", "ハッチ 1", "開"),))])[0].parts == ()

    def test_a_table_that_cannot_be_read_leaves_the_rows_alone(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store_of(fake).save([obs(id="r1", parts=(PartValue("hatch1", "ハッチ 1", "開"),))])
        broken = store_of(fake)
        del fake.layers[PARTS_URL]
        rec = broken.load()[0]
        assert rec.parts == () and broken.parts_problem
        fake.add_layer(PARTS_URL, layer)
        broken.save([replace(rec, note="x", updated_at=day(21))])
        assert rows(layer) == [["r1", "ハッチ 1", "開", None]]

    def test_parts_refused_say_so_and_the_records_are_saved(self):
        fake = FakeEsri()
        obs_layer(fake)
        parts_layer(fake)
        store = store_of(fake)
        store.save([obs(id="r1")])
        original = fake._apply

        def refuse(layer, form):
            if layer is fake.layers[PARTS_URL]:
                return {"addResults": [{"success": False, "error": {"description": "だめ"}} for _ in json.loads(form.get("adds") or "[]")],
                        "updateResults": [], "deleteResults": []}
            return original(layer, form)

        fake._apply = refuse
        with pytest.raises(PartsError) as raised:
            store.save([obs(id="r1", updated_at=day(21), parts=(PartValue("hatch1", "ハッチ 1", "開"),))])
        assert "記録は保存" in str(raised.value) and "r1" in store.last_saved

    def test_a_book_lists_the_record_and_says_the_parts_were_not_saved(self, tmp_path):
        fake = FakeEsri()
        obs_layer(fake)
        parts_layer(fake)
        db = open_local(str(tmp_path / "o.gpkg"))
        told: list[str] = []
        b = ObservationBook(store_of(fake), LocalAreaStore(db, "x"), LocalTaxonomyStore(db, "x"), vocabulary_with("船舶 > クレーン船 > 大型クレーン船"),
                            observer=lambda: "田中", prefs=Prefs(), say=told.append)
        b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.6, 35.5, 139.8, 35.7], "L1")], "L1")
        b.reload()
        del fake.layers[PARTS_URL]
        rec = b.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(PartValue("hatch1", "ハッチ 1", "開"))))
        assert rec is not None and b.record(rec.id) is not None
        assert "可動部" in told[-1] and "記録は保存" in told[-1]
        db.close()

    def test_a_record_removed_for_good_takes_its_parts(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        settings = {"url": OBS_URL, "parts": PARTS_URL, "softDelete": False}
        store = EsriObservationStore(observation_store_of(settings, [], 0), EsriClient(fake))
        rec = obs(id="r1", parts=(PartValue("hatch1", "ハッチ 1", "開"),))
        store.save([rec, obs(id="r2", parts=(PartValue("hatch1", "ハッチ 1", "閉"),))])
        again = EsriObservationStore(observation_store_of(settings, [], 0), EsriClient(fake))
        again.load()
        again.remove([rec])
        assert rows(layer) == [["r2", "ハッチ 1", "閉", None]]

    def test_the_same_part_twice_is_read_once_and_tidied(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store_of(fake).save([obs(id="r1")])
        layer.add({"OBS_ID": "r1", "PART_ID": "hatch1", "PART_NAME": "ハッチ 1", "PART_STATE": "閉"})
        layer.add({"OBS_ID": "r1", "PART_ID": "hatch1", "PART_NAME": "ハッチ 1", "PART_STATE": "開"})
        store = store_of(fake)
        rec = store.load()[0]
        assert rec.parts == (PartValue("hatch1", "ハッチ 1", "開"),)
        store.save([replace(rec, updated_at=day(21))])
        assert rows(layer) == [["r1", "ハッチ 1", "開", None]]


# ---- the local store -------------------------------------------------------------------------------------------


def test_the_local_store_keeps_them(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    store = LocalObservationStore(db)
    v = (PartValue("boom", "ブーム", "起立", 45.0, 60.0),)
    store.save([obs(parts=v), obs(id="o2")])
    assert {o.id: o.parts for o in store.load()} == {"o1": v, "o2": ()}
    db.close()


# ---- what goes out ---------------------------------------------------------------------------------------------


def test_the_csv_has_a_column_a_part_and_value_said():
    from mikage.core.obs.api import record_out
    from mikage.core.obs.csv import observations_csv

    a = obs(id="r1", parts=(PartValue("boom", "ブーム", "起立", 45.0, 60.0), PartValue("hatch1", "ハッチ 1", "開")))
    b = obs(id="r2", object_id="B", parts=(PartValue("boom", "ブーム", "伏せ"),))
    head, *lines = observations_csv([a, b, obs(id="r3", object_id="C")]).lstrip("﻿").strip().split("\r\n")
    assert head.split(",")[-4:] == ["ハッチ 1.状態", "ブーム.状態", "ブーム.角度（度）", "ブーム.数値"]
    assert [r.split(",")[-4:] for r in lines] == [["開", "起立", "45.0", "60.0"], ["", "伏せ", "", ""], ["", "", "", ""]]
    assert record_out(a)["parts"][1] == {"id": "boom", "name": "ブーム", "state": "起立", "angle": 45.0, "value": 60.0}


def test_the_export_has_them_as_a_list_in_json_and_a_line_in_csv():
    from mikage.core.obs.export import ExportColumn, ExportContext, ExportFilter, ExportFormat, items_of, render, settings_for

    records = [obs(id="r1", parts=(PartValue("boom", "ブーム", "起立", 45.0),)), obs(id="r2", object_id="B")]
    data = json.loads(render(items_of(records), ExportContext(settings_for(None).format("標準（JSON）"), ExportFilter(), 0)).text)
    assert list(data[0])[-8:] == ["PARTS", "READ_KIND", "REVIEW_STATE", "KIND_CANDIDATES", "CANDIDATE_STATE", "ABSENCE", "SECURITY_LEVEL", "SECURITY_CATEGORY"]
    assert data[0]["PARTS"] == [{"id": "boom", "name": "ブーム", "state": "起立", "angle": 45.0}] and data[1]["PARTS"] == []
    own = ExportFormat("自分の", "csv", [ExportColumn("OBS_ID", "id"), ExportColumn("PARTS", "parts")])
    text = render(items_of(records), ExportContext(own, ExportFilter(), 0)).text
    assert text.splitlines()[1:] == ["r1,ブーム 起立・右 45°", "r2,"]


# ---- many at once ----------------------------------------------------------------------------------------------


class TestMany:
    def test_bulk_edit_sets_a_state_and_keeps_the_rest(self, book):
        from mikage.core.obs.parts import with_states

        boom = PartValue("boom", "ブーム", "起立", 45.0)
        a = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(boom)))
        b = book.submit(139.71, 35.6, FormValues(object="K2", kind="船舶 > クレーン船"))
        gone = book.submit(139.72, 35.6, FormValues(object="K3", kind="船舶 > クレーン船"), present=False)
        car = book.submit(139.73, 35.6, FormValues(object="V1", kind="車両"))
        out = book.update_many([a.id, b.id, gone.id, car.id], parts={"boom": "伏せ"})
        assert len(out.saved) == 2 and out.partless == 2
        assert book.record(a.id).parts == (replace(boom, state="伏せ"),)
        assert book.record(b.id).parts == (PartValue("boom", "ブーム", "伏せ"),)
        assert "可動部を変更しなかった 2 件" in out.text()
        book.update_many([a.id, b.id], parts={"boom": ""})
        assert book.record(a.id).parts == (replace(boom, state=""),) and book.record(b.id).parts == ()
        book.update_many([a.id], quantity=3)
        assert book.record(a.id).parts == ()
        assert with_states((), [], {"boom": "x"}) == ()

    def test_the_csv_written_is_read_back_by_the_import(self, book):
        from mikage.core.obs import record_import as ri
        from mikage.core.obs.csv import observations_csv
        from mikage.core.obs.record_import import SourceRow

        boom = PartValue("boom", "ブーム", "起立", 45.0, 60.0)
        rec = book.submit(139.7, 35.6, FormValues(object="K1", kind="船舶 > クレーン船", parts=said(boom, PartValue("hatch1", "ハッチ 1", "開"))))
        text = observations_csv([book.record(rec.id)]).lstrip("﻿")
        head, line = text.strip().split("\r\n")
        columns = head.split(",")
        values = dict(zip(columns, line.split(",")))
        mapping = ri.guess_mapping(columns)
        assert mapping["parts"] == ri.PART_COLUMNS
        new = dict(values, **{"観測ID": "", "画像ID": "d2", "ブーム.状態": "伏せ", "ブーム.角度（度）": "左 90"})
        [p] = ri.plan([SourceRow(1, new)], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.action == ri.ERROR and "ブームの角度が数以外" in p.reason
        new["ブーム.角度（度）"] = "-90"
        [p] = ri.plan([SourceRow(1, new)], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.action == ri.NEW and p.warnings == []
        assert {v.name: (v.state, v.angle, v.value) for v in p.record.parts} == {"ブーム": ("伏せ", 270.0, 60.0), "ハッチ 1": ("開", None, None)}
        changed_row = dict(values, **{"ブーム.状態": "格納", "ブーム.角度（度）": "", "ブーム.数値": "", "ハッチ 1.状態": ""})
        [p] = ri.plan([SourceRow(1, changed_row)], mapping, book.records, taxonomy=book.kept_taxonomy(), update_existing=True)
        assert p.action == ri.UPDATE and p.record.parts == (PartValue("boom", "ブーム", "格納"),)
        assert p.changes["parts"] == ("ハッチ 1 開／ブーム 起立・右 45°・仰角 60°", "ブーム 格納")
        ri.apply(book, [p])
        assert book.record(rec.id).parts == (PartValue("boom", "ブーム", "格納"),)
        [p] = ri.plan([SourceRow(1, changed_row)], mapping, book.records, taxonomy=book.kept_taxonomy(), update_existing=True)
        assert p.action == ri.SAME

    def test_the_import_reads_json_and_says_what_it_leaves_out(self, book):
        from mikage.core.obs import record_import as ri
        from mikage.core.obs.record_import import SourceRow

        mapping = ri.guess_mapping(["画像ID", "種別", "経度", "緯度", "PARTS", "有無", "数量"])
        assert mapping["parts"] == "PARTS"
        row = {"画像ID": "d1", "種別": "船舶 > クレーン船", "経度": "139.7", "緯度": "35.6", "有無": "あり", "数量": "",
               "PARTS": json.dumps([{"name": "ブーム", "state": "跳ね上げ", "angle": 10}, {"name": "ハッチ 1", "angle": 5},
                                    {"name": "アーム", "state": "上"}, {"name": "居住区", "state": "x"}], ensure_ascii=False)}
        [p] = ri.plan([SourceRow(1, row)], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.record.parts == (PartValue("boom", "ブーム", "跳ね上げ", 10.0),)
        assert p.warnings == ["ブームの状態「跳ね上げ」は分類の状態（起立・伏せ・格納）になし", "ハッチ 1は回転部品以外（角度は取り込み対象外）",
                              "可動部「アーム」は種別の分類になし（取り込まない）", "可動部「居住区」は種別の分類になし（取り込まない）"]
        [p] = ri.plan([SourceRow(1, dict(row, 有無="なし"))], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.record.parts == () and "消失・数量 2 以上の記録には可動部を付与しない" in p.warnings
        [p] = ri.plan([SourceRow(1, dict(row, PARTS="[{"))], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.action == ri.ERROR and "可動部が JSON の配列以外" in p.reason


def test_the_setup_check_asks_for_the_parts_table():
    from mikage.core.health import targets

    rest = "https://x/arcgis/rest/services/MIKAGE/FeatureServer"
    config = observation_store_of({"url": f"{rest}/0", "parts": f"{rest}/48"}, [], 0)
    [t] = [t for t in targets(config) if t.url == f"{rest}/48"]
    assert t.written and t.fields["recordId"] == ["OBS_ID"] and t.fields["angle"] == ["PART_ANGLE"]


# ---- 通報 ------------------------------------------------------------------------------------------------------


class TestAlerts:
    """通報の条件: a part's state, that it changed since the thing's earlier record (開になった), that it turned."""

    @staticmethod
    def settings():
        from mikage.core.obs.alerts import alert_settings_of

        return alert_settings_of({"rules": "https://x/FeatureServer/10", "minConfidence": "", "score": False,
                                  "formats": [{"name": "速報", "delimiter": "|", "fields": ["objectName", "partsMet", "parts"]}]}, [])

    @staticmethod
    def flow():
        """A crane ship: 伏せ 前 (day 1), not said (day 2), 起立 右 90° (day 3), 起立 右 150° (day 4); another 起立 from the start."""
        boom = lambda state="", a=None: (PartValue("boom", "ブーム", state, a),) if state or a is not None else ()  # noqa: E731
        return [
            obs(id="a1", object_id="A", image_time=day(1), created_at=day(1), parts=boom("伏せ", 0.0)),
            obs(id="a2", object_id="A", image_time=day(2), created_at=day(2)),
            obs(id="a3", object_id="A", image_time=day(3), created_at=day(3), parts=boom("起立", 90.0)),
            obs(id="a4", object_id="A", image_time=day(4), created_at=day(4), parts=boom("起立", 150.0)),
            obs(id="b1", object_id="B", image_time=day(3), created_at=day(3), parts=boom("起立", 90.0)),
        ]

    def picked(self, rule_rows, records, earlier=()):
        from mikage.core.obs.alerts import DEFAULT_RULE_FIELDS, rules_of_rows, select

        rules = rules_of_rows([{"KIND": "船舶", **r} for r in rule_rows], dict(DEFAULT_RULE_FIELDS))
        return {i.record.id: i.parts_met for i in select(records, self.settings(), rules, (), (), earlier=earlier)}

    def test_a_state_a_change_and_a_turn(self):
        records = self.flow()
        assert self.picked([{"PART_NAME": "ブーム", "PART_STATES": "起立"}], records) == {
            "a3": ["ブーム 起立・右 90°"], "a4": ["ブーム 起立・右 150°"], "b1": ["ブーム 起立・右 90°"]}
        assert self.picked([{"PART_NAME": "ブーム", "PART_STATES": "起立", "PART_CHANGE": 1}], records) == {"a3": ["ブーム 伏せ→起立"]}
        assert self.picked([{"PART_CHANGE": "はい"}], records) == {"a3": ["ブーム 伏せ→起立"]}
        assert self.picked([{"PART_NAME": "ブーム", "PART_TURN_DEG": 45}], records) == {
            "a3": ["ブーム 角度 前→右 90°"], "a4": ["ブーム 角度 右 90°→右 150°"]}
        assert self.picked([{"PART_TURN_DEG": "100°"}], records) == {}
        assert self.picked([{"PART_CHANGE": 1, "PART_TURN_DEG": 45}], records) == {"a3": ["ブーム 伏せ→起立・角度 前→右 90°"]}
        assert set(self.picked([{}], records)) == {"a1", "a2", "a3", "a4", "b1"}
        assert self.picked([{"PART_NAME": "ハッチ 1"}], records) == {}

    def test_the_earlier_records_can_come_from_elsewhere(self):
        from mikage.core.obs.alerts import DEFAULT_RULE_FIELDS, earlier_query, rules_of_rows

        records = self.flow()
        period = [o for o in records if o.id in ("a3", "a4")]
        change = [{"PART_STATES": "起立", "PART_CHANGE": 1}]
        assert self.picked(change, period) == {}
        assert self.picked(change, period, earlier=records) == {"a3": ["ブーム 伏せ→起立"]}
        rules = rules_of_rows(change, dict(DEFAULT_RULE_FIELDS))
        query = earlier_query(period, rules)
        assert query.object_ids == ("A",) and query.end == day(4) and query.living
        assert earlier_query(period, rules_of_rows([{"PART_STATES": "起立"}], dict(DEFAULT_RULE_FIELDS))) is None

    def test_the_line_and_the_rule_values(self):
        from mikage.core.obs.alerts import DEFAULT_RULE_FIELDS, Moment, build_lines, rules_of_rows, select

        rules = rules_of_rows([{"KIND": "船舶", "PART_STATES": "起立", "PART_CHANGE": 1, "PART_TURN_DEG": "x"}], dict(DEFAULT_RULE_FIELDS))
        assert rules[0].part_turn == 0 and rules[0].values()["partStates"] == "起立" and rules[0].values()["partChange"] is True
        s = self.settings()
        items = select(self.flow(), s, rules, (), ())
        assert build_lines(items, s.format("速報"), Moment(0)) == ["K1|ブーム 伏せ→起立|ブーム 起立・右 90°"]


# ---- 可動部の状態 ----------------------------------------------------------------------------------------------


class TestBoard:
    """「可動部の状態」: いまの一覧, things a day by state with 平常との差, the changes."""

    @staticmethod
    def defs():
        return plan_of(PLAN).recorded()

    def test_a_thing_counts_once_a_day_by_its_latest_record(self):
        from mikage.core.obs.part_stats import UNSAID, part_board

        boom = lambda state="", a=None: (PartValue("boom", "ブーム", state, a),)  # noqa: E731
        records = [
            obs(id="a1", object_id="A", image_time=day(1), parts=boom("伏せ", 0.0)),
            obs(id="a1b", object_id="A", image_time=day(1) + 3_600_000, parts=boom("起立", 10.0)),  # the latest of day 1
            obs(id="b1", object_id="B", image_time=day(1), parts=boom("起立", 95.0)),
            obs(id="c1", object_id="C", image_time=day(1)),  # 記録なし
            obs(id="a3", object_id="A", image_time=day(3), parts=boom("格納", 180.4)),
            obs(id="x3", object_id="", image_time=day(3), parts=boom("点検中")),  # a state not offered, no thing
            obs(id="gone", object_id="D", image_time=day(3), present=False),  # 消失: not counted
            obs(id="del", object_id="E", image_time=day(3), parts=boom("起立"), deleted_at=day(4)),
        ]
        part = self.defs()[0]
        board = part_board(records, part, "day", start=day(1) - 3_600_000, end=day(3))
        assert len(board.starts) == 3 and board.records == 6 and board.things == 4
        assert board.states == ["起立", "伏せ", "格納", "点検中", UNSAID]
        assert board.counts == {"起立": [2, 0, 0], "伏せ": [0, 0, 0], "格納": [0, 0, 1], "点検中": [0, 0, 1], UNSAID: [1, 0, 0]}
        assert board.total(0) == 3 and board.color_of(UNSAID) is None and board.color_of("起立") == part.color_of("起立")
        assert [(c.record.id, c.part, c.what) for c in board.changes] == [
            ("a3", "ブーム", "起立→格納・角度 右 10°→後ろ"), ("a1b", "ブーム", "伏せ→起立")]

    def test_the_latest_day_against_the_normal_ones(self):
        from mikage.core.obs.part_stats import part_board

        records = [obs(id=f"{t}{d}", object_id=t, image_time=day(d),
                       parts=(PartValue("boom", "ブーム", "起立" if d < 10 or t in "AB" else "伏せ"),))
                   for d in range(1, 11) for t in "ABCDE"]
        board = part_board(records, self.defs()[0], "day")
        rising = {t.key: t for t in board.trends}
        assert [t.key for t in board.trends] == ["起立", "伏せ", "格納"]
        assert rising["起立"].latest == 2 and rising["起立"].normal == 5 and rising["伏せ"].latest == 3 and rising["伏せ"].surge
        assert len(part_board(records, self.defs()[0], "week").starts) in (2, 3)

    def test_records_before_the_period_say_what_it_was(self):
        from mikage.core.obs.part_stats import part_board

        records = [obs(id="a1", object_id="A", image_time=day(1), parts=(PartValue("boom", "ブーム", "伏せ"),)),
                   obs(id="a5", object_id="A", image_time=day(5), parts=(PartValue("boom", "ブーム", "起立"),))]
        board = part_board(records, self.defs()[0], start=day(4))
        assert board.records == 1 and [c.what for c in board.changes] == ["伏せ→起立"]
        assert part_board([], self.defs()[0]).starts == []

    def test_the_things_now_and_what_changed(self):
        from mikage.core.obs.part_stats import classes_with_parts, now_table, part_changes

        hatch = lambda s: PartValue("hatch1", "ハッチ 1", s)  # noqa: E731
        records = [
            obs(id="a1", object_id="A", object_name="第一", image_time=day(1), parts=(hatch("閉"), PartValue("boom", "ブーム", "伏せ"))),
            obs(id="a2", object_id="A", object_name="第一", image_time=day(5), parts=(hatch("開"),)),
            obs(id="b1", object_id="B", object_name="第二", image_time=day(2), parts=(hatch("閉"),)),
            obs(id="b2", object_id="B", object_name="第二", image_time=day(6), present=False),
            obs(id="c1", object_id="C", object_name="第三", image_time=day(1), parts=(hatch("開"),)),
        ]
        rows = now_table(records, self.defs(), start=day(4))
        assert [(r.name, r.record.id) for r in rows] == [("第一", "a2")]
        [row] = rows
        assert row.values == {"hatch1": hatch("開")} and row.changes == {"hatch1": "閉→開"}
        everything = now_table(records, self.defs())
        assert [(r.name, r.record.id, r.changes) for r in everything] == [("第一", "a2", {"hatch1": "閉→開"}), ("第三", "c1", {}),
                                                                          ("第二", "b1", {})]
        assert [(c.record.id, c.part, c.what) for c in part_changes(records, self.defs())] == [("a2", "ハッチ 1", "閉→開")]
        assert classes_with_parts(classes()) == [CRANE_SHIP]


def test_the_analysis_and_the_data_chat_read_the_parts_table():
    """データ分析 lists TBL_OBS_PART joined to the records by OBS_ID; データに質問 is told of its columns."""
    from mikage.core.analysis import esri_tables, suggest_join
    from mikage.core.config import parse_config
    from mikage.core.data_chat import offered_tables, schema_of

    rest = "https://x/arcgis/rest/services/MIKAGE/FeatureServer"
    config, problems = parse_config({"observationStores": [{"label": "共有", "url": f"{rest}/2", "parts": f"{rest}/48"}]})
    assert problems == []
    tables = esri_tables(config)
    records, parts = tables[:2]
    assert (parts.name, parts.kind, parts.title) == ("TBL_OBS_PART", "obsPart", "観測記録の可動部（共有）")
    assert suggest_join(parts, records) == ("OBS_ID", "OBS_ID")
    schema = schema_of(offered_tables(tables))
    shown = schema.of("obsPart")
    assert [c for c, _ in shown.columns] == ["OBS_ID", "PART_NAME", "PART_STATE", "PART_ANGLE", "PART_VALUE", "PART_POS"]
    assert "観測記録と記録IDで結ぶ" in shown.title


# ---- 移動部品 (rail, 2026-12-23) ----------------------------------------------------------------------------------

DOCK = "建物 > 造船ドック"
#: A rail of 200 plan units with a corner: 100 to the right, then 100 down; 400 m long.
CRANE = {"id": "crane", "name": "クレーン 1", "states": ["稼働", "停止"], "shape": "rail", "at": [0, 0, 100, 0, 100, 100],
         "body": [20, 10], "arm": 40, "rest": 90, "stand": 25, "ends": ["陸側", ""], "length": 400,
         "stops": [["格納位置", 50], ["", 3], ["外", 120]]}
ROOF = {"id": "roof", "name": "移動屋根", "shape": "rail", "at": [0, 80, 100, 80], "ends": ["閉", "開"]}


def crane():
    return plan_of({"parts": [CRANE]}).parts[0]


class TestRail:
    def test_the_definition_is_kept_as_written(self):
        problems: list[str] = []
        plan = plan_of({"parts": [CRANE, ROOF, HATCH]}, problems)
        d, roof, hatch = plan.parts
        assert problems == [] and plan_of(plan_json(plan)) == plan
        assert d.moves and d.turns and d.records() and not hatch.moves
        assert d.stops == (("格納位置", 50.0),) and d.ends == ("陸側", "") and (d.body, d.arm, d.stand, d.length_m) == ((20.0, 10.0), 40.0, 25.0, 400.0)
        assert d.summary() == "稼働・停止／位置／角度" and d.placed()
        # Without states, a number or an arm its position is still recorded.
        assert roof.records() and not roof.turns and roof.stand == 50.0 and roof.summary() == "位置"
        # The corners written in pairs too; a rail without a length is laid out under the outline.
        assert plan_of({"parts": [dict(ROOF, at=[[0, 80], [100, 80]])]}).parts[0].at == roof.at
        nowhere = plan_of({"parts": [dict(ROOF, at=[5, 5, 5, 5])]}).parts[0]
        assert not nowhere.placed()

    def test_a_position_is_along_the_rail(self):
        d = crane()
        assert d.along(0) == (0.0, 0.0, 0.0) and d.along(25) == (50.0, 0.0, 0.0) and d.along(75) == (100.0, 50.0, 90.0)
        assert d.along(100) == (100.0, 100.0, 90.0) and d.along() == d.along(25)
        assert d.tip(0.0, 25) == pytest.approx((90.0, 0.0)) and d.tip(None, 25) == pytest.approx((50.0, 40.0))
        for pos in (0, 10, 25, 60, 100):
            assert d.nearest(*d.along(pos)[:2]) == pytest.approx(pos)
        assert d.nearest(130, 50) == pytest.approx(75) and d.nearest(-20, -20) == 0.0

    def test_the_named_places(self):
        d = crane()
        assert d.places() == [("陸側の端", 0.0), ("格納位置", 50.0)]
        assert [d.place_at(p) for p in (0.4, 50.5, 51, 100)] == ["陸側の端", "格納位置", "", ""]
        # Dragged: to a place near it, else whole %.
        assert [d.snapped(p) for p in (1.2, 48.5, 52.3, 71.6, 104)] == [0.0, 50.0, 52.0, 72.0, 100.0]
        assert plan_of({"parts": [ROOF]}).parts[0].places() == [("閉", 0.0), ("開", 100.0)]

    def test_the_words_of_a_position(self):
        from mikage.core.obs.parts import end_names, pos_note, pos_text, value_text

        d, roof = crane(), plan_of({"parts": [ROOF]}).parts[0]
        assert [pos_text(p, d) for p in (None, 65, 65.25, 50)] == ["", "65%（260 m）", "65.2%（261 m）", "格納位置（50%）"]
        assert pos_text(65) == "65%" and pos_text(100, roof) == "開（100%）"
        assert pos_note(65, d) == "陸側から 260 m（全長 400 m）" and pos_note(None, roof) == "0% 閉〜100% 開"
        bare = replace(roof, ends=("", ""))
        assert end_names(bare, "船首") == ("船尾側", "船首側") and end_names(replace(bare, at=(100.0, 80.0, 0.0, 80.0)), "船首") == ("船首側", "船尾側")
        assert end_names(replace(bare, at=(0.0, 0.0, 0.0, 50.0))) == ("左側", "右側")
        v = PartValue("crane", "クレーン 1", "稼働", 30.0, None, 65.0)
        assert value_text(v, d) == "クレーン 1 稼働・65%（260 m）・右 30°"

    def test_a_position_typed(self):
        from mikage.core.obs.parts import read_pos

        d, roof = crane(), plan_of({"parts": [ROOF]}).parts[0]
        assert [read_pos(t, d) for t in ("", "65", " 65 % ", "６５％", "260 m", "格納位置", "陸側")] == [None, 65.0, 65.0, 65.0, 65.0, 50.0, 0.0]
        assert read_pos("開", roof) == 100.0
        for t, part in (("101", d), ("-1", d), ("401m", d), ("あ", d), ("20 m", roof)):
            with pytest.raises(ValueError):
                read_pos(t, part)

    def test_two_on_one_rail_keep_one_rail(self):
        from mikage.core.obs.parts import copied_part, on_rail

        d = crane()
        other = copied_part(d, [d.name])
        assert other.name == "クレーン 2" and other.id != d.id and other.at == d.at and other.stand == 39.0
        roof = plan_of({"parts": [ROOF]}).parts[0]
        new = replace(d, at=(0.0, 10.0, 100.0, 10.0), length_m=300.0, stops=(("中央", 40.0),), stand=80.0, arm=0.0)
        out = on_rail([d, other, roof], d, new)
        assert out[0] == new and out[2] == roof
        assert (out[1].at, out[1].length_m, out[1].stops) == (new.at, 300.0, new.stops) and (out[1].stand, out[1].arm) == (39.0, 40.0)

    def test_what_is_a_change(self):
        from mikage.core.obs.parts import change_text, changed, value_of

        a, b, c = (PartValue("crane", "クレーン 1", "停止", None, None, p) for p in (30.0, 39.0, 40.0))
        assert not changed(b, a) and changed(c, a) and not changed(replace(a, pos=None), c)
        assert change_text(a, c, d=crane()) == "位置 30%（120 m）→40%（160 m）" and change_text(a, replace(c, state="稼働")) == "停止→稼働・位置 30%→40%"
        assert value_of({"id": "crane", "name": "クレーン 1", "pos": 130}).pos == 100.0
        assert value_of(json.loads(values_json([c]))[0]) == c

    def test_the_shared_table_has_the_position(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        v = PartValue("crane", "クレーン 1", "稼働", 30.0, None, 65.0)
        store_of(fake).save([obs(id="r1", parts=(v,))])
        assert layer.rows[0]["attributes"]["PART_POS"] == 65.0 and store_of(fake).load()[0].parts == (v,)

    def test_a_table_without_the_column_keeps_the_rest_and_says_so(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        del layer.types["PART_POS"]
        store = store_of(fake)
        with pytest.raises(PartsError) as raised:
            store.save([obs(id="r1", parts=(PartValue("crane", "クレーン 1", "稼働", None, None, 65.0), PartValue("roof", "移動屋根", pos=10.0)))])
        assert "移動部品の位置は保存不可" in str(raised.value) and "PART_POS" in str(raised.value) and "r1" in store.last_saved
        assert rows(layer) == [["r1", "クレーン 1", "稼働", None]]
        # Records without a position are saved as before.
        store.save([obs(id="r2", object_id="B", parts=(PartValue("hatch1", "ハッチ 1", "開"),))])
        assert len(layer.rows) == 2

    def test_the_csv_is_written_and_read_back(self, book):
        from mikage.core.obs import record_import as ri
        from mikage.core.obs.csv import observations_csv
        from mikage.core.obs.record_import import SourceRow

        assert book.update_class(BIG, plan=plan_of({"parts": [CRANE, HATCH]})) == BIG
        kind = " > ".join(BIG)
        rec = book.submit(139.7, 35.6, FormValues(object="K1", kind=kind, parts=said(PartValue("crane", "クレーン 1", "稼働", 30.0, None, 65.0))))
        head, line = observations_csv([book.record(rec.id)]).lstrip("\ufeff").strip().split("\r\n")
        values = dict(zip(head.split(","), line.split(",")))
        assert values["クレーン 1.位置（%）"] == "65.0"
        columns = [*values, "ハッチ 1.位置（%）"]
        mapping = ri.guess_mapping(columns)

        def read(pos, hatch=""):
            row = dict(values, **{"観測ID": "", "画像ID": "d2", "クレーン 1.位置（%）": pos, "ハッチ 1.位置（%）": hatch})
            return ri.plan([SourceRow(1, row)], mapping, book.records, taxonomy=book.kept_taxonomy())[0]

        assert read("12.5").record.parts == (PartValue("crane", "クレーン 1", "稼働", 30.0, None, 12.5),)
        assert "クレーン 1の位置が数以外" in read("x").reason and "クレーン 1の位置が 0〜100% 以外" in read("120").reason
        assert read("5", "10").warnings == ["ハッチ 1は移動部品以外（位置は取り込まない）"]
