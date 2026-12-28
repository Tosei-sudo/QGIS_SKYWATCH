"""
The panel's workings without the screen (core/obs/book.py) over the local
GeoPackage, and when images were taken (core/obs/image_time.py).
"""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from mikage.core.gpkg import open_local
from mikage.core.obs import book as book_module
from mikage.core.obs.activities import ActivityRow, activity_entries, activity_text
from mikage.core.obs.areas import box_ring
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs, joined_image
from mikage.core.obs.image_time import image_time, metadata_items_of_xml, nitf_time, time_from_metadata, time_from_name
from mikage.core.time_text import parse_time
from mikage.core.obs.model import ObservationVocabulary
from mikage.core.obs.report import ReportOptions
from mikage.core.obs.stores import LocalAreaStore, LocalObservationStore, LocalTaxonomyStore
from mikage.core.obs.taxonomy import Taxon, find, kind_of
from mikage.tests.obs_classes import vocabulary_with


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    prefs = Prefs()
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), vocabulary_with("船舶 > 護衛艦", "船舶 > タンカー", "船舶 > 漁船", "船舶 > 支援船"),
                        observer=lambda: "田中", prefs=prefs, say=said.append)
    b.said = said
    b.reload()
    images = [ObservedImage("d3", "d3.tif", day(3), [139.6, 35.5, 139.8, 35.7], "L3"), ObservedImage("d1", "d1.tif", day(1), None, "L1"),
              ObservedImage("dx", "dx.tif", None, None, "LX")]
    b.set_open_images(images, "L1")
    yield b
    db.close()


def test_steps_through_the_images_in_time_order_and_types_a_time(book):
    assert [i.id for i in book.images] == ["d1", "d3", "dx"]
    assert book.current.id == "d1"
    assert book.step(1).id == "d3" and book.step(1).id == "dx" and book.step(1).id == "dx"
    rec = book.submit(139.7, 35.6, FormValues(object="", kind="船舶"))
    # No name typed: the class's name (only individuals are told apart by name, 2026-11-18).
    assert rec.image_time is None and rec.object_name == "船舶"
    # The time typed goes to the image and to its records made without one.
    book.set_image_time(day(2))
    assert [i.id for i in book.images] == ["d1", "dx", "d3"]
    assert book.current.id == "dx" and book.current.origin == "manual"
    assert book.record(rec.id).image_time == day(2)


def test_a_records_images_in_its_folder_are_one_image_to_record_on(book):
    """tsudo 2026-11-09: a catalog record whose folder has several images is recorded on as one image, not file by file."""
    tiles = [ObservedImage("R", "R1C2.tif", None, [139.7, 35.5, 139.8, 35.6], "T2", "metadata"),
             ObservedImage("R", "R1C1.tif", day(2), [139.6, 35.5, 139.7, 35.6], "T1", "layer")]
    scene = joined_image(tiles, "SCENE_R")
    assert (scene.id, scene.name, scene.time, scene.origin) == ("R", "SCENE_R", day(2), "layer")
    assert scene.box == [139.6, 35.5, 139.8, 35.6] and scene.layer_id == "T2" and scene.layer_ids == ("T2", "T1") and scene.file
    assert joined_image(tiles).name == "R1C2.tif"
    assert ObservedImage("d1", "d1.tif", None, None, "L1").layer_ids == ("L1",) and ObservedImage("x", "x").layer_ids == ()
    others = [i for i in book.images if i.file]
    book.set_open_images(others + [scene], "T1")
    assert [i.id for i in book.images] == ["d1", "R", "d3", "dx"]
    # Any of its layers chosen: that image; recorded on it as the record (its folder's name).
    assert book.go_to_layer("L1") and book.current.id == "d1"
    assert book.go_to_layer("T1") and book.current is scene
    rec = book.submit(139.75, 35.55, FormValues(object="", kind="船舶"))
    assert (rec.image_id, rec.image_name, rec.image_time) == ("R", "SCENE_R", day(2))
    # One of its files closed: still the image recorded on.
    book.set_open_images(others + [joined_image(tiles[1:], "SCENE_R")])
    assert book.current.id == "R" and book.current.layer_ids == ("T1",)
    assert [o.id for o in book.here()] == [rec.id]
    book.set_open_images(others)
    assert book.current.id == "d1"


def test_records_carries_over_and_marks_gone(book):
    a = book.submit(139.7, 35.6, FormValues(object="あおば", kind="船舶 > 護衛艦", activity="停泊", confidence="推定"))
    assert (a.recorded_by, a.updated_by, a.confidence) == ("田中", "田中", "推定")
    assert book.last.kind == "船舶 > 護衛艦" and book.last.confidence == "推定"
    book.submit(139.9, 35.6, FormValues(object="遠い", kind="船舶"))
    book.step(1)
    # d3's footprint holds あおば, not the far one.
    assert [c.source.object_name for c in book.carried()] == ["あおば"]
    carried = book.carry(a.object_id, True, activity="航行")
    assert carried.object_id == a.object_id and carried.activity == "航行" and carried.image_id == "d3"
    book.step(1)
    gone = book.carry(a.object_id, False)
    assert gone.present is False and gone.activity == ""
    flow = book.flow(a.object_id)
    assert [s.activity for s in flow.steps] == ["停泊", "航行", ""] and flow.present is False


def test_carrying_over_keeps_the_note_and_activity_but_not_on_what_is_gone(book):
    """tsudo 2026-12-17: 「継続のとき、備考とか活動とかそのへんも引き継いて欲しい」: every way of 継続 keeps the note."""
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶 > 護衛艦", activity="停泊", note="岸壁の北", confidence="推定"))
    b = book.submit(139.71, 35.61, FormValues(object="むらさめ", kind="船舶 > 護衛艦", activity="航行", note="出港直後"))
    c = book.submit(139.72, 35.62, FormValues(object="船A", kind="船舶", activity="停泊", note="錨泊"))
    book.step(1)
    # The row's 継続, 「すべて継続」.
    assert (book.carry(a.object_id).note, book.carry(a.object_id) is None) == ("岸壁の北", True)
    made = book.carry_all(lambda x: x.source.object_id == b.object_id)
    assert [(o.activity, o.note) for o in made] == [("航行", "出港直後")]
    # The form's 継続 (its note filled in from the record carried over): as typed; 消失 or 不可 with it as it was: none.
    src = next(x.source for x in book.carried() if x.source.object_id == c.object_id)
    gone = book.submit(src.lon, src.lat, FormValues(object="船A", kind="船舶", activity="停泊", note="錨泊"), present=False, source=src)
    assert (gone.present, gone.activity, gone.note) == (False, "", "")
    book.step(1)
    src = next(x.source for x in book.carried() if x.source.object_id == a.object_id)
    kept = book.submit(src.lon, src.lat, FormValues(object="あおば", kind="船舶 > 護衛艦", activity="停泊", note="岸壁の北・タグボート"), source=src)
    assert (kept.object_id, kept.note) == (a.object_id, "岸壁の北・タグボート")
    # Written for its 消失: kept.
    src = next(x.source for x in book.carried() if x.source.object_id == b.object_id)
    said = book.submit(src.lon, src.lat, FormValues(object="むらさめ", kind="船舶", note="曳航された"), present=False, source=src)
    assert said.note == "曳航された"
    # 「すべて消失」: none.
    book.set_open_images(book.images + [ObservedImage("d9", "d9.tif", day(9), [139.6, 35.5, 139.8, 35.7], "L9")])
    assert book.go_to("d9")
    assert [(o.object_id, o.note) for o in book.absent_all(lambda x: x.source.object_id == a.object_id)] == [(a.object_id, "")]


def test_an_ai_result_taken_as_carried_over_has_its_own_note_else_the_one_carried_over_and_its_parts(book):
    from mikage.core.obs.parts import PartValue, values_json
    ramp = (PartValue("ramp", "ランプ", "上げ"),)
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶 > 護衛艦", activity="停泊", note="岸壁の北", parts=values_json(ramp)))
    assert a.parts == ramp
    c = book.submit(139.72, 35.62, FormValues(object="船A", kind="船舶", activity="停泊", note="錨泊"))
    book.step(1)
    last = {x.source.object_id: x.source for x in book.carried()}
    entry = SimpleNamespace(lon=139.70, lat=35.60, object="", kind="", activity="", confidence="", note="", length=None, heading=None,
                            width=None, carry=last[a.object_id])
    said = SimpleNamespace(**{**vars(entry), "note": "船尾が欠け", "lat": 35.62, "carry": last[c.object_id]})
    made = book.add_many([entry, said])
    assert [(o.object_id, o.activity, o.note) for o in made] == [(a.object_id, "停泊", "岸壁の北"), (c.object_id, "停泊", "船尾が欠け")]
    # Its 可動部 as the list's 継続 (tsudo 2026-12-17).
    assert [o.parts for o in made] == [ramp, ()]


def test_remembers_what_the_next_record_offers_per_store_across_sessions(book):
    book.remember(kind="船舶 >  護衛艦 ", activity="停泊", confidence="推定")
    assert (book.last.kind, book.last.activity, book.last.confidence) == ("船舶 > 護衛艦", "停泊", "推定")
    # Only what is given changes.
    book.remember(kind="航空機")
    assert (book.last.kind, book.last.activity) == ("航空機", "停泊")
    # A new book of the same store (the next session) starts with it; another store does not.
    again = ObservationBook(book.store, book.area_store, book.taxonomy_store, ObservationVocabulary(), prefs=book.prefs)
    assert (again.last.kind, again.last.activity, again.last.confidence) == ("航空機", "停泊", "推定")
    book.prefs.set(f"last_values/{book.store.label}", "壊れた値")
    assert ObservationBook(book.store, book.area_store, book.taxonomy_store, ObservationVocabulary(), prefs=book.prefs).last == FormValues()


def test_carries_all_and_a_cloud_is_deleted_marked_and_brought_back(book):
    a = book.submit(139.70, 35.60, FormValues(object="A", kind="船舶"))
    b = book.submit(139.75, 35.65, FormValues(object="B", kind="船舶"))
    book.step(1)
    made = book.carry_all()
    assert sorted(o.object_id for o in made) == sorted([a.object_id, b.object_id]) and book.carried() == []
    area = book.add_area(box_ring([139.69, 35.59, 139.72, 35.62]), unseen="雲", note="港の上")
    assert area.recorded_by == "田中" and (area.unseen, area.note) == ("雲", "港の上")
    # Areas are deleted (marked) and brought back.
    assert book.remove_areas([area]) and book.image_areas() == [] and len(book.image_areas(deleted=True)) == 1
    assert book.restore_areas(book.image_areas(deleted=True)) and len(book.image_areas()) == 1


def test_records_every_thing_carried_over_as_gone(book):
    a = book.submit(139.70, 35.60, FormValues(object="A", kind="船舶", activity="停泊"))
    b = book.submit(139.75, 35.65, FormValues(object="B", kind="船舶", activity="航行"))
    c = book.submit(139.71, 35.61, FormValues(object="C", kind="航空機"))
    book.step(1)
    # Only the ones kept (as the list shows them).
    made = book.absent_all(lambda x: x.source.kind == "船舶")
    assert sorted((o.object_id, o.present, o.activity) for o in made) == sorted([(a.object_id, False, ""), (b.object_id, False, "")])
    assert book.status == "2 の対象物を消失として記録"
    assert [x.source.object_id for x in book.carried()] == [c.object_id]
    assert [(o.object_id, o.present) for o in book.absent_all()] == [(c.object_id, False)]
    assert book.carried() == [] and book.absent_all() == []


def test_a_thing_of_an_image_after_is_not_there_yet_not_gone(book):
    """
    不在 (tsudo 2026-12-18, 「場面で言い分ける」): things recorded on day 3 only, marked not there on day 1, are 不在
    (not come yet), by the form, their row and 「すべて」 alike; after day 3 it would be 消失.
    """
    book.step(1)
    a, b, c = (book.submit(139.70 + i / 100, 35.60, FormValues(object=n, kind="船舶")) for i, n in enumerate("ABC"))
    book.step(-1)
    assert book.current.id == "d1" and {x.side for x in book.carried()} == {"after"}
    assert book.absent_word(a.object_id, day(1)) == "不在" and book.absent_word(a.object_id, day(4)) == "消失"
    # Changing its only sighting: then never seen (不在 too, as away_ids); no time: 消失.
    assert book.absent_word(a.object_id, day(3), a.id) == "不在" and book.absent_word(a.object_id, None) == "消失"
    book.submit(139.70, 35.60, FormValues(object="A", kind="船舶"), present=False, source=a)
    assert book.status == "A（不在）を記録"
    book.carry(b.object_id, False)
    assert book.status == "B を不在として記録"
    assert [o.object_id for o in book.absent_all()] == [c.object_id] and book.status == "1 の対象物を不在として記録"
    assert book.away_ids() == {o.id for o in book.here()} and len(book.here()) == 3


def test_a_second_absence_registered_late_is_its_going_and_the_one_after_it_staying_away(book):
    """
    tsudo 2026-12-18: 「画像登録の前後により同じものが2回消失になるけど、これデータガバナンス的にはどうなの？」, card
    「画面と出力で不在に」: seen on day 1, 消失 on day 3; day 2's image comes later and says it was not there either. Both
    records stay; day 2's is now the 消失 and day 3's 不在, worked out again (the stored value is not changed).
    """
    a = book.submit(139.70, 35.60, FormValues(object="A", kind="船舶"))
    book.step(1)
    assert book.current.id == "d3"
    book.carry(a.object_id, False)
    assert book.status == "A を消失として記録"
    [d3] = book.here()
    assert book.away_ids() == set() and book.away_of([d3]) == set()
    images = [ObservedImage("d3", "d3.tif", day(3), [139.6, 35.5, 139.8, 35.7], "L3"), ObservedImage("d1", "d1.tif", day(1), None, "L1"),
              ObservedImage("d2", "d2.tif", day(2), None, "L2")]
    book.set_open_images(images)
    book.step(-1)
    assert book.current.id == "d2" and [c.side for c in book.carried()] == ["before"]
    assert book.absent_word(a.object_id, day(2)) == "消失"
    book.carry(a.object_id, False)
    assert book.status == "A を消失として記録"
    [d2] = book.here()
    assert book.away_ids() == {d3.id} and book.away_of([d2, d3]) == {d3.id}
    # The form on day 3 (changing its record): 不在 now; its saved value is as it was.
    assert book.absent_word(a.object_id, day(3), d3.id) == "不在" and book.record(d3.id).present is False


def test_offers_the_same_thing_and_names_it_by_a_known_name(book):
    a = book.submit(139.7, 35.6, FormValues(object="タンカーA", kind="船舶 > タンカー", length="180", heading="90"))
    book.step(1)
    [c] = book.candidates(139.7, 35.6003, "船舶 > タンカー", 175, 92)
    assert c.object_id == a.object_id and c.reasons[1:] == ["同じ分類", "長さ ±3%", "向き差 2°"]
    # The known name typed: the same thing.
    again = book.submit(139.7, 35.6003, FormValues(object="タンカーA", kind="船舶 > タンカー"))
    assert again.object_id == a.object_id
    # Heading is kept within a turn; a bad length is none.
    odd = book.submit(139.7, 35.6, FormValues(object="", kind="船舶", length="-3", heading="-90"))
    assert odd.length is None and odd.heading == 270


def test_changes_deletes_restores_renames_and_merges(book):
    a = book.submit(139.7, 35.6, FormValues(object="A", kind="船舶"))
    b = book.submit(139.8, 35.6, FormValues(object="B", kind="船舶 > 漁船"))
    assert book.update(a.id, note="直した", kind="船舶 ›  支援船").kind == "船舶 > 支援船"
    with pytest.raises(ValueError):
        book.update(a.id, id="x")
    assert book.move(a.id, 139.71, 35.61).lon == 139.71
    assert book.remove([book.record(a.id)]) and book.record(a.id).deleted_at is not None
    assert book.here() == [book.record(b.id)] and len(book.here(deleted=True)) == 2
    assert book.restore([book.record(a.id)]) and book.record(a.id).deleted_at is None
    assert book.rename(b.object_id, "第一丸")
    assert book.flow(b.object_id).name == "第一丸"
    assert book.merge(a.object_id, b.object_id)
    [flow] = book.flows()
    assert flow.name == "第一丸" and len(flow.observations) == 2
    # Saved: read back from the GeoPackage.
    book.reload()
    assert [f.name for f in book.flows()] == ["第一丸"]


def test_clears_the_deleted_records_then_everything_for_good(book):
    a = book.submit(139.7, 35.6, FormValues(object="A", kind="船舶"))
    b = book.submit(139.8, 35.6, FormValues(object="B", kind="船舶"))
    kept_area = book.add_area(box_ring([139.69, 35.59, 139.72, 35.62]), unseen="雲")
    gone_area = book.add_area(box_ring([139.79, 35.59, 139.82, 35.62]), unseen="霞")
    book.remove_areas([gone_area])
    book.remove([book.record(a.id)])
    book.list_image("nofile", "nofile.tif", day(5))
    assert book.can_clear()
    # Only the deleted ones: the rest stay, and nothing comes back on reading again.
    assert book.clear(deleted_only=True) == (1, 1)
    assert book.said[-1] == "ローカル の削除済みの記録 1 件・不可範囲など 1 件を消去"
    assert [o.id for o in book.records] == [b.id] and [x.id for x in book.areas] == [kept_area.id]
    book.reload()
    assert [o.id for o in book.records] == [b.id] and [x.id for x in book.areas] == [kept_area.id]
    assert any(i.id == "nofile" for i in book.images)
    # Everything: the images listed without their file go too.
    assert book.clear() == (1, 1)
    assert book.records == [] and book.areas == [] and book.listed == []
    assert [i.id for i in book.images] == ["d1", "d3", "dx"]
    book.reload()
    assert book.records == [] and book.areas == []


def test_a_store_without_clear_is_not_cleared(book):
    class Remote:
        label = "共有"

        def __init__(self, store):
            self.load, self.save, self.remove = store.load, store.save, store.remove

    book.submit(139.7, 35.6, FormValues(object="A", kind="船舶"))
    book.store = Remote(book.store)
    assert not book.can_clear() and book.clear() is None and len(book.records) == 1
    assert book.said[-1] == "共有 の記録は消去不可"


def test_renames_moves_and_removes_classes_with_the_records_under_them(book):
    assert book.add_class(["船舶", "支援船", "〇〇級"])
    a = book.submit(139.7, 35.6, FormValues(object="A", kind="船舶 > 支援船 > 〇〇級"))
    assert [kind_of(t.path) for t in book.taxonomy() if "支援船" in t.path] == ["船舶 > 支援船", "船舶 > 支援船 > 〇〇級"]
    to = book.update_class(["船舶", "支援船"], name="補助艦", members=["△△"])
    assert to == ["船舶", "補助艦"]
    assert book.record(a.id).kind == "船舶 > 補助艦 > 〇〇級"
    assert "（記録 1 件）" in book.status
    assert book.update_class(["船舶", "補助艦"], parent=["航空機"]) == ["航空機", "補助艦"]
    assert book.record(a.id).kind == "航空機 > 補助艦 > 〇〇級"
    assert book.update_class(["航空機"], name="船舶") is None and "既存" in book.status
    assert book.update_class(["車両"], before=["船舶"]) == ["車両"]
    assert [t.path[0] for t in book.taxonomy() if len(t.path) == 1][:2] == ["車両", "船舶"]
    assert book.remove_class(["航空機", "補助艦"])
    assert book.record(a.id).kind == "航空機"
    assert book.add_class(["船舶", "潜水艦"])
    assert book.set_taxonomy([{"name": "X", "children": ["Y"]}])
    assert [kind_of(t.path) for t in book.kept_taxonomy()] == ["X", "X > Y"]
    # Kept in the store: read back.
    book.reload()
    assert [kind_of(t.path) for t in book.kept_taxonomy()] == ["X", "X > Y"]


def test_the_classification_shown_is_made_again_only_when_it_or_the_records_kinds_change(book, monkeypatch):
    # A click in the form asks for it several times: every class and individual copied each time (tsudo 2026-12-28, 「重い」).
    made = []
    real = book_module.with_kinds
    monkeypatch.setattr(book_module, "with_kinds", lambda *args: (made.append(1), real(*args))[1])

    def shown():
        return [kind_of(t.path) for t in book.taxonomy()]

    first = shown()
    a = book.submit(139.7, 35.6, FormValues(object="A", kind="船舶 > 護衛艦"))
    book.submit(139.71, 35.6, FormValues(object="B", kind="船舶 > タンカー"))
    made.clear()
    assert shown() == first and shown() == first and len(made) <= 1
    # A list of its own for each who asks: one changed is not the next one's.
    book.taxonomy().clear()
    assert shown() == first
    # A kind only a record says comes with it, and goes with it.
    kept = book.records
    book.records = [*kept, replace(book.record(a.id), id="old", kind="手入力 > 種別")]
    assert shown() == [*first, "手入力", "手入力 > 種別"]
    book.records = kept
    assert shown() == first
    # The classification changed: the new one at once.
    assert book.add_class(["船舶", "潜水艦"])
    assert "船舶 > 潜水艦" in shown()
    assert book.update_class(["船舶", "潜水艦"], members=["そうりゅう"])
    assert find(book.taxonomy(), ["船舶", "潜水艦"]).members == ["そうりゅう"]


def test_reads_the_classification_again_as_changed_by_someone_else(book):
    other = ObservationBook(LocalObservationStore(book.store.gpkg), LocalAreaStore(book.store.gpkg, "ローカル"),
                            LocalTaxonomyStore(book.store.gpkg, "ローカル"), ObservationVocabulary())
    other.reload()
    assert other.set_taxonomy([{"name": "X", "children": ["Y"]}])
    assert "X" not in [kind_of(t.path) for t in book.taxonomy()]
    a = book.submit(139.7, 35.6, FormValues(object="A", kind="船舶"))
    assert book.reload_taxonomy() == f"{book.taxonomy_store.label}: 分類 2 件を取得"
    assert [kind_of(t.path) for t in book.kept_taxonomy()] == ["X", "X > Y"]
    # The records are as they were; their kinds still offered.
    assert book.record(a.id).kind == "船舶" and "船舶" in [kind_of(t.path) for t in book.taxonomy()]

    class Failing:
        label = "共有"

        def load(self):
            raise OSError("つながらない")

    book.taxonomy_store = Failing()
    assert "分類の取得に失敗: つながらない" in book.reload_taxonomy()
    assert [kind_of(t.path) for t in book.kept_taxonomy()] == ["X", "X > Y"]
    # A whole reload that cannot read them keeps them too (not the configured classification).
    book.reload()
    assert [kind_of(t.path) for t in book.kept_taxonomy()] == ["X", "X > Y"]


def test_a_classification_never_read_is_not_saved_over_the_stores(tmp_path):
    class Shared:
        """A shared table that does not answer at first."""
        label = "共有"

        def __init__(self):
            self.up, self.saved = False, []

        def load(self):
            if not self.up:
                raise OSError("つながらない")
            return [Taxon(["船舶"]), Taxon(["船舶", "潜水艦"])]

        def load_fields(self):
            return None

        def save(self, taxa):
            self.saved.append([kind_of(t.path) for t in taxa])

    db = open_local(str(tmp_path / "o.gpkg"))
    shared = Shared()
    said: list[str] = []
    book = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), shared, ObservationVocabulary(), say=said.append)
    book.reload()
    # The configured classification is shown; saved, it would delete the classes of the store's it has not.
    assert not book.add_class(["航空機"]) and shared.saved == []
    assert said[-1] == "共有 から分類を取得できていないので保存しない（分類を「更新」で取得してから）"
    shared.up = True
    book.reload_taxonomy()
    assert book.add_class(["航空機"]) and shared.saved == [["船舶", "船舶 > 潜水艦", "航空機"]]
    # Read once, a read failing later keeps it and saves go on.
    shared.up = False
    book.reload()
    assert book.add_class(["車両"]) and shared.saved[-1] == ["船舶", "船舶 > 潜水艦", "航空機", "車両"]
    db.close()


def test_lists_images_without_their_file_per_store(book):
    entry = book.list_image("EXT-1", "外部", day(2))
    assert not entry.file and [i.id for i in book.images] == ["d1", "EXT-1", "d3", "dx"]
    rec = book.submit(1, 2, FormValues(object="Z", kind="車両"))
    assert rec.image_id == "EXT-1" and rec.image_time == day(2)
    # Kept in the preferences, by store.
    assert "EXT-1" in book.prefs.get("listed_images/ローカル")
    assert book.unlist_image("EXT-1") and [i.id for i in book.images] == ["d1", "d3", "dx"]
    assert [i.id for i in book.recorded_images()] == ["EXT-1"]


def test_lists_the_catalog_images_without_their_files_at_once(book):
    """The catalog's 「ファイルなしで記録」 (tsudo, 2026-11-09: raw data in another system only, the catalog only here)."""
    from mikage.core.listed_image import ListedImage

    book.list_image("EXT-2", "手入力", None)
    entry = book.list_images([ListedImage("EXT-2", "EXT-2", day(4), [1, 2, 3, 4]), ListedImage(" EXT-3 ", "", day(1), None),
                              ListedImage("EXT-2", "重複", day(9), None), ListedImage("", "", None, None)])
    # The first one is the one recorded on; one listed before takes the catalog's values.
    assert entry.id == "EXT-2" and not entry.file and entry.time == day(4) and entry.box == [1, 2, 3, 4]
    assert [i.id for i in book.images] == ["EXT-3", "d1", "d3", "EXT-2", "dx"]
    assert next(i for i in book.images if i.id == "EXT-3").name == "EXT-3"
    assert book.status == "ファイルのない画像 2 件を追加"
    rec = book.submit(1, 2, FormValues(object="Z", kind="車両"))
    assert rec.image_id == "EXT-2" and rec.image_time == day(4) and rec.image_name == "EXT-2"
    assert "EXT-3" in book.prefs.get("listed_images/ローカル")
    # An image open with the same id: recorded on that one.
    assert book.list_images([ListedImage("d3", "d3", day(3), None)]).file
    assert book.status == "d3 は開いている画像と同じ ID（その画像で記録）"
    assert book.list_images([ListedImage(" ", "", None, None)]) is None and book.status == "画像 ID のある画像を選択"


def test_listing_catalog_images_can_take_those_listed_before_off(book):
    """The catalog's 「前の画像を閉じる」 for images without their files (tsudo 2026-11-25): in the same save, their records kept."""
    from mikage.core.listed_image import ListedImage

    book.list_images([ListedImage("EXT-1", "EXT-1", day(2), None)])
    rec = book.submit(1, 2, FormValues(object="Z", kind="車両"))
    book.list_image("EXT-9", "手入力", None)
    entry = book.list_images([ListedImage("EXT-2", "EXT-2", day(4), None)], replacing=["EXT-1", "EXT-2", "なし"])
    assert entry.id == "EXT-2" and [i.id for i in book.listed] == ["EXT-9", "EXT-2"]
    assert book.status == "ファイルのない画像 EXT-2 を追加。前の EXT-1 は一覧から除外（記録は残る）"
    assert "EXT-1" not in book.prefs.get("listed_images/ローカル")
    assert rec.id in [o.id for o in book.records] and [i.id for i in book.recorded_images()] == ["EXT-1"]
    # Several before; none listed of those: nothing said of them.
    book.list_images([ListedImage("EXT-3", "EXT-3", day(5), None)])
    book.list_images([ListedImage("EXT-4", "EXT-4", day(6), None)], replacing=["EXT-2", "EXT-3"])
    assert [i.id for i in book.listed] == ["EXT-9", "EXT-4"] and book.status.endswith("。前の 2 件は一覧から除外（記録は残る）")
    book.list_images([ListedImage("EXT-5", "EXT-5", day(7), None)], replacing=["EXT-2"])
    assert book.status == "ファイルのない画像 EXT-5 を追加"


def test_makes_a_report(book):
    book.submit(139.7, 35.6, FormValues(object="A", kind="船舶", confidence="確定"))
    page = book.report(ReportOptions(title="週報"))
    assert "<title>週報</title>" in page and "対象物 1 件" in page and "ローカル" in page and "田中" in page


class TestImageTime:
    def test_reads_text_compact_and_japanese_times(self):
        assert parse_time("2024-05-01T10:00:00Z") == 1714557600000
        assert parse_time("2024-05-01T19:00:00+09:00") == 1714557600000
        assert parse_time("20240501T100000Z") == 1714557600000
        assert parse_time("2024-05-01 10:00") == int(datetime(2024, 5, 1, 10).timestamp() * 1000)
        assert parse_time("2024年5月1日 10時") == int(datetime(2024, 5, 1, 10).timestamp() * 1000)
        assert parse_time("2024-02-31") is None and parse_time("2024") is None and parse_time("abc") is None

    def test_reads_names_metadata_nitf_and_tiff_in_the_viewers_order(self):
        assert time_from_name("S2A_20240501T012345_x.tif") == int(datetime(2024, 5, 1, 1, 23, 45).timestamp() * 1000)
        assert time_from_name("img_2024-05-01.tif") == int(datetime(2024, 5, 1).timestamp() * 1000)
        assert time_from_name("x123456789.tif") is None
        # The hour and minute without seconds after a separator (操作性点検の再検証 R10): 09:30, not 00:00.
        assert time_from_name("港湾_20261120_0930.tif") == int(datetime(2026, 11, 20, 9, 30).timestamp() * 1000)
        assert time_from_name("S1_20261120T0930_x.tif") == int(datetime(2026, 11, 20, 9, 30).timestamp() * 1000)
        # Four digits that are no time (a number of a series): the day alone, as before.
        assert time_from_name("tile_20261120_0075.tif") == int(datetime(2026, 11, 20).timestamp() * 1000)
        assert time_from_name("tile_20261120_09301.tif") == int(datetime(2026, 11, 20).timestamp() * 1000)
        xml = '<GDALMetadata><Item name="PRODUCT">L1</Item><Item name="ACQUISITION_START_TIME">2024-05-01T10:00:00Z</Item></GDALMetadata>'
        assert time_from_metadata(metadata_items_of_xml(xml)) == 1714557600000
        # As the viewer: IMAGING_DATE alone reads first (a local day).
        assert time_from_metadata([("IMAGING_DATE", "2024-05-01"), ("IMAGING_TIME", "10:00:00Z")]) == int(datetime(2024, 5, 1).timestamp() * 1000)
        assert nitf_time("20240501100000") == 1714557600000
        md = {"TIFFTAG_DATETIME": "2020:01:01 00:00:00", "NITF_IDATIM": "20240501100000"}
        assert image_time("x_20230101.tif", md) == (1714557600000, "nitf")
        assert image_time("x_20230101.tif", {"TIFFTAG_DATETIME": "2020:01:01 00:00:00"})[1] == "name"
        assert image_time("x.tif", {"TIFFTAG_DATETIME": "2020:01:01 00:00:00"})[1] == "tiff"
        assert image_time("x.tif", {"ACQUISITION_DATE": "2024-05-01T10:00:00Z", "NITF_IDATIM": "20200101000000"}) == (1714557600000, "metadata")
        assert image_time("x.tif", {}) is None


def test_makes_layers_of_the_records_areas_and_flows(book):
    from mikage.core.obs.output import observation_layers

    assert observation_layers([], []) == []
    a = book.submit(139.7, 35.6, FormValues(object="A", kind="船舶 > 漁船"))
    book.step(1)
    book.carry(a.object_id, True)
    book.add_area(box_ring([139.69, 35.59, 139.72, 35.62]))
    points, areas, lines = observation_layers(book.records, book.areas)
    assert (points.title, points.geometry, len(points.features)) == ("観測記録", "point", 2)
    assert [f.name for f in points.fields][4:6] == ["kind_1", "kind_2"]
    assert points.features[0][1]["kind_2"] == "漁船" and points.features[0][1]["present"] == "あり"
    assert (areas.geometry, areas.features[0][0][0]) == ("polygon", (139.69, 35.59))
    assert (lines.title, lines.end_field, lines.features[0][1]["images"]) == ("観測の流れ", "last", 2)



def test_records_measured_with_a_width_are_also_outlines(book):
    from mikage.core.obs.output import observation_layers

    a = book.submit(139.7, 35.6, FormValues(object="A", kind="船舶", length="120", heading="90", width="20"))
    assert (a.length, a.heading, a.width) == (120, 90, 20)
    book.submit(139.71, 35.6, FormValues(object="B", kind="船舶", length="80", heading="0"))
    points, outlines, *_ = observation_layers(book.records, book.areas)
    assert points.features[0][1]["width_m"] == 20
    assert (outlines.title, outlines.geometry, len(outlines.features)) == ("観測の外形", "polygon", 1)
    ring, values = outlines.features[0]
    assert len(ring) == 4 and (values["object"], values["length_m"], values["width_m"]) == ("A", 120, 20)
    # Heading east: the long sides run east-west.
    assert abs(ring[0][1] - ring[1][1]) < 1e-9 and ring[1][0] > ring[0][0]
    # Bad or no width typed: none kept.
    c = book.submit(139.72, 35.6, FormValues(object="C", kind="船舶", length="50", heading="0", width="x"))
    assert c.width is None
    assert book.update(c.id, width=7.5).width == 7.5


def test_gives_scripts_the_records_things_and_areas(book):
    from mikage.core.obs.api import ObservationApi

    api = ObservationApi(lambda: book, lambda _d, work: work(book))
    a = api.add_observation(139.7, 35.6, object="あおば", kind="船舶 > 護衛艦", activity="停泊", confidence="推定", length=150, heading=-90)
    assert (a["objectName"], a["confidence"], a["heading"], a["recordedBy"]) == ("あおば", "推定", 270, "田中")
    assert a["imageTime"] == "2026-10-01T01:00:00.000Z" and a["deletedAt"] is None
    with pytest.raises(ValueError, match="確度「たぶん」なし"):
        api.add_observation(139.7, 35.6, confidence="たぶん")
    with pytest.raises(LookupError):
        api.add_observation(139.7, 35.6, image="nope")
    with pytest.raises(ValueError, match="-180〜180"):
        api.add_observation(200, 35.6)
    assert [i["id"] for i in api.observation_images()] == ["d1", "d3", "dx"] and api.observation_images()[0]["current"]
    assert api.observe_image("d3")
    [c] = api.observation_candidates(139.7, 35.6003, kind="船舶 > 護衛艦", length=152)
    assert c["name"] == "あおば" and c["distance"] == 33 and c["record"]["id"] == a["id"]
    b = api.update_observation(a["id"], note="直した", heading=10)
    assert b["note"] == "直した" and b["heading"] == 10
    with pytest.raises(ValueError, match="変更不可の項目: objectName"):
        api.update_observation(a["id"], objectName="x")
    assert api.rename_observed_thing(a["objectId"], "第一")
    [thing] = api.observed_things(kind="船舶")
    assert thing["name"] == "第一" and thing["steps"][0]["activity"] == "停泊" and api.observed_things(kind="航空機") == []
    assert [o["id"] for o in api.observations(object="第一", start="2026-09-30", end=datetime(2026, 10, 2))] == [a["id"]]
    area = api.add_unseen_area(bbox=[139.69, 35.59, 139.72, 35.62], reason="雲")
    assert area["polygon"]["coordinates"][0][0] == [139.69, 35.59] and (area["imageId"], area["unseen"]) == ("d3", "雲")
    with pytest.raises(TypeError):
        api.add_unseen_area(polygon=[[0, 0], [1, 1]])
    assert api.delete_unseen_areas(area["id"]) == 1 and api.unseen_areas() == [] and len(api.unseen_areas(deleted=True)) == 1
    report = api.observation_report(title="週報", map=False)
    assert report["things"] == 1 and "<title>週報</title>" in report["html"]
    assert api.delete_observations([a["id"]]) == 1 and api.observations() == []
    # (the 不可 record the cloud made on d3 went with it)
    assert api.clear_observations(deleted_only=True) == {"observations": 2, "areas": 1}
    assert api.observations(deleted=True) == [] and api.unseen_areas(deleted=True) == []
    api.add_observation(139.7, 35.6, object="次", kind="船舶")
    assert api.clear_observations() == {"observations": 1, "areas": 0} and api.observations() == []
    assert api.confidences()[0] == {"label": "確定", "color": "#15803d", "note": "識別済み"}


def test_offers_the_activities_of_the_kinds_class(book):
    # The default classes have their own activities: a ship's are not an aircraft's.
    ship, ship_at = book.activities_for("船舶 > 護衛艦")
    assert ship_at == ["船舶"] and "航行" in ship and "駐機" not in ship
    plane, _ = book.activities_for("航空機")
    assert "駐機" in plane and "航行" not in plane
    # A class without any: the vocabulary's.
    assert book.activities_for("その他") == (book.vocabulary.activities, [])
    # Set below the 大分類: the nearest class wins; used ones follow, only those under the same class.
    assert book.update_class(["船舶"], activities=["停泊", "曳航"]) == ["船舶"]
    book.add_class(["船舶", "潜水艦"])
    assert book.update_class(["船舶", "潜水艦"], activities=["浮上", "潜航"])
    assert book.activities_for("船舶 > 潜水艦 > X級") == (["浮上", "潜航"], ["船舶", "潜水艦"])
    book.submit(139.7, 35.6, FormValues(object="A", kind="船舶", activity="給油"))
    book.submit(139.7, 35.6, FormValues(object="B", kind="航空機", activity="離陸"))
    assert book.activity_words("船舶 > 護衛艦") == ["停泊", "曳航", "給油"]
    # A class below with its own list is not the ships': its words stay with it, one typed for it too.
    book.submit(139.7, 35.6, FormValues(object="C", kind="船舶 > 潜水艦", activity="浮上"))
    book.submit(139.7, 35.6, FormValues(object="D", kind="船舶 > 潜水艦", activity="充電"))
    assert book.activity_words("船舶 > 護衛艦") == ["停泊", "曳航", "給油"]
    assert book.activity_rows("船舶 > 潜水艦") == [ActivityRow("", ["浮上", "潜航"]), ActivityRow("", ["充電"], extra=True)]
    # Nor is everything recorded offered before a class is chosen: only what was typed for classes without activities.
    book.submit(139.7, 35.6, FormValues(object="E", kind="その他", activity="点灯"))
    assert book.activity_words("") == [*book.vocabulary.activities, "点灯"]
    # Kept with the classification.
    book.reload()
    assert find_activities(book, ["船舶"]) == ["停泊", "曳航"]
    # Cleared: the 大分類's again.
    assert book.update_class(["船舶", "潜水艦"], activities=[])
    assert book.activities_for("船舶 > 潜水艦")[1] == ["船舶"]


def test_a_classs_activities_have_headings(book):
    """tsudo 2026-12-25, card 「A 見出しで分ける」 (core/obs/activities.py): written before the first of their words."""
    kept = activity_entries("活動なし\n停止:停泊、錨泊,移動： 航行、停泊、入港\n\n停止: 接岸、空: ")
    assert kept == ["活動なし", "停止: 停泊", "錨泊", "接岸", "移動: 航行", "入港"]
    assert activity_text(kept) == "活動なし\n停止: 停泊、錨泊、接岸\n移動: 航行、入港"
    assert activity_entries(activity_text(kept)) == kept
    assert activity_entries("停泊、航行") == ["停泊", "航行"] and activity_text(["停泊", "航行"]) == "停泊、航行"
    assert activity_text(None) == "" and activity_entries("") == []
    assert book.update_class(["船舶"], activities=kept)
    book.submit(139.7, 35.6, FormValues(object="A", kind="船舶", activity="給油"))
    book.reload()
    assert find_activities(book, ["船舶"]) == kept
    assert book.activity_rows("船舶 > 護衛艦") == [
        ActivityRow("", ["活動なし"]), ActivityRow("停止", ["停泊", "錨泊", "接岸"]), ActivityRow("移動", ["航行", "入港"]),
        ActivityRow("", ["給油"], extra=True)]
    # The words alone everywhere else.
    assert book.activities_for("船舶")[0] == ["活動なし", "停泊", "錨泊", "接岸", "航行", "入港"]


def find_activities(book, path):
    from mikage.core.obs.taxonomy import find

    return find(book.kept_taxonomy(), path).activities


def test_records_keep_where_they_are_in_their_images_file(book, monkeypatch):
    """
    tsudo 2026-11-19: a record keeps its pixel in the image's file (PIXEL_X・PIXEL_Y・IMAGE_FILE), found when it is
    placed (made, moved, carried into another image) from the image as it lies then; kept when it is not moved.
    """
    from mikage.core.ai_results import ImportEntry

    asked = []

    def locate(image_id, lon, lat):
        asked.append(image_id)
        if image_id == "dx":
            raise RuntimeError("not placed")
        return f"{image_id}.tif", (lon - 139.6) * 1000, (35.7 - lat) * 1000

    book.locate = locate
    a = book.submit(139.7, 35.6, FormValues(object="", kind="船舶"))
    assert (a.image_file, a.pixel_x, a.pixel_y) == ("d1.tif", pytest.approx(100), pytest.approx(100))
    # Changed but not moved: as it was (not asked again).
    b = book.update(a.id, note="見張り")
    assert (b.image_file, b.pixel_x, b.pixel_y) == (a.image_file, a.pixel_x, a.pixel_y) and asked == ["d1"]
    # Moved: found again; moved where the image is not open: none (not the old place's).
    assert book.move(a.id, 139.71, 35.6).pixel_x == pytest.approx(110)
    book.locate = None
    c = book.move(a.id, 139.72, 35.6)
    assert (c.image_file, c.pixel_x, c.pixel_y) == ("", None, None)
    book.locate = locate
    book.move(a.id, 139.7, 35.6)
    # Carried into another image: that image's pixel, not the one it came from.
    assert book.step(1).id == "d3"
    carried = book.carry(a.object_id, True)
    assert (carried.image_id, carried.image_file, carried.pixel_x) == ("d3", "d3.tif", pytest.approx(100))
    # Not found (the image's model fails): saved without it.
    book.step(1)
    lost = book.submit(139.7, 35.6, FormValues(object="", kind="船舶"))
    assert lost is not None and (lost.image_file, lost.pixel_x) == ("", None)
    # An AI result of another system brings its own pixel (found by the file's own place): kept.
    book.step(-2)
    [ai] = book.add_many([ImportEntry(139.65, 35.65, "", "船舶", "", "", "外部AI", None, None, pixel=("d1.tif", 1.5, 2.5))])
    assert (ai.image_file, ai.pixel_x, ai.pixel_y) == ("d1.tif", 1.5, 2.5)
    # Kept in the GeoPackage.
    book.reload()
    assert (book.record(a.id).image_file, book.record(a.id).pixel_x) == ("d1.tif", pytest.approx(100))
    assert book.record(ai.id).pixel_y == 2.5
    # A record not saved keeps its pixel in 送信待ち (the image may be closed when it is sent).
    monkeypatch.setattr(book.store, "save", lambda rows: (_ for _ in ()).throw(OSError("down")))
    assert book.submit(139.75, 35.62, FormValues(object="", kind="船舶")) is None
    kept = book.drafts()[-1].record
    assert (kept.image_file, kept.pixel_x, kept.pixel_y) == ("d1.tif", pytest.approx(150), pytest.approx(80))
