"""「通報」 in QGIS: from the plugin menu, rules / geofences / log read and written in tasks, the clipboard and the file."""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402

RULES = "https://x/arcgis/rest/services/Alerts/FeatureServer/0"
FENCES = "https://x/arcgis/rest/services/Alerts/FeatureServer/1"
LOG = "https://x/arcgis/rest/services/Alerts/FeatureServer/2"


@pytest.fixture
def plugin(tmp_path, request):
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")

    iface = FakeIface()
    p = small_plugin(iface, Images, Observations, request=request)
    p.initGui()
    layer = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
    QgsProject.instance().addMapLayers([layer])
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    iface.canvas.setExtent(layer.extent())
    dock = p.api.observation_dock
    dock.show()
    yield p, iface, dock, tmp_path
    p.unload()
    # Its image gone with it: left in the project, a later test of this process (xdist) had a second d1.tif to step to.
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def test_alerts_from_rules_to_the_log_clipboard_and_file(plugin):
    p, iface, dock, tmp_path = plugin
    fake = FakeEsri()
    rules = fake.add_layer(RULES, FakeLayer({n: "esriFieldTypeString" for n in ("KIND", "ACTIVITIES", "MIN_CONFIDENCE", "GEOFENCE_NAME", "NOTE")}, ""))
    rules.add({"KIND": "船舶", "ACTIVITIES": "航行", "GEOFENCE_NAME": "東京湾", "NOTE": "湾内航行"})
    fences = fake.add_layer(FENCES, FakeLayer({"NAME": "esriFieldTypeString"}, "esriGeometryPolygon"))
    fences.add({"NAME": "東京湾"}, {"rings": [[[139.6, 35.5], [139.8, 35.5], [139.8, 35.7], [139.6, 35.7], [139.6, 35.5]]]})
    log = fake.add_layer(LOG, FakeLayer({"OBS_ID": "esriFieldTypeString", "REPORT_NAME": "esriFieldTypeString", "TEXT": "esriFieldTypeString",
                                         "REPORTED_AT": "esriFieldTypeDate", "REPORTED_BY": "esriFieldTypeString"}, ""))
    out = tmp_path / "out" / "alert_{now:%Y%m%d}.txt"
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"alertReports": {
        "default": "速報", "rules": RULES, "geofences": FENCES, "table": LOG,
        "formats": [
            {"name": "詳細", "delimiter": ","},
            {"name": "速報", "fields": ["objectName", "activity", "area", "rule"], "header": "【注目】{count}件", "footer": "以上",
             "newline": "lf", "file": {"path": str(out), "encoding": "cp932"}},
        ]}}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    book = dock.book
    offer(book, "船舶 > 支援船")
    book.add(139.7, 35.6, object="船A", kind="船舶 > 支援船", activity="航行")
    book.add(139.7, 35.6, object="船B", kind="船舶", activity="停泊")
    book.add(140.5, 35.6, object="船C", kind="船舶", activity="航行")
    # From the plugin menu: 観測記録 ▸ 通報文の作成…
    action = next(a for a in p.actions if a.objectName() == "SatObsAlert")
    action.trigger()
    dialog = dock._alerts
    assert dialog.isVisible() and dialog.tabs.currentIndex() == 0
    assert dialog.format_select.currentData() == "速報" and dialog.format_select.count() == 2
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("1 件を抽出"))
    assert dialog.lines_table.item(0, 1).text() == "船A|航行|東京湾|湾内航行"
    assert dialog.preview.toPlainText() == "【注目】1件\n船A|航行|東京湾|湾内航行\n以上\n"
    # Edited by hand, then sent: the log row, the clipboard and the file.
    # A dash cp932 cannot hold (—): ? in the cp932 file only, and said; the send still finishes.
    dialog.lines_table.item(0, 1).setText("船A|航行|東京湾|至急 — 北上")
    dialog.send()
    assert wait_for(lambda: "件を通報" in dialog.status.text())
    assert "cp932 で書き込み不可の文字を ? に置き換え" in dialog.status.text() and dialog.send_button.isEnabled()
    assert [r["attributes"]["TEXT"] for r in log.rows] == ["船A|航行|東京湾|至急 — 北上"]
    assert log.rows[0]["attributes"]["REPORT_NAME"] == "速報"
    assert QApplication.clipboard().text() == "【注目】1件\n船A|航行|東京湾|至急 — 北上\n以上\n"
    written = list((tmp_path / "out").glob("alert_*.txt"))
    assert len(written) == 1 and written[0].read_bytes().decode("cp932") == "【注目】1件\n船A|航行|東京湾|至急 ? 北上\n以上\n"
    assert dialog.lines_table.rowCount() == 0
    # Reported once: not picked again unless asked.
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("0 件を抽出"))
    dialog.again_check.setChecked(True)
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("1 件を抽出"))
    # Unticked: nothing to send.
    dialog.lines_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert dialog.chosen() == ([], [])
    # 通報記録の確認… : the log, copied and deleted (so the record can be reported again).
    next(a for a in p.actions if a.objectName() == "SatObsAlertLog").trigger()
    assert dialog.tabs.currentIndex() == 1
    dialog.read_log()
    assert wait_for(lambda: dialog.status.text() == "通報記録 1 件")
    assert dialog.log_table.item(0, 3).text() == "船A|航行|東京湾|至急 — 北上" and dialog.log_table.item(0, 1).text() == "速報"
    dialog.log_table.selectRow(0)
    dialog.copy_log()
    assert QApplication.clipboard().text() == "船A|航行|東京湾|至急 — 北上\r\n"
    dialog.remove_log(confirm=False)
    assert wait_for(lambda: dialog.status.text() == "通報記録 1 行を削除")
    assert log.rows == [] and dialog.log_table.rowCount() == 0


def test_without_settings_the_dialog_says_so(plugin):
    p, iface, dock, _ = plugin
    dialog = dock.open_alerts()
    assert "alertReports" in dialog.note.text()
    assert not dialog.pick_button.isEnabled() and not dialog.log_button.isEnabled()


def _setup(p, tmp_path, extra=None):
    fake = FakeEsri()
    rules = fake.add_layer(RULES, FakeLayer({n: "esriFieldTypeString" for n in ("KIND", "ACTIVITIES", "MIN_CONFIDENCE", "GEOFENCE_NAME", "NOTE")}, ""))
    rules.add({"KIND": "船舶", "ACTIVITIES": "航行", "NOTE": "航行中"})
    log = fake.add_layer(LOG, FakeLayer({"OBS_ID": "esriFieldTypeString", "REPORT_NAME": "esriFieldTypeString", "TEXT": "esriFieldTypeString",
                                         "MANUAL": "esriFieldTypeSmallInteger"}, ""))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"alertReports": {"rules": RULES, "table": LOG, **(extra or {}),
                                                   "formats": [{"name": "速報", "fields": ["objectName", "activity", "rule", "manual"]}]}}),
                      encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    return fake, log


def test_records_added_by_hand_whatever_the_conditions(plugin):
    p, iface, dock, tmp_path = plugin
    _, log = _setup(p, tmp_path, {"notifyOnSave": False})
    book = dock.book
    a = book.add(139.7, 35.6, object="船A", kind="船舶", activity="停泊")   # outside the conditions
    b = book.add(139.7, 35.6, object="船B", kind="船舶", activity="航行")   # inside
    # From the form of a record: 「通報」.
    dock.open_form(a.lon, a.lat, editing=a)
    # (「その他 ▾」 of the form.)
    assert dock.alert_button.isVisible() and dock.form_more_button.isVisibleTo(dock.form)
    dock.alert_button.trigger()
    dialog = dock._alerts
    assert wait_for(lambda: dialog.status.text().startswith("手動で 1 件を追加"))
    assert dialog.lines_table.item(0, 1).text() == "船A|停泊|手動|手動" and dialog.lines_table.item(0, 0).text().startswith("手動 ")
    # Edited by hand: picking by the conditions keeps the edit, and the row, above what the conditions find.
    dialog.lines_table.item(0, 1).setText("船A|停泊|手動|至急")
    dialog.pick()
    assert wait_for(lambda: "件を抽出" in dialog.status.text())
    assert [dialog.lines_table.item(r, 1).text() for r in range(2)] == ["船A|停泊|手動|至急", "船B|航行|航行中|"]
    # Unticked rows stay unticked when the list is made again.
    dialog.lines_table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    dialog.pick()
    assert wait_for(lambda: dialog.lines_table.rowCount() == 2 and dialog.status.text().count("抽出") == 1)
    assert dialog.lines_table.item(1, 0).checkState() == Qt.CheckState.Unchecked
    dialog.lines_table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    # Again from the table's chosen rows: one already listed is not added twice.
    dock.add_to_alerts([a, b])
    assert wait_for(lambda: dialog.status.text().startswith("追加する記録なし"))
    dialog.send()
    assert wait_for(lambda: "件を通報" in dialog.status.text())
    assert sorted((r["attributes"]["OBS_ID"] == a.id, r["attributes"]["MANUAL"]) for r in log.rows) == [(False, 0), (True, 1)]
    assert "船A|停泊|手動|至急" in [r["attributes"]["TEXT"] for r in log.rows]


def test_a_line_with_a_near_place_is_orange(plugin):
    """近傍 (`nearKm`, tsudo 2026-12-25): the text as for a place holding the record; the row orange, its distance in the tooltip, the ticked ones counted."""
    from mikage.ui.alert_dialog import NEAR_ROW

    p, iface, dock, tmp_path = plugin
    named = "https://x/arcgis/rest/services/Alerts/FeatureServer/3"
    port = {"source": "place", "placeKinds": "港", "empty": "-"}
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False, "namedAreas": named})
    layer = fake.add_layer(named, FakeLayer({"NAME": "esriFieldTypeString", "KIND": "esriFieldTypeString"}, "esriGeometryPolygon"))
    layer.add({"NAME": "川崎港", "KIND": "港"}, {"rings": [[[139.6, 35.5], [139.6, 35.7], [139.7, 35.7], [139.7, 35.5], [139.6, 35.5]]]})
    config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    config["alertReports"]["formats"] = [{"name": "近く", "fields": ["objectName", {**port, "nearKm": 5}]},
                                         {"name": "中だけ", "fields": ["objectName", port]}]
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    p.context.reload()
    book = dock.book
    for name, lon in (("船内", 139.65), ("船近", 139.72), ("船遠", 139.9)):
        book.add(lon, 35.6, object=name, kind="船舶", activity="航行")
    dialog = dock.open_alerts()
    dialog.pick()
    assert wait_for(lambda: "件を抽出" in dialog.status.text())
    table = dialog.lines_table

    def rows():
        return {table.item(r, 1).text(): (table.item(r, 0).text().split(" ")[0] == "近傍", table.item(r, 1).background().color().name() == NEAR_ROW)
                for r in range(table.rowCount())}

    assert rows() == {"船内|川崎港": (False, False), "船近|川崎港": (True, True), "船遠|-": (False, False)}
    near = next(r for r in range(3) if table.item(r, 1).text().startswith("船近"))
    assert "川崎港の東 1.8 km" in table.item(near, 1).toolTip() and table.item(near, 0).background().color().name() == NEAR_ROW
    assert not dialog.near_note.isHidden() and "1 件" in dialog.near_note.text()
    assert "近傍" not in dialog.preview.toPlainText()
    # Unticked: not going out, not counted; the row stays orange.
    table.item(near, 0).setCheckState(Qt.CheckState.Unchecked)
    assert dialog.near_note.isHidden()
    table.item(near, 0).setCheckState(Qt.CheckState.Checked)
    assert not dialog.near_note.isHidden()
    # A format without the limit: only the areas holding the records.
    dialog.format_select.setCurrentIndex(dialog.format_select.findData("中だけ"))
    assert rows() == {"船内|川崎港": (False, False), "船近|-": (False, False), "船遠|-": (False, False)} and dialog.near_note.isHidden()


def test_a_line_with_a_near_country_is_said_without_the_colour(plugin):
    """近傍の国 (`nearKm` of a country, tsudo 2026-12-28 「橙は地名だけ」): in the tooltip only, over the squares around the record too."""
    from mikage.ui.alert_dialog import NEAR_ROW

    p, iface, dock, tmp_path = plugin
    url = "https://x/arcgis/rest/services/Alerts/FeatureServer/4"
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False, "countries": url})
    layer = fake.add_layer(url, FakeLayer({"COUNTRY_CODE": "esriFieldTypeString", "COUNTRY_NAME": "esriFieldTypeString"}, "esriGeometryPolygon"))
    layer.add({"COUNTRY_CODE": "JP", "COUNTRY_NAME": "日本"}, {"rings": [[[139.2, 35.2], [139.2, 35.9], [139.95, 35.9], [139.95, 35.2], [139.2, 35.2]]]})
    config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    config["alertReports"]["formats"] = [{"name": "国", "fields": ["objectName", {"source": "country", "nearKm": 20, "empty": "-"}]}]
    config["alertReports"]["default"] = "国"
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    p.context.reload()
    records = [dock.book.add(lon, 35.6, object=name, kind="船舶", activity="停泊") for name, lon in (("陸", 139.9), ("沖", 140.05), ("遠", 140.5))]
    dialog = dock.add_to_alerts(records)
    assert wait_for(lambda: dialog.status.text().startswith("手動で 3 件を追加"))
    table = dialog.lines_table
    rows = {table.item(r, 1).text(): r for r in range(table.rowCount())}
    # 140.05 is in the next square of the cache (140°E) and 9 km off the land.
    assert set(rows) == {"陸|JP", "沖|JP", "遠|-"}
    said = {k: "近傍の国: 日本の東 9.1 km" in table.item(r, 1).toolTip() for k, r in rows.items()}
    assert said == {"陸|JP": False, "沖|JP": True, "遠|-": False}
    r = rows["沖|JP"]
    assert "近傍" not in table.item(r, 0).text() and table.item(r, 1).background().color().name() != NEAR_ROW and dialog.near_note.isHidden()


def test_rows_taken_off_the_list_before_sending(plugin):
    p, iface, dock, tmp_path = plugin
    _, log = _setup(p, tmp_path, {"notifyOnSave": False})
    book = dock.book
    a = book.add(139.7, 35.6, object="船A", kind="船舶", activity="停泊")   # outside the conditions
    book.add(139.7, 35.6, object="船B", kind="船舶", activity="航行")       # inside
    book.add(139.7, 35.6, object="船C", kind="船舶", activity="航行")       # inside
    dialog = dock.add_to_alerts([a])
    assert wait_for(lambda: dialog.status.text().startswith("手動で 1 件を追加"))
    dialog.pick()
    assert wait_for(lambda: "件を抽出" in dialog.status.text())
    table = dialog.lines_table

    def names():
        return [table.item(r, 1).text().split("|")[0] for r in range(table.rowCount())]

    def row_of(name):
        return names().index(name)

    assert names()[0] == "船A" and sorted(names()[1:]) == ["船B", "船C"]
    # Nothing chosen: the button is off (and says so when called).
    assert not dialog.drop_button.isEnabled()
    dialog.drop_rows()
    assert dialog.status.text().startswith("一覧から削除する行なし")
    # The rows left keep their edits and ticks.
    table.item(row_of("船C"), 1).setText("船C|至急")
    table.item(row_of("船C"), 0).setCheckState(Qt.CheckState.Unchecked)
    table.selectRow(row_of("船A"))
    assert dialog.drop_button.isEnabled()
    dialog.drop_button.click()
    assert dialog.status.text() == "1 件を一覧から削除（通報の表はそのまま）"
    assert sorted(names()) == ["船B", "船C"] and not dialog.drop_button.isEnabled()
    c = row_of("船C")
    assert table.item(c, 1).text() == "船C|至急" and table.item(c, 0).checkState() == Qt.CheckState.Unchecked
    assert "船A" not in dialog.preview.toPlainText() and "船C|至急" not in dialog.preview.toPlainText()
    # Picking again: the record added by hand stays out, the edit and the tick stay.
    dialog.pick()
    assert wait_for(lambda: "件を抽出" in dialog.status.text())
    assert sorted(names()) == ["船B", "船C"] and table.item(row_of("船C"), 1).text() == "船C|至急"
    # Several rows at once; those meeting the conditions come back with the next 抽出 (as they were made).
    model = table.selectionModel()
    for r in range(table.rowCount()):
        model.select(table.model().index(r, 1), model.SelectionFlag.Select | model.SelectionFlag.Rows)
    dialog.drop_button.click()
    assert dialog.status.text().startswith("2 件を一覧から削除") and table.rowCount() == 0 and dialog.items == []
    dialog.pick()
    assert wait_for(lambda: "件を抽出" in dialog.status.text())
    assert sorted(table.item(r, 1).text() for r in range(2)) == ["船B|航行|航行中|", "船C|航行|航行中|"]
    assert all(table.item(r, 0).checkState() == Qt.CheckState.Checked for r in range(2))
    # Nothing was written to the log table.
    assert log.rows == []


def test_a_saved_record_meeting_the_conditions_is_said_in_the_message_bar(plugin):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("船C")
    dock.kind_input.setText("船舶")
    dock.activity_input.setText("停泊")
    dock.submit()
    APP.processEvents()
    # Not notable: nothing said.
    assert not wait_for(lambda: dock._alert_widget is not None, 800)
    dock.map_clicked(139.71, 35.61, None)
    dock.object_input.setText("船D")
    dock.kind_input.setText("船舶")
    dock.activity_input.setText("航行")
    dock.submit()
    assert wait_for(lambda: dock._alert_widget is not None)
    assert "船舶(船D)・航行" in dock._alert_widget.text()
    # The next notable save joins the notice shown (one notice, both records).
    first = dock._alert_widget
    dock.map_clicked(139.72, 35.62, None)
    dock.object_input.setText("船E")
    dock.kind_input.setText("船舶")
    dock.activity_input.setText("航行")
    dock.submit()
    assert wait_for(lambda: dock._alert_widget is not first)
    assert "船舶(船D)・航行、船舶(船E)・航行" in dock._alert_widget.text()
    assert [w for w in iface.messageBar().items() if w.title() == "注目の記録"] == [dock._alert_widget]
    from qgis.PyQt.QtWidgets import QPushButton
    button = next(b for b in dock._alert_widget.findChildren(QPushButton) if b.text() == "通報文を作成")
    button.click()
    dialog = dock._alerts
    assert dialog.isVisible() and dialog.lines_table.rowCount() == 2
    assert {dialog.lines_table.item(r, 1).text().split("|")[0] for r in range(2)} == {"船D", "船E"}


def test_reported_records_are_highlighted_in_the_table_and_on_the_map(plugin):
    from mikage.ui.obs_dock.common import REPORTED_ROW

    p, iface, dock, tmp_path = plugin
    _, log = _setup(p, tmp_path, {"notifyOnSave": False})
    book = dock.book
    a = book.add(139.7, 35.6, object="船A", kind="船舶", activity="停泊")
    b = book.add(139.7, 35.6, object="船B", kind="船舶", activity="航行")
    log.add({"OBS_ID": b.id, "REPORT_NAME": "速報", "TEXT": "船B"})   # reported before (by someone else)
    dock.reload()
    assert wait_for(lambda: dock.reported == {b.id})

    def colored() -> dict:
        return {dock.table.item(r, 0).text(): dock.table.item(r, 0).background().color().name() == REPORTED_ROW
                for r in range(dock.table.rowCount())}

    def halos() -> dict:
        return {m.key: m.reported for m in dock.scene().marks if m.role == "obs"}

    assert colored() == {"船A": False, "船B": True}
    assert halos() == {a.id: False, b.id: True}
    assert "通報済み" in dock.table.item(1, 0).toolTip()
    # Reported from 「通報」: highlighted at once.
    dialog = dock.add_to_alerts([a])
    assert wait_for(lambda: dialog.lines_table.rowCount() == 1)
    dialog.send()
    assert wait_for(lambda: "件を通報" in dialog.status.text())
    assert dock.reported == {a.id, b.id} and colored() == {"船A": True, "船B": True}
    # Its log row deleted: not highlighted any more.
    dialog.tabs.setCurrentIndex(1)
    dialog.read_log()
    assert wait_for(lambda: dialog.status.text() == "通報記録 2 件")
    row = next(r for r, x in enumerate(dialog._shown_log()) if x.obs_id == a.id)
    dialog.log_table.selectRow(row)
    dialog.remove_log(confirm=False)
    assert wait_for(lambda: dock.reported == {b.id})
    assert colored() == {"船A": False, "船B": True}


def test_notices_tab_lists_the_log_and_polls_only_while_shown(plugin):
    import time as _time

    p, iface, dock, tmp_path = plugin
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False, "live": {"seconds": 5, "days": 3}})
    log.types["REPORTED_AT"] = "esriFieldTypeDate"
    log.types["REPORTED_BY"] = "esriFieldTypeString"
    now = int(_time.time() * 1000)
    book = dock.book
    a = book.add(139.7, 35.6, object="船A", kind="船舶", activity="停泊")
    log.add({"OBS_ID": a.id, "REPORT_NAME": "速報", "TEXT": "船A|停泊", "REPORTED_AT": now - 60_000, "REPORTED_BY": "佐藤"})
    log.add({"OBS_ID": "old", "REPORT_NAME": "速報", "TEXT": "古い", "REPORTED_AT": now - 5 * 86_400_000})
    notices = p.docks["SatObsNotices"]
    feed = notices.alerts
    p.context.configChanged.emit()
    notices.show()
    assert wait_for(lambda: feed.table.rowCount() == 1)
    assert feed.table.item(0, 3).text() == "船A|停泊" and feed.table.item(0, 2).text() == "佐藤"
    # The interval, twice as long while the list is not looked at (another tab, QGIS not in front: as offscreen here).
    assert feed.active and feed.timer.isActive() and feed.timer.interval() == (5000 if feed.watched() else 10000)
    feed.watched = lambda: True
    feed._next()
    assert feed.timer.interval() == 5000
    feed.watched = lambda: False
    feed._next()
    assert feed.timer.interval() == 10000
    # Looked at again long enough after the last poll: polled at once.
    feed._polled_at -= 6
    polled = len(fake.asked)
    feed.looked_at()
    assert wait_for(lambda: len(fake.asked) > polled and not feed._polling)
    # A report by someone else comes in: counted on the tab, highlighted in 観測記録.
    b = book.add(139.7, 35.6, object="船B", kind="船舶", activity="航行")
    log.add({"OBS_ID": b.id, "REPORT_NAME": "速報", "TEXT": "船B|航行", "REPORTED_AT": now, "REPORTED_BY": "佐藤"})
    asked = len(fake.asked)
    feed.poll(force=True)
    assert wait_for(lambda: feed.table.rowCount() == 2)
    assert feed.table.item(0, 3).text() == "船B|航行" and feed.table.item(0, 0).font().bold()
    assert notices.tabs.tabText(notices.alerts_tab) == "通報（1）"
    assert wait_for(lambda: b.id in dock.reported)
    # Only the ids and the new row were asked for.
    queries = [f for u, f in fake.asked[asked:] if u.startswith(LOG)]
    assert [("returnIdsOnly" in f, "objectIds" in f) for f in queries] == [(True, False), (False, True)]
    notices.tabs.setCurrentIndex(notices.alerts_tab)
    assert notices.tabs.tabText(notices.alerts_tab) == "通報" and not feed.table.item(0, 0).font().bold()
    # A row deleted elsewhere goes from the list (and from the highlight).
    dock.reported = {a.id, b.id}
    log.rows = [r for r in log.rows if r["attributes"]["OBS_ID"] != b.id]
    feed.poll(force=True)
    assert wait_for(lambda: feed.table.rowCount() == 1)
    assert wait_for(lambda: dock.reported == {a.id, "old"})  # read again: the whole log
    # Hidden: no polling until shown again.
    notices.hide()
    assert not feed.active and not feed.timer.isActive()
    feed.poll()
    assert not feed._polling
    notices.show()
    assert feed.active


def test_the_settings_read_again_while_the_log_is_polled_read_it_again_at_once(plugin):
    import threading
    import time as _time

    p, iface, dock, tmp_path = plugin
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False, "live": {"seconds": 60, "days": 3}})
    log.types["REPORTED_AT"] = "esriFieldTypeDate"
    a = dock.book.add(139.7, 35.6, object="船A", kind="船舶", activity="停泊")
    log.add({"OBS_ID": a.id, "REPORT_NAME": "速報", "TEXT": "船A|停泊", "REPORTED_AT": int(_time.time() * 1000) - 60_000})
    notices = p.docks["SatObsNotices"]
    feed = notices.alerts
    p.context.configChanged.emit()
    notices.show()
    assert wait_for(lambda: feed.table.rowCount() == 1)
    hold = threading.Event()
    answer = fake.answer

    def slow(url, form):
        if url.startswith(LOG):
            hold.wait(10)
        return answer(url, form)

    fake.answer = slow
    feed.poll(force=True)
    assert feed._polling
    # The settings read again meanwhile: the list starts over, and is read again once that poll is over
    # (not a minute later: the interval).
    p.context.configChanged.emit()
    assert feed.table.rowCount() == 0
    hold.set()
    assert wait_for(lambda: feed.table.rowCount() == 1 and not feed._polling)


def test_notices_tab_without_the_log_table_says_so(plugin):
    p, iface, dock, tmp_path = plugin
    notices = p.docks["SatObsNotices"]
    notices.show()
    assert "alertReports.table" in notices.alerts.status.text()
    assert not notices.alerts.timer.isActive()


def test_place_names_from_the_smallest_named_area(plugin):
    """namedAreas: the smallest area holding a record is its place, in 抽出 and when added by hand."""
    from mikage.core.obs.alerts import forget_named_areas

    p, iface, dock, tmp_path = plugin
    forget_named_areas()
    fake = FakeEsri()
    places = fake.add_layer("https://x/arcgis/rest/services/Alerts/FeatureServer/3",
                            FakeLayer({"NAME": "esriFieldTypeString", "KIND": "esriFieldTypeString"}, "esriGeometryPolygon"))
    places.add({"NAME": "東京湾", "KIND": "海域"}, {"rings": [[[139.5, 35.0], [140.1, 35.0], [140.1, 35.7], [139.5, 35.7], [139.5, 35.0]]]})
    places.add({"NAME": "横須賀港", "KIND": "港"}, {"rings": [[[139.65, 35.25], [139.75, 35.25], [139.75, 35.35], [139.65, 35.35], [139.65, 35.25]]]})
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"alertReports": {
        "namedAreas": "https://x/arcgis/rest/services/Alerts/FeatureServer/3", "notifyOnSave": False,
        "formats": [{"name": "速報", "fields": ["objectName", {"source": "place", "empty": "地名なし"}, {"source": "placeKind", "omitEmpty": True}]}],
    }}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    book = dock.book
    book.add(139.7, 35.3, object="船A", kind="船舶", activity="航行")
    book.add(139.9, 35.5, object="船B", kind="船舶", activity="航行")
    c = book.add(141.0, 35.5, object="船C", kind="船舶", activity="航行")
    dialog = dock.open_alerts()
    assert "Esri" not in dialog.note.text() and "地名" in dialog.pick_button.toolTip()
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("3 件を抽出"))
    lines = sorted(dialog.lines_table.item(r, 1).text() for r in range(dialog.lines_table.rowCount()))
    assert lines == ["船A|横須賀港|港", "船B|東京湾|海域", "船C|地名なし"]
    dialog.items = []
    dialog.add_records([c])
    assert wait_for(lambda: "手動で 1 件を追加" in dialog.status.text())
    assert dialog.lines_table.item(0, 1).text() == "船C|地名なし"


def test_country_english_names_and_the_coordinates_when_no_place(plugin):
    """countries + fallback + several values in one + .en: in 抽出, when added by hand, and on save."""
    from mikage.core.obs.alerts import forget_named_areas

    p, iface, dock, tmp_path = plugin
    forget_named_areas()
    fake = FakeEsri()
    places = fake.add_layer("https://x/arcgis/rest/services/Alerts/FeatureServer/3",
                            FakeLayer({"NAME": "esriFieldTypeString", "NAME_EN": "esriFieldTypeString"}, "esriGeometryPolygon"))
    places.add({"NAME": "横須賀港", "NAME_EN": "Yokosuka Port"}, {"rings": [[[139.65, 35.25], [139.75, 35.25], [139.75, 35.35], [139.65, 35.35], [139.65, 35.25]]]})
    countries = fake.add_layer("https://x/arcgis/rest/services/Alerts/FeatureServer/4",
                               FakeLayer({"COUNTRY_CODE": "esriFieldTypeString", "COUNTRY_NAME": "esriFieldTypeString"}, "esriGeometryPolygon"))
    countries.add({"COUNTRY_CODE": "JPN", "COUNTRY_NAME": "日本"}, {"rings": [[[129.0, 30.0], [146.0, 30.0], [146.0, 46.0], [129.0, 46.0], [129.0, 30.0]]]})
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"alertReports": {
        "namedAreas": "https://x/arcgis/rest/services/Alerts/FeatureServer/3",
        "countries": "https://x/arcgis/rest/services/Alerts/FeatureServer/4", "notifyOnSave": False,
        "formats": [{"name": "EN", "fields": [
            "objectName", "confidence.en", {"source": "country", "empty": "--"},
            {"source": "place.en", "fallback": {"source": ["lat", "lon"], "format": "{dd}{mm}{ss}{h}"}}]}],
    }}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    book = dock.book
    book.add(139.7, 35.3, object="船A", kind="船舶", activity="航行", confidence="確定")
    book.add(139.9, 35.5, object="船B", kind="船舶", activity="航行", confidence="推定")
    c = book.add(150.25, 35.5, object="船C", kind="船舶", activity="航行", confidence="確定")
    dialog = dock.open_alerts()
    assert "Esri" not in dialog.note.text() and "国" in dialog.pick_button.toolTip()
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("3 件を抽出"))
    lines = sorted(dialog.lines_table.item(r, 1).text() for r in range(dialog.lines_table.rowCount()))
    assert lines == ["船A|Confirmed|JPN|Yokosuka Port", "船B|Probable|JPN|353000N 1395400E", "船C|Confirmed|--|353000N 1501500E"]
    layers = ("https://x/arcgis/rest/services/Alerts/FeatureServer/3/query", "https://x/arcgis/rest/services/Alerts/FeatureServer/4/query")
    asked = [form for url, form in fake.asked if url in layers]
    assert asked and all("geometry" in form or "objectIds" in form for form in asked)  # never the whole layer
    # 抽出 again: the places and countries from the cache (the squares' ids asked again, no polygon read again).
    n = len(fake.asked)
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("3 件を抽出"))
    assert not [form for url, form in fake.asked[n:] if url in layers and "objectIds" in form]
    assert sorted(dialog.lines_table.item(r, 1).text() for r in range(dialog.lines_table.rowCount())) == lines
    dialog.items = []
    dialog.add_records([c])
    assert wait_for(lambda: "手動で 1 件を追加" in dialog.status.text())
    assert dialog.lines_table.item(0, 1).text() == "船C|Confirmed|--|353000N 1501500E"


def test_pick_tells_attributes_the_layers_do_not_have(plugin):
    """抽出 reads the layers' attribute names: `country.ISO_A3` and `place.en` they lack are said (written empty), in the dialog and the message bar."""
    from mikage.core.obs.alerts import forget_named_areas

    p, iface, dock, tmp_path = plugin
    forget_named_areas()
    fake = FakeEsri()
    places = fake.add_layer("https://x/arcgis/rest/services/Alerts/FeatureServer/3",
                            FakeLayer({"NAME": "esriFieldTypeString", "PREF": "esriFieldTypeString"}, "esriGeometryPolygon"))
    places.add({"NAME": "横須賀港", "PREF": "神奈川県"}, {"rings": [[[139.65, 35.25], [139.75, 35.25], [139.75, 35.35], [139.65, 35.35], [139.65, 35.25]]]})
    countries = fake.add_layer("https://x/arcgis/rest/services/Alerts/FeatureServer/4",
                               FakeLayer({"COUNTRY_CODE": "esriFieldTypeString", "COUNTRY_NAME": "esriFieldTypeString"}, "esriGeometryPolygon"))
    countries.add({"COUNTRY_CODE": "JPN", "COUNTRY_NAME": "日本"}, {"rings": [[[129.0, 30.0], [146.0, 30.0], [146.0, 46.0], [129.0, 46.0], [129.0, 30.0]]]})
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"alertReports": {
        "namedAreas": "https://x/arcgis/rest/services/Alerts/FeatureServer/3",
        "countries": "https://x/arcgis/rest/services/Alerts/FeatureServer/4", "notifyOnSave": False,
        "formats": [{"name": "EN", "fields": ["objectName", "country.code", "country.ISO_A3", "place.pref", "place.en"]}],
    }}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    dock.book.add(139.7, 35.3, object="船A", kind="船舶", activity="航行", confidence="確定")
    dialog = dock.open_alerts()
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("1 件を抽出"))
    assert dialog.lines_table.item(0, 1).text() == "船A|JPN||神奈川県|"
    status = dialog.status.text()
    assert "フォーマットの属性に注意" in status and "country.ISO_A3 は alertReports.countries（国）に属性「ISO_A3」がないので空" in status
    assert "place.en は alertReports.namedAreas（地名）に nameEn の属性「NAME_EN」がないので空" in status and "place.pref" not in status
    assert any(w.title() == "通報" and "ISO_A3" in w.text() for w in iface.messageBar().items())
    # The layer given the attributes: nothing more to say.
    countries.types["ISO_A3"] = "esriFieldTypeString"
    places.types["NAME_EN"] = "esriFieldTypeString"
    dialog.pick()
    assert wait_for(lambda: dialog.status.text() == "1 件を抽出")


def test_other_peoples_text_is_never_read_as_html(plugin):
    """
    Security re-check 2026-11-09: a report's text, a name or a server's message
    with markup (an image on a share makes Windows sign in to that host) is
    shown as it is: escaped in tooltips and the message bar, plain in labels.
    """
    import time as _time

    from mikage.ui.docks import plain_label
    from qgis.PyQt.QtWidgets import QLabel

    p, iface, dock, tmp_path = plugin
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False, "live": {"seconds": 5, "days": 3}})
    log.types["REPORTED_AT"] = "esriFieldTypeDate"
    trap = '<img src="file://evil.example/share/x.png">至急'
    log.add({"OBS_ID": "x", "REPORT_NAME": "速報", "TEXT": trap, "REPORTED_AT": int(_time.time() * 1000)})
    notices = p.docks["SatObsNotices"]
    feed = notices.alerts
    p.context.configChanged.emit()
    notices.show()
    assert wait_for(lambda: feed.table.rowCount() == 1)
    tip = feed.table.item(0, 3).toolTip()
    assert "<img" not in tip and "&lt;img" in tip
    assert feed.status.textFormat() == Qt.TextFormat.PlainText
    assert dock.status.textFormat() == Qt.TextFormat.PlainText
    assert dock.assignment_bar.label.textFormat() == Qt.TextFormat.PlainText
    assert plain_label(QLabel()).textFormat() == Qt.TextFormat.PlainText
    # A record of the log not found: its id (someone else's text) goes to the message bar escaped.
    iface.bar.clearWidgets()
    feed.open_record(trap)
    texts = [w.text() for w in iface.bar.items()]
    assert any("&lt;img" in t for t in texts) and not any("<img" in t for t in texts)


def test_notices_tab_makes_a_mail_of_the_rows(plugin, monkeypatch):
    import time as _time
    from urllib.parse import parse_qs, unquote, urlsplit

    from mikage.core import audit
    from mikage.ui import alert_feed

    p, iface, dock, tmp_path = plugin
    opened = []
    monkeypatch.setattr(alert_feed.QDesktopServices, "openUrl", lambda url: opened.append(url.toString(url.FullyEncoded)) or True)
    recorded = []
    monkeypatch.setattr(audit, "record", lambda kind, action, target="", **kw: recorded.append((kind, action, target, kw)))
    notices = p.docks["SatObsNotices"]
    feed = notices.alerts
    # Without alertReports.mail: no button.
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False, "live": False})
    assert feed.mail_button.isHidden()
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False, "live": False,
                                     "mail": {"to": ["a@x.jp", "b@x.jp"], "subject": "【通報】{now:%Y/%m/%d} {count}件 {first:%H:%M}", "footer": "以上"}})
    assert not feed.mail_button.isHidden()
    log.types["REPORTED_AT"] = "esriFieldTypeDate"
    now = int(_time.time() * 1000)
    log.add({"OBS_ID": "a", "REPORT_NAME": "速報", "TEXT": "船A|停泊", "REPORTED_AT": now - 60_000})
    log.add({"OBS_ID": "b", "REPORT_NAME": "速報", "TEXT": "船B|航行", "REPORTED_AT": now})
    long_text = "船C|航行|" + "備考" * 40
    log.add({"OBS_ID": "c", "REPORT_NAME": "速報", "TEXT": long_text, "REPORTED_AT": now})
    p.context.configChanged.emit()
    notices.show()
    assert wait_for(lambda: feed.table.rowCount() == 3)
    # Nothing selected: all the rows, as reported (the oldest first).
    feed.mail_button.click()
    to, fields = unquote(urlsplit(opened[-1]).path), {k: v[0] for k, v in parse_qs(urlsplit(opened[-1]).query).items()}
    assert to == "a@x.jp,b@x.jp"
    assert fields["subject"].startswith("【通報】") and fields["subject"].split()[1] == "3件"
    assert fields["body"] == f"船A|停泊\r\n船B|航行\r\n{long_text}\r\n以上"
    assert "3 件のメールを作成" in feed.status.text()
    kind, action, target, kw = recorded[-1]
    assert (kind, action, target, kw["count"], kw["result"]) == ("mail", "alert-feed", "a@x.jp, b@x.jp", 3, "ok")
    # The rows selected only.
    feed.table.selectRow(0)
    feed.mail_button.click()
    assert parse_qs(urlsplit(opened[-1]).query)["body"] == [f"{long_text}\r\n以上"]
    # Too long: some rows in the mail, the whole text on the clipboard, said in the message bar.
    feed.table.clearSelection()
    s = p.context.config.alert_reports
    s.mail.max_length = 700
    QApplication.clipboard().clear()
    feed.mail_button.click()
    body = parse_qs(urlsplit(opened[-1]).query)["body"][0]
    assert len(opened[-1]) <= 700 and body == "船A|停泊\r\n船B|航行\r\n（ほか 1 件省略。全文はクリップボードから貼り付け）\r\n以上"
    assert QApplication.clipboard().text() == f"船A|停泊\r\n船B|航行\r\n{long_text}\r\n以上"
    assert "3 件のうち 2 件だけ" in iface.bar.currentItem().text()
    # The mail program not opened: the text on the clipboard, a warning.
    s.mail.max_length = 2000
    monkeypatch.setattr(alert_feed.QDesktopServices, "openUrl", lambda url: False)
    QApplication.clipboard().clear()
    feed.mail_button.click()
    assert QApplication.clipboard().text().startswith("船A|停泊")
    assert "起動に失敗" in feed.status.text() and recorded[-1][3]["result"] == "error"
    assert "起動に失敗" in iface.bar.currentItem().text()


def _put_out(dock, record):
    dialog = dock.add_to_alerts([record])
    assert wait_for(lambda: dialog.lines_table.rowCount() == 1)
    return dialog


def test_an_alert_is_put_out_at_once_and_logged_behind_again_when_it_failed(plugin):
    """A slow server (tsudo 2026-11-28): the clipboard first; the log table behind; 「記録し直す」 when that failed."""
    p, iface, dock, tmp_path = plugin
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False})
    b = dock.book.add(139.7, 35.6, object="船B", kind="船舶", activity="航行")
    dialog = _put_out(dock, b)
    QApplication.clipboard().setText("")
    fake.fail_next = {"error": {"code": 500, "message": "busy"}}
    dialog.send()
    # Out at once, before the server answers; off the list.
    assert QApplication.clipboard().text().startswith("船B|航行") and dialog.lines_table.rowCount() == 0
    assert "通報の表へ記録中" in dialog.status.text()
    assert wait_for(lambda: dialog.relog_button.isVisibleTo(dialog))
    assert "出力済み。通報の表への記録に失敗" in dialog.status.text() and b.id not in dock.reported and not log.rows
    assert any("再記録" in w.text() for w in iface.bar.items())
    dialog.log_again()
    assert wait_for(lambda: "件を通報" in dialog.status.text())
    assert [r["attributes"]["OBS_ID"] for r in log.rows] == [b.id] and b.id in dock.reported
    assert not dialog.relog_button.isVisibleTo(dialog)


def test_an_alert_put_out_and_not_logged_yet_is_not_picked_again(plugin):
    """
    Its log write failed: the server does not know it is 通報済み, so 抽出 and 「通報に追加」 take it as 通報済み
    from the dialog (not put out twice); 「通報済みも含める」 lists it all the same.
    """
    p, iface, dock, tmp_path = plugin
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False})
    b = dock.book.add(139.7, 35.6, object="船B", kind="船舶", activity="航行")
    dialog = dock.add_to_alerts([])
    dialog.pick()
    assert wait_for(lambda: dialog.lines_table.rowCount() == 1)
    fake.fail_next = {"error": {"code": 500, "message": "busy"}}
    dialog.send()
    assert wait_for(lambda: dialog.relog_button.isVisibleTo(dialog))
    dialog.pick()
    assert wait_for(lambda: "0 件を抽出" in dialog.status.text())
    assert dialog.lines_table.rowCount() == 0
    dialog.add_records([b])
    assert wait_for(lambda: "手動で 1 件を追加（うち通報済み 1 件）" in dialog.status.text())
    dialog.items = []
    dialog.again_check.setChecked(True)
    dialog.pick()
    assert wait_for(lambda: dialog.lines_table.rowCount() == 1)


def test_an_alert_logged_again_after_a_lost_answer_is_not_logged_twice(plugin):
    p, iface, dock, tmp_path = plugin
    fake, log = _setup(p, tmp_path, {"notifyOnSave": False})
    log.types["BATCH_ID"] = "esriFieldTypeString"
    b = dock.book.add(139.7, 35.6, object="船B", kind="船舶", activity="航行")
    c = dock.book.add(139.7, 35.6, object="船C", kind="船舶", activity="航行")
    dialog = dock.add_to_alerts([b, c])
    assert wait_for(lambda: dialog.lines_table.rowCount() == 2)
    answer, lost = fake.answer, []

    def losing(url, form):
        out = answer(url, form)
        if url == f"{LOG}/applyEdits" and not lost:
            # The rows went in; the answer did not come back.
            lost.append(url)
            return {"error": {"code": 504, "message": "Gateway Timeout"}}
        return out

    fake.answer = losing
    dialog.send()
    assert wait_for(lambda: dialog.relog_button.isVisibleTo(dialog))
    assert len(log.rows) == 2
    dialog.log_again()
    assert wait_for(lambda: "件を通報" in dialog.status.text())
    assert sorted(r["attributes"]["OBS_ID"] for r in log.rows) == sorted([b.id, c.id])
    assert len({r["attributes"]["BATCH_ID"] for r in log.rows}) == 1 and dock.reported >= {b.id, c.id}


def test_the_sensor_kind_from_the_satellite_catalog_and_the_image_catalog(plugin):
    """
    sensorKind・satellite.<key> (2026-12-02): the record's 衛星名 through the alias table to the satellite catalog, else
    the image catalog's sensor of its image; in 抽出 and when added by hand, said in the line's tip.
    """
    from dataclasses import replace

    from mikage.core.obs.api import forget_satellite_rows

    p, iface, dock, tmp_path = plugin
    forget_satellite_rows()
    fake = FakeEsri()
    sats_url = "https://x/arcgis/rest/services/Satellites/FeatureServer/0"
    aliases_url = "https://x/arcgis/rest/services/Satellites/FeatureServer/2"
    images_url = "https://x/arcgis/rest/services/Images/FeatureServer/0"
    sats = fake.add_layer(sats_url, FakeLayer({n: "esriFieldTypeString" for n in ("SAT_NAME", "SERIES", "SENSOR_TYPE", "TLE")}, ""))
    tle = ("1 90001U 26901A   26280.50000000  .00000100  00000-0  40000-4 0  9990\n"
           "2 90001  98.5700 350.5000 0001100  90.0000 270.0000 14.30820000    13")
    sats.add({"SAT_NAME": "WorldView-3", "SENSOR_TYPE": "光学", "TLE": tle})
    sats.add({"SAT_NAME": "ICEYE-X2", "SERIES": "ICEYE", "SENSOR_TYPE": "SAR", "TLE": tle})
    aliases = fake.add_layer(aliases_url, FakeLayer({"SAT_NAME": "esriFieldTypeString", "ALIAS": "esriFieldTypeString"}, ""))
    aliases.add({"SAT_NAME": "WorldView-3", "ALIAS": "WV03"})
    images = fake.add_layer(images_url, FakeLayer({"IMAGE_ID": "esriFieldTypeString", "SENSOR": "esriFieldTypeString"}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "satelliteCatalogs": [{"label": "衛星", "url": sats_url, "fields": {"name": "SAT_NAME", "series": "SERIES", "kind": "SENSOR_TYPE", "tle": "TLE"}}],
        "satelliteAliases": {"url": aliases_url, "fields": {"satellite": "SAT_NAME", "alias": "ALIAS"}},
        "imageCatalogs": [{"label": "衛星画像", "url": images_url, "imageFiles": False, "fields": {"id": "IMAGE_ID", "sensor": "SENSOR"}}],
        "alertReports": {"notifyOnSave": False, "formats": [
            {"name": "速報", "fields": ["objectName", "satellite", {"source": "sensorKind", "empty": "不明"}, "sensorKind.en", "satellite.name"]}]},
    }), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    a = dock.book.add(139.7, 35.6, object="船A", kind="船舶", activity="航行")
    assert a is not None and not a.satellite
    images.add({"IMAGE_ID": a.image_id, "SENSOR": "WV03"})
    dialog = dock.open_alerts()
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("1 件を抽出"))
    # No 衛星名 on the record: the image catalog's WV03, WorldView-3 by the alias table, 光学 by the satellite catalog.
    assert dialog.lines_table.item(0, 1).text() == "船A|WV03|光学|Optical|WorldView-3"
    assert "センサー: 光学（WV03・画像カタログ）" in dialog.lines_table.item(0, 1).toolTip()
    dialog.items = []
    dialog.add_records([replace(a, id="other", satellite="ICEYE-X27")])
    assert wait_for(lambda: "手動で 1 件を追加" in dialog.status.text())
    # Its own 衛星名: of the series ICEYE in the satellite catalog.
    assert dialog.lines_table.item(0, 1).text() == "船A|ICEYE-X27|SAR|SAR|ICEYE-X2"
    assert "センサー: SAR（ICEYE-X27）" in dialog.lines_table.item(0, 1).toolTip()
    forget_satellite_rows()
