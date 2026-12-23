"""
確認の流れ through every way records are written (tsudo 2026-12-05 「観測記録の担当と品質確認は本当に大事なので、
すべての分岐操作を経由するチェックをして」): what is saved behind the screen (送信中: the form, 継続, 不可), 統合 and
a name changed, the CSV import, a 担当 handed over, a record changed while it waits for review, and one changed offline.
Only the image at hand is reviewed (tsudo 2026-12-05 「外因…は確認に回す必要ない」): a sure record stays sure.
"""
import pytest

from mikage.core.config import parse_config
from mikage.core.obs import record_import as ri
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.offline_stores import OfflineObservationStore
from mikage.core.obs.reviews import DONE, RETURNED, REVIEWING, WAITING, WORKING
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalTaxonomyStore
from mikage.core.offline import OfflineWork, UploadReport, host_of
from mikage.tests.test_obs_reviews import OBS_URL, REVIEWS, World, day, mine_of
from mikage.tests.test_offline import Switch, client_of
from mikage.tests.obs_classes import vocabulary_with


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, {})
    yield w
    w.db.close()


def _sure(world, book, *ids):
    """Records made sure (as a reviewer's 確認済み leaves them)."""
    book._set_states({i: DONE for i in ids})
    assert all(world.state(i) == DONE for i in ids)


def _reviews(book):
    return book.reviews.find()


# ---- 送信中 (a shared store: the form, 継続, 不可 shown at once and sent behind) ---------------------------------


def test_what_is_sent_behind_the_screen_is_reviewed_as_what_is_saved_at_once(world):
    book = world.book("田中")
    held = book.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    # 作業中 at once (listed, drawn), and as the server keeps it.
    assert held.record.review_state == WORKING and book.record(held.record.id).review_state == WORKING
    book.send_held()
    assert world.state(held.record.id) == WORKING
    _sure(world, book, held.record.id)
    # A sure record changed through the form, sent behind: still sure, nothing queued.
    sato = world.book("佐藤")
    again = sato.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="航行"), editing=sato.record(held.record.id))
    assert again.record.review_state == DONE
    sato.send_held()
    assert world.state(held.record.id) == DONE and not _reviews(sato)


def test_a_waiting_record_held_twice_is_worked_on_again_against_the_record_before_the_first(world):
    book = world.book("田中")
    o = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    book.submit_work("d1", "d1.tif", mine_of("田中"))
    first = book.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="航行"), editing=book.record(o.id))
    assert first.record.review_state == WORKING
    book.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="入港"), editing=book.record(o.id))
    book.send_held()
    assert world.state(o.id) == WORKING and book.record(o.id).activity == "入港"


def test_carried_and_unseen_things_sent_behind_are_being_worked_on(world, tmp_path):
    world.records.types["UNSEEN_REASON"] = "esriFieldTypeString"
    book = world.book("田中")
    first = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    other = book.submit(139.72, 35.62, FormValues(object="むらさめ", kind="船舶", activity="停泊"))
    book.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.0, 35.0, 140.0, 36.0], "L1"),
                          ObservedImage("d2", "d2.tif", day(2), [139.0, 35.0, 140.0, 36.0], "L2")], "L2")
    assert book.go_to("d2")
    carried = book.hold_carry(first.object_id)
    assert carried.record.review_state == WORKING
    area = book.hold_area([[139.71, 35.61], [139.73, 35.61], [139.73, 35.63], [139.71, 35.63], [139.71, 35.61]], "雲")
    assert area is not None
    unseen = book.hold_unseen(area=area)
    assert [h.record.object_id for h in unseen] == [other.object_id] and unseen[0].record.review_state == WORKING
    book.send_held()
    assert world.state(carried.record.id) == WORKING and world.state(unseen[0].record.id) == WORKING


def test_a_sure_thing_carried_over_is_worked_on_in_the_next_image(world):
    """A record carried over from a sure one is a new record of its image: 作業中, not the record before's 確認済み."""
    book = world.book("田中")
    first = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    other = book.submit(139.72, 35.62, FormValues(object="むらさめ", kind="船舶", activity="停泊"))
    third = book.submit(139.74, 35.64, FormValues(object="船A", kind="船舶", activity="停泊"))
    _sure(world, book, first.id, other.id, third.id)
    book.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.0, 35.0, 140.0, 36.0], "L1"),
                          ObservedImage("d2", "d2.tif", day(2), [139.0, 35.0, 140.0, 36.0], "L2")], "L2")
    assert book.go_to("d2")
    carried = book.carry(first.object_id)
    [carried_all] = book.carry_all(lambda c: c.source.object_id == other.object_id)
    held = book.hold_carry(third.object_id)
    assert carried.review_state == WORKING and carried_all.review_state == WORKING and held.record.review_state == WORKING
    book.send_held()
    assert {world.state(i) for i in (carried.id, carried_all.id, held.record.id)} == {WORKING}


# ---- 統合・名前の変更・同定 ---------------------------------------------------------------------------


def test_sure_records_merged_renamed_or_identified_stay_sure(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="不明船1", kind="船舶"))
    b = book.submit(139.71, 35.60, FormValues(object="あおば", kind="船舶 > 護衛艦"))
    c = book.submit(139.75, 35.65, FormValues(object="船A", kind="船舶"))
    _sure(world, book, a.id, b.id, c.id)
    assert book.merge(a.object_id, b.object_id)
    assert book.rename(c.object_id, "船B")
    assert book.rename(c.object_id, "いずも", "船舶 > 護衛艦", basis="光学で確認")
    assert (book.record(a.id).object_id, book.record(c.id).kind) == (b.object_id, "船舶 > 護衛艦")
    assert {world.state(i) for i in (a.id, b.id, c.id)} == {DONE} and not _reviews(book)


def test_merging_records_being_worked_on_leaves_them_being_worked_on(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="不明船1", kind="船舶"))
    b = book.submit(139.71, 35.60, FormValues(object="あおば", kind="船舶"))
    assert book.merge(a.object_id, b.object_id)
    assert world.state(a.id) == WORKING and not _reviews(book)


# ---- 観測記録の一括取り込み --------------------------------------------------------------------------


def test_imported_records_and_a_sure_one_changed_are_reviewed(world):
    book = world.book("田中")
    sure = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    _sure(world, book, sure.id)
    rows = [ri.SourceRow(1, {"画像": "d1", "経度": 139.75, "緯度": 35.65, "種別": "船舶", "名前": "むらさめ"}),
            ri.SourceRow(2, {"観測ID": sure.id, "種別": "船舶", "活動": "航行"})]
    mapping = {"image_id": "画像", "lon": "経度", "lat": "緯度", "kind": "種別", "name": "名前", "id": "観測ID", "activity": "活動"}
    planned = ri.plan(rows, mapping, book.records, update_existing=True)
    assert [p.action for p in planned] == [ri.NEW, ri.UPDATE]
    outcome = ri.apply(book, planned)
    new = next(o for o in outcome.saved if o.id != sure.id)
    # The import takes each image's 担当: a sure record put right is on an image of one's 担当 (作業中 again).
    assert world.state(new.id) == WORKING and world.state(sure.id) == WORKING and not _reviews(book)
    # The dry run was its 点検: the image's records 確認待ち and its 地域 in the queue at once.
    ri.submit_imported(book, outcome, mine_of("田中"))
    # (Two virtual areas: the records are 7 km apart.)
    assert world.state(new.id) == WAITING and world.state(sure.id) == WAITING and outcome.queued == 2
    assert "確認待ちに 2 件" in outcome.text() and {i for r in _reviews(book) for i in r.record_ids} == {new.id, sure.id}


# ---- 担当の引き渡し・ほかの人が直した記録 ---------------------------------------------------------------


def test_a_handed_over_assignments_records_go_with_the_one_who_finishes_it(world):
    tanaka = world.book("田中")
    a = tanaka.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶"))
    suzuki = world.book("鈴木")
    b = suzuki.submit(139.71, 35.60, FormValues(object="むらさめ", kind="船舶"))
    # 田中 still holds the image: his records are his to finish.
    assert suzuki.submit_work("d1", "d1.tif", mine_of("鈴木"), holders=lambda: ["田中", "鈴木"]) == []
    assert (world.state(a.id), world.state(b.id)) == (WORKING, WAITING)
    # Handed to 鈴木 (田中 holds it no more): 鈴木's 完了 takes 田中's 作業中 records too, nothing left with nobody.
    suzuki.reload()
    [r] = suzuki.submit_work("d1", "d1.tif", mine_of("鈴木"), holders=lambda: ["鈴木"])
    assert world.state(a.id) == WAITING and set(r.record_ids) == {a.id, b.id}


def test_a_record_sent_back_and_put_right_by_someone_else_is_theirs_to_finish(world):
    tanaka = world.book("田中")
    a = tanaka.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    [r] = tanaka.submit_work("d1", "d1.tif", mine_of("田中"))
    reviewer = world.book("佐藤")
    reviewer.return_review(reviewer.take_review(r), "活動が違う")
    assert world.state(a.id) == RETURNED
    suzuki = world.book("鈴木")
    suzuki.update(a.id, activity="航行")
    assert world.state(a.id) == WORKING
    # Not known who holds the image: one's own last change is one's to finish.
    [again] = suzuki.submit_work("d1", "d1.tif", mine_of("鈴木"))
    assert world.state(a.id) == WAITING and again.previous == r.id


# ---- 確認待ちの記録を直す ----------------------------------------------------------------------------


def test_a_record_changed_while_it_waits_is_worked_on_again_and_a_review_meanwhile_leaves_it(world):
    tanaka = world.book("田中")
    a = tanaka.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    b = tanaka.submit(139.71, 35.60, FormValues(object="むらさめ", kind="船舶", activity="停泊"))
    [r] = tanaka.submit_work("d1", "d1.tif", mine_of("田中"))
    reviewer = world.book("佐藤")
    taken = reviewer.take_review(r)
    assert taken.state == REVIEWING
    # Changed while the reviewer looks: back in work (not made sure unseen).
    tanaka.update(a.id, activity="航行")
    assert world.state(a.id) == WORKING and len(_reviews(tanaka)) == 1
    reviewer.finish_review(taken)
    assert (world.state(a.id), world.state(b.id)) == (WORKING, DONE)
    # Its 完了 again: a new review of it alone.
    tanaka.reload()
    [again] = tanaka.submit_work("d1", "d1.tif", mine_of("田中"))
    assert again.record_ids == (a.id,) and world.state(a.id) == WAITING


# ---- オフライン（サーバーに届かない）--------------------------------------------------------------------


def test_records_changed_offline_carry_their_state(world, tmp_path):
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    switch = Switch(world.fake)
    store = OfflineObservationStore(EsriObservationStore(world.config, client_of(work, switch)), work)
    book = ObservationBook(store, LocalAreaStore(world.db, "x"), LocalTaxonomyStore(world.db, "x"), vocabulary_with("船舶 > 護衛艦"),
                           observer=lambda: "田中", prefs=Prefs(), say=world.said.append)
    book.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.0, 35.0, 140.0, 36.0], "L1")], "L1")
    book.reload()
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    b = book.submit(139.71, 35.60, FormValues(object="むらさめ", kind="船舶", activity="停泊"))
    c = book.submit(139.72, 35.60, FormValues(object="いかづち", kind="船舶", activity="停泊"))
    book.submit_work("d1", "d1.tif", mine_of("田中"))
    _sure(world, book, b.id, c.id)
    switch.down = True
    work.mark_down(OBS_URL, "test")
    work.mark_down(REVIEWS, "test")
    # One 確認待ち put right (作業中 again), one sure put right (stays sure), one sure deleted: kept to send, nothing else.
    book.update(a.id, activity="航行")
    book.update(b.id, activity="航行")
    assert book.remove([book.record(c.id)])
    assert book.record(a.id).review_state == WORKING and book.record(b.id).review_state == DONE
    assert set(work.counts()) <= {"observation"}
    switch.down = False
    work.mark_up(host_of(OBS_URL))
    report = UploadReport()
    store.upload(report, lambda d: None)
    assert (world.state(a.id), world.state(b.id)) == (WORKING, DONE) and len(world.rows()) == 1


# ---- 設定 ------------------------------------------------------------------------------------------------


def test_reviews_without_assignments_are_told():
    _, problems = parse_config({"observationStores": [{"url": OBS_URL, "reviews": REVIEWS}]})
    assert any("assignments（分担）といっしょに指定" in p for p in problems)
    _, problems = parse_config({"observationStores": [{"url": OBS_URL, "reviews": REVIEWS}], "assignments": "https://x/FeatureServer/9"})
    assert not any("assignments" in p for p in problems)
