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


# ---- 段階 2: many at once ----------------------------------------------------------------------------------


class TestMany:
    def test_bulk_edit_sets_a_state_and_keeps_the_rest(self, book):
        from mikage.core.obs.parts import with_states

        boom = PartValue("boom", "ブーム", "起立", 45.0, 50.0)
        a = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom)))
        b = book.submit(139.71, 35.6, FormValues(object="C2", kind="構造物 > クレーン"))
        gone = book.submit(139.72, 35.6, FormValues(object="C3", kind="構造物 > クレーン"), present=False)
        ship = book.submit(139.73, 35.6, FormValues(object="S1", kind="船舶"))
        out = book.update_many([a.id, b.id, gone.id, ship.id], parts={"boom": "伏せ"})
        assert len(out.saved) == 2 and out.partless == 2
        assert book.record(a.id).parts == (replace(boom, state="伏せ"),)
        assert book.record(b.id).parts == (PartValue("boom", "ブーム", "伏せ"),)
        assert "可動部を変えなかった 2 件" in out.text()
        # 記録なし: the state cleared; a part saying nothing else gone.
        book.update_many([a.id, b.id], parts={"boom": ""})
        assert book.record(a.id).parts == (replace(boom, state=""),) and book.record(b.id).parts == ()
        # Several things: no parts.
        book.update_many([a.id], quantity=3)
        assert book.record(a.id).parts == ()
        assert with_states((), [], {"boom": "x"}) == ()

    def test_the_csv_written_is_read_back_by_the_import(self, book):
        from mikage.core.obs import record_import as ri
        from mikage.core.obs.csv import observations_csv
        from mikage.core.obs.record_import import SourceRow

        boom = PartValue("boom", "ブーム", "起立", 45.0, 52.0, 60.0)
        rec = book.submit(139.7, 35.6, FormValues(object="C1", kind="構造物 > クレーン", parts=said(boom, PartValue("hook", "フック", "上・下"))))
        text = observations_csv([book.record(rec.id)]).lstrip("﻿")
        head, line = text.strip().split("\r\n")
        columns = head.split(",")
        values = dict(zip(columns, line.split(",")))
        mapping = ri.guess_mapping(columns)
        assert mapping["parts"] == ri.PART_COLUMNS
        # A new record of another image with the same parts; one changed by its 観測ID.
        new = dict(values, **{"観測ID": "", "画像ID": "d2", "ブーム.状態": "伏せ", "ブーム.向き（度）": "-90"})
        [p] = ri.plan([SourceRow(1, new)], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.action == ri.NEW and p.warnings == []
        assert {v.name: (v.state, v.direction, v.length, v.value) for v in p.record.parts} == {
            "ブーム": ("伏せ", 270.0, 52.0, 60.0), "フック": ("上・下", None, None, None)}
        changed = dict(values, **{"ブーム.状態": "格納", "ブーム.向き（度）": "", "ブーム.長さ（m）": "", "ブーム.数値": "", "フック.状態": ""})
        [p] = ri.plan([SourceRow(1, changed)], mapping, book.records, taxonomy=book.kept_taxonomy(), update_existing=True)
        assert p.action == ri.UPDATE and p.record.parts == (PartValue("boom", "ブーム", "格納"),)
        assert p.changes["parts"] == ("フック 上・下／ブーム 起立 45°・仰角 60°", "ブーム 格納")
        ri.apply(book, [p])
        assert book.record(rec.id).parts == (PartValue("boom", "ブーム", "格納"),)
        [p] = ri.plan([SourceRow(1, changed)], mapping, book.records, taxonomy=book.kept_taxonomy(), update_existing=True)
        assert p.action == ri.SAME

    def test_the_import_reads_json_and_says_what_it_leaves_out(self, book):
        from mikage.core.obs import record_import as ri
        from mikage.core.obs.record_import import SourceRow

        mapping = ri.guess_mapping(["画像ID", "種別", "経度", "緯度", "PARTS", "有無", "数量"])
        assert mapping["parts"] == "PARTS"
        row = {"画像ID": "d1", "種別": "構造物 > クレーン", "経度": "139.7", "緯度": "35.6", "有無": "あり", "数量": "",
               "PARTS": json.dumps([{"name": "ブーム", "state": "跳ね上げ", "dir": 10}, {"name": "アーム", "state": "上"}], ensure_ascii=False)}
        [p] = ri.plan([SourceRow(1, row)], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.record.parts == (PartValue("boom", "ブーム", "跳ね上げ", 10.0),)
        assert p.warnings == ["ブームの状態「跳ね上げ」は分類の状態（起立・伏せ・格納）にない", "可動部「アーム」は種別の分類にない（取り込まない）"]
        [p] = ri.plan([SourceRow(1, dict(row, 有無="なし"))], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.record.parts == () and "消失・数量 2 以上の記録には可動部を付けない" in p.warnings
        [p] = ri.plan([SourceRow(1, dict(row, PARTS="[{"))], mapping, book.records, taxonomy=book.kept_taxonomy())
        assert p.action == ri.ERROR and "可動部が JSON の配列でない" in p.reason
        cols = ri.guess_mapping(["画像ID", "ブーム.向き（度）"])
        [p] = ri.plan([SourceRow(1, {"画像ID": "d1", "ブーム.向き（度）": "北"})], cols, book.records, taxonomy=book.kept_taxonomy())
        assert p.action == ri.ERROR and "ブームの向きが数でない" in p.reason


def test_the_setup_check_asks_for_the_parts_table():
    from mikage.core.health import targets

    rest = "https://x/arcgis/rest/services/MIKAGE/FeatureServer"
    config = observation_store_of({"url": f"{rest}/0", "parts": f"{rest}/48"}, [], 0)
    [t] = [t for t in targets(config) if t.url == f"{rest}/48"]
    assert t.written and t.fields["recordId"] == ["OBS_ID"] and t.fields["state"] == ["PART_STATE"]


class TestAlerts:
    """通報の条件: a part's state, that it changed since the thing's earlier record (起立になった), that it turned."""

    @staticmethod
    def settings():
        from mikage.core.obs.alerts import alert_settings_of

        return alert_settings_of({"rules": "https://x/FeatureServer/10", "minConfidence": "", "score": False,
                                  "formats": [{"name": "速報", "delimiter": "|", "fields": ["objectName", "partsMet", "parts"]}]}, [])

    @staticmethod
    def flow():
        """A crane: 伏せ (day 1), not said (day 2), 起立 90° (day 3), 起立 150° (day 4); another crane 起立 from the start."""
        boom = lambda state="", d=None: (PartValue("boom", "ブーム", state, d),) if state or d is not None else ()  # noqa: E731
        return [
            obs(id="a1", object_id="A", image_time=day(1), created_at=day(1), parts=boom("伏せ", 0.0)),
            obs(id="a2", object_id="A", image_time=day(2), created_at=day(2)),
            obs(id="a3", object_id="A", image_time=day(3), created_at=day(3), parts=boom("起立", 90.0)),
            obs(id="a4", object_id="A", image_time=day(4), created_at=day(4), parts=boom("起立", 150.0)),
            obs(id="b1", object_id="B", image_time=day(3), created_at=day(3), parts=boom("起立", 90.0)),
        ]

    def picked(self, rows, records, earlier=()):
        from mikage.core.obs.alerts import DEFAULT_RULE_FIELDS, rules_of_rows, select

        rules = rules_of_rows([{"KIND": "構造物", **r} for r in rows], dict(DEFAULT_RULE_FIELDS))
        return {i.record.id: i.parts_met for i in select(records, self.settings(), rules, (), (), earlier=earlier)}

    def test_a_state_a_change_and_a_turn(self):
        records = self.flow()
        assert self.picked([{"PART_NAME": "ブーム", "PART_STATES": "起立"}], records) == {
            "a3": ["ブーム 起立 90°"], "a4": ["ブーム 起立 150°"], "b1": ["ブーム 起立 90°"]}
        # 起立になった: a3 (伏せ on day 1, day 2 said nothing of it); not a4 (still 起立), not b1 (nothing before).
        assert self.picked([{"PART_NAME": "ブーム", "PART_STATES": "起立", "PART_CHANGE": 1}], records) == {"a3": ["ブーム 伏せ→起立"]}
        # Any change of state, of any part.
        assert self.picked([{"PART_CHANGE": "はい"}], records) == {"a3": ["ブーム 伏せ→起立"]}
        # 向きが変わった (45° or more): a3 (0 → 90) and a4 (90 → 150); 100° or more: none.
        assert self.picked([{"PART_NAME": "ブーム", "PART_TURN_DEG": 45}], records) == {
            "a3": ["ブーム 向き 0°→90°"], "a4": ["ブーム 向き 90°→150°"]}
        assert self.picked([{"PART_TURN_DEG": "100°"}], records) == {}
        # Both at once.
        assert self.picked([{"PART_CHANGE": 1, "PART_TURN_DEG": 45}], records) == {"a3": ["ブーム 伏せ→起立・向き 0°→90°"]}
        # A rule asking nothing of parts meets every record of the class; another part's name meets none.
        assert set(self.picked([{}], records)) == {"a1", "a2", "a3", "a4", "b1"}
        assert self.picked([{"PART_NAME": "フック"}], records) == {}

    def test_the_earlier_records_can_come_from_elsewhere(self):
        """A shared store: the records picked are the period's; the things' earlier ones are asked for (earlier_query)."""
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

        rules = rules_of_rows([{"KIND": "構造物", "PART_STATES": "起立", "PART_CHANGE": 1, "PART_TURN_DEG": "x"}],
                              dict(DEFAULT_RULE_FIELDS))
        assert rules[0].part_turn == 0 and rules[0].values()["partStates"] == "起立" and rules[0].values()["partChange"] is True
        s = self.settings()
        items = select(self.flow(), s, rules, (), ())
        assert build_lines(items, s.format("速報"), Moment(0)) == ["C1|ブーム 伏せ→起立|ブーム 起立 90°"]


class TestBoard:
    """「可動部の状態」: things a day by state, 平常との差, the rose, the changes."""

    @staticmethod
    def part():
        return PartDef("ブーム", "boom", ("起立", "伏せ", "格納"), direction=True)

    def test_a_thing_counts_once_a_day_by_its_latest_record(self):
        from mikage.core.obs.part_stats import UNSAID, part_board

        boom = lambda state="", d=None: (PartValue("boom", "ブーム", state, d),)  # noqa: E731
        records = [
            obs(id="a1", object_id="A", image_time=day(1), parts=boom("伏せ", 0.0)),
            obs(id="a1b", object_id="A", image_time=day(1) + 3_600_000, parts=boom("起立", 10.0)),  # the latest of day 1
            obs(id="b1", object_id="B", image_time=day(1), parts=boom("起立", 95.0)),
            obs(id="c1", object_id="C", image_time=day(1)),  # 記録なし
            obs(id="a3", object_id="A", image_time=day(3), parts=boom("格納", 182.0)),
            obs(id="x3", object_id="", image_time=day(3), parts=boom("点検中")),  # a state not offered, no thing
            obs(id="gone", object_id="D", image_time=day(3), present=False),  # 消失: not counted
            obs(id="del", object_id="E", image_time=day(3), parts=boom("起立"), deleted_at=day(4)),
        ]
        board = part_board(records, self.part(), "day", start=day(1) - 3_600_000, end=day(3))
        assert len(board.starts) == 3 and board.records == 6 and board.things == 4
        assert board.states == ["起立", "伏せ", "格納", "点検中", UNSAID]
        assert board.counts == {"起立": [2, 0, 0], "伏せ": [0, 0, 0], "格納": [0, 0, 1], "点検中": [0, 0, 1], UNSAID: [1, 0, 0]}
        assert board.total(0) == 3 and board.color_of(UNSAID) is None and board.color_of("起立") == self.part().color_of("起立")
        # The rose: 北 (10°), 東 (95°), 南 (182°).
        assert board.rose["起立"][0] == 1 and board.rose["起立"][4] == 1 and board.rose["格納"][8] == 1 and board.directions() == 3
        # The changes of A: 伏せ→起立 (and a turn under 30° is not one), then 起立→格納 with a turn.
        assert [(c.record.id, c.what) for c in board.changes] == [
            ("a3", "起立→格納・向き 10°→182°"), ("a1b", "伏せ→起立")]

    def test_the_latest_day_against_the_normal_ones(self):
        from mikage.core.obs.part_stats import part_board

        records = [obs(id=f"{t}{d}", object_id=t, image_time=day(d), parts=(PartValue("boom", "ブーム", "起立" if d < 10 or t in "AB" else "伏せ"),))
                   for d in range(1, 11) for t in "ABCDE"]
        board = part_board(records, self.part(), "day")
        rising = {t.key: t for t in board.trends}
        assert [t.key for t in board.trends] == ["起立", "伏せ", "格納"]
        assert rising["起立"].latest == 2 and rising["起立"].normal == 5 and rising["伏せ"].latest == 3 and rising["伏せ"].surge
        # Weeks: one step a week.
        assert len(part_board(records, self.part(), "week").starts) in (2, 3)

    def test_records_before_the_period_say_what_it_was(self):
        from mikage.core.obs.part_stats import part_board

        records = [obs(id="a1", object_id="A", image_time=day(1), parts=(PartValue("boom", "ブーム", "伏せ"),)),
                   obs(id="a5", object_id="A", image_time=day(5), parts=(PartValue("boom", "ブーム", "起立"),))]
        board = part_board(records, self.part(), start=day(4))
        assert board.records == 1 and [c.what for c in board.changes] == ["伏せ→起立"]
        assert part_board([], self.part()).starts == []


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
    assert [c for c, _ in shown.columns] == ["OBS_ID", "PART_NAME", "PART_STATE", "DIRECTION", "LENGTH_M", "PART_VALUE"]
    assert "観測記録と記録IDで結ぶ" in shown.title
