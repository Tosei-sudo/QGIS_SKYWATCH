"""
確認の流れ (core/obs/reviews.py, core/obs/review_flow.py; tsudo 2026-12-05):
records' states as saved, a 担当's 完了 put in the queue by image × 地域,
確認済み・差し戻し, external records; what is changed later (統合, 同定, a
sure record put right) not reviewed (tsudo 2026-12-05).
"""
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs import external_import as ei
from mikage.core.obs.alerts import NamedArea
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.model import Observation, observation_store_of
from mikage.core.obs.reviews import (
    DEFAULT_REVIEW_FIELDS, DONE, RETURNED, REVIEWING, WAITING, WORKING, UnitArea, read_changed, review_table_of, unit_areas,
)
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalTaxonomyStore, ReviewTaken
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.obs_classes import vocabulary_with

OBS_URL = "https://x/FeatureServer/0"
REVIEWS = "https://x/FeatureServer/7"
FIELDS = ["OBS_ID", "IMAGE_ID", "IMAGE_NAME", "IMAGE_TIME", "OBJECT_ID", "OBJECT_NAME", "KIND", "READ_KIND", "ACTIVITY", "PRESENT",
          "NOTE", "OBSERVER", "UPDATED_BY", "CREATED_AT", "UPDATED_AT", "DELETED_AT", "REVIEW_STATE", "CONFIDENCE"]


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


def _type(name: str) -> str:
    if name.endswith("_AT") or name == "IMAGE_TIME":
        return "esriFieldTypeDate"
    return "esriFieldTypeSmallInteger" if name in ("PRESENT", "SELF_REVIEW") else "esriFieldTypeString"


class World:
    def __init__(self, tmp_path, reviews: dict):
        self.fake = FakeEsri()
        self.records = self.fake.add_layer(OBS_URL, FakeLayer({n: _type(n) for n in FIELDS}))
        self.reviews = self.fake.add_layer(REVIEWS, FakeLayer({n: _type(n) for n in DEFAULT_REVIEW_FIELDS.values()}, ""))
        problems: list[str] = []
        self.config = observation_store_of({"url": OBS_URL, "reviews": {"url": REVIEWS, **reviews}}, problems, 0)
        assert not problems
        self.db = open_local(str(tmp_path / "o.gpkg"))
        self.said: list[str] = []

    def book(self, who: str) -> ObservationBook:
        store = EsriObservationStore(self.config, EsriClient(self.fake))
        b = ObservationBook(store, LocalAreaStore(self.db, "x"), LocalTaxonomyStore(self.db, "x"), vocabulary_with("船舶 > 護衛艦"),
                            observer=lambda: who, prefs=Prefs(), say=self.said.append)
        b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.0, 35.0, 140.0, 36.0], "L1")], "L1")
        b.reload()
        return b

    def rows(self):
        return [r["attributes"] for r in self.reviews.rows]

    def state(self, record_id: str) -> str:
        return next(r["attributes"]["REVIEW_STATE"] for r in self.records.rows if r["attributes"]["OBS_ID"] == record_id)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, {"skipKinds": ["車両"]})
    yield w
    w.db.close()


def mine_of(name):
    return lambda n: n == name


def test_the_settings_are_read_and_wrong_ones_told():
    problems: list[str] = []
    c = review_table_of({"url": REVIEWS, "areaWhere": "CATEGORY_ID IN ('C1')", "clusterMeters": 2000, "skipKinds": ["車両"]},
                        problems, "r")
    assert not problems and (c.area_where, c.cluster_m, c.buffer_m, c.skip_kinds) == ("CATEGORY_ID IN ('C1')", 2000.0, 500.0, ("車両",))
    # skipRecorders: no longer used (2026-12-07: the teams' 二重確認); told, the rest read.
    c = review_table_of({"url": REVIEWS, "skipRecorders": ["外部A"]}, problems, "r")
    assert c is not None and problems == ["r.skipRecorders は使わなくなった（2026-12-07 から、二重確認はチームごと: "
                                          "撮像依頼 ▸ チーム… の「観測記録を二重確認する」）"]
    problems.clear()
    assert review_table_of({"url": REVIEWS, "clusterMeters": -1, "odd": 1}, problems, "r") is not None and len(problems) == 2
    problems.clear()
    observation_store_of({"url": OBS_URL, "reviews": OBS_URL}, problems, 0)
    assert problems == ["observationStores[0].reviews は観測記録とは別のテーブルで指定"]


def test_a_new_record_is_being_worked_on_and_completing_puts_its_area_in_the_queue(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶"))
    b = book.submit(139.71, 35.60, FormValues(object="むらさめ", kind="船舶"))
    car = book.submit(139.90, 35.90, FormValues(object="車", kind="車両"))
    assert world.state(a.id) == WORKING
    reviews = book.submit_work("d1", "d1.tif", mine_of("田中"), check_notes="点検: 注意なし")
    # One virtual area (the two ships close together); the car left out of reviewing: sure at once.
    assert len(reviews) == 1 and set(reviews[0].record_ids) == {a.id, b.id} and reviews[0].area_id.startswith("VA-")
    assert (world.state(a.id), world.state(car.id)) == (WAITING, DONE)
    [row] = world.rows()
    assert (row["STATE"], row["SUBJECT_USER"], row["CHECK_NOTES"]) == (WAITING, "田中", "点検: 注意なし")
    # The state is written alone: not who changed it nor when.
    assert next(r["attributes"]["UPDATED_BY"] for r in world.records.rows if r["attributes"]["OBS_ID"] == a.id) == "田中"
    # Done again (the 担当 could not be written): nothing put twice.
    assert book.submit_work("d1", "d1.tif", mine_of("田中")) == [] and len(world.rows()) == 1


def test_an_area_waits_until_everyone_recording_there_is_done(world):
    tanaka, suzuki = world.book("田中"), world.book("鈴木")
    named = [NamedArea("横須賀港", [[[139.6, 35.5], [139.8, 35.5], [139.8, 35.7], [139.6, 35.7], [139.6, 35.5]]], size=10, box=(139.6, 35.5, 139.8, 35.7),
                       attributes={"NAMED_AREA_ID": "NA-1"}, roles={"id": "NAMED_AREA_ID"})]
    mine = tanaka.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶"))
    theirs = suzuki.submit(139.72, 35.61, FormValues(object="いずも", kind="船舶"))
    tanaka.reload()
    assert tanaka.submit_work("d1", "d1.tif", mine_of("田中"), areas_for=lambda _p: named) == []
    assert world.state(mine.id) == WAITING and not world.rows()
    suzuki.reload()
    [r] = suzuki.submit_work("d1", "d1.tif", mine_of("鈴木"), areas_for=lambda _p: named)
    assert (r.area_id, r.area_name, set(r.record_ids), set(r.subjects)) == ("NA-1", "横須賀港", {mine.id, theirs.id}, {"田中", "鈴木"})


def test_reviewing_finishing_and_sending_back(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶"))
    [r] = book.submit_work("d1", "d1.tif", mine_of("田中"))
    reviewer = world.book("佐藤")
    taken = reviewer.take_review(r)
    assert taken.state == REVIEWING and taken.reviewer == "佐藤" and not taken.self_review
    # Someone else meanwhile: told.
    with pytest.raises(ReviewTaken):
        world.book("鈴木").take_review(r)
    back = reviewer.return_review(taken, "位置がずれている", findings={a.id: "艦首の位置"})
    assert back.state == RETURNED and world.state(a.id) == RETURNED
    with pytest.raises(ValueError):
        reviewer.return_review(taken, " ")
    # Put right and done again: a new review following the one sent back.
    book.reload()
    assert book.returned_to(book.reviews.find(), ["田中"])[0].id == r.id
    fixed = book.submit(139.701, 35.60, FormValues(object="あおば", kind="船舶"), editing=book.record(a.id))
    assert world.state(fixed.id) == WORKING
    [again] = book.submit_work("d1", "d1.tif", mine_of("田中"))
    assert again.previous == r.id and again.id != r.id
    assert book.returned_to(book.reviews.find(), ["田中"]) == []
    # One's own work may be reviewed, said on the review (tsudo 2026-12-05).
    own = book.take_review(again, self_review=True)
    assert own.self_review
    book.finish_review(own)
    assert world.state(a.id) == DONE
    assert {x["STATE"] for x in world.rows()} == {RETURNED, DONE}


def test_a_sure_record_changed_later_stays_sure_and_is_not_reviewed(world):
    # tsudo 2026-12-05: 外因（モノの統合や、判明による書き換え、遡った修正）は確認に回す必要ない (not holding the image's 担当).
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    b = book.submit(139.71, 35.60, FormValues(object="あおば2", kind="船舶"))
    [r] = book.submit_work("d1", "d1.tif", mine_of("田中"))
    book.finish_review(book.take_review(r, self_review=True))
    sato = world.book("佐藤")
    changed = sato.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="航行"), editing=sato.record(a.id))
    assert world.state(changed.id) == DONE and sato.record(a.id).activity == "航行"
    sato.update_many([a.id], confidence="推定")
    assert sato.merge(b.object_id, a.object_id)
    assert sato.rename(a.object_id, "いずも", "船舶 > 護衛艦", basis="光学で確認", confidence="確定")
    assert (world.state(a.id), world.state(b.id), sato.record(b.id).kind) == (DONE, DONE, "船舶 > 護衛艦")
    # A record kept before the reviews (no state) is sure too: deleting it is not reviewed either.
    world.records.add({"OBS_ID": "old", "IMAGE_ID": "d1", "OBJECT_ID": "T", "OBJECT_NAME": "古い", "KIND": "船舶", "PRESENT": 1,
                       "UPDATED_AT": day(2)}, {"x": 139.7, "y": 35.6})
    sato.reload()
    assert sato.remove([sato.record("old")])
    # Nothing more in the queue than the 担当's review.
    assert [x["REVIEW_ID"] for x in world.rows()] == [r.id]


def test_a_sure_record_put_right_on_an_image_one_holds_is_reviewed_again(world):
    # tsudo 2026-12-05 「担当中の画像の分は回す」: put right by hand there, 作業中 again and in the queue at the 完了.
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    b = book.submit(139.71, 35.60, FormValues(object="不明船", kind="船舶"))
    [r] = book.submit_work("d1", "d1.tif", mine_of("田中"))
    book.finish_review(book.take_review(r, self_review=True))
    sato = world.book("佐藤")
    sato.holds_image = lambda image_id: image_id == "d1"
    # 同定 and 統合 there are not (what was found out, not what was seen).
    assert sato.rename(b.object_id, "いずも", "船舶 > 護衛艦")
    assert world.state(b.id) == DONE
    # Unchanged (only saved again): sure still.
    sato.update(a.id, activity="停泊")
    assert world.state(a.id) == DONE
    sato.update(a.id, activity="航行")
    assert world.state(a.id) == WORKING
    # Sent behind the screen (送信中) alike.
    held = sato.hold_submit(139.71, 35.60, FormValues(object="いずも", kind="船舶 > 護衛艦", activity="航行"), editing=sato.record(b.id))
    assert held.record.review_state == WORKING
    sato.send_held()
    assert world.state(b.id) == WORKING
    # Its 完了: 佐藤's to finish (田中 holds the image no more), a new review following the first.
    [again] = sato.submit_work("d1", "d1.tif", mine_of("佐藤"), holders=lambda: ["佐藤"])
    assert set(again.record_ids) == {a.id, b.id} and again.subjects == ("田中",) and again.previous == ""
    assert (world.state(a.id), world.state(b.id)) == (WAITING, WAITING)


def test_a_waiting_record_changed_by_a_person_is_worked_on_again_not_by_a_merge_or_an_identification(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    b = book.submit(139.71, 35.60, FormValues(object="不明船", kind="船舶"))
    c = book.submit(139.72, 35.60, FormValues(object="むらさめ", kind="船舶"))
    [r] = book.submit_work("d1", "d1.tif", mine_of("田中"))
    # 同定 and 統合 (what was found out later) leave them 確認待ち: the reviewer sees them as they are now.
    assert book.rename(b.object_id, "いずも", "船舶 > 護衛艦")
    assert book.merge(c.object_id, a.object_id)
    assert (world.state(b.id), world.state(c.id)) == (WAITING, WAITING)
    # Saved again unchanged: still 確認待ち. Put right by hand: 作業中 again, 確認待ち at the next 完了.
    book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"), editing=book.record(a.id))
    assert world.state(a.id) == WAITING
    book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="航行"), editing=book.record(a.id))
    assert world.state(a.id) == WORKING
    book.submit_work("d1", "d1.tif", mine_of("田中"))
    assert world.state(a.id) == WAITING and [x["REVIEW_ID"] for x in world.rows()] == [r.id]


def test_records_a_system_sends_wait_by_system_and_image(world):
    store = EsriObservationStore(world.config, EsriClient(world.fake))
    rows = [Observation(f"x{i}", "d1", "d1.tif", day(1), f"T{i}", "船", "船舶", "", True, "", 139.7, 35.6, day(2), day(2),
                        recorded_by="判読システムA") for i in range(2)]
    from mikage.core.obs.ai_origin import AiOrigin

    rows = [Observation(**{**o.__dict__, "ai": AiOrigin("外部判読", layer="判読システムA", result_id=o.id)}) for o in rows]
    outcomes = [ei.Outcome(i, o.id, ei.NEW, record=o) for i, o in enumerate(rows)]
    ei.apply(store, outcomes)
    [r] = world.rows()
    assert (r["SUBJECT_USER"], r["AREA_ID"], r["STATE"]) == ("判読システムA", "system:判読システムA", WAITING)
    assert world.state("x0") == WAITING


def test_areas_of_the_records():
    def o(i, lon, lat):
        return Observation(f"r{i}", "B", "b.tif", 1, f"t{i}", "", "船舶", "", True, "", lon, lat, 1, 1)

    near1, near2, far = o(1, 139.70, 35.60), o(2, 139.71, 35.60), o(3, 139.90, 35.90)
    areas = unit_areas([near1, near2, far], [])
    assert areas["r1"] == areas["r2"] != areas["r3"] and areas["r1"].contains(139.705, 35.60)
    # A record inside a virtual area already reviewed joins it.
    kept = UnitArea("VA-OLD", "仮想地域", ((139.89, 35.89), (139.91, 35.89), (139.91, 35.91), (139.89, 35.91), (139.89, 35.89)))
    assert unit_areas([far], [], [kept])["r3"].id == "VA-OLD"
    # What a record says changed, or only who or when.
    assert read_changed(near1, Observation(**{**near1.__dict__, "lon": 139.8}))
    assert not read_changed(near1, Observation(**{**near1.__dict__, "updated_at": 9, "updated_by": "x", "review_state": WORKING}))


# ---- 通報・書き出し by the state (段階 4) ----------------------------------------------------------


def _states() -> list[Observation]:
    base = dict(image_id="IMG1", image_name="a.tif", image_time=day(1), kind="船舶", activity="停泊", present=True, note="", created_at=day(1),
                updated_at=day(1))
    return [Observation(id=i, object_id=f"T{i}", object_name=i, lon=139.7, lat=35.6, review_state=s, **base)
            for i, s in (("w", "作業中"), ("q", "確認待ち"), ("r", "差し戻し"), ("d", "確認済み"), ("o", ""))]


def test_alerts_mark_what_is_not_looked_over_and_leave_a_sure_line_as_before():
    from mikage.core.obs.alerts import AlertFormat, AlertItem, AlertField, Moment, build_lines

    rows = _states()
    items = [AlertItem(record=o) for o in rows]
    default = AlertFormat("既定")
    lines = build_lines(items, default, Moment(now=day(2)))
    # 作業中も通報に使う（未確認の印付き）: the mark last, and only on those not looked over.
    assert [line.endswith("|未確認") for line in lines] == [True, True, True, False, False]
    assert lines[3].count("|") == lines[0].count("|") - 1
    own = AlertFormat("独自", fields=[AlertField(source="objectName"), AlertField(source="reviewState"), AlertField(source="unconfirmed")])
    assert build_lines(items, own, Moment(now=day(2))) == ["w|作業中|未確認", "q|確認待ち|未確認", "r|差し戻し|未確認", "d|確認済み|", "o||"]


def test_exports_leave_work_in_progress_out_unless_asked():
    from mikage.core.obs.csv import observations_csv
    from mikage.core.obs.export import BUILTIN_JSON, ExportContext, ExportFilter, builtin_formats, items_of, render, select_records

    rows = _states()
    assert [o.id for o in select_records(rows, ExportFilter())] == ["d", "o", "q", "r"]
    assert [o.id for o in select_records(rows, ExportFilter(review="sure"))] == ["d", "o"]
    assert len(select_records(rows, ExportFilter(review="all"))) == 5
    fmt = next(f for f in builtin_formats() if f.name == BUILTIN_JSON)
    out = render(items_of(select_records(rows, ExportFilter())), ExportContext(fmt, ExportFilter(), day(3)))
    data = json.loads(out.text)
    assert [d["REVIEW_STATE"] for d in data] == ["確認済み", "", "確認待ち", "差し戻し"] and list(data[0])[-5] == "REVIEW_STATE"
    # The standard CSV: a column while some record has a state (a store without the reviews: as before).
    head = observations_csv(rows).splitlines()[0]
    assert head.endswith("継続の判定,消失・不在,確認の状態")
    assert "確認の状態" not in observations_csv([replace(o, review_state="") for o in rows]).splitlines()[0]


def test_a_record_changed_after_it_was_reported_is_taken_again_as_a_correction():
    # tsudo 2026-12-05: 訂正の場合、通報に、その趣旨の文言（コンフィグで指定）を入れられるように.
    from mikage.core.obs.alerts import AlertFormat, AlertSettings, Moment, alert_format_of, build_lines, select

    rows = [replace(o, review_state="") for o in _states()[3:]]  # d, o: sure, made on day 1
    fixed = replace(rows[0], updated_at=day(5), activity="航行")
    settings = AlertSettings(present_only=True)
    reported = {"d": day(2), "o": day(2)}
    # Reported, then changed on day 5: taken again (the period by its change), the other not.
    items = select([fixed, rows[1]], settings, reported=set(reported), start=day(4), end=day(6), reported_at=reported)
    assert [(i.record.id, i.correction) for i in items] == [("d", True)]
    assert select([fixed, rows[1]], settings, reported=set(reported), start=day(4), end=day(6)) == []
    problems = []
    fmt = alert_format_of({"name": "速報", "correctionText": "【訂正】", "fields": [{"source": "correction", "omitEmpty": True}, "objectName", "activity"]},
                          problems, "f")
    assert problems == [] and build_lines(items, fmt, Moment(now=day(6))) == ["【訂正】|d|航行"]
    assert build_lines(items, AlertFormat("既定"), Moment(now=day(6)))[0].endswith("|訂正")
    alert_format_of({"name": "x", "correctionText": ""}, problems, "f")
    assert problems == ["f.correctionText は訂正の行に入れる文字列（「【訂正】」など）で指定"]


# ---- 過去の記録の移行 (tools/arcgis/obs_quality_migrate.py; tsudo 2026-12-05) ----------------------------


class _Field:
    def __init__(self, name):
        self.name = name


class _Cursor:
    def __init__(self, rows, names, write=False):
        self.rows, self.names, self.write, self.i = rows, names, write, -1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for self.i, r in enumerate(self.rows):
            yield [r.get(n) for n in self.names]

    def updateRow(self, row):
        assert self.write
        self.rows[self.i].update(zip(self.names, row))


class _Arcpy:
    """A file geodatabase's tables ({name: [{field: value}]}) as the tool reads and writes them."""

    def __init__(self, tables):
        self.tables, self.updated = tables, []
        arcpy = self

        class da:
            @staticmethod
            def SearchCursor(path, names):
                return _Cursor(arcpy._table(path)["rows"], names)

            @staticmethod
            def UpdateCursor(path, names):
                arcpy.updated.append(path.rsplit("\\", 1)[-1])
                return _Cursor(arcpy._table(path)["rows"], names, write=True)

        self.da = da

    def _table(self, path):
        return self.tables[path.rsplit("\\", 1)[-1]]

    def Exists(self, path):
        return path.rsplit("\\", 1)[-1] in self.tables

    def ListFields(self, path):
        return [_Field(n) for n in self._table(path)["fields"]]


@pytest.fixture
def migrate(monkeypatch):
    import os
    import sys

    tools = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "arcgis")
    monkeypatch.syspath_prepend(tools)
    import obs_quality_migrate

    yield obs_quality_migrate
    sys.modules.pop("obs_quality_migrate", None)


def test_the_migration_makes_the_records_kept_before_sure_and_fills_the_read_kind(migrate, monkeypatch, capsys):
    rows = [{"OBS_ID": "r1", "KIND": "船舶 > 護衛艦", "READ_KIND": None, "REVIEW_STATE": None, "UPDATED_AT": day(1)},
            {"OBS_ID": "r2", "KIND": "船舶 > 護衛艦", "READ_KIND": "船舶", "REVIEW_STATE": ""},
            {"OBS_ID": "r3", "KIND": "船舶", "READ_KIND": "", "REVIEW_STATE": WORKING},
            {"OBS_ID": "r4", "KIND": "", "READ_KIND": None, "REVIEW_STATE": WAITING},
            {"OBS_ID": "r5", "KIND": "航空機", "READ_KIND": "航空機", "REVIEW_STATE": DONE}]
    reviews = [{"REVIEW_ID": "v1", "STATE": WAITING, "NOTE": None}, {"REVIEW_ID": "v2", "STATE": RETURNED, "NOTE": "位置"},
               {"REVIEW_ID": "v3", "STATE": DONE, "NOTE": None}]
    arcpy = _Arcpy({"TBL_OBSERVATION": {"fields": ["OBJECTID", "OBS_ID", "KIND", "READ_KIND", "REVIEW_STATE", "UPDATED_AT"], "rows": rows},
                    "TBL_OBS_REVIEW": {"fields": ["REVIEW_ID", "STATE", "DONE_AT", "NOTE"], "rows": reviews}})
    monkeypatch.setitem(__import__("sys").modules, "arcpy", arcpy)
    p = migrate.plan(rows)
    assert p.changes == {"r1": {"REVIEW_STATE": DONE, "READ_KIND": "船舶 > 護衛艦"}, "r2": {"REVIEW_STATE": DONE},
                         "r3": {"READ_KIND": "船舶"}}
    assert (p.states, p.read_kinds, p.no_kind, dict(p.left)) == (2, 2, 1, {WORKING: 1, WAITING: 1})
    # A try first: nothing changed.
    base = ["--workspace", "C:/gis/test.gdb", "--no-class-ids"]
    assert migrate.main([*base, "--dry-run"]) == 0 and arcpy.updated == []
    assert "3 件が変わる" in capsys.readouterr().out
    migrate.main(base)
    assert [(r["REVIEW_STATE"], r["READ_KIND"]) for r in rows] == [
        (DONE, "船舶 > 護衛艦"), (DONE, "船舶"), (WORKING, "船舶"), (WAITING, None), (DONE, "航空機")]
    assert rows[0]["UPDATED_AT"] == day(1) and [r["STATE"] for r in reviews] == [WAITING, RETURNED, DONE]
    # Again: only what is left (the states not sure), asked for (--all-states), the open reviews closed too.
    assert not migrate.plan(rows).changes
    migrate.main([*base, "--all-states"])
    assert [r["REVIEW_STATE"] for r in rows] == [DONE] * 5
    assert [r["STATE"] for r in reviews] == [DONE] * 3 and reviews[0]["NOTE"] == "移行で確認済み"
    assert reviews[1]["NOTE"] == "位置（移行で確認済み）" and reviews[0]["DONE_AT"] is not None and reviews[2].get("DONE_AT") is None
    # The 同定 (class_ids.py) skipped without a classification table, and a table without the columns stopped.
    capsys.readouterr()
    migrate.main(base[:2])
    assert "同定（分類 ID・個体 ID）:\n  飛ばした（分類体系の表がない" in capsys.readouterr().out
    arcpy.tables["TBL_OBSERVATION"]["fields"].remove("REVIEW_STATE")
    with pytest.raises(SystemExit, match="REVIEW_STATE がない"):
        migrate.main(base)
