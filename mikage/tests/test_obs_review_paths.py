"""
確認の流れ through every way records are written (tsudo 2026-12-05 「観測記録の担当と品質確認は本当に大事なので、
すべての分岐操作を経由するチェックをして」): what is saved behind the screen (送信中: the form, 継続, 不可), 統合 and
a name changed, the CSV import, a 担当 handed over, a record changed while it waits for review, and a 訂正 made offline.
"""
import json

import pytest

from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.obs import record_import as ri
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.model import ObservationVocabulary
from mikage.core.obs.offline_stores import REVIEW, OfflineObservationStore
from mikage.core.obs.reviews import CORRECTION, DONE, IDENTIFY, RETURNED, REVIEWING, WAITING, WORKING
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalTaxonomyStore
from mikage.core.offline import OfflineWork, UploadReport, host_of
from mikage.tests.test_obs_reviews import OBS_URL, REVIEWS, World, day, mine_of
from mikage.tests.test_offline import Switch, client_of


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, {})
    yield w
    w.db.close()


def _sure(world, book, *ids):
    """Records made sure (as a reviewer's 確認済み leaves them)."""
    book._set_states({i: DONE for i in ids})
    assert all(world.state(i) == DONE for i in ids)


def _reviews(book, kind):
    return [r for r in book.reviews.find() if r.kind == kind]


# ---- 送信中 (a shared store: the form, 継続, 不可 shown at once and sent behind) ---------------------------------


def test_what_is_sent_behind_the_screen_is_reviewed_as_what_is_saved_at_once(world):
    book = world.book("田中")
    held = book.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    # 作業中 at once (listed, drawn), and as the server keeps it.
    assert held.record.review_state == WORKING and book.record(held.record.id).review_state == WORKING
    book.send_held()
    assert world.state(held.record.id) == WORKING
    _sure(world, book, held.record.id)
    # A sure record changed through the form, sent behind: a 訂正 with its values before, once the server took it.
    sato = world.book("佐藤")
    again = sato.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="航行"), editing=sato.record(held.record.id))
    assert again.record.review_state == WAITING and not _reviews(sato, CORRECTION)
    sato.send_held()
    assert world.state(held.record.id) == WAITING
    [c] = _reviews(sato, CORRECTION)
    assert (c.subjects, c.record_ids, c.before) == (("佐藤",), (held.record.id,), {held.record.id: {"activity": "停泊"}})


def test_a_record_held_twice_before_it_went_keeps_the_values_before_the_first_change(world):
    book = world.book("田中")
    o = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    _sure(world, book, o.id)
    book.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="航行"), editing=book.record(o.id))
    book.hold_submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="入港"), editing=book.record(o.id))
    book.send_held()
    [c] = _reviews(book, CORRECTION)
    assert c.before == {o.id: {"activity": "停泊"}} and world.state(o.id) == WAITING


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


# ---- 統合・名前の変更・同定 ---------------------------------------------------------------------------


def test_sure_records_merged_into_another_thing_are_a_correction_put_back_apart(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="不明船1", kind="船舶"))
    b = book.submit(139.71, 35.60, FormValues(object="あおば", kind="船舶 > 護衛艦"))
    _sure(world, book, a.id, b.id)
    assert book.merge(a.object_id, b.object_id)
    assert world.state(a.id) == WAITING
    [c] = _reviews(book, CORRECTION)
    assert c.before == {a.id: {"object_id": a.object_id, "object_name": "不明船1", "kind": "船舶"}}
    # Sent back: 「変更前に戻す」 makes it its own thing again.
    reviewer = world.book("佐藤")
    back = reviewer.return_review(reviewer.take_review(c), "別のモノ")
    assert book.undo_review(back)
    assert (book.record(a.id).object_id, book.record(a.id).object_name, world.state(a.id)) == (a.object_id, "不明船1", DONE)


def test_merging_records_being_worked_on_leaves_them_being_worked_on(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="不明船1", kind="船舶"))
    b = book.submit(139.71, 35.60, FormValues(object="あおば", kind="船舶"))
    assert book.merge(a.object_id, b.object_id)
    assert world.state(a.id) == WORKING and not _reviews(book, CORRECTION)


def test_a_sure_things_name_changed_alone_is_a_correction_and_a_new_kind_keeps_the_name_before(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="船A", kind="船舶"))
    _sure(world, book, a.id)
    assert book.rename(a.object_id, "船B")
    [c] = _reviews(book, CORRECTION)
    assert c.before == {a.id: {"object_name": "船A"}} and world.state(a.id) == WAITING
    # 同定 with a new name: one 同定 (not a 訂正 too), its name before kept; 「変更前に戻す」 puts both back.
    b = book.submit(139.75, 35.65, FormValues(object="不明船", kind="船舶"))
    _sure(world, book, b.id)
    assert book.rename(b.object_id, "いずも", "船舶 > 護衛艦", basis="光学で確認")
    [i] = _reviews(book, IDENTIFY)
    assert i.before == {b.object_id: {"kind": "船舶", "name": "不明船"}} and len(_reviews(book, CORRECTION)) == 1
    assert world.state(b.id) == DONE
    reviewer = world.book("佐藤")
    back = reviewer.return_review(reviewer.take_review(i), "根拠が弱い")
    assert book.undo_review(back)
    assert (book.record(b.id).object_name, book.record(b.id).kind) == ("不明船", "船舶")


# ---- 観測記録の一括取り込み --------------------------------------------------------------------------


def test_imported_records_are_reviewed_and_a_sure_one_changed_is_a_correction(world):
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
    assert world.state(new.id) == WORKING and world.state(sure.id) == WAITING
    [c] = _reviews(book, CORRECTION)
    assert c.before == {sure.id: {"activity": "停泊"}}
    # The dry run was its 点検: the image's records 確認待ち and its 地域 in the queue at once.
    ri.submit_imported(book, outcome, mine_of("田中"))
    assert world.state(new.id) == WAITING and outcome.queued == 1 and "確認待ちに 1 件" in outcome.text()
    [r] = [x for x in book.reviews.find() if x.kind != CORRECTION]
    assert new.id in r.record_ids and sure.id not in r.record_ids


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
    assert world.state(a.id) == WORKING and not _reviews(tanaka, CORRECTION)
    reviewer.finish_review(taken)
    assert (world.state(a.id), world.state(b.id)) == (WORKING, DONE)
    # Its 完了 again: a new review of it alone.
    tanaka.reload()
    [again] = tanaka.submit_work("d1", "d1.tif", mine_of("田中"))
    assert again.record_ids == (a.id,) and world.state(a.id) == WAITING


def test_a_correction_changed_again_by_the_one_who_made_it_stays_waiting_in_it(world):
    book = world.book("田中")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    _sure(world, book, a.id)
    book.update(a.id, activity="航行")
    book.update(a.id, activity="入港")
    [c] = _reviews(book, CORRECTION)
    assert world.state(a.id) == WAITING and c.before == {a.id: {"activity": "停泊"}}


# ---- オフライン（サーバーに届かない）--------------------------------------------------------------------


def test_a_correction_made_offline_is_sent_after_its_record(world, tmp_path):
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    switch = Switch(world.fake)
    store = OfflineObservationStore(EsriObservationStore(world.config, client_of(work, switch)), work)
    book = ObservationBook(store, LocalAreaStore(world.db, "x"), LocalTaxonomyStore(world.db, "x"), ObservationVocabulary(),
                           observer=lambda: "田中", prefs=Prefs(), say=world.said.append)
    book.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.0, 35.0, 140.0, 36.0], "L1")], "L1")
    book.reload()
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶", activity="停泊"))
    b = book.submit(139.71, 35.60, FormValues(object="むらさめ", kind="船舶", activity="停泊"))
    _sure(world, book, a.id, b.id)
    switch.down = True
    work.mark_down(OBS_URL, "test")
    work.mark_down(REVIEWS, "test")
    book.update(a.id, activity="航行")
    assert book.remove([book.record(b.id)])
    assert "訂正はサーバーにつながったら確認に回す（送信待ち）" in world.said
    assert len(work.pending(REVIEW, store.label)) == 2 and not world.rows()
    # Back online: the records, then their 訂正 (states and reviews).
    switch.down = False
    work.mark_up(host_of(OBS_URL))
    report = UploadReport()
    store.upload(report, lambda d: None)
    assert not work.pending(REVIEW, store.label) and report.sent.get(REVIEW) == 2
    assert (world.state(a.id), world.state(b.id)) == (WAITING, WAITING)
    [c] = [x for x in world.rows() if x["REVIEW_KIND"] == CORRECTION]
    assert json.loads(c["BEFORE_VALUES"]) == {a.id: {"activity": "停泊"}, b.id: {"deleted_at": None}}


# ---- 設定 ------------------------------------------------------------------------------------------------


def test_reviews_without_assignments_are_told():
    _, problems = parse_config({"observationStores": [{"url": OBS_URL, "reviews": REVIEWS}]})
    assert any("assignments（分担）といっしょに指定" in p for p in problems)
    _, problems = parse_config({"observationStores": [{"url": OBS_URL, "reviews": REVIEWS}], "assignments": "https://x/FeatureServer/9"})
    assert not any("assignments" in p for p in problems)
