"""
観測記録の取り込み（外部判読）(tsudo 2026-12-03: 「観測結果について、外部からの情報を取り込みたい…裏から流し込む」
「CSVで受け取るのが多いので…規定形式で流し込めるAPIを」; design https://claude.ai/artifact/9fjHsYjKNDpnpieMQkCnf5,
resends 「仮にきたことを考えて、上書きの方針で」): the file's shape, what each record becomes, the store written, the
command over an inbox, and the function.
"""
import copy
import json
import os
import uuid
from dataclasses import replace

import pytest

from mikage.core import audit
from mikage.core.ai_results import recorded_tags
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, UnreachableError
from mikage.core.job_tools import UsageError
from mikage.core.obs import external_import as ei
from mikage.core.obs.ai_origin import EXTERNAL_READING, AiOrigin, of_layer_run, origin_label, origin_text
from mikage.core.obs.import_target import ImportTarget, import_file, store_config
from mikage.core.obs.model import DEFAULT_OBSERVATION_FIELDS
from mikage.core.obs.stores import EsriObservationStore
from mikage.core import observation_import_job as job
from mikage.tests.fake_esri import FakeEsri, FakeLayer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAMPLE = os.path.join(ROOT, "docs", "observation-import", "sample.json")
OBS_URL = "https://gis.example/server/rest/services/O/FeatureServer/0"
CLASSES = "https://gis.example/server/rest/services/O/FeatureServer/3"
MEMBERS = "https://gis.example/server/rest/services/O/FeatureServer/4"
MEMBER_FIELDS = ("MEMBER_ID", "CLASS_PATH", "MEMBER_NAME", "ALIASES", "SPECS", "PHOTOS", "NOTE", "SORT_ORDER")
_DATES = {"imageTime", "created", "updated", "deleted", "aiDetectedAt"}
_NUMBERS = {"length": "esriFieldTypeDouble", "heading": "esriFieldTypeDouble", "width": "esriFieldTypeDouble",
            "pixelX": "esriFieldTypeDouble", "pixelY": "esriFieldTypeDouble", "aiScore": "esriFieldTypeDouble",
            "present": "esriFieldTypeSmallInteger", "quantity": "esriFieldTypeInteger", "namedAreaObjectId": "esriFieldTypeInteger"}
TAXONOMY = [{"name": "船舶", "children": [
    {"name": "艦艇", "nameLabel": "艦名", "children": [{"name": "護衛艦", "members": ["いずも", "かが"]}]},
    {"name": "貨物船"},
]}, {"name": "航空機"}]
#: 2026-12-03 00:00 UTC (the records' 09:12 JST is T0 + 12 minutes).
T0 = 1796256000000


def obs_layer(fake: FakeEsri, without=()) -> FakeLayer:
    types = {}
    for role, name in DEFAULT_OBSERVATION_FIELDS.items():
        if name in without:
            continue
        types[name] = "esriFieldTypeDate" if role in _DATES else _NUMBERS.get(role, "esriFieldTypeString")
    return fake.add_layer(OBS_URL, FakeLayer(types))


def settings(**store):
    config, problems = parse_config({
        "observationStores": [{"label": "共有", "url": OBS_URL, **store}],
        "observationVocabulary": {"taxonomy": TAXONOMY},
    })
    assert problems == []
    return config


def record(rid="A-1", **kw):
    base = {"id": rid, "time": "2026-12-03T09:12:00+09:00", "lon": 139.65, "lat": 35.29, "kind": "船舶 > 艦艇 > 護衛艦"}
    base.update(kw)
    # kind=None: a record with its classId only.
    return {k: v for k, v in base.items() if not (k == "kind" and v is None)}


def data(*records, system="判読システムA", **top):
    return {"format": "mikage-observations", "version": 1, "system": system, "records": list(records), **top}


def target(fake, config=None):
    config = config or settings()
    return ImportTarget(config, store_config(config), EsriClient(fake))


def rows(layer):
    return {r["attributes"]["AI_RESULT_ID"]: r["attributes"] for r in layer.rows}


def run(fake, value, config=None, save=True, now=T0):
    return import_file(ei.parse_value(value, "x.json"), target(fake, config), save, now)


# ---- the file --------------------------------------------------------------------------------------


class TestFile:
    def test_the_sample_fits_the_schema_and_reads(self):
        with open(SAMPLE, encoding="utf-8") as f:
            value = json.load(f)
        read = ei.parse_value(value)
        assert read.usable and read.record_problems == {}
        assert read.system == value["system"] and len(read.records) == len(value["records"])

    def test_defaults_fill_what_a_record_leaves_out_and_null_empties(self):
        read = ei.parse_value(data(record("A-1"), record("A-2", confidence="確定"), record("A-3", confidence=None),
                                   defaults={"confidence": "推定", "image": {"id": "S-1"}}))
        assert [r["confidence"] for r in read.records] == ["推定", "確定", None]
        assert all(r["image"] == {"id": "S-1"} for r in read.records)

    def test_problems_of_the_whole_file(self):
        assert ei.parse_text("{").problems[0].startswith("JSON として読み込み不可")
        assert ei.parse_value([]).problems == ["全体が { \"system\": …, \"records\": [ … ] } の形のオブジェクト以外"]
        assert "system（システムの名前）なし" in ei.parse_value({"records": [record()]}).problems
        assert ei.parse_value(data()).problems == ["records: 記録が 1 件未満"]
        assert ei.parse_value(data(record(), extra=1)).problems == ["未対応のキー「extra」"]
        assert ei.parse_value(data(record(), defaults={"kind": "船舶"})).problems == ["defaults に書き込み不可のキー「kind」"]
        assert ei.parse_value(data(record(), system=" A")).problems == ["system: 空か前後に空白"]
        assert ei.parse_value(data(record(), format="other")).problems == ["format: mikage-observations 以外"]

    def test_problems_of_a_record_are_its_own(self):
        read = ei.parse_value(data(
            record("A-1"),
            {"id": "A-2", "time": "2026-12-03T09:12:00", "lon": 200, "lat": 35.0},
            record("A-3", heading="北", image={"name": "x"}),
            record("A-4", colour="red"),
        ))
        assert read.usable and 0 not in read.record_problems
        assert set(read.record_problems[1]) == {"種別なし（kind か classId）",
                                                "観測日時（time）: 日時の形（2026-12-03T09:12:00+09:00 のように時差まで）以外",
                                                "経度（lon）: 180 超過"}
        assert set(read.record_problems[2]) == {"向き（heading）: 数以外",
                                                "画像（image）: 形式が不正（{ \"id\": …, \"name\": …, \"satellite\": … } か null）"}
        assert read.record_problems[3] == ["未対応のキー「colour」"]

    def test_ids_are_made_of_the_system_and_its_ids(self):
        a = ei.record_id_of("A", "1")
        assert a == ei.record_id_of("A", "1") and a != ei.record_id_of("B", "1") and a != ei.record_id_of("A", "2")
        assert uuid.UUID(a).version == 5
        thing = ei.thing_id_of("A", "T-1")
        assert thing == ei.thing_id_of("A", "T-1") and thing != ei.thing_id_of("B", "T-1")
        assert thing.startswith("OBJ-") and len(thing) == 14 and not set(thing[4:]) & set("ILOU")


# ---- what a record becomes -------------------------------------------------------------------------


class TestImport:
    def test_new_records_are_written_with_their_origin_and_sent_again_are_the_same(self):
        fake = FakeEsri()
        layer = obs_layer(fake)
        value = data(record("A-1", name="かが", activity="停泊", length=248, heading=360, confidence="推定",
                            image={"id": "SCENE-778", "satellite": "WV03"}),
                     record("A-2", kind="船舶 > 貨物船", present=False, activity="航行", quantity=3))
        result = run(fake, value)
        assert result.ok and result.counts()[ei.NEW] == 2
        written = rows(layer)
        a, b = written["A-1"], written["A-2"]
        assert a["OBS_ID"] == ei.record_id_of("判読システムA", "A-1")
        assert (a["SOURCE"], a["AI_LAYER"], a["OBSERVER"], a["UPDATED_BY"]) == (EXTERNAL_READING, "判読システムA", "判読システムA", "判読システムA")
        assert (a["IMAGE_ID"], a["IMAGE_NAME"], a["SATELLITE"], a["IMAGE_TIME"]) == ("SCENE-778", "SCENE-778", "WV03", T0 + 12 * 60_000)
        assert (a["OBJECT_NAME"], a["KIND"], a["ACTIVITY"], a["LENGTH_M"], a["HEADING"], a["CONFIDENCE"], a["PRESENT"]) == (
            "かが", "船舶 > 艦艇 > 護衛艦", "停泊", 248, 0, "推定", 1)
        # 消失: no activity, no quantity; no image: IMAGE_ID empty, a new thing named after its class.
        assert (b["PRESENT"], b["ACTIVITY"], b["QUANTITY"], b["IMAGE_ID"], b["OBJECT_NAME"]) == (0, "", None, "", "貨物船")
        assert a["OBJECT_ID"].startswith("OBJ-") and a["OBJECT_ID"] != b["OBJECT_ID"]
        # The same file again: nothing written, the things kept.
        edits = len([u for u, _ in fake.asked if "applyEdits" in u])
        again = run(fake, value, now=T0 + 60_000)
        assert again.ok and again.counts()[ei.SAME] == 2
        assert len([u for u, _ in fake.asked if "applyEdits" in u]) == edits
        assert [o.record.object_id for o in again.outcomes] == [a["OBJECT_ID"], b["OBJECT_ID"]]

    def test_a_record_sent_again_with_other_values_is_overwritten(self):
        fake = FakeEsri()
        layer = obs_layer(fake)
        run(fake, data(record("A-1", activity="停泊", note="初回")))
        created = rows(layer)["A-1"]["CREATED_AT"]
        result = run(fake, data(record("A-1", activity="航行", lon=139.66)), now=T0 + 3_600_000)
        assert result.counts()[ei.UPDATE] == 1 and set(result.outcomes[0].changed) == {"activity", "note", "point"}
        row = rows(layer)["A-1"]
        assert (row["ACTIVITY"], row["NOTE"], row["CREATED_AT"], row["UPDATED_AT"]) == ("航行", "", created, T0 + 3_600_000)
        assert len(layer.rows) == 1

    def test_a_record_a_person_changed_or_deleted_is_left(self):
        fake = FakeEsri()
        obs_layer(fake)
        run(fake, data(record("A-1"), record("A-2")))
        store = EsriObservationStore(store_config(settings()), EsriClient(fake))
        mine = {o.ai.result_id: o for o in store.load()}
        store.save([replace(mine["A-1"], note="直した", updated_by="田中", updated_at=T0 + 1000)])
        store.remove([mine["A-2"]], T0 + 2000)
        result = run(fake, data(record("A-1", activity="航行"), record("A-2", activity="航行")), now=T0 + 5000)
        assert [o.action for o in result.outcomes] == [ei.CHANGED, ei.DELETED]
        assert result.outcomes[0].reason == "田中 が MIKAGE で編集した記録（上書きしない）"
        assert result.ok
        assert {o.ai.result_id: o.note for o in store.load()}["A-1"] == "直した"

    def test_someone_changing_it_during_the_import_is_not_overwritten(self, monkeypatch):
        fake = FakeEsri()
        obs_layer(fake)
        run(fake, data(record("A-1")))
        t = target(fake)
        read = ei.parse_value(data(record("A-1", activity="航行")))
        real_find = t.store.find

        def find_then_change(query, *a, **kw):
            found = real_find(query, *a, **kw)
            other = EsriObservationStore(store_config(settings()), EsriClient(fake))
            o = other.load()[0]
            other.save([replace(o, note="他の人", updated_at=o.updated_at + 9000)])
            return found

        monkeypatch.setattr(t.store, "find", find_then_change)
        result = import_file(read, t, True, T0 + 60_000)
        assert result.outcomes[0].action == ei.CHANGED and "取り込みの間" in result.outcomes[0].reason

    def test_things_go_on_by_object_id_thing_then_known_name(self):
        fake = FakeEsri()
        layer = obs_layer(fake)
        run(fake, data(record("A-1", thing="T-9"), record("A-2", name="いずも"), record("A-3", name="いずも"),
                       record("A-4", name="名無し", kind="船舶 > 貨物船"), record("A-5", name="名無し", kind="船舶 > 貨物船")))
        first = rows(layer)
        assert first["A-1"]["OBJECT_ID"] == ei.thing_id_of("判読システムA", "T-9") and first["A-1"]["OBJECT_NAME"] == "護衛艦"
        # A known individual's name twice in a file: one thing. A name of a class without individual names: a thing each.
        assert first["A-2"]["OBJECT_ID"] == first["A-3"]["OBJECT_ID"]
        assert first["A-4"]["OBJECT_ID"] != first["A-5"]["OBJECT_ID"]
        # The next file: the same thing (T-9) keeps its name; the known individual goes on; objectId first.
        run(fake, data(record("B-1", thing="T-9", time="2026-12-04T09:00:00+09:00"),
                       record("B-2", name="いずも", time="2026-12-04T09:00:00+09:00"),
                       record("B-3", objectId=first["A-4"]["OBJECT_ID"], thing="T-1", kind="船舶 > 貨物船")), now=T0 + 86_400_000)
        second = rows(layer)
        assert second["B-1"]["OBJECT_ID"] == first["A-1"]["OBJECT_ID"] and second["B-1"]["OBJECT_NAME"] == "護衛艦"
        assert second["B-2"]["OBJECT_ID"] == first["A-2"]["OBJECT_ID"]
        assert second["B-3"]["OBJECT_ID"] == first["A-4"]["OBJECT_ID"] and second["B-3"]["OBJECT_NAME"] == "名無し"

    def test_a_name_written_another_way_is_the_same_thing_and_not_that_of_another_class(self):
        """想定外データ (tsudo 2026-12-24): the name of the thing there is kept; two things of a name under two 大分類."""
        fake = FakeEsri()
        layer = obs_layer(fake)
        run(fake, data(record("A-1", name="DDH-183"), record("A-2", name="ＤＤＨ　１８３")))
        run(fake, data(record("B-1", name="ddh183", time="2026-12-04T09:00:00+09:00")), now=T0 + 86_400_000)
        made = rows(layer)
        assert len({r["OBJECT_ID"] for r in made.values()}) == 1 and {r["OBJECT_NAME"] for r in made.values()} == {"DDH-183"}
        result = run(fake, data(record("C-1", objectId=made["A-1"]["OBJECT_ID"], kind="航空機")), now=T0 + 86_400_000)
        assert result.outcomes[0].warnings == ["対象物「DDH-183」の他の記録は「船舶」"]

    def test_a_record_with_a_problem_is_left_and_the_rest_written(self):
        fake = FakeEsri()
        layer = obs_layer(fake)
        result = run(fake, data(record("A-1"), record("A-2", kind="船舶 > 潜水艦"), record("A-1", name="重複"),
                                record("A-3", confidence="たぶん"), record("A-4", classId="nope"),
                                {"id": "A-5", "time": "x", "lon": 0, "lat": 0, "kind": "船舶"}))
        assert [o.action for o in result.outcomes] == [ei.NEW, ei.ERROR, ei.ERROR, ei.ERROR, ei.ERROR, ei.ERROR]
        reasons = [o.reason for o in result.outcomes]
        assert reasons[1] == "分類体系にない種別「船舶 > 潜水艦」"
        assert reasons[2] == "同じ id が 1 件目にもある"
        assert reasons[3] == "確度「たぶん」なし（確定・推定・不明）"
        assert reasons[4] == "分類体系にない分類 ID「nope」"
        assert reasons[5].startswith("観測日時（time）: 日時の形")
        assert not result.ok and result.errors == 5 and set(rows(layer)) == {"A-1"}
        assert result.text().startswith("新規 1・エラー 5（2 件目 A-2: 分類体系にない種別")

    def test_a_dry_run_writes_nothing(self):
        fake = FakeEsri()
        layer = obs_layer(fake)
        result = run(fake, data(record("A-1")), save=False)
        assert result.dry_run and result.counts()[ei.NEW] == 1 and layer.rows == []
        assert result.text() == "試行: 新規 1"

    def test_the_class_and_individual_ids_of_a_table_that_keeps_them(self):
        fake = FakeEsri()
        obs_layer(fake)
        classes = fake.add_layer(CLASSES, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "MEMBERS", "SORT_ORDER", "CLASS_ID", "NAME_LABEL")}, ""))
        members = fake.add_layer(MEMBERS, FakeLayer({n: "esriFieldTypeString" for n in MEMBER_FIELDS}, ""))
        classes.add({"PATH": "船舶", "SORT_ORDER": 0, "CLASS_ID": "c-ship"})
        classes.add({"PATH": "船舶 > 護衛艦", "MEMBERS": "いずも,かが", "SORT_ORDER": 1, "CLASS_ID": "c-dd", "NAME_LABEL": "艦名"})
        members.add({"MEMBER_ID": "m-kaga", "CLASS_PATH": "船舶 > 護衛艦", "MEMBER_NAME": "かが", "ALIASES": "DDH-184"})
        config = settings(taxonomyTable={"url": CLASSES, "members": MEMBERS})
        layer = fake.layers[OBS_URL]
        result = run(fake, data(record("A-1", kind="船舶 > 護衛艦", name="かが"), record("A-2", kind=None, classId="c-dd", name="DDH-184"),
                                record("A-3", kind="船舶 > 護衛艦", classId="c-ship")), config)
        written = rows(layer)
        assert (written["A-1"]["CLASS_ID"], written["A-1"]["MEMBER_ID"]) == ("c-dd", "m-kaga")
        assert (written["A-2"]["KIND"], written["A-2"]["MEMBER_ID"]) == ("船舶 > 護衛艦", "m-kaga")
        # An other name: the individual's thing too (the same as A-1's).
        assert written["A-2"]["OBJECT_ID"] == written["A-1"]["OBJECT_ID"]
        assert result.outcomes[2].reason == "種別「船舶 > 護衛艦」と分類 ID「c-ship」（船舶）が別の分類"

    def test_a_record_is_at_the_building_its_point_is_in(self):
        from mikage.core import buildings as bl
        from mikage.tests.building_fakes import REST, add_building_layers

        fake = FakeEsri()
        layer = obs_layer(fake)
        add_building_layers(fake, rows=False, only={2})
        ledger = fake.layers[f"{REST}/2"]
        ring = [[[139.64, 35.28], [139.64, 35.30], [139.66, 35.30], [139.66, 35.28], [139.64, 35.28]]]
        ledger.add({"BUILDING_ID": "BLD-1", "BUILDING_NAME": "第1ドック", "BUILDING_STATE": "使用中"}, {"rings": ring})
        old = [[[139.69, 35.28], [139.69, 35.30], [139.71, 35.30], [139.71, 35.28], [139.69, 35.28]]]
        ledger.add({"BUILDING_ID": "BLD-OLD", "BUILDING_NAME": "旧", "BUILDING_STATE": bl.DEMOLISHED}, {"rings": old})
        config = settings()
        config.buildings = bl.building_settings_of({"url": f"{REST}/2"}, [])
        run(fake, data(record("A-1"), record("A-2", lon=139.70), record("A-3", lon=140.0)), config)
        assert [rows(layer)[i]["BUILDING_ID"] for i in ("A-1", "A-2", "A-3")] == ["BLD-1", None, None]
        # The ledger not read: told, and the record there keeps its building.
        broken = settings()
        broken.buildings = bl.building_settings_of({"url": f"{REST}/9"}, [])
        result = run(fake, data(record("A-1", activity="航行")), broken, now=T0 + 1000)
        assert result.notes[0].startswith("建物台帳は読み込み不可") and rows(layer)["A-1"]["BUILDING_ID"] == "BLD-1"
        assert result.counts()[ei.UPDATE] == 1

    def test_a_layer_without_the_optional_columns_still_reads_as_unchanged(self):
        fake = FakeEsri()
        obs_layer(fake, without=("SATELLITE", "QUANTITY", "SOURCE", "AI_LAYER", "AI_RESULT_ID", "CLASS_ID", "MEMBER_ID"))
        value = data(record("A-1", image={"id": "S", "satellite": "WV03"}, quantity=4))
        first = run(fake, value)
        assert first.ok and first.notes == ["保存先に出どころの列（SOURCE・AI_LAYER・AI_RESULT_ID）なし。出どころ「外部判読」は保存不可（管理者に連絡）"]
        assert run(fake, value, now=T0 + 1000).counts()[ei.SAME] == 1

    def test_the_server_not_answering_is_told_to_send_again(self):
        fake = FakeEsri()
        obs_layer(fake)

        def down(url, form):
            raise UnreachableError("つながらない")

        result = import_file(ei.parse_value(data(record("A-1"))), ImportTarget(settings(), store_config(settings()), EsriClient(down)))
        assert result.stopped and result.problems[0].startswith("保存先「共有」は読み込み不可")
        assert result.as_json()["ok"] is False

    def test_the_result_as_json(self):
        fake = FakeEsri()
        obs_layer(fake)
        result = run(fake, data(record("A-1"), record("A-2", kind="x")))
        out = result.as_json()
        assert out["format"] == "mikage-observations-result" and out["counts"]["new"] == 1 and out["counts"]["error"] == 1
        assert out["records"][0]["result"] == "new" and out["records"][0]["obsId"] == ei.record_id_of("判読システムA", "A-1")
        assert out["records"][1] == {"index": 2, "id": "A-2", "result": "error", "label": "エラー", "obsId": "", "objectId": "",
                                     "objectName": "", "reason": "分類体系にない種別「x」", "warnings": []}
        json.dumps(out, ensure_ascii=False)


# ---- the origin ------------------------------------------------------------------------------------


def test_an_external_reading_is_no_ai_result():
    ai = AiOrigin(EXTERNAL_READING, layer="判読システムA", result_id="A-1")
    assert origin_label(ai) == "外部判読" and origin_text(ai) == "外部判読（判読システムA #A-1）"
    # A detection layer or AI table of the same name and id is not marked as recorded by it.
    assert not of_layer_run(ai, "A-1", None, (), "判読システムA")
    assert of_layer_run(replace(ai, source="AI検出"), "A-1", None, (), "判読システムA")

    class R:
        pass

    r = R()
    r.ai = ai
    assert recorded_tags([r]) == set()


# ---- the command and the function ------------------------------------------------------------------


@pytest.fixture
def served(monkeypatch):
    """A store behind the fake server, its settings file's text, and every request's url."""
    fake = FakeEsri()
    layer = obs_layer(fake)
    config = {"observationStores": [{"label": "共有", "url": OBS_URL}], "observationVocabulary": {"taxonomy": TAXONOMY}}

    def send(url, form, headers=None):
        return fake(url, form)

    monkeypatch.setattr(job, "url_transport", lambda context=None: send)
    return fake, layer, config


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    old = os.path.getmtime(path) - 60
    os.utime(path, (old, old))


def test_the_inbox_is_taken_and_files_moved(tmp_path, served):
    fake, layer, config = served
    (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _write(inbox / "a.json", data(record("A-1"), record("A-2")))
    _write(inbox / "b.json", data(record("B-1"), record("B-2", kind="x")))
    (inbox / "broken.json").write_text("{", encoding="utf-8")
    os.utime(inbox / "broken.json", (os.path.getmtime(inbox / "broken.json") - 60,) * 2)
    _write(inbox / "old.result.json", {"x": 1})
    (inbox / "young.json").write_text("{}", encoding="utf-8")
    args = ["--config", str(tmp_path / "config.json"), "--folder", str(tmp_path / "state"), "--quiet", "--inbox", str(inbox)]
    assert job.main(args) == 2
    assert sorted(os.listdir(inbox / "done")) == ["a.json", "a.result.json", "b.json", "b.result.json"]
    assert sorted(os.listdir(inbox / "error")) == ["broken.json", "broken.result.json"]
    assert sorted(os.listdir(inbox)) == ["done", "error", "old.result.json", "young.json"]
    result = json.loads((inbox / "done" / "b.result.json").read_text(encoding="utf-8"))
    assert result["counts"]["new"] == 1 and result["counts"]["error"] == 1 and result["records"][1]["reason"] == "分類体系にない種別「x」"
    assert set(rows(layer)) == {"A-1", "A-2", "B-1"}
    log = open(next(p for p in (tmp_path / "state").iterdir() if p.name.startswith("import-")), encoding="utf-8").read()
    assert "a.json: 判読システムA → 共有: 新規 2" in log and "broken.json" in log
    # Sent again under another name: unchanged, moved beside the first with a number.
    _write(inbox / "a.json", data(record("A-1"), record("A-2")))
    os.remove(inbox / "young.json")
    assert job.main(args) == 0
    assert "a-2.json" in os.listdir(inbox / "done")
    assert json.loads((inbox / "done" / "a-2.result.json").read_text(encoding="utf-8"))["counts"]["unchanged"] == 2


def test_a_file_another_program_holds_stays_for_the_next_run(tmp_path, served, monkeypatch):
    """
    Windows: a file still open in another program cannot be moved. It stays in the inbox for the next run (taken
    again: unchanged) and the other files go on; not copied into done/ every run beside it nor the run stopped
    as an unexpected error (shutil.move copied it, then could not delete it; sequence audit 2026-12-16).
    """
    from mikage.tests import windows_files

    if not windows_files.available():
        pytest.skip("no /proc")
    fake, layer, config = served
    (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    _write(inbox / "a.json", data(record("A-1")))
    _write(inbox / "b.json", data(record("B-1")))
    args = ["--config", str(tmp_path / "config.json"), "--folder", str(tmp_path / "state"), "--quiet", "--inbox", str(inbox)]
    held = windows_files.Held().install(monkeypatch)
    with open(inbox / "a.json", encoding="utf-8"):
        assert job.main(args) == 0
        assert job.main(args) == 0
    assert held.refused
    assert sorted(os.listdir(inbox / "done")) == ["b.json", "b.result.json"]
    assert sorted(os.listdir(inbox)) == ["a.json", "a.result.json", "done"]
    assert set(rows(layer)) == {"A-1", "B-1"}
    log = open(next(p for p in (tmp_path / "state").iterdir() if p.name.startswith("import-")), encoding="utf-8").read()
    assert "a.json は移動不可" in log and "予期しないエラー" not in log
    # Let go of: moved at the next run.
    assert job.main(args) == 0
    assert sorted(os.listdir(inbox / "done")) == ["a.json", "a.result.json", "b.json", "b.result.json"]


def test_a_dry_run_moves_nothing_and_one_file_gets_its_result(tmp_path, served):
    fake, layer, config = served
    (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    _write(tmp_path / "one.json", data(record("A-1")))
    base = ["--config", str(tmp_path / "config.json"), "--folder", str(tmp_path / "state"), "--quiet"]
    assert job.main([*base, "--file", str(tmp_path / "one.json"), "--dry-run"]) == 0
    assert layer.rows == [] and json.loads((tmp_path / "one.result.json").read_text(encoding="utf-8"))["dryRun"] is True
    assert job.main([*base, "--file", str(tmp_path / "one.json")]) == 0
    assert set(rows(layer)) == {"A-1"}
    assert job.main([*base]) == 2
    assert job.main([*base, "--file", str(tmp_path / "one.json"), "--store", "なし"]) == 2


def test_the_function_takes_a_dict_text_or_path_and_audits_its_edits(tmp_path, served, monkeypatch):
    fake, layer, config = served
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "local"))
    parsed, _ = parse_config({**config, "auditLog": {"folder": str(tmp_path / "share")}})
    result = job.import_observations(data(record("A-1")), parsed, client=EsriClient(fake))
    assert result.ok and result.counts()[ei.NEW] == 1
    text = json.dumps(data(record("A-2")), ensure_ascii=False)
    assert job.import_observations(text, parsed, client=EsriClient(fake)).counts()[ei.NEW] == 1
    path = tmp_path / "f.json"
    path.write_text(json.dumps(data(record("A-3")), ensure_ascii=False), encoding="utf-8")
    assert job.import_observations(str(path), parsed, client=EsriClient(fake)).file == "f.json"
    assert job.import_observations(str(tmp_path / "none.json"), parsed, client=EsriClient(fake)).problems[0].startswith("ファイルなし")
    assert set(rows(layer)) == {"A-1", "A-2", "A-3"} and audit.current() is None
    # Its edits in the audit log: kept in the tool's folder, sent to the folder of auditLog.
    assert list((tmp_path / "local").rglob("audit-*.jsonl"))
    sent = list((tmp_path / "share").rglob("mikage-audit_*"))
    assert sent and any("observation-import" in p.read_text(encoding="utf-8", errors="ignore") for p in sent)
    with pytest.raises(UsageError, match="observationStores にない保存先"):
        job.import_observations(data(record("A-1")), parsed, store="なし", client=EsriClient(fake))


def test_the_script_is_the_command():
    import importlib.util

    spec = importlib.util.spec_from_file_location("import_observations_script", os.path.join(ROOT, "mikage", "import_observations.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main is job.main and module.import_observations is job.import_observations
    assert copy.copy(module.__all__) == ["import_observations", "main"]


def test_the_csv_example_of_the_docs_runs(tmp_path, served, monkeypatch, capsys):
    """docs/observation-import/example_from_csv.py (python.md): the CSV made into the file and imported by the function."""
    import importlib.util

    fake, layer, config = served
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "local"))
    folder = os.path.join(ROOT, "docs", "observation-import")
    spec = importlib.util.spec_from_file_location("example_from_csv", os.path.join(folder, "example_from_csv.py"))
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    csv_path = os.path.join(folder, "example.csv")
    value, skipped = example.to_data(csv_path)
    assert skipped == ["A-20261203-0004"]
    read = ei.parse_value(value)
    assert read.usable and read.record_problems == {}
    assert [r["time"] for r in value["records"]] == ["2026-12-03T09:12:00+09:00", "2026-12-03T09:12:00+09:00",
                                                    "2026-12-03T14:40:00+09:00"]
    assert value["records"][0]["thing"] == "A-TRK-0042" and value["records"][0]["image"] == {"id": "SCENE-778", "satellite": "WV03"}
    assert "image" not in value["records"][2]
    # The script itself, its constants pointed at this repository and a settings file of the fake server.
    (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(example, "CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(example, "PLUGINS", ROOT)
    assert example.main([csv_path, "--dry-run", "--json", str(tmp_path / "made.json")]) == 1
    assert layer.rows == [] and json.loads((tmp_path / "made.json").read_text(encoding="utf-8")) == value
    assert "試行: 新規 3" in capsys.readouterr().out
    assert example.main([csv_path]) == 1
    assert set(rows(layer)) == {"A-20261203-0001", "A-20261203-0002", "A-20261203-0003"}
    out = capsys.readouterr().out
    assert "種別の対応がないため送らない: A-20261203-0004" in out and "新規 3" in out
    example.main([csv_path])
    assert "変更なし 3" in capsys.readouterr().out
