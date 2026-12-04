"""
確認の流れ in QGIS (tsudo 2026-12-05, 観測記録の品質保証): 「点検…」's 完了
puts the 地域 in the queue before the 担当 goes 完了; 「記録の確認…」 takes
a review (one's own after a warning), sends it back with a reason or finishes
it; a sure record changed is a 訂正, outside the 担当.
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


def _setup(p, dock, tmp_path):
    fake = FakeEsri()
    records = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, S) for n in [*FIELDS, "READ_KIND", "REVIEW_STATE"]}))
    reviews = fake.add_layer(REVIEWS, FakeLayer({n: D if n.endswith("_AT") else "esriFieldTypeSmallInteger" if n == "SELF_REVIEW" else S
                                                 for n in DEFAULT_REVIEW_FIELDS.values()}, ""))
    work = fake.add_layer(WORK, FakeLayer({"IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": D, "ASSIGNEE": S, "STATUS": S, "NOTE": S,
                                           "TAKEN_AT": D, "DONE_AT": D}, ""))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL, "reviews": REVIEWS}], "assignments": WORK,
                                  "editTracking": {"user": "田中"}}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    dock.list_catalog_images([_listed("IMG1", 1)])
    assert wait_for(lambda: dock.book is not None and dock.book.loaded and not dock._running and not dock._queue)
    return records, reviews, work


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
    p.context.config.assignments.checks = type(p.context.config.assignments.checks)(off=("noArea",))
    bar.check_button.click()
    assert wait_for(lambda: dock.check_dialog() is not None)
    dock.check_dialog().accept()
    assert wait_for(lambda: len(reviews.rows) == 1 and work.rows[0]["attributes"]["STATUS"] == "完了")
    assert _state(records, o.id) == WAITING and reviews.rows[0]["attributes"]["CHECK_NOTES"] == "点検: 注意なし"
    # 「記録の確認…」: the queue.
    next(a for a in p.actions if a.objectName() == "SatObsReviews").trigger()
    dialog = dock._reviews_dialog
    assert wait_for(lambda: dialog.table.rowCount() == 1)
    dialog.table.selectRow(0)
    assert wait_for(lambda: dialog.records.rowCount() == 1 and dialog.records.item(0, 0).text() == "あおば")
    assert dialog.take_button.isEnabled() and not dialog.done_button.isEnabled()
    # One's own work: asked first (tsudo 2026-12-05: 同じ人でも注意付きで).
    asked = []
    dialog.ask_self = lambda r: asked.append(r) or False
    dialog.take()
    assert asked and reviews.rows[0]["attributes"]["STATE"] == WAITING
    dialog.ask_self = lambda r: True
    dialog.take()
    assert wait_for(lambda: reviews.rows[0]["attributes"]["STATE"] == REVIEWING and dialog.done_button.isEnabled())
    assert reviews.rows[0]["attributes"]["SELF_REVIEW"] == 1 and "（本人）" in dialog.table.item(0, 3).text()
    # Sent back: a reason first.
    dialog.records.item(0, 5).setText("艦首の位置がずれている")
    dialog.send_back()
    assert dialog.status.text() == "差し戻しの理由を入力" and reviews.rows[0]["attributes"]["STATE"] == REVIEWING
    dialog.note_input.setText("位置を直して")
    dialog.send_back()
    assert wait_for(lambda: reviews.rows[0]["attributes"]["STATE"] == RETURNED)
    assert _state(records, o.id) == RETURNED and "艦首" in reviews.rows[0]["attributes"]["FINDINGS"]
    # What was sent back to oneself.
    dialog.which.setCurrentIndex(dialog.which.findData("returned"))
    assert wait_for(lambda: dialog.table.rowCount() == 1 and dialog.table.item(0, 3).text().startswith(RETURNED))


def test_a_sure_record_is_changed_outside_the_assignment(bare, tmp_path):
    p, iface, dock, _ = bare
    records, reviews, work = _setup(p, dock, tmp_path)
    o = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.book._set_states({o.id: DONE})
    # One's 担当 open on another image: a change of a sure record is not stopped (a 訂正).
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
    assert _state(records, o.id) == WAITING
    assert wait_for(lambda: len(reviews.rows) == 1)
    assert reviews.rows[0]["attributes"]["REVIEW_KIND"] == "訂正" and "停泊" in reviews.rows[0]["attributes"]["BEFORE_VALUES"]
