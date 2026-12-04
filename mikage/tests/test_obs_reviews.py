"""
確認の流れ (core/obs/reviews.py, core/obs/review_flow.py; tsudo 2026-12-05):
records' states as saved, a 担当's 完了 put in the queue by image × 地域,
訂正 and 同定 queued, 確認済み・差し戻し・変更前に戻す, external records.
"""
from datetime import datetime, timezone

import pytest

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs import external_import as ei
from mikage.core.obs.alerts import NamedArea
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.model import Observation, ObservationVocabulary, observation_store_of
from mikage.core.obs.reviews import (
    ASSIGNMENT, CORRECTION, DEFAULT_REVIEW_FIELDS, DONE, IDENTIFY, RETURNED, REVIEWING, WAITING, WORKING, UnitArea,
    changed_fields, restored, review_table_of, unit_areas,
)
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalTaxonomyStore, ReviewTaken
from mikage.tests.fake_esri import FakeEsri, FakeLayer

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
        b = ObservationBook(store, LocalAreaStore(self.db, "x"), LocalTaxonomyStore(self.db, "x"), ObservationVocabulary(),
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
    c = review_table_of({"url": REVIEWS, "areaWhere": "CATEGORY_ID IN ('C1')", "clusterMeters": 2000, "skipRecorders": ["外部A"]},
                        problems, "r")
    assert not problems and (c.area_where, c.cluster_m, c.buffer_m, c.skip_recorders) == ("CATEGORY_ID IN ('C1')", 2000.0, 500.0, ("外部A",))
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
    assert (row["REVIEW_KIND"], row["STATE"], row["SUBJECT_USER"], row["CHECK_NOTES"]) == (ASSIGNMENT, WAITING, "田中", "点検: 注意なし")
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


def test_a_sure_record_changed_is_a_correction_with_its_values_before(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    [r] = book.submit_work("d1", "d1.tif", mine_of("田中"))
    book.finish_review(book.take_review(r, self_review=True))
    sato = world.book("佐藤")
    changed = sato.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="航行"), editing=sato.record(a.id))
    assert world.state(changed.id) == WAITING
    [c] = [x for x in sato.reviews.find() if x.kind == CORRECTION]
    assert (c.state, c.subjects, c.record_ids, c.before) == (WAITING, ("佐藤",), (a.id,), {a.id: {"activity": "停泊"}})
    # Changed again before anyone takes it: the first values before stay.
    sato.update_many([a.id], confidence="推定")
    [c] = [x for x in sato.reviews.find() if x.kind == CORRECTION]
    assert c.before[a.id] == {"activity": "停泊", "confidence": ""}
    # Sent back: 「変更前に戻す」 puts the sure values back.
    back = book.return_review(book.take_review(c), "航行の根拠がない")
    assert sato.undo_review(back)
    assert (sato.record(a.id).activity, sato.record(a.id).confidence, world.state(a.id)) == ("停泊", "", DONE)
    assert any(x["PREVIOUS_ID"] == c.id and x["STATE"] == DONE for x in world.rows())
    # A record kept before the reviews (no state) is sure too.
    world.records.add({"OBS_ID": "old", "IMAGE_ID": "d1", "OBJECT_ID": "T", "OBJECT_NAME": "古い", "KIND": "船舶", "PRESENT": 1,
                       "UPDATED_AT": day(2)}, {"x": 139.7, "y": 35.6})
    sato.reload()
    assert sato.remove([sato.record("old")])
    assert world.state("old") == WAITING
    assert [x for x in sato.reviews.find() if x.kind == CORRECTION and "old" in x.record_ids][0].before["old"] == {"deleted_at": None}


def test_identifying_a_thing_is_reviewed_once(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="不明船", kind="船舶"))
    assert book.rename(a.object_id, "いずも", "船舶 > 護衛艦", basis="光学で確認", confidence="確定")
    [r] = [x for x in book.reviews.find() if x.kind == IDENTIFY]
    assert (r.object_id, r.before, r.basis, r.confidence, r.record_ids) == (a.object_id, {a.object_id: {"kind": "船舶"}}, "光学で確認",
                                                                             "確定", (a.id,))
    # The record's own state is its 判読's: not changed by the 同定.
    assert world.state(a.id) == WORKING
    sent_back = world.book("佐藤").return_review(world.book("佐藤").take_review(r), "根拠が弱い")
    assert book.undo_review(sent_back)
    assert book.record(a.id).kind == "船舶" and len([x for x in book.reviews.find() if x.kind == IDENTIFY]) == 2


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
    # 判読 before and after.
    moved = Observation(**{**near1.__dict__, "lon": 139.8, "activity": "航行"})
    assert changed_fields(near1, moved) == {"lon": 139.70, "activity": ""}
    assert restored(moved, changed_fields(near1, moved)) == near1
