"""
可動部 (tsudo 2026-12-01: 「観測対象に可動部（クレーンとか）があったときに、その状態を構造的に観測記録したい」
「最終的にグラフィックとかで可視化できるように」; design https://claude.ai/artifact/KceZFmhdtd7ZjJiJqvbhqA,
継続 「フォームのときだけ引き継ぐ」, データ 「子テーブル（1 可動部 1 行）」). A class names its parts (inherited
below); a record keeps a state, a direction and length (root to tip) and a number of each; a shared store keeps them
in TBL_OBS_PART (one row a part, a line root to tip), the local one in a column of its own.
"""
import json
from dataclasses import asdict, replace
from datetime import datetime, timezone

import pytest

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs, _counted
from mikage.core.obs.flows import carried_into
from mikage.core.obs.model import Observation, ObservationVocabulary, observation_store_of
from mikage.core.obs.offline_stores import record_of
from mikage.core.obs.parts import (
    DEFAULT_STATE_COLORS, OTHER_STATE_COLOR, PartDef, PartValue, default_part_id, definitions_at, kept_parts, match, measured,
    parts_at, parts_json, parts_of, relative_text, same_state, value_of, value_text, values_json, values_of, values_text,
)
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore, PartsError
from mikage.core.obs.taxonomy import Taxon, find, normalize, taxa_from_json, taxonomy_of
from mikage.core.offline import Pending
from mikage.tests.fake_esri import FakeEsri, FakeLayer

OBS_URL = "https://x/FeatureServer/0"
PARTS_URL = "https://x/FeatureServer/7"
CRANE = ["構造物", "クレーン"]
QUAY = [*CRANE, "岸壁クレーン"]
BOOM = {"id": "boom", "name": "ブーム", "states": ["起立", "伏せ", "格納"], "direction": True, "value": {"name": "仰角", "unit": "°"}}


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


def obs(**o) -> Observation:
    base = dict(id="o1", image_id="d1", image_name="d1.tif", image_time=day(1), object_id="A", object_name="C1", kind="構造物 > クレーン",
                activity="", present=True, note="", lon=139.7, lat=35.6, created_at=day(20), updated_at=day(20), deleted_at=None)
    base.update(o)
    return Observation(**base)


def classes():
    return normalize([Taxon(["構造物"]), Taxon(CRANE, parts=parts_of([BOOM, {"name": "フック", "states": "上・下"}])),
                      Taxon(QUAY, parts=parts_of([{"id": "boom", "name": "ブーム", "states": ["起立", "伏せ"], "direction": True}])),
                      Taxon(["船舶"])])


# ---- what a class names ----------------------------------------------------------------------------------


class TestDefinitions:
    def test_a_part_as_written_and_back(self):
        problems: list[str] = []
        (boom, hook) = parts_of(json.dumps([BOOM, {"name": "フック", "states": "上、下", "colors": ["#123456", "red"]}]), problems)
        assert problems == []
        assert boom == PartDef("ブーム", "boom", ("起立", "伏せ", "格納"), (), True, "仰角", "°")
        assert hook.id == default_part_id("フック") and hook.states == ("上", "下") and hook.colors == ("#123456", "")
        assert parts_of(parts_json([boom, hook])) == [boom, hook]
        assert boom.summary() == "起立・伏せ・格納／向き・長さ／仰角（°）"

    def test_colours_and_problems(self):
        boom = parts_of([BOOM])[0]
        assert [boom.color_of(s) for s in boom.states] == list(DEFAULT_STATE_COLORS[:3])
        assert boom.color_of("ほか") == OTHER_STATE_COLOR
        assert parts_of([{"name": "a", "colors": ["#000000"], "states": ["x"]}])[0].color_of("x") == "#000000"
        problems: list[str] = []
        assert parts_of([{"states": ["x"]}, {"name": "a"}, {"name": "a"}], problems) == [PartDef("a", default_part_id("a"))]
        assert problems == ["parts[0] は name のある可動部で指定"]
        parts_of("{", problems)
        assert problems[-1] == "parts は可動部の配列（JSON）で指定"

    def test_parts_are_inherited_and_one_named_below_replaces_the_one_above(self):
        taxa = classes()
        assert [(p.name, at) for p, at in parts_at(taxa, CRANE)] == [("ブーム", CRANE), ("フック", CRANE)]
        quay = parts_at(taxa, QUAY)
        assert [(p.name, at) for p, at in quay] == [("ブーム", QUAY), ("フック", CRANE)]
        assert quay[0][0].states == ("起立", "伏せ")
        assert definitions_at(taxa, ["船舶"]) == []

    def test_the_classification_keeps_its_parts(self):
        taxa = classes()
        again = taxa_from_json(json.loads(json.dumps([t.to_json() for t in taxa], ensure_ascii=False)))
        assert find(again, CRANE).parts == find(taxa, CRANE).parts
        problems: list[str] = []
        tree = taxonomy_of([{"name": "構造物", "children": [{"name": "クレーン", "parts": [BOOM]}]}], problems)
        assert problems == [] and find(tree, CRANE).parts[0].name == "ブーム"

    def test_a_local_classification_keeps_its_parts(self, tmp_path):
        db = open_local(str(tmp_path / "o.gpkg"))
        store = LocalTaxonomyStore(db, "ローカル")
        store.save(classes())
        assert find(store.load(), QUAY).parts == find(classes(), QUAY).parts
        db.close()


# ---- what a record says --------------------------------------------------------------------------------


class TestValues:
    def test_a_value_as_kept_and_back(self):
        v = value_of({"id": "boom", "name": "ブーム", "state": "起立", "dir": 400, "len": "45 m", "value": 60, "base": [139.7, 35.6]})
        assert v == PartValue("boom", "ブーム", "起立", 40.0, 45.0, 60.0, (139.7, 35.6))
        assert values_of(values_json([v])) == (v,)
        # As a dataclass makes it (a draft, a record kept while offline).
        assert value_of(asdict(v)) == v
        # Nothing said: none; a base without a direction: none.
        assert value_of({"name": "ブーム"}) is None
        assert value_of({"name": "ブーム", "state": "伏せ", "base": [1, 2]}).base is None
        assert values_of("not json") == ()

    def test_a_record_keeps_its_parts_in_one_order(self):
        a = PartValue("b", "フック", "上")
        b = PartValue("a", "ブーム", "起立")
        o = obs(parts=[b, asdict(a)])
        # By name (the screens show them in their class's order).
        assert o.parts == (a, b)
        assert Observation(**asdict(o)) == o

    def test_the_tip_and_the_line(self):
        v = PartValue("boom", "ブーム", direction=90.0, length=100.0)
        line = v.line(139.7, 35.6)
        assert line[0] == (139.7, 35.6) and line[1][0] > 139.7 and abs(line[1][1] - 35.6) < 1e-5
        direction, length = measured(*line)
        assert round(direction) == 90 and round(length) == 100
        assert PartValue("boom", "ブーム", "起立").line(1, 2) is None

    def test_texts(self):
        boom = parts_of([BOOM])[0]
        v = PartValue("boom", "ブーム", "起立", 45.0, 52.0, 60.0)
        assert value_text(v, boom) == "ブーム 起立 45°・仰角 60°"
        assert value_text(v, boom, with_name=False, length=True) == "起立 45° 52 m・仰角 60°"
        assert values_text([v, PartValue("h", "フック", "上")], [boom]) == "ブーム 起立 45°・仰角 60°／フック 上"
        assert relative_text(315, 0, "船首") == "船首から左 45°"
        assert relative_text(90, 45, "船首") == "船首から右 45°"
        assert relative_text(10, 10, "船首") == "船首方向"

    def test_matching_and_sameness(self):
        defs = parts_of([BOOM])
        by_name = PartValue("", "ブーム", "起立")
        assert match([by_name], defs) == {"boom": by_name}
        a, b = PartValue("boom", "ブーム", "起立", 10.0), PartValue("boom", "ブーム", "起立", 35.0)
        assert same_state(a, b) and not same_state(a, replace(b, direction=45.0)) and not same_state(a, replace(b, state="伏せ"))

    def test_none_on_a_gone_record_nor_on_several_things(self):
        v = (PartValue("boom", "ブーム", "起立"),)
        assert kept_parts(v, True, None) == v
        assert kept_parts(v, False, None) == () and kept_parts(v, True, 3) == ()
        assert _counted([obs(parts=v, present=False)])[0].parts == ()
        assert _counted([obs(parts=v, quantity=2)])[0].parts == ()

    def test_a_thing_carried_over_from_the_list_has_none(self):
        img = ObservedImage("d2", "d2.tif", day(2), [139.6, 35.5, 139.8, 35.7], "L1")
        o = carried_into(obs(parts=(PartValue("boom", "ブーム", "起立"),)), img)
        assert o.parts == ()

    def test_a_record_waiting_offline_keeps_them(self):
        o = obs(parts=(PartValue("boom", "ブーム", "起立", 30.0, 40.0, None, (139.70001, 35.6)),))
        p = Pending("record", "共有", o.id, "save", json.loads(json.dumps({"record": asdict(o)})))
        assert record_of(p) == o


# ---- the form ------------------------------------------------------------------------------------------


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), ObservationVocabulary(),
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
        assert [p.name for p in book.parts_for("構造物 > クレーン > 岸壁クレーン")] == ["ブーム", "フック"]
        boom = PartValue("boom", "ブーム", "起立", 45.0, 50.0, 60.0)
        rec = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom)))
        assert rec.parts == (boom,)
        book.reload()
        assert book.record(rec.id).parts == (boom,)

    def test_a_change_without_parts_said_keeps_the_records(self, book):
        boom = PartValue("boom", "ブーム", "起立")
        rec = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom)))
        again = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", note="x"), editing=rec)
        assert again.parts == (boom,)
        cleared = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts="[]"), editing=again)
        assert cleared.parts == ()

    def test_values_of_parts_the_class_no_longer_has_are_kept(self, book):
        old = PartValue("arm", "アーム", "伸長")
        boom = PartValue("boom", "ブーム", "伏せ")
        rec = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(old, PartValue("boom", "ブーム", "起立"))))
        again = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom)), editing=rec)
        assert {p.name: p.state for p in again.parts} == {"アーム": "伸長", "ブーム": "伏せ"}

    def test_a_gone_record_and_several_things_have_none(self, book):
        boom = PartValue("boom", "ブーム", "起立")
        assert book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom)), present=False).parts == ()
        assert book.submit(139.7, 35.6, FormValues(object="C2", kind="構造物 > クレーン", quantity="3", parts=said(boom))).parts == ()

    def test_a_thing_carried_over_from_the_form_has_what_the_form_says(self, book):
        boom = PartValue("boom", "ブーム", "起立")
        rec = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom)))
        book.set_open_images([ObservedImage("d2", "d2.tif", day(2), [139.6, 35.5, 139.8, 35.7], "L2")], "L2")
        # The form opened by 継続 says the last values (the dock fills them in): kept as said.
        carried = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom)), source=rec)
        assert carried.object_id == rec.object_id and carried.parts == (boom,)
        # Not said (the list's 継続): none.
        other = book.carry(rec.object_id)
        assert other is None or other.parts == ()


# ---- the shared store (TBL_OBS_PART) ---------------------------------------------------------------------


def obs_layer(fake):
    names = ["OBS_ID", "IMAGE_ID", "OBJECT_ID", "OBJECT_NAME", "KIND", "PRESENT", "CREATED_AT", "UPDATED_AT", "DELETED_AT"]
    types = {n: "esriFieldTypeDate" if n.endswith("_AT") else "esriFieldTypeSmallInteger" if n == "PRESENT" else "esriFieldTypeString"
             for n in names}
    return fake.add_layer(OBS_URL, FakeLayer(types))


def parts_layer(fake, geometry="esriGeometryPolyline"):
    types = {"OBS_ID": "esriFieldTypeString", "PART_ID": "esriFieldTypeString", "PART_NAME": "esriFieldTypeString",
             "PART_STATE": "esriFieldTypeString", "DIRECTION": "esriFieldTypeDouble", "LENGTH_M": "esriFieldTypeDouble",
             "PART_VALUE": "esriFieldTypeDouble"}
    return fake.add_layer(PARTS_URL, FakeLayer(types, geometry))


def store_of(fake, parts=True):
    problems: list[str] = []
    config = observation_store_of({"url": OBS_URL, **({"parts": PARTS_URL} if parts else {})}, problems, 0)
    assert problems == []
    return EsriObservationStore(config, EsriClient(fake))


def rows(layer):
    return sorted(([r["attributes"]["OBS_ID"], r["attributes"]["PART_NAME"], r["attributes"].get("PART_STATE"), r["geometry"]]
                   for r in layer.rows), key=lambda r: (r[0], r[1]))


class TestSharedStore:
    def test_settings(self):
        problems: list[str] = []
        config = observation_store_of({"url": OBS_URL, "parts": {"url": PARTS_URL, "fields": {"state": "STATE"}}}, problems, 0)
        assert problems == [] and config.parts.url == PARTS_URL and config.parts.fields["state"] == "STATE"
        assert config.parts.fields["recordId"] == "OBS_ID"
        observation_store_of({"url": OBS_URL, "parts": OBS_URL}, problems, 0)
        assert problems == ["observationStores[0].parts は観測記録とは別のレイヤーで指定"]

    def test_parts_are_rows_of_their_own_with_a_line(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store = store_of(fake)
        assert store.keeps_parts()
        boom = PartValue("boom", "ブーム", "起立", 90.0, 100.0, 60.0)
        hook = PartValue("hook", "フック", "上")
        store.expect_new(["r1"])
        store.save([obs(id="r1", parts=(boom, hook)), obs(id="r2", object_id="B")])
        got = rows(layer)
        assert [r[:3] for r in got] == [["r1", "フック", "上"], ["r1", "ブーム", "起立"]]
        assert got[0][3] is None
        path = got[1][3]["paths"][0]
        assert path[0] == [139.7, 35.6] and path[1][0] > 139.7
        # Read back as saved.
        read = {o.id: o.parts for o in store_of(fake).load()}
        assert read == {"r1": (hook, boom), "r2": ()}

    def test_a_change_updates_adds_and_removes_rows(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store = store_of(fake)
        boom = PartValue("boom", "ブーム", "起立", 90.0, 100.0)
        store.save([obs(id="r1", parts=(boom, PartValue("hook", "フック", "上")))])
        first = {r["attributes"]["PART_NAME"]: r["attributes"]["OBJECTID"] for r in layer.rows}
        # Read by someone else, then changed: the boom laid down (its line gone), the hook not seen, an arm added.
        other = store_of(fake)
        rec = other.load()[0]
        other.save([replace(rec, updated_at=day(21), parts=(PartValue("boom", "ブーム", "伏せ"), PartValue("arm", "アーム", "伸長")))])
        got = rows(layer)
        assert [r[:3] for r in got] == [["r1", "アーム", "伸長"], ["r1", "ブーム", "伏せ"]]
        assert all(r[3] is None for r in got)
        assert first["ブーム"] not in {r["attributes"]["OBJECTID"] for r in layer.rows}
        # Saved again unchanged: nothing sent to the table of parts.
        asked = len(fake.asked)
        other.save([replace(rec, updated_at=day(22), parts=(PartValue("boom", "ブーム", "伏せ"), PartValue("arm", "アーム", "伸長")))])
        assert [u for u, _ in fake.asked[asked:] if u.startswith(PARTS_URL)] == []

    def test_a_record_moved_moves_its_lines(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store = store_of(fake)
        boom = PartValue("boom", "ブーム", "起立", 0.0, 50.0)
        store.save([obs(id="r1", parts=(boom,))])
        store.save([obs(id="r1", lon=139.71, updated_at=day(21), parts=(boom,))])
        assert layer.rows[0]["geometry"]["paths"][0][0] == [139.71, 35.6]

    def test_a_root_measured_away_from_the_record_is_read_back(self):
        fake = FakeEsri()
        obs_layer(fake)
        parts_layer(fake)
        boom = PartValue("boom", "ブーム", "起立", 45.0, 30.0, None, (139.7002, 35.6001))
        store_of(fake).save([obs(id="r1", parts=(boom,))])
        assert store_of(fake).load()[0].parts == (boom,)

    def test_a_table_without_lines_keeps_the_values(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake, geometry="")
        boom = PartValue("boom", "ブーム", "起立", 45.0, 30.0)
        store_of(fake).save([obs(id="r1", parts=(boom,))])
        assert layer.rows[0]["geometry"] is None and layer.rows[0]["attributes"]["DIRECTION"] == 45.0
        assert store_of(fake).load()[0].parts == (boom,)

    def test_without_the_table_no_parts_are_kept(self):
        fake = FakeEsri()
        obs_layer(fake)
        store = store_of(fake, parts=False)
        assert not store.keeps_parts()
        assert store.as_kept([obs(parts=(PartValue("boom", "ブーム", "起立"),))])[0].parts == ()

    def test_a_table_that_cannot_be_read_leaves_the_rows_alone(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store_of(fake).save([obs(id="r1", parts=(PartValue("boom", "ブーム", "起立"),))])
        broken = store_of(fake)
        del fake.layers[PARTS_URL]
        rec = broken.load()[0]
        assert rec.parts == () and broken.parts_problem
        fake.add_layer(PARTS_URL, layer)
        broken.save([replace(rec, note="x", updated_at=day(21))])
        assert [r[:3] for r in rows(layer)] == [["r1", "ブーム", "起立"]]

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
            store.save([obs(id="r1", updated_at=day(21), parts=(PartValue("boom", "ブーム", "起立"),))])
        assert "記録は保存" in str(raised.value) and "r1" in store.last_saved

    def test_a_book_lists_the_record_and_says_the_parts_were_not_saved(self, tmp_path):
        fake = FakeEsri()
        obs_layer(fake)
        parts_layer(fake)
        db = open_local(str(tmp_path / "o.gpkg"))
        said: list[str] = []
        b = ObservationBook(store_of(fake), LocalAreaStore(db, "x"), LocalTaxonomyStore(db, "x"), ObservationVocabulary(),
                            observer=lambda: "田中", prefs=Prefs(), say=said.append)
        b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.6, 35.5, 139.8, 35.7], "L1")], "L1")
        b.reload()
        del fake.layers[PARTS_URL]
        rec = b.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said_parts()))
        assert rec is not None and b.record(rec.id) is not None
        assert "可動部" in said[-1] and "記録は保存" in said[-1]
        db.close()

    def test_a_record_removed_for_good_takes_its_parts(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store = EsriObservationStore(observation_store_of({"url": OBS_URL, "parts": PARTS_URL, "softDelete": False}, [], 0),
                                     EsriClient(fake))
        rec = obs(id="r1", parts=(PartValue("boom", "ブーム", "起立"),))
        store.save([rec, obs(id="r2", parts=(PartValue("boom", "ブーム", "伏せ"),))])
        assert store.removes_for_good()
        again = EsriObservationStore(observation_store_of({"url": OBS_URL, "parts": PARTS_URL, "softDelete": False}, [], 0),
                                     EsriClient(fake))
        again.load()
        again.remove([rec])
        assert [r[:3] for r in rows(layer)] == [["r2", "ブーム", "伏せ"]]

    def test_the_same_part_twice_is_read_once_and_tidied(self):
        fake = FakeEsri()
        obs_layer(fake)
        layer = parts_layer(fake)
        store_of(fake).save([obs(id="r1")])
        layer.add({"OBS_ID": "r1", "PART_ID": "boom", "PART_NAME": "ブーム", "PART_STATE": "伏せ"})
        layer.add({"OBS_ID": "r1", "PART_ID": "boom", "PART_NAME": "ブーム", "PART_STATE": "起立"})
        store = store_of(fake)
        rec = store.load()[0]
        assert rec.parts == (PartValue("boom", "ブーム", "起立"),)
        store.save([replace(rec, updated_at=day(21))])
        assert [r[:3] for r in rows(layer)] == [["r1", "ブーム", "起立"]]


def said_parts() -> str:
    return values_json([PartValue("boom", "ブーム", "起立")])


# ---- the local store -----------------------------------------------------------------------------------


def test_the_local_store_keeps_them(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    store = LocalObservationStore(db)
    v = (PartValue("boom", "ブーム", "起立", 45.0, 30.0, 60.0, (139.7001, 35.6)),)
    store.save([obs(parts=v), obs(id="o2")])
    assert {o.id: o.parts for o in store.load()} == {"o1": v, "o2": ()}
    db.close()


# ---- what goes out ---------------------------------------------------------------------------------------


def test_the_csv_has_a_column_a_part_and_value_said():
    from mikage.core.obs.api import record_out
    from mikage.core.obs.csv import observations_csv

    a = obs(id="r1", parts=(PartValue("boom", "ブーム", "起立", 45.0, 52.0, 60.0), PartValue("ramp", "ランプ", "上げ")))
    b = obs(id="r2", object_id="B", parts=(PartValue("boom", "ブーム", "伏せ"),))
    head, *rows = observations_csv([a, b, obs(id="r3", object_id="C")]).lstrip("﻿").strip().split("\r\n")
    columns = head.split(",")
    assert columns[-5:] == ["ブーム.状態", "ブーム.向き（度）", "ブーム.長さ（m）", "ブーム.数値", "ランプ.状態"]
    assert [r.split(",")[-5:] for r in rows] == [["起立", "45.0", "52.0", "60.0", "上げ"], ["伏せ", "", "", "", ""], ["", "", "", "", ""]]
    assert record_out(a)["parts"][0] == {"id": "boom", "name": "ブーム", "state": "起立", "dir": 45.0, "len": 52.0, "value": 60.0}


def test_the_export_has_them_as_a_list_in_json_and_a_line_in_csv():
    import json

    from mikage.core.obs.export import ExportColumn, ExportContext, ExportFilter, ExportFormat, items_of, render, settings_for

    rows = [obs(id="r1", parts=(PartValue("boom", "ブーム", "起立", 45.0, 52.0),)), obs(id="r2", object_id="B")]
    data = json.loads(render(items_of(rows), ExportContext(settings_for(None).format("標準（JSON）"), ExportFilter(), 0)).text)
    assert list(data[0])[-1] == "PARTS"
    assert data[0]["PARTS"] == [{"id": "boom", "name": "ブーム", "state": "起立", "dir": 45.0, "len": 52.0}] and data[1]["PARTS"] == []
    own = ExportFormat("自分の", "csv", [ExportColumn("OBS_ID", "id"), ExportColumn("PARTS", "parts")])
    text = render(items_of(rows), ExportContext(own, ExportFilter(), 0)).text
    assert text.splitlines()[1:] == ["r1,ブーム 起立 45°", "r2,"]
