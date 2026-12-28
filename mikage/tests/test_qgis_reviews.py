"""
確認の流れ in QGIS (tsudo 2026-12-05, 観測記録の品質保証): 「点検…」's 完了
puts the 地域 in the queue before the 担当 goes 完了; 「記録の確認…」 takes
a review (one's own after a warning), sends it back with a reason or finishes
it; a sure record changed stays sure, outside the 担当 (only the image at
hand is reviewed).
"""
import json
from dataclasses import replace

import pytest

pytest.importorskip("qgis.core")

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.obs.reviews import DEFAULT_REVIEW_FIELDS, DONE, RETURNED, REVIEWING, WAITING  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import FIELDS, TYPES, URL, _listed, bare  # noqa: E402,F401 (the fixture)

REVIEWS = "https://example.com/arcgis/rest/services/Obs/FeatureServer/7"
WORK = "https://example.com/arcgis/rest/services/Work/FeatureServer/0"
S, D = "esriFieldTypeString", "esriFieldTypeDate"


def _setup(p, dock, tmp_path, **more):
    fake = FakeEsri()
    records = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, S) for n in [*FIELDS, "READ_KIND", "REVIEW_STATE"]}))
    reviews = fake.add_layer(REVIEWS, FakeLayer({n: D if n.endswith("_AT") else "esriFieldTypeSmallInteger" if n == "SELF_REVIEW" else S
                                                 for n in DEFAULT_REVIEW_FIELDS.values()}, ""))
    work = fake.add_layer(WORK, FakeLayer({"IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": D, "ASSIGNEE": S, "STATUS": S, "NOTE": S,
                                           "TAKEN_AT": D, "DONE_AT": D}, ""))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL, "reviews": REVIEWS}], "assignments": WORK,
                                  "editTracking": {"user": "田中"}, **more}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    dock.list_catalog_images([_listed("IMG1", 1)])
    assert wait_for(lambda: dock.book is not None and dock.book.loaded and not dock._running and not dock._queue)
    return (records, reviews, work, fake) if more else (records, reviews, work)


def _state(layer, record_id):
    return next(r["attributes"].get("REVIEW_STATE") for r in layer.rows if r["attributes"]["OBS_ID"] == record_id)


def test_completing_queues_the_area_and_a_review_is_sent_back(bare, tmp_path):
    p, iface, dock, _ = bare
    records, reviews, work = _setup(p, dock, tmp_path)
    bar = dock.assignment_bar
    dock.set_active(True)
    assert wait_for(lambda: any(r["attributes"]["ASSIGNEE"] == "田中" for r in work.rows) and bar.check_button.isVisible())
    o = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    assert _state(records, o.id) == "作業中"
    # 「点検して完了」 with nothing found: 完了 without a window (tsudo 2026-12-07).
    bar.check_button.click()
    assert wait_for(lambda: len(reviews.rows) == 1 and work.rows[0]["attributes"]["STATUS"] == "完了")
    assert dock.check_dialog() is None and "確認待ちに 1 件" in dock.status.text()
    assert _state(records, o.id) == WAITING and reviews.rows[0]["attributes"]["CHECK_NOTES"] == "点検: 注意なし"
    # 「記録の確認…」: the queue.
    next(a for a in p.actions if a.objectName() == "SatObsReviews").trigger()
    dialog = dock._reviews_dialog
    assert wait_for(lambda: dialog.table.rowCount() == 1)
    dialog.table.selectRow(0)
    assert wait_for(lambda: dialog.records.rowCount() == 1 and dialog.records.item(0, 0).text() == "あおば")
    # What 点検 said, once (it was 「点検: 点検: 注意なし」).
    assert "点検: 注意なし" in dialog.detail.text() and "点検: 点検" not in dialog.detail.text()
    assert dialog.take_button.isEnabled() and not dialog.done_button.isEnabled()
    # One's own work: asked first (tsudo 2026-12-05: 同じ人でも注意付きで).
    asked = []
    dialog.ask_self = lambda r: asked.append(r) or False
    dialog.take()
    assert asked and reviews.rows[0]["attributes"]["STATE"] == WAITING
    dialog.ask_self = lambda r: True
    dialog.take()
    assert wait_for(lambda: reviews.rows[0]["attributes"]["STATE"] == REVIEWING and dialog.done_button.isEnabled())
    assert reviews.rows[0]["attributes"]["SELF_REVIEW"] == 1 and "（本人）" in dialog.table.item(0, 2).text()
    # Sent back: a reason first.
    dialog.records.item(0, 4).setText("艦首の位置がずれている")
    dialog.send_back()
    assert dialog.status.text() == "差し戻しの理由を入力" and reviews.rows[0]["attributes"]["STATE"] == REVIEWING
    dialog.note_input.setText("位置を直して")
    dialog.send_back()
    assert wait_for(lambda: reviews.rows[0]["attributes"]["STATE"] == RETURNED)
    assert _state(records, o.id) == RETURNED and "艦首" in reviews.rows[0]["attributes"]["FINDINGS"]
    # What was sent back to oneself.
    dialog.which.setCurrentIndex(dialog.which.findData("returned"))
    assert wait_for(lambda: dialog.table.rowCount() == 1 and dialog.table.item(0, 2).text().startswith(RETURNED))


def test_a_sure_record_is_changed_outside_the_assignment(bare, tmp_path):
    p, iface, dock, _ = bare
    records, reviews, work = _setup(p, dock, tmp_path)
    o = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.book._set_states({o.id: DONE})
    # One's 担当 open on another image: a change of a sure record is not stopped (put right without the image's 担当:
    # not reviewed again).
    work.add({"IMAGE_ID": "OTHER", "IMAGE_NAME": "other.tif", "ASSIGNEE": "田中", "STATUS": "作業中", "TAKEN_AT": 1})
    dock.assignment_bar.reload()
    assert wait_for(lambda: len(dock.assignment_bar.items) == 1)
    sure = dock.book.record(o.id)
    assert dock.owns(dock.book.current, lambda: None, records=[sure])
    assert not dock.owns(dock.book.current, lambda: None, records=[replace(sure, review_state="作業中")])
    dialog = dock.open_work_dialog()
    if dialog is not None:
        dialog.reject()
    dock.book.update(o.id, activity="航行")
    assert _state(records, o.id) == DONE and dock.book.record(o.id).activity == "航行" and not reviews.rows


LOG = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/2"


def test_unconfirmed_records_are_reported_marked_and_a_change_after_is_told(bare, tmp_path):
    # 段階 4 (tsudo 2026-12-05): 作業中も通報に使う（未確認の印付き）; 通報後に訂正あり; 書き出しは確認待ち以降が既定.
    p, iface, dock, _ = bare
    records, reviews, work, fake = _setup(p, dock, tmp_path, alertReports={"table": LOG, "formats": [{"name": "既定"}]})
    log = fake.add_layer(LOG, FakeLayer({"OBS_ID": S, "REPORT_NAME": S, "TEXT": S, "REPORTED_AT": D, "REPORTED_BY": S}, ""))
    o = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    sure = dock.book.add(139.71, 35.61, object="いずも", kind="船舶", activity="停泊")
    dock.book._set_states({sure.id: DONE})
    # (The fake server does not answer a period's time conditions: the records here are the period's.)
    dock.book.fetch = lambda _query: list(dock.book.records)
    dock.open_alerts(0)
    dialog = dock._alerts
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("2 件を抽出"))
    rows = {dialog.lines_table.item(r, 1).text().split("|")[1]: r for r in range(2)}
    # (After the mark, the 重要度 score.)
    assert dialog.lines_table.item(rows["船舶(あおば)"], 0).text().startswith("未確認") and dialog.lines_table.item(rows["船舶(あおば)"], 1).text().endswith("|未確認")
    assert "未確認" not in dialog.lines_table.item(rows["船舶(いずも)"], 0).text() + dialog.lines_table.item(rows["船舶(いずも)"], 1).text()
    dialog.send()
    assert wait_for(lambda: len(log.rows) == 2)
    # Changed after it was reported: 「通報後」 says so.
    assert all(r["attributes"]["REPORTED_AT"] >= max(o.updated_at, sure.updated_at) for r in log.rows)
    dock.book.update(sure.id, activity="航行")
    dock.open_alerts(1)
    dialog.read_log()
    assert wait_for(lambda: dialog.log_table.rowCount() == 2 and any(dialog.log_table.item(r, 5).text() for r in range(2)))
    after = {dialog.log_table.item(r, 4).text(): dialog.log_table.item(r, 5).text() for r in range(2)}
    assert after == {sure.id: "訂正あり", o.id: ""}
    # Picked again as a 訂正 (tsudo 2026-12-05: その趣旨の文言を通報に), the other one not (reported, unchanged).
    dock.open_alerts(0)
    from qgis.PyQt.QtCore import QDateTime

    dialog.end_edit.setDateTime(QDateTime.currentDateTime().addSecs(3600))  # (the period ends when the window was made)
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("1 件を抽出"))
    # (A sure record put right stays sure: not 未確認.)
    assert dialog.lines_table.item(0, 0).text().startswith("訂正") and "未確認" not in dialog.lines_table.item(0, 0).text()
    assert dialog.lines_table.item(0, 1).text().endswith("|訂正")
    # 観測記録の書き出し: 作業中 left out by default, all on asking (not remembered).
    dock.open_export()
    export = dock._export
    assert export.review_select.isVisible() and export.review_select.currentData() == "submitted"
    from mikage.core.obs.export import ExportFilter, select_records

    flt, _ = export.options()
    assert flt.review == "submitted" and [r.id for r in select_records(dock.book.records, ExportFilter(review=flt.review))] == [sure.id]
    # The one left out is told, not only counted out (ありえない操作の検証 2026-12-28).
    export.start_check.setChecked(False)
    export.place_select.setCurrentIndex(export.place_select.findData("extent"))
    from qgis.core import QgsRectangle

    dock.canvas.setExtent(QgsRectangle(130.0, 30.0, 150.0, 40.0))
    export.count()
    assert wait_for(lambda: export.count_label.text() == "該当する記録 1 件（ほかに、確認の状態で除いた記録 1 件）"), export.count_label.text()
    export.review_select.setCurrentIndex(export.review_select.findData("all"))
    assert export.count_label.text() == "該当する記録 2 件"
    flt, _ = export.options()
    assert len(select_records(dock.book.records, ExportFilter(review=flt.review))) == 2


def test_an_assignment_on_an_image_not_read_is_not_given_back_with_ones_records(bare, tmp_path):
    # 抜け穴 (tsudo 2026-12-05): a shared store's image not read here counted 0 of one's records, so 手放す let them go 作業中.
    p, iface, dock, _ = bare
    records, reviews, work = _setup(p, dock, tmp_path)
    records.add({"OBS_ID": "r-old", "IMAGE_ID": "OLD", "IMAGE_NAME": "old.tif", "IMAGE_TIME": 1, "OBJECT_ID": "T1",
                 "OBJECT_NAME": "あおば", "KIND": "船舶", "PRESENT": 1, "NOTE": "", "OBSERVER": "田中", "UPDATED_BY": "田中",
                 "CREATED_AT": 1, "UPDATED_AT": 1, "REVIEW_STATE": "作業中"}, {"x": 139.7, "y": 35.6})
    work.add({"IMAGE_ID": "OLD", "IMAGE_NAME": "old.tif", "ASSIGNEE": "田中", "STATUS": "作業中", "TAKEN_AT": 1})
    bar = dock.assignment_bar
    bar.reload()
    assert wait_for(lambda: len(bar.items) == 1)
    dialog = dock.open_work_dialog()
    if dialog is not None:
        dialog.reject()
    assert not dock.records_read("OLD")
    failed = []
    bar.give_back(bar.items[0], confirm=False, failed=failed.append)
    assert wait_for(lambda: failed)
    assert "自分の記録が 1 件あるため解除不可" in failed[0] and len(work.rows) == 1 and dock.records_read("OLD")


def test_the_form_on_a_shared_store_sends_behind_reviewed_and_a_sure_record_changed_on_ones_image_is_reviewed_again(bare, tmp_path):
    # 不具合 (tsudo 2026-12-05 「すべての分岐操作を経由するチェック」): what the form sent behind the screen (送信中)
    # skipped the states: a new record was taken as sure.
    p, iface, dock, _ = bare
    records, reviews, work = _setup(p, dock, tmp_path)
    assert dock.holds()
    dock.set_active(True)
    assert wait_for(lambda: any(r["attributes"]["ASSIGNEE"] == "田中" for r in work.rows))
    dock.map_clicked(139.7, 35.6, None)
    assert dock.form.isVisible()
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock._pick_activity("停泊")
    dock.submit()
    assert wait_for(lambda: len(records.rows) == 1 and not dock.book.sending_ids())
    rid = records.rows[0]["attributes"]["OBS_ID"]
    assert _state(records, rid) == "作業中"
    dock.book._set_states({rid: DONE})
    # Opened in the form and changed on the image one holds: 作業中 again, reviewed at its 完了 (tsudo 2026-12-05
    # 「担当中の画像の分は回す」).
    assert dock.holds_image("IMG1") and not dock.holds_image("OTHER")
    dock.open_record(dock.book.record(rid))
    assert dock.form.isVisible()
    dock._pick_activity("航行")
    dock.submit()
    assert wait_for(lambda: records.rows[0]["attributes"]["ACTIVITY"] == "航行" and not dock.book.sending_ids())
    assert _state(records, rid) == "作業中" and not reviews.rows


def test_open_image_opens_the_reviews_image_when_it_is_not_open(bare, tmp_path):
    # tsudo 2026-12-05 「画像を開くを押したときの挙動を実機で確認」: an image not open only moved the map (nothing opened).
    p, iface, dock, _ = bare
    records, reviews, work = _setup(p, dock, tmp_path)
    o = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    [r] = dock.book.submit_work("IMG1", "IMG1", lambda n: n == "田中")
    dock.unlist_catalog_images(["IMG1"])
    assert not any(e.id == "IMG1" for e in dock.book.images)
    dock.catalog = None  # (no image catalog: listed without its file, as one no catalog has)
    next(a for a in p.actions if a.objectName() == "SatObsReviews").trigger()
    dialog = dock._reviews_dialog
    assert wait_for(lambda: dialog.table.rowCount() == 1)
    dialog.table.selectRow(0)
    assert wait_for(lambda: dialog.records.rowCount() == 1)
    dialog.open_button.click()
    assert wait_for(lambda: dock.book.current is not None and dock.book.current.id == r.image_id)
    assert dock.book.record(o.id) is not None


def test_who_holds_an_image_is_read_again_for_the_completion(bare, tmp_path):
    # A 担当 handed over: its 完了 takes the records of the one who handed it (review_flow.taken_over), as the table says now.
    p, iface, dock, _ = bare
    records, reviews, work = _setup(p, dock, tmp_path)
    work.add({"IMAGE_ID": "IMG1", "IMAGE_NAME": "IMG1", "ASSIGNEE": "田中", "STATUS": "完了", "TAKEN_AT": 1, "DONE_AT": 2})
    work.add({"IMAGE_ID": "IMG1", "IMAGE_NAME": "IMG1", "ASSIGNEE": "鈴木", "STATUS": "作業中", "TAKEN_AT": 3})
    work.add({"IMAGE_ID": "IMG2", "IMAGE_NAME": "IMG2", "ASSIGNEE": "佐藤", "STATUS": "作業中", "TAKEN_AT": 3})
    holders = dock.assignment_bar.holders_now("IMG1")
    assert holders() == ["鈴木"]


TEAMS = "https://example.com/arcgis/rest/services/Req/FeatureServer/2"


def test_completing_follows_the_teams_double_check(bare, tmp_path):
    # 観測記録の二重確認 (tsudo 2026-12-07): opt-in by team; without it the records are sure at 完了, no review.
    p, iface, dock, _ = bare
    records, reviews, work, fake = _setup(p, dock, tmp_path, requestStores=[
        {"label": "撮像依頼", "url": "https://example.com/arcgis/rest/services/Req/FeatureServer/0", "groups": TEAMS}])
    teams = fake.add_layer(TEAMS, FakeLayer({"GROUP_NAME": S, "MEMBERS": S, "PARENT_GROUP": S,
                                             "DOUBLE_CHECK": "esriFieldTypeSmallInteger"}, ""))
    teams.add({"GROUP_NAME": "企画部", "DOUBLE_CHECK": 0})
    teams.add({"GROUP_NAME": "第1課", "MEMBERS": "田中", "PARENT_GROUP": "企画部", "DOUBLE_CHECK": 0})
    bar = dock.assignment_bar
    dock.set_active(True)
    assert wait_for(lambda: any(r["attributes"]["ASSIGNEE"] == "田中" for r in work.rows) and bar.check_button.isVisible())
    # The hint says where the records go (read in a task, the row told).
    bar.render()
    assert wait_for(lambda: "そのまま確認済み" in bar.check_button.toolTip()), bar.check_button.toolTip()
    o = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    bar.check_button.click()
    assert wait_for(lambda: work.rows[0]["attributes"]["STATUS"] == "完了"), dock.status.text()
    assert _state(records, o.id) == DONE and not reviews.rows
    assert "確認済み 1 件（二重確認なし）" in dock.status.text() and "確認待ち" not in dock.status.text()

    # The team above double-checks: 確認待ち (read again at the 完了).
    teams.rows[0]["attributes"]["DOUBLE_CHECK"] = 1
    work.rows[0]["attributes"]["STATUS"] = "作業中"
    bar.reload()
    assert wait_for(lambda: bar.check_button.isVisible())
    o2 = dock.book.add(139.71, 35.61, object="むらさめ", kind="船舶", activity="停泊")
    bar.check_button.click()
    assert wait_for(lambda: work.rows[0]["attributes"]["STATUS"] == "完了" and len(reviews.rows) == 1), dock.status.text()
    assert _state(records, o2.id) == WAITING and "確認待ちに 1 件" in dock.status.text()
    assert "チーム「企画部」が二重確認" in dock.double_check_hint()
