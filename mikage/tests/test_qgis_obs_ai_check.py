"""
「点検して完了」 with the AI's results (`aiContinuation.checkScore`, tsudo 2026-12-24 「一覧を見てから継続」): the things of the
image before matched to a sure result are listed first, the least sure first, and are 継続 with the 完了 (点検で自動継続,
without the activity, note and 可動部 nobody looked at); one taken out of the list is 未処理 again.
"""
import json

import pytest

pytest.importorskip("qgis.core")

from qgis.PyQt.QtCore import Qt  # noqa: E402

from mikage.core.obs.ai_origin import CONTINUED_AT_CHECK  # noqa: E402
from mikage.core.obs.flows import living  # noqa: E402
from mikage.core.obs.self_check import UNHANDLED  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_ai_results import APP, open_catalog_image, plugin  # noqa: E402,F401 (the fixture)
from mikage.tests.test_qgis_handover import WORK, D, S  # noqa: E402
from mikage.tests.test_qgis_obs_ai import second, settled  # noqa: E402,F401 (the fixture)
from mikage.tests.test_qgis_observations import FIELDS, TYPES  # noqa: E402
from mikage.tests.test_qgis_observations import URL as RECORDS  # noqa: E402


def checks(p, dock, tmp_path, score=0.85, **more):
    """The settings file with 分担 and `checkScore`; the 分担 table, IMG2 taken."""
    work = p.context.esri().transport.add_layer(WORK, FakeLayer({"IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": D, "ASSIGNEE": S, "STATUS": S,
                                                                 "NOTE": S, "TAKEN_AT": D, "DONE_AT": D}, ""))
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config.update({"assignments": WORK, "editTracking": {"user": "田中"}, "aiContinuation": {"checkScore": score}, **more})
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    bar = dock.assignment_bar
    assert wait_for(lambda: bar.read_at > 0 and settled(dock) and len(dock.feed.rows) == 2)
    bar.take()
    assert wait_for(lambda: bar.check_button.isVisible() and settled(dock))
    return work


def status(work) -> str:
    return work.rows[0]["attributes"]["STATUS"]


def here(dock) -> dict:
    return {o.object_id: o for o in living(dock.book.records) if o.image_id == "IMG2"}


def listed(dialog) -> list:
    return [dialog.matches.item(i).text() for i in range(dialog.matches.count())]


def found(dialog) -> list:
    return [dialog.findings.item(i).text() for i in range(dialog.findings.count())]


def test_the_matches_are_listed_and_carried_over_with_the_completion(second, tmp_path):  # noqa: F811
    p, dock, ship, near, far = second
    dock.book.update(ship.id, note="係留索 4 本")
    work = checks(p, dock, tmp_path)
    # The list says before: green, and what the 点検 will do.
    assert dock._ai_now().settled == {ship.object_id} == dock._ai_now().sure
    assert dock.ai_label.text() == "AI 一致 1（点検で継続 1）・新規 1・該当なし 1"
    assert "点検して完了" in dock.table.item(dock._row_keys.index(f"c:{ship.object_id}"), 1).toolTip()
    dock.assignment_bar.check_button.click()
    dialog = dock.check_dialog()
    assert dialog is not None and not dialog.matches.isHidden()
    assert listed(dialog) == ["第一丸（船舶）  確信度 0.90・前の位置から 9 m"]
    # The two others (a candidate only, nothing near): 未処理 as before.
    assert len(found(dialog)) == 2 and not any("第一丸" in t for t in found(dialog))
    assert dialog.done_button.text() == "1 件を継続して、このまま完了" and dialog.cancel_button.isDefault()
    # Chosen: its row in the dock (on this image: one 未処理 too, not the image it was seen in), nothing recorded yet.
    dialog.matches.setCurrentRow(0)
    assert dock._chosen_rows()[0] == {f"c:{ship.object_id}"} and here(dock) == {}
    dialog.findings.setCurrentRow(next(i for i, t in enumerate(found(dialog)) if "第三丸" in t))
    assert dock._chosen_rows()[0] == {f"c:{far.object_id}"} and dock.book.current.id == "IMG2"
    dialog.accept()
    assert wait_for(lambda: status(work) == "完了")
    [o] = here(dock).values()
    assert (o.object_id, o.object_name, o.kind, o.ai.result_id, o.ai.continuation) == (ship.object_id, "第一丸", "船舶", "d-4", CONTINUED_AT_CHECK)
    assert o.lon > ship.lon and o.note == "" and o.activity == "停泊"  # (the source's own `activity`, not the record's)
    assert "点検で自動継続" in dock.table.item(dock._row_keys.index(f"o:{o.id}"), 1).toolTip()


def test_one_taken_out_of_the_list_is_unhandled_again(second, tmp_path):  # noqa: F811
    p, dock, ship, near, far = second
    work = checks(p, dock, tmp_path)
    for o in (near, far):
        dock.carry(o.object_id, False)
    dock.assignment_bar.check_button.click()
    dialog = dock.check_dialog()
    assert found(dialog) == [] and dialog.findings.isHidden() and dialog.reason.isHidden()
    assert dialog.done_button.text() == "1 件を継続して完了" and "ほかに注意なし" in dialog.lead.text()
    # Not let through by a key pressed by habit.
    assert dialog.cancel_button.isDefault()
    dialog.matches.item(0).setCheckState(Qt.CheckState.Unchecked)
    [text] = found(dialog)
    assert "未処理" in text and "第一丸" in text and not dialog.reason.isHidden()
    assert dialog.done_button.text() == "このまま完了" and dialog.note.startswith("点検: 前の画像の対象物が未処理 1 件")
    dialog.matches_all.click()
    assert dialog.done_button.text() == "1 件を継続して完了" and dialog.note == "点検: 注意なし、AI の一致で継続 1 件"
    dialog.matches_all.click()
    assert [f.check for f in dialog.settled.findings] == [UNHANDLED] and dialog.matches_all.checkState() == Qt.CheckState.Unchecked
    dialog.accept()
    assert wait_for(lambda: status(work) == "完了")
    assert ship.object_id not in here(dock)


@pytest.mark.parametrize("why", ["not said", "a source's own", "not sure enough", "an individual", "out of sight", "said to be new", "no class"])
def test_what_the_check_leaves_to_a_person(second, tmp_path, why):  # noqa: F811
    p, dock, ship, _near, _far = second
    more = {"aiContinuation": {}} if why == "not said" else {}
    if why == "a source's own":
        config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        config["aiResultSources"][0]["continuation"] = {"checkScore": False}
        more = {"aiResultSources": config["aiResultSources"]}
    if why == "no class":
        # A thing without a class (an older record) near what the AI calls 「ship」, no class either: the form asks (分類の必須化).
        config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        del config["aiResultSources"][0]["kinds"]
        more = {"aiResultSources": config["aiResultSources"],
                "aiContinuation": {"checkScore": 0.85, "rules": [{"label": "近く", "near": 50, "kind": "any"}]}}
    checks(p, dock, tmp_path, 0.95 if why == "not sure enough" else 0.85, **more)
    if why == "an individual":
        dock.book.record(ship.id).member_id = "M-1"
        dock.render()
    if why == "out of sight":
        # (One read late: a 不可範囲 drawn here records the things in it 不可 at once.)
        dock.book.areas.append(dock.book._new_area([(139.69, 35.59), (139.71, 35.59), (139.71, 35.61), (139.69, 35.61)], "雲", "", None))
        dock.render()
    if why == "said to be new":
        dock.unmatch([ship.object_id])
    if why == "no class":
        dock.book.record(ship.id).kind = ""
        dock.feed.follow_book()
        dock.render()
        assert any(c.pick is not None and c.pick.object_id == ship.object_id for c in dock.feed.continued.values())
    # Green still where only the score of 「確認不要」 says so; not when the settings file does and this is not one of them.
    assert dock._ai_now().sure == ({ship.object_id} if why in ("not said", "a source's own", "out of sight") else set())
    assert "点検で継続" not in dock.ai_label.text()
    result = dock.check_result("IMG2")
    assert result.matches == [] and any("第一丸" in f.text for f in result.findings) and not result.skipped


def test_the_check_again_when_the_match_changed_meanwhile(second, tmp_path):  # noqa: F811
    p, dock, ship, near, far = second
    work = checks(p, dock, tmp_path)
    dock.assignment_bar.check_button.click()
    dialog = dock.check_dialog()
    # Someone said meanwhile that it is not that one: the 点検 is shown again, nothing recorded.
    dock.feed.pick(dialog.result.matches[0].result, "")
    dialog.accept()
    again = dock.check_dialog()
    assert again is not None and again is not dialog and again.matches.count() == 0 and len(found(again)) == 3
    assert here(dock) == {} and status(work) == "作業中"
    again.reject()
    # Recorded by hand meanwhile: not a second time.
    dock.feed.pick(dialog.result.matches[0].result, ship.object_id)
    dock.assignment_bar.check_button.click()
    dialog = dock.check_dialog()
    dock.carry(ship.object_id, True)
    dialog.accept()
    assert wait_for(lambda: status(work) == "完了")
    assert [o.object_id for o in living(dock.book.records) if o.image_id == "IMG2"] == [ship.object_id]


def test_not_saved_the_work_stays_open(second, tmp_path, monkeypatch):  # noqa: F811
    p, dock, ship, _near, _far = second
    work = checks(p, dock, tmp_path)
    monkeypatch.setattr(type(dock.book), "add_many", lambda self, *a, **k: None)
    dock.assignment_bar.check_button.click()
    dock.check_dialog().accept()
    assert "担当は作業中のまま" in dock.status.text() and status(work) == "作業中" and here(dock) == {}
    # (Pressed again: looked over again.)
    dock.assignment_bar.check_button.click()
    assert dock.check_dialog() is not None


def test_a_person_saving_the_record_has_looked_at_it(second, tmp_path):  # noqa: F811
    p, dock, ship, _near, _far = second
    work = checks(p, dock, tmp_path)
    dock.assignment_bar.check_button.click()
    dock.check_dialog().accept()
    assert wait_for(lambda: status(work) == "完了")
    [o] = here(dock).values()
    dock.book.update(o.id, note="確認")
    [o] = here(dock).values()
    assert (o.note, o.ai.result_id, o.ai.continuation) == ("確認", "d-4", "自動継続")


@pytest.mark.parametrize("plugin", [{"top": {"observationStores": [{"label": "共有", "url": RECORDS}]}}], indirect=True)
def test_on_a_shared_store_the_records_are_saved_before_the_completion(plugin):  # noqa: F811
    p, iface, tmp_path = plugin
    dock, esri = p.api.observation_dock, p.context.esri().transport
    columns = {n: TYPES.get(n, "esriFieldTypeString") for n in (*FIELDS, "SOURCE", "AI_LAYER", "AI_RESULT_ID", "AI_MODEL", "AI_CONTINUATION")}
    layer = esri.add_layer(RECORDS, FakeLayer({**columns, "WIDTH_M": "esriFieldTypeDouble", "AI_SCORE": "esriFieldTypeDouble",
                                               "AI_DETECTED_AT": "esriFieldTypeDate"}))

    def still() -> bool:
        return settled(dock) and dock.book.loaded and not dock._running and not dock._queue and not dock.sending_ids()

    iface.setActiveLayer(open_catalog_image(tmp_path, "IMG1"))
    assert wait_for(lambda: dock.book.current is not None and dock.book.current.id == "IMG1" and len(dock.feed.rows) == 3 and still())
    dock.record_found([dock.feed.rows[0][1].tag])
    assert wait_for(lambda: len(layer.rows) == 1 and still())
    iface.setActiveLayer(open_catalog_image(tmp_path, "IMG2"))
    assert wait_for(lambda: dock.book.current.id == "IMG2" and len(dock.feed.rows) == 2 and still())
    work = checks(p, dock, tmp_path)
    assert wait_for(lambda: still() and len(dock._ai_now().settled) == 1)

    # Not saved: the 担当 stays open, nothing 完了.
    dock.assignment_bar.check_button.click()
    assert wait_for(lambda: dock.check_dialog() is not None)
    esri.fail_next = {"error": {"code": 500, "message": "busy"}}
    dock.check_dialog().accept()
    assert wait_for(lambda: "担当は作業中のまま" in dock.status.text() and still())
    assert status(work) == "作業中" and len(layer.rows) == 1
    # Again: saved first, then 完了.
    dock.assignment_bar.check_button.click()
    assert wait_for(lambda: dock.check_dialog() is not None)
    dialog = dock.check_dialog()
    assert dialog.matches.count() == 1
    dialog.accept()
    assert wait_for(lambda: status(work) == "完了" and len(layer.rows) == 2 and still())
    sent = layer.rows[1]["attributes"]
    assert (sent["IMAGE_ID"], sent["AI_RESULT_ID"], sent["AI_CONTINUATION"], sent["OBJECT_ID"]) == (
        "IMG2", "d-4", CONTINUED_AT_CHECK, layer.rows[0]["attributes"]["OBJECT_ID"])
