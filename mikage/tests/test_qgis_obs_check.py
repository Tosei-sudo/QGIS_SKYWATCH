"""
担当の決まりと点検 in QGIS (tsudo 2026-12-05, 観測記録の品質保証): 「点検して完了」 (no window when nothing
is found, 2026-12-07), its window and 「点検だけ」, one's 担当 on
another image closed before recording on the next, the 担当 left open shown at the start, the 担当 not
moving said in the 分担 list, the form kept through a QGIS closed half way, offline.
"""
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.qgis_io.prefs import observations as obs_prefs  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_alerts import plugin  # noqa: E402,F401
from mikage.tests.test_qgis_handover import _setup  # noqa: E402
from mikage.ui.obs_check_dialog import CheckDialog  # noqa: E402


def _own_row(work, image_id: str):
    return next((r["attributes"] for r in work.rows if r["attributes"]["IMAGE_ID"] == image_id and r["attributes"]["ASSIGNEE"] == "田中"), None)


def test_check_shows_what_was_found_and_finishes_from_its_window(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    bar = dock.assignment_bar
    image = dock.book.current
    dock.set_active(True)
    assert wait_for(lambda: _own_row(work, image.id) is not None and bar.check_button.isVisible())
    # The 点検 button stands out (tsudo 2026-12-05) and says it finishes (2026-12-07).
    assert bar.check_button.text() == "点検して完了" and "background" in bar.check_button.styleSheet()
    first = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.book.add(139.71, 35.6, object="あおば2", kind="船舶", activity="停泊")
    dock.book.records[-1].object_id = first.object_id
    bar.check_button.click()
    dialog = dock.check_dialog()
    assert dialog is not None
    texts = [dialog.findings.item(i).text() for i in range(dialog.findings.count())]
    assert any("同じ対象物を 2 回" in t for t in texts)
    # Findings: 「このまま完了」, with why; Enter answers 取消.
    assert dialog.done_button.text() == "このまま完了" and dialog.cancel_button.isDefault() and dialog.reason.isVisible()
    dialog.findings.setCurrentRow(0)
    dialog.reject()
    assert _own_row(work, image.id)["STATUS"] == "作業中"
    bar.check_button.click()
    dialog = dock.check_dialog()
    dialog.reason.setText("2 隻並んで停泊")
    assert dialog.note.endswith("理由: 2 隻並んで停泊")
    dialog.accept()
    assert wait_for(lambda: _own_row(work, image.id)["STATUS"] == "完了")
    # Closed, the window is gone (2026-12-26: one for every image stayed with the dock).
    assert wait_for(lambda: not dock.findChildren(CheckDialog)) and dock.check_dialog() is None


def test_nothing_found_finishes_without_a_window(plugin):
    """tsudo 2026-12-07 「無問題の場合確認ダイアログもなしに完了まで進む」: the 点検 kept in the audit log, the 完了 said."""
    from mikage.core import audit

    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path, mode="exclusive")
    dock.set_active(True)
    image = dock.book.current
    assert wait_for(lambda: _own_row(work, image.id) is not None and dock.assignment_bar.check_button.isVisible())
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    seen = []
    keep = audit.record
    audit.record = lambda *a, **k: (seen.append((a, k)), keep(*a, **k))[1]
    try:
        dock.assignment_bar.check_button.click()
        assert dock.check_dialog() is None
        # Pressed twice before the 完了 is written: done once.
        dock.check_assignment(dock.assignment_bar.holder())
        assert wait_for(lambda: _own_row(work, image.id)["STATUS"] == "完了")
    finally:
        audit.record = keep
    assert [k.get("result") for a, k in seen if a[:2] == ("assignment", "obs-check")] == ["ok"]
    assert wait_for(lambda: "注意なしで担当を完了" in dock.status.text() and "クリック記録を停止" in dock.status.text())
    assert not dock.active


def test_who_asks_for_a_check_under_way_is_told_how_it_ends(plugin):
    """
    2026-12-26: 「点検して完了」 pressed in the window of the 担当 not closed (OpenWorkDialog) while the same image's 点検 was
    under way: the window waited for good, its buttons off.
    """
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path, mode="exclusive")
    dock.set_active(True)
    image = dock.book.current
    assert wait_for(lambda: _own_row(work, image.id) is not None and dock.assignment_bar.check_button.isVisible())
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    mine, told = dock.assignment_bar.holder(), []
    dock.check_assignment(mine, then=lambda: told.append("first"))
    assert mine.image_id in dock._checking()
    window = dock.ask_open_work([mine], "leave", image)
    window.accepted.connect(lambda: told.append("window"))
    window.check_button.click()
    assert window.busy and not told
    assert wait_for(lambda: dock.open_work_dialog() is None)
    assert told == ["first", "window"] and _own_row(work, image.id)["STATUS"] == "完了"
    assert not dock._check_followers
    # One that does not end well.
    dock._checking().add(image.id)
    dock.check_assignment(mine, then=lambda: told.append("完了"), cancelled=lambda: told.append("取消"))
    dock._told_too(image.id, None, None)[1]()
    assert told == ["first", "window", "取消"]
    dock._checking().discard(image.id)


def test_looking_over_only_shows_the_window_and_leaves_it_open(plugin):
    """「点検だけ（完了しない）」 (the 分担 row's right-click, tsudo 2026-12-07): the window even with nothing found, Enter closes it."""
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path, mode="exclusive")
    bar = dock.assignment_bar
    dock.set_active(True)
    image = dock.book.current
    assert wait_for(lambda: _own_row(work, image.id) is not None and bar.check_button.isVisible())
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    assert bar.check_only_action.text() == "点検だけ（完了しない）"
    bar.check_only_action.trigger()
    dialog = dock.check_dialog()
    assert dialog is not None and dialog.findings.count() == 0 and dialog.look_only
    assert dialog.cancel_button.isDefault() and dialog.cancel_button.text() == "閉じる" and not dialog.done_button.isDefault()
    assert "自分の記録 1 件" in dialog.lead.text() and "完了可能" not in dialog.lead.text()
    dialog.reject()
    assert _own_row(work, image.id)["STATUS"] == "作業中" and dock.active
    # 完了 is still on its window.
    bar.check_only_action.trigger()
    dock.check_dialog().accept()
    assert wait_for(lambda: _own_row(work, image.id)["STATUS"] == "完了")


def test_the_row_offers_looking_over_only_on_its_right_click(plugin):
    from qgis.PyQt.QtCore import QPoint
    from qgis.PyQt.QtGui import QContextMenuEvent

    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path, mode="exclusive")
    bar = dock.assignment_bar
    dock.set_active(True)
    image = dock.book.current
    assert wait_for(lambda: _own_row(work, image.id) is not None and bar.check_button.isVisible())
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), bar.mapToGlobal(QPoint(5, 5)))
    bar.contextMenuEvent(event)
    assert event.isAccepted() and bar._menu.actions() == [bar.check_only_action]
    bar._menu.close()
    assert "点検だけ" in bar.check_button.toolTip()


def test_the_next_image_waits_for_the_last_one_to_be_closed(plugin):
    """
    協業: one's 担当 with one's records is not left (tsudo 2026-12-05 「担当をとって記録した場合はそこから離れられない」):
    another image chosen takes the dock back to it and asks it closed (保留 is not closing; 手放す only without one's
    records); once 完了, on to the image asked for, 「クリック記録」 stopped (管理 ▸ 設定, on by default).
    """
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    first = dock.book.current
    dock.set_active(True)
    # (The row written and read back: a busy machine tells the dock a moment after the server has it.)
    assert wait_for(lambda: _own_row(work, first.id) is not None and dock.assignment_bar.check_button.isVisible())
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.book.list_image("A", "a.tif", None, None)
    assert not dock._went()
    leave = dock.open_work_dialog()
    assert dock.book.current.id == first.id and leave is not None and [x.image_id for x in leave.rows] == [first.id]
    assert "a.tif に移動する前に" in leave.lead.text() and leave.cancel_button.text() == "この画像に残る"
    assert "未完了のため移動不可" in dock.status.text()
    # Every way of going: ▶◀ and the image list too (the window raised again, the dock kept on its image).
    dock.step(1)
    assert dock.book.current.id == first.id and dock.open_work_dialog() is leave
    # One's record is on it: not given back (it would stay 作業中 with nobody to finish it).
    assert not leave.release_button.isEnabled() and "1 件" in leave.release_button.toolTip()
    assert dock.active
    assert leave.check_button.text() == "点検して完了"
    leave._do("check")
    # Nothing found: 完了 without the 点検 window (tsudo 2026-12-07).
    assert dock.check_dialog() is None
    # 完了 written: the window closes, the dock goes on to the image asked for, 「クリック記録」 stopped.
    assert wait_for(lambda: _own_row(work, first.id)["STATUS"] == "完了" and dock.open_work_dialog() is None)
    assert wait_for(lambda: dock.book.current.id == "A" and not dock.active)


def test_recording_goes_on_after_the_assignment_is_done_when_turned_off(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    assert dock.stop_after_done_check.isChecked() and obs_prefs.stop_after_done()
    dock.stop_after_done_check.setChecked(False)
    assert not obs_prefs.stop_after_done()
    first = dock.book.current
    dock.set_active(True)
    assert wait_for(lambda: _own_row(work, first.id) is not None and dock.assignment_bar.check_button.isVisible())
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.assignment_bar.check_button.click()
    assert wait_for(lambda: _own_row(work, first.id)["STATUS"] == "完了")
    assert dock.active and "クリック記録を停止" not in dock.status.text()
    dock.stop_after_done_check.setChecked(True)


def test_an_assignment_without_ones_records_is_left_freely_and_given_back_at_the_next(plugin):
    """Taken, nothing recorded: looking through the images stays free; recording on another asks it given back (手放す)."""
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    first = dock.book.current
    dock.set_active(True)
    assert wait_for(lambda: _own_row(work, first.id) is not None and dock.assignment_bar.items)
    dock.set_active(False)
    dock.book.list_image("A", "a.tif", None, None)
    assert dock._went() and dock.book.current.id == "A" and dock.open_work_dialog() is None
    dock.set_active(True)
    gate = dock.open_work_dialog()
    assert gate is not None and "a.tif で記録する前に" in gate.lead.text() and gate.release_button.isEnabled()
    gate._do("release")
    assert wait_for(lambda: _own_row(work, first.id) is None and dock.open_work_dialog() is None)
    assert wait_for(lambda: dock.active and _own_row(work, "A") is not None)


def test_handing_over_closes_it_too(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    first = dock.book.current
    work.add({"IMAGE_ID": first.id, "IMAGE_NAME": first.name, "ASSIGNEE": "田中", "STATUS": "保留", "TAKEN_AT": 1})
    dock.assignment_bar.reload()
    assert wait_for(lambda: len(dock.assignment_bar.items) == 1)
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.book.list_image("A", "a.tif", None, None)
    dock._went()
    gate = dock.open_work_dialog()
    assert gate is not None and dock.book.current.id == first.id
    gate.hand_chosen("佐藤")
    assert wait_for(lambda: work.rows[0]["attributes"]["ASSIGNEE"] == "佐藤" and dock.open_work_dialog() is None)
    # Then on to the image asked for; 「すべて継続」 there takes it.
    assert wait_for(lambda: dock.book.current.id == "A")
    dock.carry_all()
    assert wait_for(lambda: _own_row(work, "A") is not None)


def test_open_assignments_are_shown_at_the_start(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    work.add({"IMAGE_ID": "OLD", "IMAGE_NAME": "old.tif", "ASSIGNEE": "田中", "STATUS": "作業中", "TAKEN_AT": 1})
    dock._open_work_asked = False
    dock.assignment_bar.reload()
    assert wait_for(lambda: dock.open_work_dialog() is not None)
    dialog = dock.open_work_dialog()
    assert [x.image_id for x in dialog.rows] == ["OLD"] and "前回から作業中" in dialog.lead.text()
    assert dialog.open_button.text() == "開いて続ける" and dialog.cancel_button.text() == "閉じる"
    dialog.reject()
    # Once a run of QGIS.
    dock.assignment_bar.reload()
    assert wait_for(lambda: dock.assignment_bar._task is None)
    assert dock.open_work_dialog() is None


def test_an_assignment_not_moving_is_said_in_the_list(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    now = int(time.time() * 1000)
    work.add({"IMAGE_ID": "OLD", "IMAGE_NAME": "old.tif", "ASSIGNEE": "鈴木", "STATUS": "作業中", "TAKEN_AT": now - 13 * 3_600_000})
    work.add({"IMAGE_ID": "NEW", "IMAGE_NAME": "new.tif", "ASSIGNEE": "鈴木", "STATUS": "作業中", "TAKEN_AT": now})
    next(a for a in p.actions if a.objectName() == "SatObsAssignments").trigger()
    dialog = dock._handover
    assert wait_for(lambda: dialog.table.rowCount() == 2)
    statuses = {dialog.table.item(r, 0).text(): dialog.table.item(r, 3).text() for r in range(2)}
    assert statuses == {"old.tif": "作業中（12 時間以上動きなし）", "new.tif": "作業中"}


def test_read_again_says_who_took_the_image_since(plugin):
    """「最新を取得」 on the image kept open: another who took it meanwhile is said (the line stayed as first read)."""
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    bar = dock.assignment_bar
    image = dock.book.current
    dock.set_active(True)
    assert wait_for(lambda: _own_row(work, image.id) is not None and bar._image_task is None and bar._task is None)
    work.add({"IMAGE_ID": image.id, "IMAGE_NAME": image.name, "ASSIGNEE": "鈴木", "STATUS": "作業中",
              "TAKEN_AT": int(time.time() * 1000)})
    assert "鈴木" not in bar.label.text()
    dock.manage_part.reload_button.click()
    assert wait_for(lambda: "鈴木" in bar.label.text())


def test_the_form_typed_comes_back_after_qgis_closed_half_way(plugin):
    p, iface, dock, tmp_path = plugin
    dock.set_active(True)
    dock.open_form(139.7, 35.6)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.backup_form()
    kept = obs_prefs.form_backup()
    assert kept["values"]["object"] == "あおば" and kept["image"] == dock.book.current.id
    # Closed as usual: nothing kept.
    dock.close_form()
    assert obs_prefs.form_backup() is None
    # QGIS closed with it open: the next start keeps it as a record not saved.
    obs_prefs.set_form_backup(kept)
    assert dock.restore_backup()
    assert wait_for(lambda: len(dock.book.drafts()) == 1)
    d = dock.book.drafts()[0]
    assert d.values["object"] == "あおば" and "QGIS が途中で終わった" in d.reason
    assert obs_prefs.form_backup() is None


def test_offline_the_work_goes_on_and_the_images_are_taken_when_back(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    bar = dock.assignment_bar
    first = dock.book.current
    work.add({"IMAGE_ID": "OLD", "IMAGE_NAME": "old.tif", "ASSIGNEE": "田中", "STATUS": "作業中", "TAKEN_AT": 1})
    bar.reload()
    assert wait_for(lambda: len(bar.items) == 1)
    dialog = dock.open_work_dialog()
    if dialog is not None:
        dialog.reject()
    down = {"on": True}
    bar.offline = lambda: down["on"]
    # No gate, no taking: recording goes on.
    dock.set_active(True)
    assert dock.active and first.id in bar.owed and _own_row(work, first.id) is None
    down["on"] = False
    dock.back_online()
    assert wait_for(lambda: _own_row(work, first.id) is not None and dock.assignment_bar.items)
    assert wait_for(lambda: dock.open_work_dialog() is not None)
    dialog = dock.open_work_dialog()
    assert "オフライン中" in dialog.lead.text() and {x.image_id for x in dialog.rows} == {first.id, "OLD"}


def test_the_image_closed_with_the_assignment_open_asks_it_closed(plugin):
    from qgis.core import QgsProject, QgsRasterLayer

    from mikage.tests.test_qgis_alerts import geotiff

    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    first = dock.book.current
    dock.set_active(True)
    # (Taken as the dock knows it too: the row is on the server a moment before the answer is here.)
    assert wait_for(lambda: _own_row(work, first.id) is not None and dock.assignment_bar.items)
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.set_active(False)
    # The next image opened from the catalog with 「前の画像を閉じる」: the first one's layer goes.
    later = QgsRasterLayer(geotiff(tmp_path / "d2.tif", "2026-10-02T01:00:00Z"), "d2")
    QgsProject.instance().addMapLayers([later])
    QgsProject.instance().removeMapLayers(list(first.layer_ids))
    assert wait_for(lambda: dock.open_work_dialog() is not None)
    dialog = dock.open_work_dialog()
    assert [x.image_id for x in dialog.rows] == [first.id] and "移動する前に" in dialog.lead.text()
    assert "閉じたが、担当は未完了" in dock.status.text()
    # Not open any more: 開く brings it back to go on (or 点検 / 渡す from here).
    assert dialog.open_button.isEnabled() and not dialog.release_button.isEnabled()
    # The first reading of the 分担 coming only now: this window stays (not the one of a QGIS that ended half way).
    dock._open_work_asked = False
    dock._assignments_read()
    assert dock.open_work_dialog() is dialog and dialog.isVisible()


def test_check_says_a_known_individual_moved_faster_than_it_can(plugin):
    """ありえない移動 (tsudo 2026-12-15): a known individual's record too far from its record before, by its 最大速力."""
    from dataclasses import replace

    from mikage.core.obs.taxonomy import Member, Taxon

    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path, mode="exclusive")
    bar = dock.assignment_bar
    dock.set_active(True)
    image = dock.book.current
    assert wait_for(lambda: _own_row(work, image.id) is not None and bar.check_button.isVisible())
    dock.book._taxonomy = [Taxon(["船舶"], specs={"最大速力": "30 kn"}),
                           Taxon(["船舶", "護衛艦"], members=["かが"], member_info={"かが": Member("かが", id="m-kaga")})]
    here = dock.book.add(139.7, 35.6, object="かが", kind="船舶 > 護衛艦", activity="航行")
    here.member_id, here.image_time = "m-kaga", 1_765_000_000_000
    # An hour before, 120 km off (30 kn is about 56 km/h).
    dock.book.records.append(replace(here, id="earlier", image_id="A", image_name="a.tif", image_time=here.image_time - 3_600_000,
                                     lon=141.02, recorded_by="鈴木"))
    bar.check_button.click()
    dialog = dock.check_dialog()
    assert dialog is not None
    texts = [dialog.findings.item(i).text() for i in range(dialog.findings.count())]
    assert any("ありえない移動" in t and "鈴木 さん" in t and "最大速力 30 kn" in t for t in texts), texts
    dialog.reject()
    assert _own_row(work, image.id)["STATUS"] == "作業中"
