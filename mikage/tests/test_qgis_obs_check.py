"""
担当の決まりと点検 in QGIS (tsudo 2026-12-05, 観測記録の品質保証): 「点検…」 and its window, one's 担当 on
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


def _own_row(work, image_id: str):
    return next((r["attributes"] for r in work.rows if r["attributes"]["IMAGE_ID"] == image_id and r["attributes"]["ASSIGNEE"] == "田中"), None)


def test_check_shows_what_was_found_and_finishes_from_its_window(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    bar = dock.assignment_bar
    image = dock.book.current
    dock.set_active(True)
    assert wait_for(lambda: _own_row(work, image.id) is not None and bar.check_button.isVisible())
    # The 点検 button stands out (tsudo 2026-12-05).
    assert bar.check_button.text() == "点検…" and "background" in bar.check_button.styleSheet()
    first = dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.book.add(139.71, 35.6, object="あおば2", kind="船舶", activity="停泊")
    dock.book.records[-1].object_id = first.object_id
    bar.check_button.click()
    dialog = dock.check_dialog()
    assert dialog is not None
    texts = [dialog.findings.item(i).text() for i in range(dialog.findings.count())]
    assert any("同じモノを 2 回" in t for t in texts) and any("確認範囲がない" in t for t in texts)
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


def test_nothing_found_finishes_with_enter(plugin):
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path, mode="exclusive")
    p.context.config.assignments.checks = type(p.context.config.assignments.checks)(off=("noArea",))
    dock.set_active(True)
    image = dock.book.current
    assert wait_for(lambda: _own_row(work, image.id) is not None and dock.assignment_bar.check_button.isVisible())
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.assignment_bar.check_button.click()
    dialog = dock.check_dialog()
    assert dialog.findings.count() == 0 and dialog.done_button.text() == "完了" and dialog.done_button.isDefault()
    assert "自分の記録 1 件" in dialog.lead.text()
    dialog.accept()
    assert wait_for(lambda: _own_row(work, image.id)["STATUS"] == "完了")


def test_the_next_image_waits_for_the_last_one_to_be_closed(plugin):
    """協業: recording on another image asks to close one's 担当 first (保留 is not closing); 手放す only without one's records."""
    p, iface, dock, tmp_path = plugin
    fake, work, _ = _setup(p, tmp_path)
    p.context.config.assignments.checks = type(p.context.config.assignments.checks)(off=("noArea",))
    first = dock.book.current
    dock.set_active(True)
    assert wait_for(lambda: _own_row(work, first.id) is not None)
    dock.book.add(139.7, 35.6, object="あおば", kind="船舶", activity="停泊")
    dock.set_active(False)
    dock.book.list_image("A", "a.tif", None, None)
    dock._went()
    dock.set_active(True)
    gate = dock.open_work_dialog()
    assert gate is not None and not dock.active and [x.image_id for x in gate.rows] == [first.id]
    assert "a.tif で記録する前に" in gate.lead.text()
    # One's record is on it: not given back (it would stay 作業中 with nobody to finish it).
    assert not gate.release_button.isEnabled() and "1 件" in gate.release_button.toolTip()
    gate._do("check")
    check = dock.check_dialog()
    assert check is not None
    check.accept()
    # 完了 written: the window closes and the recording asked for starts, on the image taken now.
    assert wait_for(lambda: _own_row(work, first.id)["STATUS"] == "完了" and not gate.isVisible())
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
    dock.carry_all()
    gate = dock.open_work_dialog()
    assert gate is not None
    gate.hand_chosen("佐藤")
    assert wait_for(lambda: work.rows[0]["attributes"]["ASSIGNEE"] == "佐藤" and not gate.isVisible())
    # Then 「すべて継続」 goes on, on the image taken now.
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
    assert wait_for(lambda: _own_row(work, first.id) is not None)
    assert wait_for(lambda: dock.open_work_dialog() is not None)
    dialog = dock.open_work_dialog()
    assert "オフラインの間" in dialog.lead.text() and {x.image_id for x in dialog.rows} == {first.id, "OLD"}
