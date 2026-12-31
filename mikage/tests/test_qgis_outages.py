"""
衛星の障害情報 in QGIS (tsudo, 2026-11-16): the menu's 「衛星の障害情報…」
lists and enters outages in the table, the day's calculation holds back what
only the stopped satellite could take, 「復旧」 brings it back, and those who
only ask for pictures see the list without its buttons.
"""
import json

import pytest

pytest.importorskip("qgis.core")

from qgis.PyQt.QtCore import QDate, QDateTime, QTime  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from mikage.core.plan.outages import OUTAGE, ONGOING, RECOVERED  # noqa: E402
from mikage.core.request.daily import TAKEN  # noqa: E402
from mikage.tests import test_qgis_request_shots as shots_test  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_plan import T  # noqa: E402
from mikage.tests.test_satellite_outages import TYPES  # noqa: E402
from mikage.ui.outage_dialog import COLUMNS, OutageDialog  # noqa: E402

base_plugin = shots_test.base_plugin
plugin = shots_test.plugin
OUTAGES = "https://example.com/arcgis/rest/services/Req/FeatureServer/27"


def _with_outages(plugin):
    p, fake, tmp_path = shots_test._setup(plugin)
    fake.add_layer(OUTAGES, FakeLayer(dict(TYPES), "esriGeometryNone"))
    config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    config["satelliteOutages"] = OUTAGES
    (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.api.reload_config()
    assert p.api.problems == [], p.api.problems
    return p, fake, tmp_path


def _open(p):
    next(a for a in p.actions if a.objectName() == "SatObsOutages").trigger()
    dialog = p.outage_dialog
    assert dialog is not None and dialog.isVisible()
    assert wait_for(lambda: dialog.task is None), dialog.status.text()
    return dialog


def test_entered_held_back_and_recovered(plugin, monkeypatch):
    monkeypatch.setenv("USERNAME", "tsudo")
    p, fake, tmp_path = _with_outages(plugin)
    dialog = _open(p)
    assert dialog.model.rowCount() == 0 and dialog.status.text().startswith("復旧していない障害 0 件")
    assert dialog.add_button.isVisible() and not dialog.edit_button.isEnabled()
    # 新規…: the satellites of the catalog to choose from; the form says what is missing.
    plan = p.docks["SatObsImagingPlan"]
    plan.load_catalog()
    assert wait_for(lambda: plan.catalog_sats), plan.status.text()
    form = dialog.add()
    assert form.satellite.findText("OPT 1") >= 0
    form.satellite.setCurrentText("")
    form._accept()
    assert form.problem.text() == "衛星かシステムを選択" and form.isVisible()
    form.satellite.setCurrentText("OPT 1")
    form.reason.setText("姿勢制御の不具合")
    form.stop.setChecked(True)
    # Long before the day calculated (2026-10-07), whatever today is: 60 days before today reached into that day from
    # 2026-12-04 on, and its recovery a day later then fell on it.
    form.start.setDateTime(QDateTime(QDate(2026, 9, 1), QTime(9, 0)))
    assert form.no_expected.isChecked() and not form.expected.isEnabled()
    form._accept()
    assert wait_for(lambda: dialog.task is None and len(fake.layers[OUTAGES].rows) == 1), dialog.status.text()
    row = fake.layers[OUTAGES].rows[0]["attributes"]
    assert (row["SAT_NAME"], row["STOP_IMAGING"], row["OUTAGE_REASON"], row["CREATED_USER"]) == ("OPT 1", 1, "姿勢制御の不具合", "tsudo")
    assert row["EXPECTED_END"] is None and row["RECOVERED_AT"] is None
    assert wait_for(lambda: dialog.model.rowCount() == 1)
    assert dialog.model.item(0, COLUMNS.index("状態")).text() == ONGOING
    assert dialog.model.item(0, COLUMNS.index("影響")).text() == "撮像停止"
    assert dialog.status.text().startswith("障害を登録。復旧していない障害 1 件")
    # Handed to the others at once: the satellite marked in the plan's list.
    assert len(p.context.known_outages()) == 1 and plan.catalog_sats[0].outages
    assert any("（障害）" in item.text(0) for item, _node in plan.tree._items)

    # The day's file: only OPT 1 could take them, so both wait for it.
    daily = shots_test._calculate(p, tmp_path)
    got = {c.request.name: (c.result, c.reason) for c in daily.plan.candidates}
    assert all(r != TAKEN and why.startswith(OUTAGE + "（OPT 1: 姿勢制御の不具合、撮像停止") for r, why in got.values()), got
    assert "。障害中の衛星: OPT 1（撮像停止）" in daily.status.text(), daily.status.text()

    # 復旧: the row keeps it as history, hidden from the list until 「復旧済みも表示」.
    dialog.table.selectRow(0)
    assert dialog.recover_button.isEnabled()
    dialog.recover()
    assert wait_for(lambda: dialog.task is None and fake.layers[OUTAGES].rows[0]["attributes"]["RECOVERED_AT"] is not None)
    assert wait_for(lambda: dialog.model.rowCount() == 0)
    dialog.show_recovered.setChecked(True)
    assert dialog.model.rowCount() == 1 and dialog.model.item(0, 0).text() == RECOVERED
    assert not any("（障害）" in item.text(0) for item, _node in plan.tree._items)
    # Recovered now is after the day calculated (in the past): still held back that day.
    daily = shots_test._calculate(p, tmp_path)
    assert all(c.result != TAKEN for c in daily.plan.candidates)
    # 編集…: recovered a day after it started, long before the day: OPT 1 is used again.
    dialog.table.selectRow(0)
    form = dialog.edit()
    assert form.has_recovered.isChecked() and form.stop.isChecked() and form.reason.text() == "姿勢制御の不具合"
    form.recovered.setDateTime(form.start.dateTime().addDays(1))
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.status.text().startswith("障害を更新")), dialog.status.text()
    assert len(fake.layers[OUTAGES].rows) == 1
    daily = shots_test._calculate(p, tmp_path)
    assert any(c.result == TAKEN for c in daily.plan.candidates), [(c.result, c.reason) for c in daily.plan.candidates]
    assert "障害中の衛星" not in daily.status.text()
    QApplication.processEvents()


def test_not_saved_the_form_comes_back_as_typed_and_another_persons_recovery_stays(plugin):
    """2026-12-28 (ありえない操作の検証): a refusal lost what was typed; a memo took back someone else's 「復旧」."""
    p, fake, _tmp_path = _with_outages(plugin)
    dialog = _open(p)
    form = dialog.add()
    form.satellite.setCurrentText("OPT 1")
    form.reason.setText("姿勢制御の不具合")
    form.note.setPlainText("朝に確認")
    real = fake.answer
    fake.answer = lambda url, asked: {"error": {"code": 500, "message": "止まっている"}} if url.endswith("applyEdits") else real(url, asked)
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.form_shown is not form)
    again = dialog.form_shown
    assert again.isVisible() and again.problem.text().startswith("保存に失敗")
    assert (again.satellite.currentText(), again.reason.text(), again.note.toPlainText()) == ("OPT 1", "姿勢制御の不具合", "朝に確認")
    fake.answer = real
    again._accept()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 1), dialog.status.text()
    [row] = [r["attributes"] for r in fake.layers[OUTAGES].rows]
    # The form is open while someone else enters the recovery.
    dialog.table.selectRow(0)
    form = dialog.edit()
    row["RECOVERED_AT"] = row["START_TIME"] + 3_600_000
    form.note.setPlainText("連絡済み")
    form._accept()
    assert wait_for(lambda: dialog.task is None and row["NOTE"] == "連絡済み"), dialog.status.text()
    assert row["RECOVERED_AT"] == row["START_TIME"] + 3_600_000


def test_those_who_ask_only_look(plugin):
    p, fake, _tmp_path = _with_outages(plugin)
    fake.layers[OUTAGES].add({"OUTAGE_ID": "OUT-1", "SAT_NAME": "OPT 1", "START_TIME": int(T), "NO_ASC_LEFT": 1,
                              "OUTAGE_REASON": "片側のみ"})
    dialog = OutageDialog(p.context, lambda: [], lambda feature: feature != "outages.edit")
    dialog.show()
    dialog.run()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 1), dialog.status.text()
    assert dialog.model.item(0, COLUMNS.index("影響")).text() == "使用不可の方向: 昇交左"
    assert not any(b.isVisible() for b in (dialog.add_button, dialog.edit_button, dialog.recover_button, dialog.delete_button))
    dialog.table.selectRow(0)
    assert dialog.add() is None and dialog.edit() is None
    dialog.delete(ask=False)
    assert len(fake.layers[OUTAGES].rows) == 1
    dialog.close()


def test_without_the_table_the_menu_says_so(plugin):
    p, _fake, _tmp_path = shots_test._setup(plugin)
    pushed = []
    p.iface.messageBar().pushInfo = lambda title, text: pushed.append(text)
    next(a for a in p.actions if a.objectName() == "SatObsOutages").trigger()
    assert p.outage_dialog is None and pushed == ["衛星の障害情報の表が未設定（管理者に連絡: satelliteOutages）［E703］"]


def test_shots_handed_out_are_marked_in_the_schedule_and_not_changed(plugin):
    from qgis.PyQt.QtCore import QDate

    from mikage.core.request.model import jst_day
    from mikage.tests import test_qgis_requests as base
    from mikage.ui.schedule_dock import COLUMNS as SCHEDULE_COLUMNS

    p, fake, tmp_path = _with_outages(plugin)
    daily = shots_test._calculate(p, tmp_path)
    daily.write(ask=False)
    assert wait_for(lambda: daily.task is None and len(fake.layers[shots_test.SHOTS].rows) == 1), daily.status.text()
    shot = fake.layers[shots_test.SHOTS].rows[0]["attributes"]
    # Entered after the file was handed out: the direction of its shot closed.
    side = {("昇交", "右"): "NO_ASC_RIGHT", ("昇交", "左"): "NO_ASC_LEFT", ("降交", "右"): "NO_DESC_RIGHT",
            ("降交", "左"): "NO_DESC_LEFT"}[(shot["ORBIT_DIR"], shot["LOOK_SIDE"])]
    fake.layers[OUTAGES].add({"OUTAGE_ID": "OUT-1", "SAT_NAME": "OPT 1", "START_TIME": int(T) - 86_400_000, side: 1,
                              "OUTAGE_REASON": "片側のみ"})
    before = [dict(r["attributes"]) for r in fake.layers[base.HISTORY].rows]
    dock = p.api.schedule
    day = jst_day(T)
    dock.calendar.setSelectedDate(QDate(day.year, day.month, day.day))
    dock.show()
    dock.reload(refresh=True)
    assert wait_for(lambda: dock._loaded and not dock.busy and dock.day == day.isoformat() and dock.outages), dock.status.text()
    notes = [dock.model.item(i, SCHEDULE_COLUMNS.index("理由")).text() for i in range(dock.model.rowCount())]
    assert notes and all(n.startswith("衛星の障害の影響あり（使用不可の方向）") for n in notes), notes
    assert "衛星の障害の影響あり 2 件（予定は変更しない" in dock.status.text()
    assert "片側のみ" in dock.model.item(0, SCHEDULE_COLUMNS.index("衛星")).toolTip()
    # Nothing written back.
    assert [dict(r["attributes"]) for r in fake.layers[base.HISTORY].rows] == before
    # Read again without it (deleted as entered by mistake): no longer marked.
    p.context.set_outages([])
    assert wait_for(lambda: not dock.model.item(0, SCHEDULE_COLUMNS.index("理由")).text().startswith("衛星の障害"))


def test_a_systems_stop_entered_and_held_back(plugin, monkeypatch):
    """システムの障害 (2026-11-24): 対象 「システム」 with 受付停止 holds back every satellite of SYS-A."""
    from mikage.core.plan.outages import SYSTEM_STOP

    monkeypatch.setenv("USERNAME", "tsudo")
    p, fake, tmp_path = _with_outages(plugin)
    fake.layers[OUTAGES].types.update(SYSTEM_NAME="esriFieldTypeString", LIMIT_ORDERS_PER_DAY="esriFieldTypeInteger",
                                            LIMIT_SCENES_PER_DAY="esriFieldTypeInteger")
    dialog = _open(p)
    form = dialog.add()
    assert form.kind.isEnabled() and form.system.findText("SYS-A") >= 0
    orders, orders_spin = form.limits["orders_per_day"]
    assert not orders.isVisible()
    form.kind.setCurrentText("システム")
    assert form.system.isVisible() and not form.satellite.isVisible() and orders.isVisible()
    assert form.stop.text() == "受付停止" and form.no_night.isVisible() and form.limits["max_off_nadir"][0].isVisible()
    form.system.setCurrentText("SYS-A")
    form.reason.setText("年末年始")
    form.stop.setChecked(True)
    orders.setChecked(True)
    orders_spin.setValue(3)
    # Long before the day calculated (2026-10-07), whatever today is (60 days before today missed it from 2026-12-07 on).
    form.start.setDateTime(QDateTime(QDate(2026, 9, 1), QTime(9, 0)))
    form._accept()
    assert wait_for(lambda: dialog.task is None and len(fake.layers[OUTAGES].rows) == 1), dialog.status.text()
    row = fake.layers[OUTAGES].rows[0]["attributes"]
    assert (row["SYSTEM_NAME"], row["SAT_NAME"], row["STOP_IMAGING"], row["LIMIT_ORDERS_PER_DAY"]) == ("SYS-A", None, 1, 3)
    assert wait_for(lambda: dialog.model.rowCount() == 1)
    assert dialog.model.item(0, COLUMNS.index("対象")).text() == "システム: SYS-A"
    assert dialog.model.item(0, COLUMNS.index("影響")).text() == "受付停止、1 日 3 件まで"
    daily = shots_test._calculate(p, tmp_path)
    got = [(c.result, c.reason) for c in daily.plan.candidates]
    assert got and all(r != TAKEN and why.startswith(SYSTEM_STOP + "（SYS-A: 年末年始") for r, why in got), got
    assert "障害中の衛星・システム: システム SYS-A（受付停止、1 日 3 件まで）" in daily.status.text(), daily.status.text()
    dialog.close()


def test_a_table_without_the_system_attribute_offers_only_satellites(plugin):
    p, _fake, _tmp_path = _with_outages(plugin)
    dialog = _open(p)
    form = dialog.add()
    assert not form.kind.isEnabled() and form.kind.currentText() == "衛星" and "SYSTEM_NAME" in form.kind.toolTip()
    form.reject()
    dialog.close()


def test_shots_handed_to_a_stopped_system_are_marked(plugin):
    from qgis.PyQt.QtCore import QDate

    from mikage.core.request.model import jst_day
    from mikage.ui.schedule_dock import COLUMNS as SCHEDULE_COLUMNS

    p, fake, tmp_path = _with_outages(plugin)
    fake.layers[OUTAGES].types.update(SYSTEM_NAME="esriFieldTypeString")
    daily = shots_test._calculate(p, tmp_path)
    daily.write(ask=False)
    assert wait_for(lambda: daily.task is None and len(fake.layers[shots_test.SHOTS].rows) == 1), daily.status.text()
    fake.layers[OUTAGES].add({"OUTAGE_ID": "OUT-S", "SYSTEM_NAME": "SYS-A", "START_TIME": int(T) - 86_400_000, "STOP_IMAGING": 1,
                              "OUTAGE_REASON": "年末年始"})
    dock = p.api.schedule
    day = jst_day(T)
    dock.calendar.setSelectedDate(QDate(day.year, day.month, day.day))
    dock.show()
    dock.reload(refresh=True)
    assert wait_for(lambda: dock._loaded and not dock.busy and dock.day == day.isoformat() and dock.outages), dock.status.text()
    notes = [dock.model.item(i, SCHEDULE_COLUMNS.index("理由")).text() for i in range(dock.model.rowCount())]
    assert notes and all(n.startswith("システムの障害の影響あり（受付停止）") for n in notes), notes
    assert "システムの障害の影響あり 2 件（予定は変更しない" in dock.status.text(), dock.status.text()
    assert "年末年始" in dock.model.item(0, SCHEDULE_COLUMNS.index("システム")).toolTip()
