"""
The observations dock in QGIS (the viewer's observations.spec.ts): images
opened as raster layers in time order, records made by a click and by two
points, carried over, marked gone, dragged, deleted and brought back,
checked areas, CSV, layers and the report — on the local GeoPackage and on a
fake Esri store (answered in tasks).
"""
import calendar
import json
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsCoordinateReferenceSystem, QgsMapLayerType, QgsProject, QgsRasterLayer, QgsRectangle, QgsSettings, QgsVectorLayerTemporalProperties  # noqa: E402
from qgis.gui import QgsMapToolPan  # noqa: E402
from qgis.PyQt.QtCore import QDateTime, QItemSelectionModel, QPoint, Qt  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QDockWidget, QFormLayout, QFrame, QLabel, QPushButton, QToolButton  # noqa: E402

from mikage.core.esri import EsriClient, EsriError  # noqa: E402
from mikage.core.obs.flows import living  # noqa: E402
from mikage.core.obs.taxonomy import Taxon  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.prefs import observations as obs_prefs  # noqa: E402
from mikage.qgis_io.closing import delete_later  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID, image_layer, observed_image  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.ui.obs_report_dialog import ReportDialog  # noqa: E402
from mikage.ui.row_buttons import RowButtons  # noqa: E402

URL = "https://example.com/arcgis/rest/services/Obs/FeatureServer/0"
URL2 = "https://example.com/arcgis/rest/services/Obs2/FeatureServer/0"
FIELDS = ["OBS_ID", "IMAGE_ID", "IMAGE_NAME", "IMAGE_TIME", "OBJECT_ID", "OBJECT_NAME", "KIND", "ACTIVITY", "PRESENT", "NOTE",
          "LENGTH_M", "HEADING", "CONFIDENCE", "OBSERVER", "UPDATED_BY", "CREATED_AT", "UPDATED_AT", "DELETED_AT"]
TYPES = {"IMAGE_TIME": "esriFieldTypeDate", "CREATED_AT": "esriFieldTypeDate", "UPDATED_AT": "esriFieldTypeDate",
         "DELETED_AT": "esriFieldTypeDate", "PRESENT": "esriFieldTypeSmallInteger", "LENGTH_M": "esriFieldTypeDouble", "HEADING": "esriFieldTypeDouble"}


def ms(day: int, hour: int = 1) -> int:
    return int(datetime(2026, 10, day, hour, tzinfo=timezone.utc).timestamp() * 1000)


def geotiff(path, when: str = "", name_only: bool = False, west: float = 139.6):
    """A small GeoTIFF over Tokyo Bay (139.6–139.8, 35.5–35.7; `west` its west edge), its acquisition time in the GDAL metadata."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), 20, 20, 1, gdal.GDT_Byte)
    ds.SetGeoTransform([west, 0.01, 0, 35.7, 0, -0.01])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    if when:
        ds.SetMetadataItem("ACQUISITION_START_TIME", when)
    ds.GetRasterBand(1).Fill(100)
    ds = None
    return str(path)


@pytest.fixture
def plugin(tmp_path, request):
    # Layers another test of this process left in the project would be images here too.
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")

    iface = FakeIface()
    p = small_plugin(iface, Observations, request=request)
    p.initGui()
    project = QgsProject.instance()
    layers = []
    for day in (1, 2, 3):
        layer = QgsRasterLayer(geotiff(tmp_path / f"d{day}.tif", f"2026-10-0{day}T01:00:00Z"), f"d{day}")
        assert layer.isValid()
        layers.append(layer)
    project.addMapLayers(layers)
    iface.canvas.setDestinationCrs(layers[0].crs())
    iface.canvas.setLayers(layers)
    iface.canvas.setExtent(layers[0].extent())
    dock = p.api.observation_dock
    dock.show()
    yield p, iface, dock, layers, tmp_path
    p.unload()
    project.removeAllMapLayers()
    QgsSettings().remove("mikage")


def test_the_maps_labels_say_the_class_with_the_name_unless_turned_off(plugin):
    """tsudo 2026-12-25: 「〇〇(個体名)」 on the map too, 「オプトアウトにして」; the report's map as the map."""
    from mikage.qgis_io.prefs import observations as obs_prefs
    from mikage.ui.obs_report_dialog import report_scene

    p, iface, dock, layers, _ = plugin
    book, on = dock.book, dock.class_label_check
    offer(book, "船舶 > 護衛艦 > いずも型", "船舶 > 支援船")
    assert on.isChecked() and on.text() == "地図のラベルに分類名を表示" and on in dock.image_menu.actions()
    p.api.add_observation(139.70, 35.60, object="かが", kind="船舶 > 護衛艦 > いずも型", activity="停泊")
    p.api.add_observation(139.71, 35.61, object="", kind="船舶 > 支援船")
    assert sorted(m.label for m in dock.scene().marks) == ["いずも型(かが)・停泊", "支援船"]
    # What is kept, and the list (種別 has its own column), say the name alone.
    assert sorted(o.object_name for o in book.living()) == ["かが", "支援船"]
    assert not any("いずも型(かが)" in dock.table.item(r, c).text() for r in range(dock.table.rowCount())
                   for c in range(dock.table.columnCount()) if dock.table.item(r, c))
    # Turned off: the name alone, at once, for the things carried over too, and next time.
    on.trigger()
    assert sorted(m.label for m in dock.scene().marks) == ["かが・停泊", "支援船"] and obs_prefs.class_in_labels() is False
    dock.step(1)
    assert sorted(m.label for m in dock.scene().marks if m.role == "ghost") == ["かが", "支援船"]
    on.trigger()
    assert sorted(m.label for m in dock.scene().marks if m.role == "ghost") == ["いずも型(かが)", "支援船"] and obs_prefs.class_in_labels() is True
    # The report's map.
    records = book.living()
    assert sorted(m.label for m in report_scene(records, [], ["船舶"]).marks) == ["いずも型(かが)", "支援船"]
    assert sorted(m.label for m in report_scene(records, [], ["船舶"], None).marks) == ["かが", "支援船"]


def test_reads_the_images_in_time_order_and_follows_the_chosen_layer(plugin):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert book.label == "ローカル" and not dock.store_select.isVisible()
    assert [(i.name, i.origin) for i in book.images] == [("d1.tif", "metadata"), ("d2.tif", "metadata"), ("d3.tif", "metadata")]
    assert book.images[0].time == ms(1) and book.images[0].box == pytest.approx([139.6, 35.5, 139.8, 35.7])
    assert dock.image_select.count() == 3
    dock.step(1)
    assert book.current.name == "d2.tif" and iface.activeLayer() is layers[1]
    iface.setActiveLayer(layers[2])
    assert book.current.name == "d3.tif"
    # 「この画像のみ」: the others are hidden, then shown again.
    root = QgsProject.instance().layerTreeRoot()
    dock.only.setChecked(True)
    assert [root.findLayer(x.id()).itemVisibilityChecked() for x in layers] == [False, False, True]
    dock.step(-1)
    assert [root.findLayer(x.id()).itemVisibilityChecked() for x in layers] == [False, True, False]
    dock.only.setChecked(False)
    assert all(root.findLayer(x.id()).itemVisibilityChecked() for x in layers)


def test_a_records_images_in_its_folder_are_one_image_to_record_on(plugin):
    """tsudo 2026-11-09: a catalog record opened from its folder (several files) is one image in the list, recorded on as the record."""
    from mikage.qgis_io.obs_images import IMAGE_FILE

    p, iface, dock, layers, tmp_path = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    (tmp_path / "SCENE_R" / "PAN").mkdir(parents=True)
    group = root.insertGroup(0, "R")
    tiles = []
    for i, rel in enumerate(("PAN/R1C1.tif", "PAN/R1C2.tif", "PAN/R1C3.tif")):
        layer = image_layer(geotiff(tmp_path / "SCENE_R" / rel, west=139.6 + 0.2 * i), rel, image_id="R", time=ms(4))
        layer.setCustomProperty(IMAGE_FILE, rel)
        project.addMapLayer(layer, False)
        group.addLayer(layer)
        tiles.append(layer)
    dock.refresh_images()
    # One image of the record, named by its id (tsudo 2026-11-10; it was its folder's name), its footprint around the files.
    assert [i.name for i in book.images] == ["d1.tif", "d2.tif", "d3.tif", "R"]
    scene = book.images[3]
    assert scene.id == "R" and scene.layer_ids == tuple(x.id() for x in tiles) and scene.time == ms(4)
    assert scene.box == pytest.approx([139.6, 35.5, 140.2, 35.7])
    assert dock.image_select.count() == 4 and dock.image_select.itemText(3).endswith("  R（3 ファイル）")
    iface.setActiveLayer(tiles[1])
    assert book.current.id == "R"
    dock.set_active(True)
    dock.map_clicked(139.95, 35.6, None)
    assert dock.form.isVisible()
    # Another of its files chosen in the layers panel: the same image, the form stays open.
    iface.setActiveLayer(tiles[2])
    assert dock.form.isVisible() and book.current.id == "R"
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶 > 護衛艦")
    dock.submit()
    [a] = book.living()
    assert (a.image_id, a.image_name, a.image_time) == ("R", "R", ms(4))
    # 「この画像のみ」: all its files show; ◀ ▶ go image by image (to its first file).
    dock.only.setChecked(True)
    assert [root.findLayer(x.id()).itemVisibilityChecked() for x in layers + tiles] == [False] * 3 + [True] * 3
    dock.step(-1)
    assert book.current.name == "d3.tif" and iface.activeLayer() is layers[2]
    assert [root.findLayer(x.id()).itemVisibilityChecked() for x in layers + tiles] == [False, False, True] + [False] * 3
    dock.step(1)
    assert book.current.id == "R" and iface.activeLayer() is tiles[0]
    dock.only.setChecked(False)
    # One of its files closed: still the image recorded on, with its records.
    project.removeMapLayer(tiles[2].id())
    assert book.current.id == "R" and book.current.layer_ids == (tiles[0].id(), tiles[1].id())
    assert [o.id for o in book.here()] == [a.id]


def test_records_by_a_click_carries_over_marks_gone_drags_deletes_and_restores(plugin):
    p, iface, dock, layers, tmp_path = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    assert book.current.name == "d1.tif"
    dock.set_active(True)
    assert dock.canvas.mapTool() is dock.tool and dock.status.text() == "地図クリックで記録（白抜きの印は継続）"
    dock.map_clicked(139.7, 35.6, None)
    assert dock.form.isVisible() and dock.submit_button.text() == "記録（Enter）"
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶 > 護衛艦")
    dock._pick_activity("停泊")
    dock.confidence_select.setCurrentIndex(dock.confidence_select.findData("推定"))
    dock.submit()
    [a] = book.living()
    assert (a.object_name, a.kind, a.activity, a.confidence, a.recorded_by, a.image_name) == ("あおば", "船舶 > 護衛艦", "停泊", "推定", "田中", "d1.tif")
    assert not dock.form.isVisible() and dock.status.text() == "あおば（停泊）を記録"
    marks = dock.scene().marks
    assert [(m.role, m.label, m.ring) for m in marks] == [("obs", "護衛艦(あおば)・停泊（推定）", "#d97706")]
    # The next image: carried over (a hollow mark), then still there.
    dock.step(1)
    assert dock.carry_label.text() == "前後の画像の対象物 1 件" and dock.carry_all_button.isVisible()
    assert [m.role for m in dock.scene().marks] == ["ghost"]
    ghost = dock.scene().marks[0]
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    assert dock.submit_button.text() == "継続（Enter）" and dock.object_input.text() == "あおば" and dock.absent_button.isVisible()
    dock._pick_activity("航行")
    dock.submit()
    assert [o.activity for o in book.flow(a.object_id).observations] == ["停泊", "航行"]
    # The last image: gone.
    dock.step(1)
    dock.carry(a.object_id, False)
    assert book.flow(a.object_id).present is False
    assert [m.label for m in dock.scene().marks] == ["護衛艦(あおば)（消失）（推定）"]
    # Dragged: its place corrected.
    [here] = book.here()
    mark = dock.scene().marks[0]
    dock.map_dragged(mark, 139.71, 35.61, False)
    assert dock.scene().marks[0].lon == 139.71 and book.record(here.id).lon == here.lon
    dock.map_dragged(mark, 139.71, 35.61, True)
    assert book.record(here.id).lon == 139.71 and dock.status.text() == "あおば の位置を修正"
    # Deleted, then brought back from 「削除済みも表示」.
    dock.map_clicked(139.71, 35.61, dock.scene().marks[0])
    assert dock.delete_button.isVisible() and dock.submit_button.text() == "更新（Enter）"
    dock._delete_pending()
    assert book.here() == [] and dock.status.text() == "1 件の記録を削除"
    dock.deleted_check.setChecked(True)
    assert dock.table.item(0, 0).font().strikeOut()
    dock.restore(book.here(deleted=True))
    assert len(book.here()) == 1
    # Kept in the GeoPackage: a new book reads it back.
    dock.reset_stores()
    assert len(dock.book.living()) == 3 and dock.book is not book


def test_the_form_carrying_a_thing_over_starts_with_its_note_and_activity(plugin):
    """tsudo 2026-12-17: 「継続のとき、備考とか活動とかそのへんも引き継いて欲しい」."""
    p, iface, dock, layers, tmp_path = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶 > 護衛艦")
    dock._pick_activity("停泊")
    dock.note_input.setText("岸壁の北")
    dock.submit()
    [a] = book.living()
    dock.step(1)
    ghost = next(m for m in dock.scene().marks if m.role == "ghost")
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    assert dock.submit_button.text() == "継続（Enter）"
    assert (dock.activity_input.text(), dock.note_input.text()) == ("停泊", "岸壁の北")
    # Nothing typed yet (closing it asks nothing).
    assert not dock._typed()
    dock.submit()
    assert [(o.activity, o.note) for o in book.flow(a.object_id).observations] == [("停泊", "岸壁の北")] * 2
    # 消失 from the form: the note of the thing seen is not kept.
    dock.step(1)
    ghost = next(m for m in dock.scene().marks if m.role == "ghost")
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    assert dock.note_input.text() == "岸壁の北"
    dock.submit(False)
    assert (book.flow(a.object_id).present, book.flow(a.object_id).observations[-1].note) == (False, "")


def test_clears_the_local_records_after_asking(plugin, monkeypatch):
    p, iface, dock, layers, tmp_path = plugin
    book = dock.book
    dock.set_active(True)
    for name in ("あおば", "しらせ"):
        dock.map_clicked(139.7, 35.6, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
    dock.remove([o for o in book.living() if o.object_name == "しらせ"])
    dock.tabs.setCurrentIndex(dock.manage_tab)
    # Cannot be undone: the administrators' only (担当「管理者」 with the records'), not shown otherwise.
    assert not dock.clear_button.isVisible()
    p.role_keeper.choose(["OBSERVER", "ADMIN"])
    assert dock.clear_button.isVisible() and dock.clear_button.isEnabled()
    dock.tabs.setCurrentIndex(dock.record_tab)
    dock.tabs.setCurrentIndex(dock.manage_tab)
    assert dock.clear_button.isVisible()
    answers = [None, True, False]
    asked = []
    monkeypatch.setattr(dock, "ask_clear", lambda b: asked.append(len(b.records)) or answers.pop(0))
    # Cancelled: nothing goes.
    assert dock.clear_local() is None and len(book.records) == 2
    # Only the deleted one.
    assert dock.clear_local() == (1, 0)
    assert [o.object_name for o in book.records] == ["あおば"] and dock.status.text() == "ローカル の削除済みの記録 1 件・不可範囲など 0 件を消去"
    # Everything, for good: a new book reads nothing back.
    assert dock.clear_local() == (1, 0)
    assert asked == [2, 2, 1] and book.records == [] and dock.scene().marks == []
    dock.reset_stores()
    assert dock.book.records == []


def test_the_kind_chosen_is_the_next_new_records_default_in_later_sessions_too(plugin):
    """
    With 「管理 ▸ 設定」's 「新規の記録は前回の値から開始」 on (tsudo 2026-12-02: opt-in; off, a new record starts
    empty): the last kind, activity and 確度 start the next new record, in later sessions too.
    """
    p, iface, dock, layers, tmp_path = plugin
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    # Off as it starts: empty.
    assert not dock.carry_check.isChecked() and not obs_prefs.carry_last_values()
    assert (dock.kind_input.text(), dock.activity_input.text(), dock.confidence_select.currentData()) == ("", "", "")
    dock.close_form()
    dock.carry_check.setChecked(True)
    assert obs_prefs.carry_last_values()
    dock.map_clicked(139.7, 35.6, None)
    # No class put in by itself when none was chosen before (分類の必須化, 2026-12-24).
    assert dock.kind_input.text() == ""
    offer(dock.book, "船舶 > 護衛艦")
    dock.kind_input.setText("船舶 > 護衛艦")
    dock.submit()
    dock.map_clicked(139.71, 35.61, None)
    assert dock.kind_input.text() == "船舶 > 護衛艦"
    # Chosen in the form (by its class buttons or typed), then left without recording: still the next one's.
    dock.kind_input.setText("航空機")
    dock._kind_changed()
    dock.escape()
    dock.map_clicked(139.72, 35.62, None)
    assert dock.kind_input.text() == "航空機"
    dock.close_form()
    # The stores read again (the settings file reloaded, or QGIS started again): kept.
    dock.reset_stores()
    offer(dock.book, "船舶 > 護衛艦")
    dock.set_active(True)
    dock.map_clicked(139.72, 35.62, None)
    assert dock.kind_input.text() == "航空機"
    # A record changed or carried over shows its own kind and does not change the default by being opened.
    dock.kind_input.setText("船舶 > 護衛艦")
    dock._kind_changed()
    dock.submit()
    [o] = [o for o in dock.book.living() if o.kind == "船舶 > 護衛艦" and o.lon == 139.72]
    dock.kind_input.setText("")
    dock.map_clicked(o.lon, o.lat, next(m for m in dock.scene().marks if m.key == o.id))
    assert dock.pending[2] is not None
    dock.kind_input.setText("車両")
    dock._kind_changed()
    dock.escape()
    dock.map_clicked(139.65, 35.65, None)
    assert dock.kind_input.text() == "船舶 > 護衛艦"
    # Off again: empty, the last one still kept for when it is on.
    dock.close_form()
    dock.carry_check.setChecked(False)
    dock.map_clicked(139.66, 35.66, None)
    assert dock.kind_input.text() == "" and dock.book.last.kind == "船舶 > 護衛艦"


def test_the_kind_is_chosen_level_by_level_with_every_top_class_shown(plugin):
    p, iface, dock, layers, tmp_path = plugin
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.choose_kind(["船舶", "護衛艦"])
    # 大分類 stays on show with the chosen one pressed, so another one is a click away.
    rows = dock.kind_level_rows()
    assert rows[0][0] == "大分類" and rows[0][2] == "船舶" and {"船舶", "航空機", "車両"} <= set(rows[0][1])
    assert rows[1][2] == "護衛艦"
    top = dock.kind_levels.findChildren(QToolButton)
    [plane] = [b for b in top if b.text() == "航空機"]
    plane.click()
    assert dock.kind_input.text() == "航空機"
    # The pressed one again clears that level and the ones below.
    [ship] = [b for b in dock.kind_levels.findChildren(QToolButton) if b.text() == "航空機"]
    assert ship.isChecked()
    ship.click()
    assert dock.kind_input.text() == "" and dock.kind_level_rows()[0][2] == ""
    # A kind typed outside the classes still shows on its level.
    dock.kind_input.setText("船舶 > 未知の艦")
    dock._kind_changed()
    assert dock.kind_level_rows()[1][2] == "未知の艦" and "未知の艦" in dock.kind_level_rows()[1][1]
    # A thin line between two levels (tsudo 2026-12-02: 「改行されたりするとどこまでどの階層かわからなくなる」).
    levels = dock.kind_levels
    assert levels.rows >= 2 and levels.row_at[:2] == [0, 2]
    line = levels.grid.itemAtPosition(1, 0).widget()
    assert isinstance(line, QFrame) and line.frameShape() == QFrame.Shape.HLine and levels.grid.itemAtPosition(1, 1).widget() is line
    dock.close_form()


def test_the_activities_switch_with_the_top_class(plugin):
    p, iface, dock, layers, tmp_path = plugin
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)

    def chips():
        return dock.chips_box.words()

    dock.choose_kind(["船舶"])
    assert "航行" in chips() and "駐機" not in chips()
    dock._pick_activity("航行")
    dock.choose_kind(["航空機"])
    assert "駐機" in chips() and "航行" not in chips()
    # Not one of the aircraft's: left out.
    assert dock.activity_input.text() == ""
    dock._chip(1)
    assert dock.activity_input.text() == "駐機"
    # A class's own activities, changed in the 分類 tab's way.
    assert dock.book.update_class(["航空機"], activities=["給油", "駐機"])
    dock._kind_changed()
    assert chips()[:2] == ["給油", "駐機"] and dock.activity_input.text() == "駐機"


def test_every_activity_has_a_button_and_the_first_nine_a_key(plugin):
    """tsudo 2026-12-25: 「9まではショートカットとして動くようにしつつ、10以降も、ショートカットはないけどボタンで押せるように」."""
    p, iface, dock, layers, tmp_path = plugin
    dock.set_active(True)
    words = [f"活動{c}" for c in "あいうえおかきくけこさし"]
    assert dock.book.update_class(["船舶"], activities=words)
    dock.map_clicked(139.7, 35.6, None)
    dock.choose_kind(["船舶"])

    buttons = dock.chips_box.buttons
    # The number is shown only where the key works.
    assert [b.text() for b in buttons()] == [f"{i} {w}" for i, w in enumerate(words[:9], 1)] + words[9:]
    assert dock.activity_words() == words
    buttons()[10].click()
    assert dock.activity_input.text() == words[10]
    assert [b.text() for b in buttons() if b.isChecked()] == [words[10]]
    dock._chip(9)
    assert dock.activity_input.text() == words[8]
    dock._chip(10)
    assert dock.activity_input.text() == words[8]
    # One typed for a record is offered after the class's own, as a button too.
    dock.activity_input.setText("手入力の活動")
    dock.submit()
    dock.map_clicked(139.72, 35.6, None)
    dock.choose_kind(["船舶"])
    assert [b.text() for b in buttons()][9:] == [*words[9:], "手入力の活動"]
    # In a row of its own (「手入力」), those of the class without a heading across the form as before.
    assert dock.chips_box.captions() == ["手入力"]


def test_the_activities_are_in_a_row_per_heading(plugin):
    """tsudo 2026-12-25: 「活動の候補…あまりにも多くなりがちで」, card 「A 見出しで分ける」: headings written in the classification
    editor, the words records used that it does not name in the last row; the record keeps the word alone."""
    p, iface, dock, layers, tmp_path = plugin
    p.edit_taxonomy(["船舶"])
    editor = p.docks["SatObsTaxonomy"]
    editor.activities_input.setPlainText("停止： 停泊、錨泊\n移動: 航行、入港、出港\n作業: 荷役、給油、補給、整備、訓練\n停止: 接岸")
    editor.apply()
    assert dock.book.activities_for("船舶 > 護衛艦") == (
        ["停泊", "錨泊", "接岸", "航行", "入港", "出港", "荷役", "給油", "補給", "整備", "訓練"], ["船舶"])
    # Shown again as a line per heading; kept with each heading before its first word.
    assert editor.activities_input.toPlainText() == "停止: 停泊、錨泊、接岸\n移動: 航行、入港、出港\n作業: 荷役、給油、補給、整備、訓練"
    dock.book.reload()
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.choose_kind(["船舶"])
    rows = dock.chips_box
    assert rows.captions() == ["停止", "移動", "作業"]
    assert [b.text() for b in rows.buttons()] == ["1 停泊", "2 錨泊", "3 接岸", "4 航行", "5 入港", "6 出港", "7 荷役", "8 給油", "9 補給", "整備", "訓練"]
    # A click presses it (the rows are not made again); the key's number runs on over the rows.
    train = rows.buttons()[-1]
    train.click()
    assert dock.activity_input.text() == "訓練" and rows.buttons()[-1] is train and train.isChecked()
    dock._chip(4)
    assert dock.activity_input.text() == "航行" and [b.text() for b in rows.buttons() if b.isChecked()] == ["4 航行"]
    dock.activity_input.setText("停泊中")
    dock.submit()
    assert [o.activity for o in dock.book.living()] == ["停泊中"]
    dock.map_clicked(139.72, 35.6, None)
    dock.choose_kind(["船舶"])
    assert rows.captions() == ["停止", "移動", "作業", "手入力"] and rows.words()[-1] == "停泊中"
    # Another class has its own; none of the ships'.
    dock.choose_kind(["航空機"])
    assert rows.captions() == [] and "停泊中" not in rows.words()
    dock.close_form()


def test_a_length_typed_full_width_or_with_a_unit_is_kept_and_an_unreadable_one_keeps_the_form(plugin, tmp_path):
    p, iface, dock, layers, _ = plugin
    dock.set_two_point(True)
    dock.map_clicked(139.7, 35.5985, None)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("タンカーB")
    dock.kind_input.setText("船舶")
    # Typed with the IME on (full-width digits and point) and with a unit: kept, not quietly dropped.
    dock.length_input.setText("１２０．５")
    dock.heading_input.setText("９０°")
    dock.submit()
    [a] = dock.book.living()
    assert a.length == 120.5 and a.heading == 90
    # Changed to something that is not a number: the form stays open and says which, and the record keeps its length.
    dock.set_two_point(False)
    dock.open_form(a.lon, a.lat, editing=a)
    dock.length_input.setText("120m くらい")
    dock.submit()
    assert dock.form.isVisible() and dock.pending is not None
    assert dock.measure_note.text() == "長さ（m）は数字で入力（「120m くらい」は読み込み不可）"
    assert dock.book.living()[0].length == 120.5
    dock.length_input.setText("130 m")
    dock.submit()
    assert not dock.form.isVisible() and dock.book.living()[0].length == 130
    # A file that can't be written (open in Excel, a folder gone): said in the dock, not a Python error.
    assert dock.save_csv(str(tmp_path / "gone" / "records.csv")) is None
    assert dock.status.text().startswith("CSV の保存に失敗: ")
    assert dock.save_csv(str(tmp_path / "records.csv")) == str(tmp_path / "records.csv")


def test_measures_by_two_points_and_offers_the_same_thing(plugin):
    p, iface, dock, layers, _ = plugin
    dock.set_two_point(True)
    assert dock.active and dock.status.text().startswith("後端 →")
    # The rear first, then the front.
    dock.map_clicked(139.7, 35.5985, None)
    assert dock.rear == (139.7, 35.5985) and dock.status.text() == "前端をクリック（Esc で取消）"
    dock.map_hovered(139.7, 35.5995)
    assert dock.scene().rubber_label == "111 m・000°"
    dock.map_clicked(139.7, 35.6, None)
    # On 「詳細」, the form opened on 「基本」 with 「詳細 2」 saying what is there.
    assert dock.length_input.isVisibleTo(dock.detail_page) and float(dock.length_input.text()) == pytest.approx(166.8, abs=0.2)
    assert dock.form_tabs.currentWidget() is dock.basic_page and dock.form_tabs.tabText(1) == "詳細 2"
    assert dock.heading_input.text() == "0.0"
    dock.object_input.setText("タンカーA")
    dock.kind_input.setText("船舶")
    dock.submit()
    [a] = dock.book.living()
    assert a.length == pytest.approx(166.8, abs=0.2) and a.heading == 0
    [m] = dock.scene().marks
    assert m.ends is not None
    # Painted over the canvas: the mark where the record is, found again by a click there.
    from qgis.PyQt.QtGui import QImage, QPainter

    image = QImage(800, 600, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    dock.overlay.paint(painter)
    painter.end()
    at = dock.overlay.to_pixel(a.lon, a.lat)
    assert dock.overlay.hit(at.x() + 2, at.y() - 2).key == a.id
    # The next image: the same thing offered near, picked with Alt+1.
    dock.step(1)
    dock.set_two_point(False)
    dock.map_clicked(139.7001, 35.5993, None)
    assert [c.name for c in dock.offered] == ["タンカーA"] and dock.candidates_box.isVisible()
    dock._candidate_key(1)
    assert dock.object_input.text() == "タンカーA" and dock.kind_input.text() == "船舶"
    dock.submit()
    assert len(dock.book.flow(a.object_id).observations) == 2
    # Esc steps back: the first point, then the form.
    dock.set_two_point(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.escape()
    assert dock.rear is None and dock.status.text() == "後端を取り消し"
    # Esc with the map focused (the dock's key is not active then) does the same.
    from qgis.PyQt.QtCore import QEvent, Qt
    from qgis.PyQt.QtGui import QKeyEvent

    def esc_on_map():
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        dock.canvas.keyPressEvent(event)
        return event.isAccepted()

    assert dock.canvas.mapTool() is dock.tool
    dock.map_clicked(139.7, 35.6, None)
    assert dock.rear is not None
    assert esc_on_map() and dock.rear is None and dock.status.text() == "後端を取り消し"
    dock.set_area_mode(True)
    dock.map_clicked(139.7, 35.6, None)
    assert dock.area_points
    esc_on_map()
    assert not dock.area_points and dock.area_mode
    esc_on_map()
    assert not dock.area_mode
    # A drag under way: left where it was.
    dock.dragging = ("x", 1.0, 2.0)
    esc_on_map()
    assert dock.dragging is None
    # Other keys go on to QGIS.
    other = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_X, Qt.KeyboardModifier.NoModifier)
    dock.tool.keyPressEvent(other)
    assert not other.isAccepted()
    # Enter with the map focused saves the open form (both Enter keys), else goes on to QGIS.
    def enter_on_map(key=Qt.Key.Key_Return):
        event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
        dock.canvas.keyPressEvent(event)
        return event.isAccepted()

    dock.close_form()
    assert not enter_on_map()
    before = len(dock.book.here())
    dock.set_two_point(False)
    dock.map_clicked(139.71, 35.61, None)
    assert dock.form.isVisible()
    dock.object_input.setText("タグボートB")
    dock.kind_input.setText("船舶")
    dock.canvas.setFocus()
    assert enter_on_map(Qt.Key.Key_Enter) and not dock.form.isVisible()
    assert len(dock.book.here()) == before + 1 and dock.book.flow_by_name("タグボートB") is not None
    # The area too.
    dock.set_area_mode(True)
    dock._area_view()
    assert enter_on_map()
    assert not dock.area_mode


def test_a_same_thing_chosen_is_carried_over_though_its_name_is_its_classs(plugin):
    """tsudo 2026-12-02: a 車両 recorded by a point, measured by 3 points on the next image and chosen among the 同一候補 (Alt+1),
    was a new thing: only an individual's name (艦名) was its key. The one chosen is carried over, whatever its name."""
    p, iface, dock, layers, _ = plugin
    dock.set_active(True)
    for lon in (139.7, 139.7003):
        dock.map_clicked(lon, 35.6, None)
        dock.kind_input.setText("車両")
        dock._pick_activity("停泊")
        dock.submit()
    a, b = sorted(dock.book.living(), key=lambda o: o.lon)
    assert a.object_name == b.object_name == "車両" and a.object_id != b.object_id
    dock.step(1)
    dock.set_points(3)
    for lon, lat in ((139.7003, 35.5996), (139.7003, 35.6004), (139.70033, 35.6)):
        dock.map_clicked(lon, lat, None)
    assert [c.object_id for c in dock.offered] == [b.object_id, a.object_id]
    dock.kind_input.clear()
    dock.activity_input.clear()
    dock._candidate_key(2)
    # Its kind and activity come with it; the one chosen is pressed, not every 「車両」.
    assert (dock.object_input.text(), dock.kind_input.text(), dock.activity_input.text()) == ("車両", "車両", "停泊")
    pressed = [w.isChecked() for w in dock.candidates_box.findChildren(QToolButton)]
    assert pressed == [False, True]
    dock.submit()
    assert [o.image_name for o in dock.book.flow(a.object_id).observations] == ["d1.tif", "d2.tif"]
    assert dock.book.flow(a.object_id).observations[-1].width is not None
    # Another name typed after choosing: not that thing.
    dock.map_clicked(139.71, 35.5996, None)
    dock.map_clicked(139.71, 35.6004, None)
    dock.map_clicked(139.71003, 35.6, None)
    dock._candidate_key(1)
    dock.object_input.setText("トラックX")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert len(dock.book.flow(b.object_id).observations) == 1


def test_a_thing_recorded_by_a_point_is_measured_by_three_points_as_it_is_carried_over(plugin):
    """tsudo 2026-12-02 「1点の記録を継続なんだけど3点にする方法」: with 2–4 点, a click on a thing carried over opens its form and
    measures it from the rear on (Enter alone carries it over as before); 「地図で測る」 (M) measures the thing of any form."""
    p, iface, dock, layers, _ = plugin
    dock.set_active(True)
    for lon, name in ((139.7, "タンカーP"), (139.75, "タンカーQ")):
        dock.map_clicked(lon, 35.6, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
    a = dock.book.flow_by_name("タンカーP")
    # 1 点: a click on the mark carries over at once, nothing measured.
    dock.step(1)
    ghost = next(m for m in dock.scene().marks if "タンカーP" in m.label)
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    assert dock.submit_button.text() == "継続（Enter）" and dock.measuring == 0
    dock.close_form()
    # 3 点: the form opens measuring; the rear may be on the thing's own mark.
    dock.set_points(3)
    assert dock.status.text().endswith("（白抜きの印は、クリックして測ると継続）")
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    assert dock.form.isVisible() and dock.submit_button.text() == "継続（Enter）" and dock.measuring == 3
    assert dock.status.text() == "後端 → 前端 → 側面をクリックで測って継続（測らずに継続は Enter、Esc で取消）"
    dock.map_clicked(139.7, 35.5985, ghost)
    assert dock.rear == (139.7, 35.5985) and dock.form.isVisible()
    # Esc takes back the rear, measuring goes on; the next Esc closes the form.
    dock.escape()
    assert dock.rear is None and dock.measuring == 3 and dock.form.isVisible()
    dock.map_clicked(139.7, 35.5985, None)
    dock.map_clicked(139.7, 35.6, None)
    dock.map_hovered(139.7002, 35.5992)
    assert dock.scene().rubber_outline is not None
    dock.map_clicked(139.7002, 35.5992, None)
    # The form stays the thing's 継続, with what was measured; the place is the centre measured.
    assert dock.form.isVisible() and dock.submit_button.text() == "継続（Enter）" and dock.measuring == 0
    assert float(dock.length_input.text()) == pytest.approx(166.8, abs=0.2) and float(dock.width_input.text()) == pytest.approx(36.2, abs=0.3)
    assert dock.heading_input.text() == "0.0" and dock.form_tabs.tabText(1) == "詳細 3"
    assert dock.pending[1] == pytest.approx(35.59925, abs=1e-6) and dock.status.text().endswith("Enter で継続")
    scene = dock.scene()
    assert scene.rubber_outline is not None and len(scene.rubber_outline) == 4 and " × " in scene.rubber_label
    dock.submit()
    flow = dock.book.flow(a.object_id)
    assert [o.image_name for o in flow.observations] == ["d1.tif", "d2.tif"]
    last = flow.observations[-1]
    assert last.width == pytest.approx(36.2, abs=0.3) and last.lat == pytest.approx(35.59925, abs=1e-6) and dock.scene().rubber_outline is None
    # Another thing's mark clicked before the rear: that one's form instead.
    other = next(m for m in dock.scene().marks if "タンカーQ" in m.label)
    dock.map_clicked(other.lon, other.lat, other)
    assert dock.object_input.text() == "タンカーQ" and dock.measuring == 3
    # Enter alone: carried over as it was.
    dock.submit()
    assert dock.measuring == 0 and len(dock.book.flow_by_name("タンカーQ").observations) == 2
    # 「地図で測る」 on a record changed (1 点: by 3 points; ▼ 2 点 keeps the width).
    dock.set_points(1)
    mark = next(m for m in dock.scene().marks if m.key == last.id)
    dock.map_clicked(mark.lon, mark.lat, mark)
    assert dock.submit_button.text() == "更新（Enter）" and dock.measure_button.isVisibleTo(dock.detail_page)
    dock.measure_form()
    assert dock.measuring == 3
    dock.set_points(2)
    assert dock.measuring == 2 and dock.form.isVisible()
    dock.map_clicked(139.7, 35.599, None)
    dock.map_clicked(139.7, 35.6, None)
    assert float(dock.length_input.text()) == pytest.approx(111.2, abs=0.2) and float(dock.width_input.text()) == pytest.approx(36.2, abs=0.3)
    dock.submit()
    changed = dock.book.record(last.id)
    assert changed.length == pytest.approx(111.2, abs=0.2) and changed.lat == pytest.approx(35.5995, abs=1e-6)
    assert len(dock.book.flow(a.object_id).observations) == 2


def test_another_plugin_opens_the_form_with_what_it_measured(plugin):
    """tsudo 2026-12-06 (mikage-pen, a pen's loop round a thing): measured_on_map opens the form with the length, width and
    heading; a loop round one thing carried over continues it, round one record changes it, round the open form measures again;
    either_way turns the heading to the one before. click_on_map is a click, flip_heading turns the form round."""
    p, iface, dock, layers, _ = plugin

    def ring(lon, lat, d=0.002):
        return [(lon - d, lat - d), (lon + d, lat - d), (lon + d, lat + d), (lon - d, lat + d)]

    dock.set_active(True)
    for lon, name in ((139.7, "タンカーP"), (139.75, "タンカーQ")):
        dock.map_clicked(lon, 35.6, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
    a = dock.book.flow_by_name("タンカーP")
    dock.step(1)
    dock.set_active(False)
    # Round the one thing carried over: its 継続 (recording started), the values in 詳細, the outline with its front drawn.
    assert dock.measured_on_map(139.7001, 35.6001, 150, 10, width=20, ring=ring(139.7, 35.6), either_way=True) == "carried"
    assert dock.active and dock.form_open() and dock.submit_button.text() == "継続（Enter）"
    assert (dock.length_input.text(), dock.width_input.text(), dock.heading_input.text()) == ("150.0", "20.0", "10.0")
    scene = dock.scene()
    assert scene.rubber_outline is not None and scene.placed and dock.status.text().endswith("Enter で継続")
    # Round it again with the form open: measured again, the heading kept the way it was (190 → 10).
    assert dock.measured_on_map(139.7, 35.6, 140, 190, width=22, ring=ring(139.7, 35.6), either_way=True) == "remeasured"
    assert (dock.length_input.text(), dock.heading_input.text()) == ("140.0", "10.0")
    assert dock.flip_heading() and dock.heading_input.text() == "190.0" and dock.form_measure.heading == 190
    dock.submit()
    last = dock.book.flow(a.object_id).observations[-1]
    assert last.image_name == "d2.tif" and last.length == pytest.approx(140) and last.heading == pytest.approx(190)
    # Nothing inside: a new record there.
    assert dock.measured_on_map(139.65, 35.65, 30, 270, ring=ring(139.65, 35.65)) == "new"
    assert dock.submit_button.text() == "記録（Enter）" and dock.length_input.text() == "30.0" and dock.width_input.text() == ""
    dock.close_form()
    # Round this image's record: it is changed, the heading turned to its own (20 → 200).
    assert dock.measured_on_map(139.7, 35.6, 145, 20, width=21, ring=ring(139.7, 35.6), either_way=True) == "changed"
    assert dock.submit_button.text() == "更新（Enter）" and dock.heading_input.text() == "200.0"
    dock.close_form()
    # A click: the thing carried over under it opens.
    dock.click_on_map(139.75, 35.6)
    assert dock.object_input.text() == "タンカーQ" and dock.submit_button.text() == "継続（Enter）"
    dock.close_form()
    assert not dock.flip_heading()


def test_measures_the_width_by_three_or_four_points(plugin):
    p, iface, dock, layers, _ = plugin
    dock.set_points(3)
    assert dock.active and dock.points_select.currentData() == 3 and dock.status.text().startswith("後端 → 前端 → 側面")
    dock.map_clicked(139.7, 35.5985, None)
    dock.map_clicked(139.7, 35.6, None)
    assert dock.placed == [(139.7, 35.6)] and not dock.form.isVisible()
    assert dock.status.text() == "側面（舷側）をクリック（Esc で取消）"
    # The outline follows the pointer.
    dock.map_hovered(139.7002, 35.5992)
    scene = dock.scene()
    assert scene.rubber_outline is not None and len(scene.rubber_outline) == 4 and " × " in scene.rubber_label
    dock.map_clicked(139.7002, 35.5992, None)
    assert dock.width_input.isVisibleTo(dock.detail_page) and float(dock.width_input.text()) == pytest.approx(36.2, abs=0.3)
    assert float(dock.length_input.text()) == pytest.approx(166.8, abs=0.2) and dock.heading_input.text() == "0.0"
    dock.object_input.setText("タンカーB")
    dock.kind_input.setText("船舶")
    dock.submit()
    [a] = dock.book.living()
    assert a.width == pytest.approx(36.2, abs=0.3) and a.lon == pytest.approx(139.7, abs=1e-9)
    [m] = dock.scene().marks
    assert m.outline is not None and len(m.outline) == 4
    # Four points: both sides, the centre halfway between them.
    dock.set_points(4)
    for lon, lat in ((139.71, 35.5985), (139.71, 35.6), (139.7102, 35.5992)):
        dock.map_clicked(lon, lat, None)
    assert dock.status.text() == "反対側の側面をクリック（Esc で取消）" and len(dock.placed) == 2
    # Esc takes back the last point only.
    dock.escape()
    assert dock.placed == [(139.71, 35.6)] and dock.status.text() == "側面を取り消し"
    dock.map_clicked(139.7102, 35.5992, None)
    dock.map_clicked(139.7099, 35.5992, None)
    assert float(dock.width_input.text()) == pytest.approx(27.15, abs=0.3)
    dock.object_input.setText("タンカーC")
    dock.kind_input.setText("船舶")
    dock.submit()
    c = next(o for o in dock.book.living() if o.object_name == "タンカーC")
    assert c.width == pytest.approx(27.15, abs=0.3) and c.lon > 139.71
    # 「L」 goes round 1 → 2 → 3 → 4 → 1.
    dock.set_points(4)
    dock.set_points(dock.points % 4 + 1)
    assert dock.points == 1 and dock.points_select.currentData() == 1


def _painted(scene, style):
    """The scene painted (pixels = lon / lat as given) in a style, on a transparent image."""
    from qgis.PyQt.QtCore import QPointF, Qt
    from qgis.PyQt.QtGui import QImage, QPainter

    from mikage.ui.obs_overlay import ScenePainter

    image = QImage(200, 200, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    scene_painter = ScenePainter(lambda lon, lat: QPointF(lon, lat), style=style)
    scene_painter.paint(painter, scene)
    painter.end()
    return image, scene_painter


def test_the_marks_painted_as_outlines_leave_what_they_mark_clear():
    """「印」 枠だけ (tsudo, 2026-11-09): nothing filled over the thing; 非表示: only the input being made."""
    from mikage.ui.obs_overlay import Mark, Scene

    def scene():
        # A record by one click (reported), one with a width (front at the top), a thing carried over and a checked area.
        return Scene(marks=[
            Mark("obs", 50, 50, "#e11d48", "A", ring="#16a34a", key="a", reported=True),
            Mark("obs", 150, 100, "#2563eb", "B", key="b", ends=((150, 60), (150, 140)),
                 outline=[(140, 60), (160, 60), (160, 140), (140, 140)]),
            Mark("ghost", 50, 150, "#16a34a", "C", key="c"),
        ], areas=[([(5, 5), (195, 5), (195, 195), (5, 195), (5, 5)], "")], pending=(100, 20))

    def alpha(image, x, y):
        return image.pixelColor(x, y).alpha()

    normal, _ = _painted(scene(), "normal")
    outline, outline_painter = _painted(scene(), "outline")
    hidden, hidden_painter = _painted(scene(), "hidden")
    # The middle of a mark: filled as before; clear as outlines (the area's fill gone too).
    assert alpha(normal, 50, 50) == 255 and alpha(outline, 50, 50) == 0
    # Its rings (the class's colour inside the 確度's) and the reported ring are still there.
    assert outline.pixelColor(57, 50).red() > 150 and outline.pixelColor(59, 50).green() > 100
    assert alpha(outline, 64, 50) > 0 and alpha(outline, 61, 50) < alpha(normal, 61, 50)
    # A record with a width: its outline is the frame, nothing along its middle line or inside.
    # (Below its middle: its name is above.)
    assert alpha(normal, 150, 120) > 0 and alpha(outline, 150, 120) == 0 and alpha(outline, 145, 120) == 0
    assert alpha(outline, 140, 120) > 0 and alpha(outline, 150, 57) > 0
    # The thing carried over: no white fill.
    assert alpha(normal, 50, 150) > 0 and alpha(outline, 50, 150) == 0
    assert alpha(outline, 10, 100) == 0 and alpha(normal, 10, 100) > 0
    assert {m.key for _p, m in outline_painter.painted} == {"a", "b", "c"}
    # Hidden: no marks (none to click), the area gone, the place clicked still shown.
    assert alpha(hidden, 57, 50) == 0 and alpha(hidden, 140, 80) == 0 and alpha(hidden, 6, 100) == 0
    assert alpha(hidden, 100, 20) > 0 and hidden_painter.painted == []
    # …but the record open in the form stays.
    s = scene()
    s.marks[1].editing = True
    _image, painter = _painted(s, "hidden")
    assert [m.key for _p, m in painter.painted] == ["b"]


def test_the_marks_style_is_chosen_kept_and_toggled_by_a_key(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.mark_style_select.currentData() == "normal" and dock.overlay.style == "normal"
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.submit()
    [a] = dock.book.living()
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QImage, QPainter

    def paint():
        image = QImage(800, 600, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        dock.overlay.paint(painter)
        painter.end()
        at = dock.overlay.to_pixel(a.lon, a.lat)
        return image.pixelColor(int(at.x()), int(at.y())).alpha(), dock.overlay.hit(at.x(), at.y())

    alpha, hit = paint()
    assert alpha == 255 and hit.key == a.id
    dock.mark_style_select.setCurrentIndex(dock.mark_style_select.findData("outline"))
    assert obs_prefs.mark_style() == "outline" and dock.overlay.style == "outline"
    alpha, hit = paint()
    assert alpha == 0 and hit.key == a.id
    # 「H」: hidden (nothing to click: a click records a new thing), then back to the outlines.
    dock.toggle_marks()
    assert dock.mark_style_select.currentData() == "hidden" and obs_prefs.mark_style() == "hidden"
    alpha, hit = paint()
    assert alpha == 0 and hit is None
    dock.toggle_marks()
    assert dock.mark_style_select.currentData() == "outline"
    # Ctrl+Alt+D anywhere does the same.
    p.shortcuts.actions["ToggleMarks"].trigger()
    assert dock.mark_style_select.currentData() == "hidden"
    p.shortcuts.actions["ToggleMarks"].trigger()
    assert dock.mark_style_select.currentData() == "outline"
    # Kept for the next session.
    dock.set_mark_style("hidden")
    from mikage.ui.observation_dock import ObservationDock

    again = ObservationDock(iface, dock.context, lambda: None)
    try:
        assert again.mark_style_select.currentData() == "hidden" and again.overlay.style == "hidden"
        again.toggle_marks()
        assert again.mark_style_select.currentData() == "normal"
    finally:
        again.close_down()
        delete_later(again)  # as the plugin puts its own away (Python would collect it piece by piece, tests later)


def test_a_cloud_over_the_images_whole_footprint(plugin):
    p, iface, dock, layers, _ = plugin
    dock.set_active(True)
    dock.map_clicked(139.70, 35.60, None)
    dock.object_input.setText("A")
    dock.kind_input.setText("船舶")
    dock.submit()
    dock.step(1)
    dock.set_area_mode(True)
    assert dock.area_form.isVisible() and dock.status.text().startswith("不可範囲（雲など）:")
    dock._area_image()
    assert dock.area_ring[0] == pytest.approx([139.6, 35.5])
    dock.escape()
    assert not dock.area_mode


def test_a_cloud_and_one_thing_not_seen_are_recorded_neither_there_nor_gone(plugin):
    # 不可 (tsudo 2026-11-19, 案A): a 不可範囲 records the things carried into it at once; the form's 「不可」 one thing.
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    for name, lon, lat in (("A", 139.70, 35.60), ("B", 139.75, 35.65), ("C", 139.78, 35.68)):
        dock.map_clicked(lon, lat, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock._pick_activity("停泊")
        dock.submit()
    dock.step(1)
    assert dock.unseen_area_button.isVisible() and not dock.unseen_inside_button.isVisible()
    dock.set_area_mode(True)
    assert dock.area_form.title() == "不可範囲（雲など）" and dock.area_submit_button.text() == "不可範囲を記録（Enter）"
    assert dock.area_reason.isVisible() and dock.area_reason.currentText() == "雲"
    assert dock.status.text().startswith("不可範囲（雲など）:") and dock.unseen_area_button.isChecked()
    for lon, lat in ((139.69, 35.59), (139.72, 35.59), (139.72, 35.62)):
        dock.map_clicked(lon, lat, None)
    dock.map_hovered(139.69, 35.62)
    assert dock.scene().area_pending is not None
    dock.map_clicked(139.69, 35.62, None)
    dock.area_reason.setCurrentText("霞")
    dock._submit_area()
    assert not dock.area_mode and dock.status.text() == "不可範囲（霞）を記録（中の前後の画像の対象物 1 件を不可として記録）"
    [a] = [o for o in book.here() if o.unseen]
    assert (a.object_name, a.unseen, a.present, a.activity) == ("A", "霞", False, "")
    scene = dock.scene()
    assert len(scene.unseen_areas) == 1 and scene.areas == []
    assert [(m.label, m.unseen) for m in scene.marks if m.role == "obs"] == [("船舶(A)（不可（霞））", True)]
    # 「すべて継続」 leaves nothing in the cloud; the form's 「不可」 (▼ a reason) records one thing alone.
    ghost = next(m for m in dock.scene().marks if m.role == "ghost" and m.lon == 139.75)
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    assert dock.unseen_button.isVisible() and [x.text() for x in dock.unseen_button.menu().actions()] == ["雲", "霞", "影", "画像の欠け", "その他"]
    dock.unseen_button.menu().actions()[2].trigger()
    assert dock.status.text() == "B（不可（影））を記録"
    dock.carry_all()
    assert sorted((o.object_name, o.present, o.unseen) for o in book.here()) == [("A", False, "霞"), ("B", False, "影"), ("C", True, "")]
    # The flow says so, and the next image carries A and B from where they were last seen.
    flow = book.flow(a.object_id)
    assert flow.unseen == "霞" and flow.activity == "停泊"
    # Its steps on the map: the 不可 record where A was last seen, one mark with both labels.
    dock.chosen = a.object_id
    # (The images are 2026-10-01/02 01:00Z, shown in this PC's time.)
    shown = [time.strftime("%m-%d %H:%M", time.localtime(calendar.timegm((2026, 10, d, 1, 0, 0)))) for d in (1, 2)]
    assert [m.label for m in dock.scene().marks if m.role == "step"] == [f"{shown[0]}・{shown[1]}（不可）"]
    dock.chosen = None
    dock.step(1)
    assert sorted(c.source.object_name for c in book.carried()) == ["A", "B", "C"]
    # Deleting the cloud deletes its 不可 record too.
    dock.step(-1)
    [area] = book.image_areas()
    assert book.remove_areas([area]) and [o.object_name for o in book.here() if o.unseen] == ["B"]


def _things_then_next_image(dock):
    """A, B and C recorded on the first image (A low left, B and C up right); the second image chosen."""
    dock.set_active(True)
    for name, lon, lat in (("A", 139.70, 35.60), ("B", 139.75, 35.65), ("C", 139.78, 35.68)):
        dock.map_clicked(lon, lat, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock._pick_activity("停泊")
        dock.submit()
    dock.step(1)


def _key_on_map(dock, key):
    from qgis.PyQt.QtCore import QEvent
    from qgis.PyQt.QtGui import QKeyEvent

    event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
    dock.canvas.keyPressEvent(event)
    return event.isAccepted()


def test_a_cloud_drawn_as_a_polygon_takes_only_what_is_inside_it(plugin):
    """tsudo 2026-12-15: 「不可範囲、いま範囲入力が矩形だけど、あれポリゴンで入れたい」. A click a corner, the first corner
    clicked again closes it; what is inside its box but not inside it stays as it was."""
    p, iface, dock, layers, _ = plugin
    book = dock.book
    _things_then_next_image(dock)
    dock.set_area_mode(True)
    assert dock.status.text().startswith("不可範囲（雲など）: 地図のクリックで頂点、ダブルクリック・右クリック・最初の頂点で閉じる")
    assert dock.area_range.text() == "範囲: 未指定（地図のクリックで頂点）"
    dock.map_clicked(139.68, 35.58, None)
    dock.map_clicked(139.80, 35.58, None)
    assert dock.status.text() == "次の頂点をクリック（Backspace で 1 点戻す、Esc で取消）"
    # A corner clicked wrong: Backspace on the map takes it back.
    dock.map_clicked(139.79, 35.69, None)
    assert _key_on_map(dock, Qt.Key.Key_Backspace) and dock.status.text() == "頂点を 1 つ取り消し（残り 2）"
    dock.map_clicked(139.68, 35.70, None)
    assert dock.status.text().startswith("次の頂点をクリック。ダブルクリック・右クリック・最初の頂点で閉じる")
    dock.map_hovered(139.69, 35.69)
    s = dock.scene()
    assert s.area_corners == [(139.68, 35.58), (139.80, 35.58), (139.68, 35.70)] and s.area_pending[-1] == (139.69, 35.69)
    assert dock.area_range.text() == "範囲: 描画中（頂点 3）"
    # Closed by a click on its first corner.
    dock.map_clicked(139.68, 35.58, None)
    ring = [[139.68, 35.58], [139.80, 35.58], [139.68, 35.70], [139.68, 35.58]]
    assert dock.area_ring == ring and dock.status.text() == "範囲を確定（頂点 3）。Enter で記録"
    assert dock.area_range.text() == "範囲: 多角形・頂点 3・約 72 km²"
    dock._submit_area()
    assert not dock.area_mode and dock.status.text() == "不可範囲（雲）を記録（中の前後の画像の対象物 1 件を不可として記録）"
    [area] = book.image_areas()
    assert area.ring == ring and area.unseen == "雲"
    # B and C lie inside its box, not inside it: carried over by 「すべて継続」, A left 不可.
    dock.carry_all()
    assert sorted((o.object_name, o.present, o.unseen) for o in book.here()) == [("A", False, "雲"), ("B", True, ""), ("C", True, "")]
    # Read again from the store as drawn.
    dock.reload()
    assert wait_for(lambda: book.loaded and not dock._running)
    [area] = [a for a in book.image_areas() if a.unseen]
    assert [list(p) for p in area.ring] == ring


def test_clicks_off_the_earth_of_a_utm_map_do_nothing_and_say_why(plugin, monkeypatch):
    """A UTM map zoomed far out: no place under the pointer (QgsCsException before, ありえない操作の検証 2026-12-28)."""
    from qgis.gui import QgsMapMouseEvent
    from qgis.PyQt.QtCore import QEvent

    p, iface, dock, layers, _ = plugin
    _things_then_next_image(dock)
    dock.set_active(True)
    assert wait_for(lambda: dock.active and not dock._running)
    tool, canvas = dock.tool, dock.canvas

    def mouse(kind, x, y, button=Qt.MouseButton.LeftButton):
        return QgsMapMouseEvent(canvas, kind, QPoint(x, y), button, button)

    records = len(dock.book.here())
    # Nothing on the map yet (QGIS just started): no place, no view either.
    with monkeypatch.context() as empty:
        empty.setattr(canvas, "extent", QgsRectangle)
        tool.canvasPressEvent(mouse(QEvent.Type.MouseButtonPress, 30, 30))
        assert dock.status.text() == "地図に表示中のものなし（画像かレイヤーを開くと記録可能）"
        dock.map_input_part._area_view()
        assert dock.map_input_part.area_ring is None and dock.status.text() == "地図に表示中のものなし（画像かレイヤーを開くと指定可能）"
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:32654"))
    canvas.setExtent(QgsRectangle(-3e7, -3e7, 3e7, 3e7))
    for x, y in ((3, 3), (canvas.width() - 3, 3)):
        assert tool._lon_lat(mouse(QEvent.Type.MouseMove, x, y)) is None
        dock.say("")
        tool.canvasMoveEvent(mouse(QEvent.Type.MouseMove, x, y))
        tool.canvasPressEvent(mouse(QEvent.Type.MouseButtonPress, x, y))
        tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, x, y))
        tool.canvasDoubleClickEvent(mouse(QEvent.Type.MouseButtonDblClick, x, y))
        assert dock.rear is None and len(dock.book.here()) == records
        assert "では位置の読み込み不可の場所" in dock.status.text()
    # Pressed on the earth and let go off it: the last place on it counts.
    got = []
    tool._clicked = lambda lon, lat, mark: got.append((lon, lat))
    at = canvas.getCoordinateTransform().transform(4e5, -4e6)
    tool.canvasPressEvent(mouse(QEvent.Type.MouseButtonPress, round(at.x()), round(at.y())))
    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 3, 3))
    assert len(got) == 1 and 130 < got[0][0] < 150 and -45 < got[0][1] < -25


def test_a_polygon_cloud_is_closed_by_a_double_or_right_click_never_crossing_itself(plugin):
    from qgis.gui import QgsMapMouseEvent
    from qgis.PyQt.QtCore import QEvent

    p, iface, dock, layers, _ = plugin
    _things_then_next_image(dock)
    tool, canvas = dock.tool, dock.canvas

    def mouse(kind, x, y, button=Qt.MouseButton.LeftButton):
        return QgsMapMouseEvent(canvas, kind, QPoint(x, y), button, button)

    def click(x, y):
        tool.canvasPressEvent(mouse(QEvent.Type.MouseButtonPress, x, y))
        tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, x, y))

    def right_click(x, y):
        tool.canvasPressEvent(mouse(QEvent.Type.MouseButtonPress, x, y, Qt.MouseButton.RightButton))
        tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, x, y, Qt.MouseButton.RightButton))

    dock.set_area_mode(True)
    assert canvas.mapTool() is tool
    # Two corners do not close.
    click(100, 100)
    click(300, 100)
    right_click(300, 100)
    assert dock.area_ring is None and len(dock.area_points) == 2 and dock.status.text() == "閉じるには頂点 3 つ以上"
    # A double click: its first click is the last corner, the double click closes it, its last release does nothing.
    click(300, 300)
    tool.canvasDoubleClickEvent(mouse(QEvent.Type.MouseButtonDblClick, 300, 300))
    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 300, 300))
    assert dock.area_ring is not None and len(dock.area_ring) == 4 and len(dock.area_points) == 3
    assert dock.area_range.text().startswith("範囲: 多角形・頂点 3・約 ")
    # Backspace opens it again without its last corner.
    assert _key_on_map(dock, Qt.Key.Key_Backspace) and dock.area_ring is None and len(dock.area_points) == 2
    # A figure of eight is not taken.
    click(100, 300)
    click(300, 300)
    right_click(300, 300)
    assert dock.area_ring is None and dock.status.text() == "線が交差（Backspace で頂点を戻して描き直し）"
    # Enter records it once fixed (closed and recorded at once).
    assert _key_on_map(dock, Qt.Key.Key_Backspace) and _key_on_map(dock, Qt.Key.Key_Backspace)
    click(300, 300)
    click(100, 300)
    assert dock.area_ring is None and _key_on_map(dock, Qt.Key.Key_Return)
    assert not dock.area_mode and len(dock.book.image_areas()) == 1
    # Esc lets go of the corners first, then of the mode.
    dock.set_area_mode(True)
    click(100, 100)
    click(300, 100)
    assert _key_on_map(dock, Qt.Key.Key_Escape) and dock.area_mode and dock.area_points == []
    assert dock.status.text().startswith("不可範囲（雲など）: 地図のクリックで頂点")
    assert _key_on_map(dock, Qt.Key.Key_Escape) and not dock.area_mode
    # A pen (mikage-pen) taps: the last corner tapped again closes it.
    dock.set_area_mode(True)
    for lon, lat in ((139.66, 35.56), (139.69, 35.56), (139.69, 35.59)):
        dock.click_on_map(lon, lat)
    dock.click_on_map(139.69, 35.59)
    assert dock.area_ring == [[139.66, 35.56], [139.69, 35.56], [139.69, 35.59], [139.66, 35.56]]
    dock.set_area_mode(False)


def test_a_cloud_over_the_view_or_the_image_is_a_box(plugin):
    """「多角形だけ」 (tsudo 2026-12-15): a box only by 「表示範囲」「画像の範囲」, the corners clicked let go."""
    p, iface, dock, layers, _ = plugin
    _things_then_next_image(dock)
    dock.set_area_mode(True)
    dock.map_clicked(139.68, 35.58, None)
    dock._area_view()
    assert dock.area_points == [] and dock.area_range.text().startswith("範囲: ") and " × " in dock.area_range.text()
    # A click after: a new polygon.
    dock.map_clicked(139.68, 35.58, None)
    assert dock.area_ring is None and dock.area_points == [(139.68, 35.58)] and dock.area_range.text() == "範囲: 描画中（頂点 1）"
    assert _key_on_map(dock, Qt.Key.Key_Backspace) and dock.area_points == [] and dock.area_range.text() == "範囲: 未指定（地図のクリックで頂点）"
    # Enter with nothing drawn says how.
    dock._submit_area()
    assert dock.area_mode and dock.status.text() == "範囲を指定（地図のクリックで頂点、または「表示範囲」「画像の範囲」）"
    dock.set_area_mode(False)


def test_lists_an_image_without_its_file_and_types_a_time(plugin):
    p, iface, dock, layers, _ = plugin
    dock.list_button.setChecked(True)
    dock.list_id.setText("EXT-1")
    dock.list_name.setText("外部")
    dock._list_from_form()
    book = dock.book
    assert book.current.id == "EXT-1" and not book.current.file and dock.time_row.isVisible()
    assert dock.status.text() == "ファイルのない画像 外部 を追加"
    from qgis.PyQt.QtCore import QDateTime

    dock.time_input.setDateTime(QDateTime.fromMSecsSinceEpoch(ms(2, 12)))
    dock._set_image_time()
    assert [i.id for i in book.images] == ["d1.tif", "d2.tif", "EXT-1", "d3.tif"]
    assert not dock.time_row.isVisible()
    assert "EXT-1" in obs_prefs.SettingsPrefs().get("listed_images/ローカル")


def test_saves_csv_adds_layers_and_makes_a_report(plugin):
    p, iface, dock, layers, tmp_path = plugin
    offer(dock.book, "船舶 > 漁船")
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("A")
    dock.kind_input.setText("船舶 > 漁船")
    dock.submit()
    dock.step(1)
    dock.carry(dock.book.living()[0].object_id, True)
    path = dock.save_csv(str(tmp_path / "o.csv"))
    text = open(path, encoding="utf-8").read()
    assert text.startswith("﻿") and text.count("\n") == 3
    made = dock.to_layers()
    assert [x.name() for x in made] == ["観測記録", "観測の流れ"]
    points, lines = made
    assert points.featureCount() == 2 and "kind_2" in points.fields().names()
    assert points.temporalProperties().isActive() and points.temporalProperties().startField() == "image_time"
    assert lines.temporalProperties().mode() == QgsVectorLayerTemporalProperties.TemporalMode.ModeFeatureDateTimeStartAndEndFromFields
    # The report, its map drawn off the main thread.
    dialog = ReportDialog(dock, dock.book, dock.canvas, dock)
    assert dialog.count_label.text() == "対象物 1・記録 2・画像 2"
    got = []
    dialog.make(lambda html, o, image: got.append((html, image)))
    assert wait_for(lambda: got, 10000)
    html, image = got[0]
    assert "<h2>位置</h2>" in html and 'src="data:image/jpeg;base64,' in html and image is not None
    pdf = tmp_path / "r.pdf"
    dialog._pdf(html, dialog.options(), image, str(pdf))
    assert pdf.stat().st_size > 1000


def test_saves_and_reads_an_esri_store_in_tasks(plugin, tmp_path, monkeypatch):
    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    # Another settings file chooses its first store; the Esri stores come first.
    assert dock.store_select.count() == 2 and dock.store_select.currentText() == "共有" and dock.store_set.remote
    assert wait_for(lambda: dock.book.loaded)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("共有の対象物")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert wait_for(lambda: len(layer.rows) == 1)
    assert wait_for(lambda: dock.status.text() == "共有の対象物を記録")
    assert layer.rows[0]["attributes"]["OBSERVER"] == "田中"
    # The report opened again, its last inputs restored: counted while the store is asked, with no error in its slots.
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: errors.append(value))
    first = ReportDialog(dock, dock.book, dock.canvas, dock)
    first.kind_select.setCurrentIndex(1)
    first.memory.save()
    again = ReportDialog(dock, dock.book, dock.canvas, dock)
    assert again.kind_select.currentText() == first.kind_select.currentText() == "船舶"
    assert again.count_label.text() == "観測記録を取得中…" and not errors
    # The classification read again in a task too.
    dock.reload_taxonomy()
    assert wait_for(lambda: dock.status.text().endswith("件を取得"))
    # The local store is the other choice, with its own records.
    dock.store_select.setCurrentIndex(1)
    assert dock.book.label == "ローカル" and dock.book.living() == []
    dock.store_select.setCurrentIndex(0)
    assert [o.object_name for o in living(dock.book.records)] == ["共有の対象物"]


def _click_row(table, row: int, modifier=Qt.KeyboardModifier.NoModifier) -> None:
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifier, table.visualRect(table.model().index(row, 1)).center())


def _chosen_rows(dock) -> list[int]:
    return sorted({i.row() for i in dock.table.selectionModel().selectedRows()})


class _PaintedButton:
    """A button painted in a row of 「この画像」 (ui/row_buttons.py): pressed by a click on it, pressed in as painted."""

    def __init__(self, table, row: int, text: str):
        self.table, self.row = table, row
        self.buttons = table.findChild(RowButtons)
        [self.i] = [i for i, b in enumerate(self.buttons.of(row)) if b.text == text]

    def click(self) -> None:
        at = self.buttons.rects(self.row)[self.i].center()
        QTest.mouseClick(self.table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)

    def isChecked(self) -> bool:  # noqa: N802 (as a QToolButton's)
        return bool(self.buttons.of(self.row)[self.i].checked)


def _flow_button(table, row: int):
    """The 「流れ」 button of a row of 「この画像」."""
    return _PaintedButton(table, row, "流れ")


def test_a_record_clicked_stays_chosen_after_the_read_in_a_task(plugin, tmp_path):
    # 2026-11-09 tsudo: one row clicked in the list was chosen for a moment, then let go. The record opened in the form is
    # read again (an Esri store, in a task), and the list shown anew forgot which row was chosen (and where it was scrolled).
    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    assert wait_for(lambda: dock.book.loaded)
    for name, lon in (("あおば", 139.65), ("いぶき", 139.7), ("うらが", 139.75)):
        dock.set_active(True)
        dock.map_clicked(lon, 35.6, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
        assert wait_for(lambda: not dock._running and not dock._queue)
    assert dock.table.rowCount() == 3
    _click_row(dock.table, 1)
    assert dock.form.isVisible() and dock.pending[2].object_name == "いぶき"
    assert wait_for(lambda: not dock._refreshing and not dock._running and not dock._queue)
    assert _chosen_rows(dock) == [1] and dock.table.currentRow() == 1
    # Ctrl + click adds one; both stay chosen whenever the list is shown again (a save, a refresh, the 通報 read).
    _click_row(dock.table, 2, Qt.KeyboardModifier.ControlModifier)
    dock.render()
    assert _chosen_rows(dock) == [1, 2] and dock.bulk_button.isVisible()
    assert sorted(o.object_name for o in dock.selected_records()) == ["いぶき", "うらが"]
    # Qt answers QApplication.keyboardModifiers() with the last ones it saw (Ctrl): a plain click below the rows lets go
    # of them, or a row clicked in a later test of this process reads as Ctrl + click.
    viewport = dock.table.viewport()
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(2, viewport.height() - 2))


def test_the_rows_chosen_and_the_scroll_stay_while_the_same_list_is_shown_again(plugin):
    p, iface, dock, layers, _ = plugin
    dock.in_view_check.setChecked(False)  # the whole image (「あ」 is west of the map's view)
    book = dock.book
    dock.resize(500, 700)
    for i in range(60):
        book.add(139.6 + i * 0.002, 35.6, object=f"対象物{i:02d}", kind="船舶", activity="停泊")
    dock.render()
    APP.processEvents()
    table, bar = dock.table, dock.table.verticalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(bar.maximum())
    scrolled = bar.value()
    names = [table.item(r, 0).text() for r in range(table.rowCount())]
    sel = table.selectionModel()
    for name in ("対象物57", "対象物59"):
        sel.select(table.model().index(names.index(name), 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    # A record added elsewhere moves the rows: the same records are chosen again, not the same row numbers.
    book.add(139.5, 35.6, object="あ", kind="船舶")
    dock.render()
    assert table.item(0, 0).text() == "あ" and bar.value() == scrolled
    assert sorted(o.object_name for o in dock.selected_records()) == ["対象物57", "対象物59"]
    # Another image: its own list, nothing chosen.
    dock.step(1)
    assert _chosen_rows(dock) == [] and bar.value() == 0
    dock.step(-1)
    assert _chosen_rows(dock) == []
    # 「流れ」 of a row: its thing's flow below the list, the button pressed; the rows chosen stay. Pressed again, it closes.
    _click_row(table, 3)
    _flow_button(table, 3).click()
    chosen = dock.chosen
    assert chosen and dock.flow_box.isVisible() and _flow_button(table, 3).isChecked() and not _flow_button(table, 4).isChecked()
    dock.render()
    assert dock.chosen == chosen and _flow_button(table, 3).isChecked() and _chosen_rows(dock) == [3]
    _flow_button(table, 3).click()
    assert dock.chosen is None and not dock.flow_box.isVisible() and not _flow_button(table, 3).isChecked()


def test_a_things_flow_opens_below_the_list_and_a_row_of_it_clicked_only_goes_to_its_image(plugin):
    # tsudo 2026-11-18: 「モノタブは流れボタンを押したときにそれだけ見れれば十分じゃない？」 (no 「モノ」 tab: a row's 「流れ」
    # shows the flow below the list and the track on the map), and 「ものタブを選んで、下のテーブルで行を選択したら、
    # 入力モードになるんだけど、これは仕様？」 (a look at a flow is not an edit).
    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert book.current.name == "d1.tif"
    first = book.add(139.7, 35.6, object="船A", kind="船舶", activity="停泊")
    dock.step(2)
    assert book.current.name == "d3.tif"
    book.add(139.72, 35.6, object="船A", kind="船舶", activity="航行")
    book.add(139.75, 35.55, object="船B", kind="船舶", activity="停泊")
    dock.render()
    APP.processEvents()
    table = dock.table
    assert not dock.flow_box.isVisible() and not dock.scene().track
    names = [table.item(r, 0).text() for r in range(table.rowCount())]
    _flow_button(table, names.index("船A")).click()
    assert dock.flow_box.isVisible() and dock.flow_box.title().startswith("船A") and dock.steps_table.rowCount() == 2
    # Its track on the map, and where it was in each image.
    assert dock.scene().track == [(139.7, 35.6), (139.72, 35.6)] and len([m for m in dock.scene().marks if m.role == "step"]) == 2
    # Another row's 「流れ」: that thing's flow instead.
    _flow_button(table, names.index("船B")).click()
    assert dock.flow_box.title().startswith("船B") and dock.steps_table.rowCount() == 1 and not dock.scene().track
    _flow_button(table, names.index("船A")).click()
    # A row of the flow clicked goes to that image and shows the record; recording and the form stay off.
    steps = dock.steps_table
    QTest.mouseClick(steps.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, steps.visualRect(steps.model().index(0, 1)).center())
    assert book.current.name == "d1.tif"
    assert not dock.active and not dock.form.isVisible() and not dock.record_button.isChecked()
    assert dock.flow_box.isVisible() and dock.chosen == first.object_id
    assert {i.row() for i in steps.selectionModel().selectedRows()} == {0}
    assert "の画像へ移動。ダブルクリックでこの記録を編集" in dock.status.text()
    # A double click opens the record in the form (and recording, to move it), as before.
    steps.cellDoubleClicked.emit(0, 0)
    assert dock.active and dock.form.isVisible() and dock.pending[2] is not None and dock.pending[2].id == first.id
    dock.set_active(False)
    # × closes it, and its track.
    dock.flow_close.click()
    assert not dock.flow_box.isVisible() and dock.chosen is None and not dock.scene().track


def test_a_things_kind_is_chosen_in_its_flow_level_by_level_as_in_the_form(plugin):
    # tsudo 2026-11-25: 「観測記録の流れの、種別を一気に直せる機能、あそこにツリー選択がほしい」: 「この対象物の詳細 ▸ 種別」 has
    # the form's level buttons (picked over a folding tree), a click puts the kind in the field, 「名前・種別の変更」 saves it.
    p, iface, dock, layers, _ = plugin
    book = dock.book
    for path in (["船舶", "護衛艦"], ["船舶", "補給艦"], ["船舶", "護衛艦", "あきづき型"]):
        assert book.add_class(path)
    book.add(139.7, 35.6, object="船A", kind="船舶", activity="停泊")
    dock.step(1)
    book.add(139.72, 35.6, object="船A", kind="船舶", activity="航行")
    book.add(139.75, 35.55, object="船B", kind="航空機", activity="駐機")
    dock.render()
    APP.processEvents()
    table = dock.table
    names = [table.item(r, 0).text() for r in range(table.rowCount())]
    _flow_button(table, names.index("船A")).click()
    levels = dock.rekind_levels
    # Drawn once 「この対象物の詳細」 is opened, the thing's kind pressed.
    assert not levels.buttons()
    dock.flow_more.set_open(True)
    APP.processEvents()
    assert dock.rekind_input.isVisible() and levels.isVisible()
    assert [(name, chosen) for name, _choices, chosen in levels.drawn] == [("大分類", "船舶"), ("種別", "")]
    assert {"船舶", "航空機", "車両"} <= set(levels.drawn[0][1]) and set(levels.drawn[1][1]) == {"護衛艦", "補給艦"}
    assert [b.isChecked() for b in levels.buttons() if b.text() == "船舶"] == [True]
    levels.press("護衛艦")
    assert dock.rekind_input.text() == "船舶 > 護衛艦"
    assert [(name, chosen) for name, _choices, chosen in levels.drawn] == [("大分類", "船舶"), ("種別", "護衛艦"), ("級", "")]
    levels.press("あきづき型")
    assert dock.rekind_input.text() == "船舶 > 護衛艦 > あきづき型"
    # The pressed one again clears that level and the ones below.
    levels.press("護衛艦")
    assert dock.rekind_input.text() == "船舶"
    # Typed, the levels follow (a kind outside the classification still shows on its level).
    dock.rekind_input.setText("船舶 > 未知の艦")
    assert levels.drawn[1][2] == "未知の艦" and "未知の艦" in levels.drawn[1][1]
    levels.press("補給艦")
    # Nothing saved until 「名前・種別の変更」; then every record of the thing.
    assert {o.kind for o in book.living() if o.object_name == "船A"} == {"船舶"}
    [rename] = [b for b in dock.flow_more.findChildren(QPushButton) if b.text() == "名前・種別の変更"]
    rename.click()
    assert wait_for(lambda: {o.kind for o in book.living() if o.object_name == "船A"} == {"船舶 > 補給艦"})
    assert {o.kind for o in book.living() if o.object_name == "船B"} == {"航空機"}
    # Another thing's flow (「この対象物の詳細」 folded again): its kind, pressed.
    _flow_button(dock.table, [dock.table.item(r, 0).text() for r in range(dock.table.rowCount())].index("船B")).click()
    assert not dock.flow_more.is_open() and dock.rekind_input.text() == "航空機"
    dock.flow_more.set_open(True)
    assert levels.drawn[0][2] == "航空機" and [b.isChecked() for b in levels.buttons() if b.text() == "航空機"] == [True]
    # Folded, its rows hide again (only its own rows are shown or hidden: a level's drop-down is never opened by it).
    dock.flow_more.set_open(False)
    assert not dock.rekind_input.isVisible() and not levels.isVisible()


def test_records_saved_offline_are_told_and_the_dock_keeps_drawing(plugin, tmp_path):
    # Re-check 2026-11-09: the note on what waits once broke every render of the dock (and the map's marks) while offline.
    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}], "localObservations": False}), encoding="utf-8")
    settings.set_config_source(str(config))

    def esri():
        client = EsriClient(p.context.offline.transport(fake))
        client.offline = p.context.offline
        return client

    p.context.esri = esri
    p.context.reload()
    assert wait_for(lambda: dock.book is not None and dock.book.loaded)
    p.offline.act_forced.setChecked(True)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("オフラインの対象物")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert wait_for(lambda: dock.waiting_ids())
    dock.render()
    assert dock.offline_note.isVisibleTo(dock) and "送信待ち 1 件" in dock.offline_note.text()
    assert layer.rows == [] and [o.object_name for o in living(dock.book.records)] == ["オフラインの対象物"]


def test_the_store_chosen_follows_the_settings_file(plugin, tmp_path):
    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    for url in (URL, URL2):
        fake.add_layer(url, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    p.context.esri = lambda: EsriClient(fake)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    b.write_text(json.dumps({"observationStores": [{"label": "部署", "url": URL2}]}), encoding="utf-8")
    assert dock.store_select.currentText() == "ローカル"
    settings.set_config_source(str(a))
    p.context.reload()
    assert dock.store_select.currentText() == "共有" and dock.book.label == "共有"
    # The same file read again keeps what was chosen by hand.
    dock.store_select.setCurrentIndex(1)
    p.context.reload()
    assert dock.store_select.currentText() == "ローカル" and dock.book.label == "ローカル"
    # Another file: its first store, though the local one is in it too.
    settings.set_config_source(str(b))
    p.context.reload()
    assert dock.store_select.currentText() == "部署" and dock.book.label == "部署"
    # The same file with other stores in it: its first store again.
    dock.store_select.setCurrentIndex(1)
    b.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}, {"label": "部署", "url": URL2}]}),
                 encoding="utf-8")
    p.context.reload()
    assert dock.store_select.currentText() == "共有" and dock.store_select.count() == 3
    # No settings file: the local store.
    settings.set_config_source("")
    p.context.reload()
    assert dock.store_select.count() == 1 and dock.book.label == "ローカル"
    assert wait_for(lambda: not dock._running)


def test_local_records_can_be_turned_off_in_the_settings(plugin, tmp_path):
    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}], "localObservations": False}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    # Only the Esri store, chosen in place of the local one.
    assert dock.store_select.count() == 1 and dock.store_set.remote and dock.book.label == "共有"
    assert not dock.store_select.isVisible() and not dock.clear_button.isEnabled()
    # With no Esri store either, nothing can be recorded.
    config.write_text(json.dumps({"localObservations": False}), encoding="utf-8")
    p.context.reload()
    assert dock.sets == [] and dock.book is None
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    assert dock.book is None
    # Turned on again, the local store is back.
    config.write_text(json.dumps({}), encoding="utf-8")
    p.context.reload()
    assert dock.book.label == "ローカル"


def test_opens_a_catalog_image_signed_in_by_an_authcfg(tmp_path):
    path = geotiff(tmp_path / "c.tif")
    layer = image_layer(path, "カタログ画像", image_id="CAT-9", time=ms(5), authcfg="abc1234")
    assert "authcfg='abc1234'" in layer.source() and layer.customProperty(IMAGE_ID) == "CAT-9"
    assert "token" not in layer.source()
    info = observed_image(layer)
    # Named by the catalog's id too (tsudo 2026-11-10: the records' image names were file names for some images).
    assert (info.id, info.name, info.time, info.origin) == ("CAT-9", "CAT-9", ms(5), "layer")
    url = image_layer("https://example.com/c.tif", "遠隔", authcfg="abc1234")
    assert url.source().startswith("/vsicurl/https://example.com/c.tif")


def test_edits_the_classification_as_a_tree(plugin, tmp_path):
    p, iface, dock, layers, _ = plugin
    editor = p.docks["SatObsTaxonomy"]
    offer(dock.book, "船舶 > 支援船")
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("A")
    dock.kind_input.setText("船舶 > 支援船")
    dock.submit()
    dock.edit_taxonomy(["船舶", "支援船"])
    assert editor.isVisible() and editor.selected == "船舶 > 支援船"
    assert editor.tree.currentItem().text(0) == "支援船" and editor.form.isVisible()
    assert editor.form.title() == "船舶 > 支援船（種別）" and editor.levels_note.text() == "階層: 大分類 › 種別 › 級 › 船名"
    # Renamed where it stands: the record follows.
    editor.tree.currentItem().setText(0, "補助艦")
    assert dock.book.living()[0].kind == "船舶 > 補助艦" and editor.selected == "船舶 > 補助艦"
    # A class added below (＋ / Insert), by typing its name in a new row.
    editor.start_add("船舶 > 補助艦")
    adding = editor.tree.currentItem()
    adding.setText(0, "〇〇級")
    assert editor.selected == "船舶 > 補助艦 > 〇〇級" and editor._item_of("船舶 > 補助艦 > 〇〇級") is not None
    # Dragged onto another class: moved below it, the records too.
    editor._dropped("船舶 > 補助艦", "航空機", "inside")
    assert dock.book.living()[0].kind == "航空機 > 補助艦"
    # Reordered among its siblings with Alt+↑.
    editor.select(["車両"])
    editor.reorder(-1)
    tops = [editor.tree.topLevelItem(i).text(0) for i in range(editor.tree.topLevelItemCount())]
    assert tops.index("車両") < tops.index("航空機")
    # Specifications: what a class above says shows until this class says otherwise.
    editor.select(["航空機"])
    editor._spec_inputs["全長"].setText("40")
    editor.apply()
    editor.select(["航空機", "補助艦"])
    assert editor._spec_inputs["全長"].placeholderText() == "40 m（航空機）"
    editor.add_members(["航空機", "補助艦"], ["一号", "二号"])
    assert dock.book.taxonomy()[[t.path for t in dock.book.taxonomy()].index(["航空機", "補助艦"])].members == ["一号", "二号"]
    assert editor.member == "一号" and editor.member_form.isVisible() and not editor.form.isVisible()
    editor.select(["航空機", "補助艦"])
    assert editor.members_line.text() == "一号・二号" and editor.members_label.text() == "既知の個体（2）"
    # A photo from a file, kept in the local GeoPackage.
    from qgis.PyQt.QtGui import QColor, QImage

    png = tmp_path / "p.png"
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    image.save(str(png))
    editor.add_photo_files([str(png)])
    [ref] = [t for t in dock.book.taxonomy() if t.path == ["航空機", "補助艦"]][0].photos
    assert ref.startswith("local:") and editor._pixmap(ref) is not None and editor.photo_layout.count() == 1
    # Search: the matching classes and those above them.
    editor.query.setText("二号")
    assert editor.tree.topLevelItemCount() == 1 and editor.tree.topLevelItem(0).child(0).text(0) == "補助艦"
    editor.query.clear()
    # Deleted in two presses: the records keep the class above.
    editor.select(["航空機", "補助艦"])
    editor._delete_key()
    assert editor._item_of("航空機 > 補助艦") is not None and "再度押すと" in editor.status.text()
    editor._delete_key()
    assert editor._item_of("航空機 > 補助艦") is None and dock.book.living()[0].kind == "航空機"
    # 「全体の諸元の項目…」: one added and saved.
    d = editor.fields_dialog("all")
    d.add_field()
    editor.save_fields("all", d.fields())
    assert dock.book.spec_fields[-1].name == "項目14" and dock.status.text() == "諸元の項目 14 件を設定"
    # 「更新」: the classification as someone else saved it since.
    dock.book.taxonomy_store.save([Taxon(["船舶"]), Taxon(["船舶", "新型"])])
    editor.select(["車両"])
    [refresh] = [b for b in editor.findChildren(QPushButton) if b.text() == "最新を取得"]
    refresh.click()
    assert editor._item_of("船舶 > 新型") is not None and editor.selected is None
    assert dock.status.text().endswith("分類 2 件を取得")


def test_gives_scripts_the_observations_through_plugin_api(plugin, tmp_path):
    p, iface, dock, layers, _ = plugin
    api = p.api
    a = api.add_observation(139.7, 35.6, object="A", kind="船舶")
    assert a["imageName"] == "d1.tif" and [m.label for m in dock.scene().marks] == ["船舶(A)"]
    assert api.observe_image("d2.tif") and dock.book.current.name == "d2.tif"
    area = api.add_unseen_area(bbox=[139.69, 35.59, 139.72, 35.62], reason="雲")
    assert (area["imageId"], area["unseen"]) == ("d2.tif", "雲")
    out = tmp_path / "r.html"
    report = api.observation_report(title="週報", save=str(out))
    assert report["things"] == 1 and 'src="data:image/jpeg;base64,' in out.read_text(encoding="utf-8")
    assert api.observation_report.__doc__.startswith("The report")


def test_gives_scripts_an_esri_store_waiting_for_its_tasks(plugin, tmp_path):
    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    dock.store_select.setCurrentIndex(0)
    # A record is of a class (分類の必須化, 2026-12-24).
    with pytest.raises(RuntimeError, match="分類を選択"):
        p.api.add_observation(139.7, 35.6, object="共有A")
    a = p.api.add_observation(139.7, 35.6, object="共有A", kind="船舶")
    assert len(layer.rows) == 1 and a["objectName"] == "共有A"
    assert p.api.delete_observations(a["id"]) == 1 and p.api.observations(object=a["objectId"]) == []
    # A shared store is not read whole (2026-11-18): a script names what it wants.
    with pytest.raises(ValueError, match="全件は読まない"):
        p.api.observations()
    assert [o["id"] for o in p.api.observations(object=a["objectId"], deleted=True)] == [a["id"]]


def test_the_classification_editor_sets_a_classs_activities(plugin):
    p, iface, dock, layers, tmp_path = plugin
    p.edit_taxonomy(["船舶"])
    editor = p.docks["SatObsTaxonomy"]
    assert editor.activities_input.toPlainText().startswith("停泊")
    editor.activities_input.setPlainText("停泊、曳航")
    editor.apply()
    assert dock.book.activities_for("船舶 > 護衛艦") == (["停泊", "曳航"], ["船舶"])
    dock.book.add_class(["船舶", "護衛艦"])
    p.edit_taxonomy(["船舶", "護衛艦"])
    # Empty: the class above's, shown faintly.
    assert editor.activities_input.toPlainText() == "" and editor.activities_input.placeholderText() == "停泊、曳航（船舶）"


def test_a_record_that_could_not_be_saved_comes_back_in_the_form(plugin, monkeypatch):
    p, iface, dock, layers, tmp_path = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶 > 護衛艦")
    dock.note_input.setText("入港直後")
    # The store refuses (as an Esri store does when the network or the token fails).
    monkeypatch.setattr(type(book), "submit", lambda self, *a, **k: None)
    dock.submit()
    assert dock.form.isVisible() and dock.object_input.text() == "あおば" and dock.note_input.text() == "入港直後"
    assert any("送信待ちに保管" in w.text() for w in iface.bar.items())
    monkeypatch.undo()
    dock.submit()
    assert not dock.form.isVisible() and [o.note for o in book.living()] == ["入港直後"]


def test_the_record_chosen_in_the_list_opens_below_the_list(plugin):
    p, iface, dock, layers, _ = plugin
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.submit()
    dock.parentWidget().resize(400, 300)
    dock.resize(400, 300)
    APP.processEvents()
    # Its row opens the record's form, under the table (above a thing's flow).
    assert dock.table.rowCount() == 1
    dock._row_clicked(0, 0)
    assert dock.form.isVisible() and dock.form.title() == "船舶(あおば)"
    work = dock.work_area.layout()
    order = [work.itemAt(i).widget() for i in range(work.count())]
    assert order.index(dock.table) < order.index(dock.form) < order.index(dock.flow_box)
    APP.processEvents()
    APP.processEvents()
    assert dock.form.y() > dock.table.y()
    # Scrolled to it when the dock is too small to show it all.
    bar = dock.scroll.verticalScrollBar()
    assert bar.maximum() > 0 and bar.value() > 0


def test_the_lists_are_filtered_by_a_top_class(plugin):
    p, iface, dock, layers, _ = plugin
    dock.in_view_check.setChecked(False)  # the whole image (みずほ is east of the map's view)
    offer(dock.book, "船舶 > 護衛艦")
    dock.set_active(True)
    for name, kind, lon in (("あおば", ["船舶", "護衛艦"], 139.7), ("はやて", ["航空機"], 139.8), ("みずほ", ["船舶"], 139.9)):
        dock.map_clicked(lon, 35.6, None)
        dock.object_input.setText(name)
        dock.choose_kind(kind)
        dock.submit()

    def names():
        return sorted(dock.table.item(r, 0).text() for r in range(dock.table.rowCount()))

    # The count where the tab said it (tsudo 2026-11-18: no tabs).
    assert dock.class_filter_row.isVisible() and dock.count_label.text() == "この画像 3 件"
    combo = dock.root_filter
    roots = [combo.itemData(i) for i in range(combo.count())]
    assert roots[0] == "" and {"船舶", "航空機", "車両"} <= set(roots)
    assert names() == ["あおば", "はやて", "みずほ"]
    # Only the ships, of how many.
    combo.setCurrentIndex(combo.findData("船舶"))
    combo.activated.emit(combo.currentIndex())
    assert names() == ["あおば", "みずほ"] and dock.count_label.text() == "この画像 2 / 3 件"
    dock.filter_root("航空機")
    assert names() == ["はやて"]
    # A class below (「分類体系の編集」's 「この画像で絞り込み」) shows its top class and the path.
    editor = p.docks["SatObsTaxonomy"]
    editor.select(["船舶", "護衛艦"])
    [narrow] = [b for b in editor.findChildren(QPushButton) if b.text() == "この画像で絞り込み"]
    narrow.click()
    assert dock.class_filter == ["船舶", "護衛艦"]
    assert names() == ["あおば"] and combo.currentData() == "船舶" and "護衛艦" in dock.class_filter_label.text()
    # Nothing of a top class: says so; × shows all again.
    dock.filter_root("車両")
    assert dock.table.rowCount() == 1 and "絞り込み" in dock.table.item(0, 0).text() and dock.count_label.text() == "この画像 0 / 3 件"
    dock.unfilter_button.click()
    assert names() == ["あおば", "はやて", "みずほ"] and combo.currentData() == "" and dock.count_label.text() == "この画像 3 件"
    # The classes are edited in 「分類体系の編集」, opened from 「管理」 (at the class shown).
    dock.filter_root("船舶")
    dock.tabs.setCurrentIndex(dock.manage_tab)
    assert dock.taxonomy_button.isVisible() and dock.taxonomy_button.text() == "分類体系の編集…"
    editor.hide()
    dock.taxonomy_button.click()
    assert editor.isVisible() and editor.selected == "船舶"


def test_carry_all_keeps_to_the_top_class_shown(plugin):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    for name, kind, lon in (("A", "船舶", 139.70), ("B", "航空機", 139.71), ("C", "船舶", 139.76), ("D", "航空機", 139.77)):
        dock.map_clicked(lon, 35.60, None)
        dock.object_input.setText(name)
        dock.kind_input.setText(kind)
        dock.submit()
    dock.step(1)
    dock.filter_root("船舶")
    # Only the ships count, and only they are recorded; the aircraft stay as they were.
    assert dock.carry_label.text() == "前後の画像の対象物 2 件"
    dock.carry_all()
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", True), ("C", True)]
    # Unfiltered again: the aircraft are still to be done.
    dock.filter_root(None)
    assert dock.carry_label.text() == "前後の画像の対象物 2 件" and dock.carry_all_button.isVisibleTo(dock)
    dock.carry_all()
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", True), ("B", True), ("C", True), ("D", True)]


def test_absent_all_records_every_thing_shown_as_gone(plugin):
    """「すべて消失」: every carried-over thing the list shows is recorded as gone here."""
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    for name, kind, lon in (("A", "船舶", 139.70), ("B", "航空機", 139.71), ("C", "船舶", 139.76), ("D", "航空機", 139.77)):
        dock.map_clicked(lon, 35.60, None)
        dock.object_input.setText(name)
        dock.kind_input.setText(kind)
        dock.submit()
    dock.step(1)
    assert dock.absent_all_button.isVisibleTo(dock) and dock.absent_all_button.text() == "すべて消失"
    dock.filter_root("船舶")
    assert dock.carry_label.text() == "前後の画像の対象物 2 件" and dock.absent_all_button.isVisibleTo(dock)
    dock.absent_all()
    assert dock.status.text() == "2 の対象物を消失として記録"
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", False), ("C", False)]
    # Unfiltered again: the aircraft are still to be done.
    dock.filter_root(None)
    assert dock.carry_label.text() == "前後の画像の対象物 2 件" and dock.absent_all_button.isVisibleTo(dock)
    dock.carry(next(c.source.object_id for c in book.carried() if c.source.object_name == "D"))
    dock.absent_all()
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", False), ("B", False), ("C", False), ("D", True)]
    assert dock.carry_label.text() == "" and not dock.absent_all_button.isVisibleTo(dock)


def test_several_rows_chosen_carry_or_lose_just_those(plugin):
    """
    「選択を継続」「選択を消失」 (tsudo 2026-12-11): with two rows or more chosen in the list, the buttons record only the
    things of the images before chosen; one row chosen, or only this image's records, 「すべて」 as before.
    """
    from qgis.PyQt.QtCore import QItemSelectionModel

    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    for name, lon in (("A", 139.70), ("B", 139.71), ("C", 139.76), ("D", 139.77)):
        dock.map_clicked(lon, 35.60, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
    dock.step(1)
    ids = {c.source.object_name: c.source.object_id for c in book.carried()}

    def choose(*keys: str) -> None:
        dock.table.clearSelection()
        model, last = dock.table.model(), dock.table.columnCount() - 1
        for key in keys:
            r = dock._row_keys.index(key)
            dock.table.selectionModel().select(model.index(r, 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        assert len(dock.table.selectionModel().selectedRows()) == len(keys)

    # One row chosen: 「すべて」 still.
    choose(f"c:{ids['A']}")
    assert (dock.carry_all_button.text(), dock.absent_all_button.text()) == ("すべて継続", "すべて消失")
    assert dock.carry_label.text() == "前後の画像の対象物 4 件"
    # Two: 「選択を継続」「選択を消失」, and only they are recorded.
    choose(f"c:{ids['A']}", f"c:{ids['C']}")
    assert (dock.carry_all_button.text(), dock.absent_all_button.text()) == ("選択を継続", "選択を消失")
    assert dock.carry_label.text() == "前後の画像の対象物 4 件・選択 2 件" and dock.carry_all_button.isVisibleTo(dock)
    assert "一覧で選択した" in dock.carry_all_button.toolTip()
    dock.carry_all()
    assert dock.status.text() == "2 の対象物を継続として記録"
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", True), ("C", True)]
    # The rows recorded are this image's now: nothing chosen is carried over, so 「すべて」 again.
    assert (dock.carry_all_button.text(), dock.carry_label.text()) == ("すべて継続", "前後の画像の対象物 2 件")
    # A record of this image and a thing of the image before chosen: just that thing.
    here_a = next(o for o in book.here() if o.object_name == "A")
    choose(f"o:{here_a.id}", f"c:{ids['B']}")
    assert dock.absent_all_button.text() == "選択を消失" and dock.carry_label.text() == "前後の画像の対象物 2 件・選択 1 件"
    dock.absent_all()
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", True), ("B", False), ("C", True)]
    # Only this image's records chosen: 「すべて」 (the records have their own buttons).
    here_b = next(o for o in book.here() if o.object_name == "B")
    choose(f"o:{here_a.id}", f"o:{here_b.id}")
    assert dock.carry_all_button.text() == "すべて継続" and dock.carry_label.text() == "前後の画像の対象物 1 件"
    dock.carry_all()
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", True), ("B", False), ("C", True), ("D", True)]
    assert not dock.carry_all_button.isVisibleTo(dock)


def test_a_thing_of_an_image_after_is_not_there_yet(plugin):
    """
    不在 (tsudo 2026-12-18: 「すでに記録がある画像の前の画像にも今、消失オプションが出ると思うんだけど、これ直感的には
    消失じゃなくて不在？」, card 「場面で言い分ける」): a thing recorded only on a later image is 「不在」 on an earlier one
    (its row, the form, 「すべて」; mixed with things of the image before: 「すべて消失・不在」), and its record says so in
    the list, on the map and in its flow. An image before a 不在 does not offer it; one between it and day 3 still would.
    """
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)

    def record(name: str, lon: float) -> None:
        dock.map_clicked(lon, 35.60, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()

    record("A", 139.70)
    dock.step(2)
    record("B", 139.72)
    record("C", 139.74)
    dock.step(-1)
    assert book.current.name == "d2.tif"

    def row_buttons() -> dict:
        found = dock.table.findChild(RowButtons)
        return {dock.table.item(r, 0).text(): [b.text for b in found.of(r)] for r, key in enumerate(dock._row_keys) if key.startswith("c:")}

    assert row_buttons() == {"A": ["継続", "消失"], "B": ["継続", "不在"], "C": ["継続", "不在"]}
    assert dock.absent_all_button.text() == "すべて消失・不在" and "不在（後の画像だけの対象物）" in dock.absent_all_button.toolTip()
    # The form: 「不在」 for B, 「消失」 for A.
    sources = {c.source.object_name: c.source for c in book.carried()}
    dock.open_form(sources["A"].lon, sources["A"].lat, source=sources["A"])
    assert dock.absent_button.text() == "消失"
    dock.close_form()
    dock.open_form(sources["B"].lon, sources["B"].lat, source=sources["B"])
    assert (dock.absent_button.text(), dock.absent_button.toolTip()) == ("不在", "この画像での不在（いない）を記録。消失は、見えたあとの最初の 1 回のみ")
    dock.submit(False)
    assert dock.status.text() == "B（不在）を記録"
    gone_b = next(o for o in book.here() if o.object_name == "B")
    row = dock._row_keys.index(f"o:{gone_b.id}")
    assert dock.table.item(row, 2).text() == "不在"
    assert any(m.label == "船舶(B)（不在）" for m in dock._base_scene().marks)
    # Its flow: 不在 then seen.
    dock.toggle_flow(gone_b.object_id)
    assert [dock.steps_table.item(r, 1).text() for r in range(dock.steps_table.rowCount())] == ["不在", "—"]
    dock.toggle_flow(gone_b.object_id)
    # Day 1: A is recorded there; B was not there yet on day 2, so not offered; C only: 「すべて不在」.
    dock.step(-1)
    assert [c.source.object_name for c in book.carried()] == ["C"] and dock.absent_all_button.text() == "すべて不在"
    dock.absent_all()
    assert dock.status.text() == "1 の対象物を不在として記録"
    # Day 2 again: C is offered still (between its 不在 and day 3), its row 「不在」.
    dock.step(1)
    assert row_buttons() == {"A": ["継続", "消失"], "C": ["継続", "不在"]}


def test_the_list_keeps_to_the_maps_view(plugin):
    """
    「一覧は地図の表示範囲の記録のみ」 (tsudo 2026-12-15, on unless turned off in 管理 ▸ 設定): the list shows what the
    map shows and follows it once still; the form's record and the rows chosen stay; 「すべて継続」「すべて消失」 read
    「範囲内を継続」「範囲内を消失」 and record only the things in view (the card's 「範囲内だけ」).
    """
    from qgis.core import QgsRectangle
    from qgis.PyQt.QtCore import QItemSelectionModel

    from mikage.qgis_io.prefs import observations as obs_prefs

    p, iface, dock, layers, _ = plugin
    book = dock.book
    canvas = iface.canvas
    assert dock.in_view_check.isChecked() and obs_prefs.list_in_view()
    dock.set_active(True)
    for name, lon in (("A", 139.62), ("B", 139.64), ("C", 139.76), ("D", 139.78)):
        dock.map_clicked(lon, 35.60, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
    dock.set_active(False)

    def names() -> list[str]:
        return sorted(o.object_name for r in dock._row_records for o in r)

    def look(west: float, east: float) -> None:
        canvas.setExtent(QgsRectangle(west, 35.55, east, 35.65))
        assert dock._view_timer.isActive()  # follows once the map is still
        dock._view_settled()

    assert names() == ["A", "B", "C", "D"] and dock.count_label.text() == "この画像 4 件"
    look(139.60, 139.68)
    assert names() == ["A", "B"] and dock.count_label.text() == "表示範囲 2 / この画像 4 件"
    assert "表示範囲" in dock.count_label.toolTip()
    # A move that shows the same records does not show the list anew.
    shown = []
    real = dock.render
    dock.render = lambda: (shown.append(1), real())[1]
    try:
        look(139.605, 139.685)
        assert not shown
        look(139.70, 139.80)
        assert shown and names() == ["C", "D"]
    finally:
        dock.render = real
    # Nothing in view: said so, with the image's count.
    look(139.90, 139.95)
    assert dock.table.rowCount() == 1 and dock.table.item(0, 0).text().startswith("表示範囲に記録なし（この画像 4 件）")
    # The rows chosen stay out of view (Ctrl + click, then the map moved).
    look(139.60, 139.80)
    a = next(o for o in book.here() if o.object_name == "A")
    c = next(o for o in book.here() if o.object_name == "C")
    dock.table.clearSelection()
    model, last = dock.table.model(), dock.table.columnCount() - 1
    for key in (f"o:{a.id}", f"o:{c.id}"):
        r = dock._row_keys.index(key)
        dock.table.selectionModel().select(model.index(r, 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    look(139.75, 139.80)
    assert names() == ["A", "C", "D"] and {r.row() for r in dock.table.selectionModel().selectedRows()} == {
        dock._row_keys.index(f"o:{a.id}"), dock._row_keys.index(f"o:{c.id}")}
    dock.table.clearSelection()
    # The record open in the form stays too.
    dock.open_record(a)
    look(139.75, 139.80)
    assert "A" in names() and "B" not in names()
    dock.close_form()

    # The image after: the things carried over in view only, and 「範囲内を継続」 records just those.
    dock.step(1)
    look(139.60, 139.68)
    assert dock.carry_label.text() == "前後の画像の対象物 2 件（範囲外 2 件）"
    assert (dock.carry_all_button.text(), dock.absent_all_button.text()) == ("範囲内を継続", "範囲内を消失")
    assert "地図の表示範囲にある" in dock.carry_all_button.toolTip()
    dock.carry_all()
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", True), ("B", True)]
    # Panned to the rest: 「すべて」 again (all that is left is in view), and the list shows the image's records in view.
    look(139.70, 139.80)
    assert (dock.carry_all_button.text(), dock.carry_label.text()) == ("すべて継続", "前後の画像の対象物 2 件")
    assert dock.count_label.text() == "表示範囲 0 / この画像 2 件"
    dock.absent_all()
    assert sorted((o.object_name, o.present) for o in book.here()) == [("A", True), ("B", True), ("C", False), ("D", False)]

    # Turned off: the whole image, kept for next time; the map's moves leave the list alone.
    dock.in_view_check.setChecked(False)
    assert not obs_prefs.list_in_view()
    assert names() == ["A", "B", "C", "D"] and dock.count_label.text() == "この画像 4 件"
    canvas.setExtent(QgsRectangle(139.60, 35.55, 139.68, 35.65))
    assert not dock._view_timer.isActive()
    dock.in_view_check.setChecked(True)
    assert obs_prefs.list_in_view() and names() == ["A", "B"]


def test_others_records_are_read_quietly(plugin, tmp_path):
    """観測記録の読み直し: another computer's record shows after a refresh; a form opened on a record they changed is filled again."""
    from dataclasses import replace

    from mikage.core.obs.flows import now_ms
    from mikage.core.obs.model import observation_store_of
    from mikage.core.obs.stores import EsriObservationStore

    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL, "refreshMinutes": 2}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    assert wait_for(lambda: dock.book.loaded)
    assert dock._refresh_timer.isActive() and dock._refresh_timer.interval() == 120_000
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("共有の対象物")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert wait_for(lambda: dock.status.text() == "共有の対象物を記録")
    theirs = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
    [mine] = theirs.load()
    theirs.save([replace(mine, note="鈴木の備考", updated_by="鈴木", updated_at=now_ms() + 1000)])
    # Opened before their change, nothing typed yet: filled again with theirs.
    dock.open_form(mine.lon, mine.lat, editing=dock.book.record(mine.id))
    assert wait_for(lambda: dock.note_input.text() == "鈴木の備考")
    assert dock.pending[2].note == "鈴木の備考"
    dock.close_form()
    # A record of theirs: shown after the quiet read (on another image, at most every 30 s; forced here).
    theirs.save([replace(mine, id="theirs-1", object_id="B", object_name="鈴木の対象物", updated_at=now_ms())])
    dock.refresh(force=True)
    assert wait_for(lambda: any(o.object_name == "鈴木の対象物" for o in dock.book.records))


def test_a_read_asked_while_one_reads_is_done_after_it(plugin, tmp_path, monkeypatch):
    """
    観測記録の読み直し: a read asked (a record opened to change, after a
    conflict…) while a quiet read is still going, which read before what is
    asked for, is done once more after it, not dropped; another store chosen
    meanwhile is not held back by it.
    """
    import threading

    from mikage.core.obs.flows import now_ms
    from mikage.core.obs.model import observation_store_of
    from mikage.core.obs.stores import EsriObservationStore
    from mikage.tests.test_obs import obs

    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    assert wait_for(lambda: dock.book.loaded)
    book = dock.book
    theirs = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
    # The first read is slow to end (a busy computer): it has read, and ends only once let go.
    read, let_go, real, reads = threading.Event(), threading.Event(), book.refresh, []

    def slow():
        said = real()
        reads.append(said)
        if len(reads) == 1:
            read.set()
            let_go.wait(10)
        return said

    monkeypatch.setattr(book, "refresh", slow)
    dock.refresh(force=True)
    assert wait_for(read.is_set)
    theirs.save([obs(id="theirs-1", object_id="B", object_name="鈴木の対象物", updated_by="鈴木", updated_at=now_ms())])
    dock.refresh(force=True)  # asked while the first one has not ended
    let_go.set()
    assert wait_for(lambda: any(o.object_name == "鈴木の対象物" for o in book.records))
    assert wait_for(lambda: not dock._refreshing and not dock._running and not dock._queue) and len(reads) == 2
    # Another store chosen while one reads: its own reads are not held back.
    read.clear(), let_go.clear(), reads.clear()
    dock.refresh(force=True)
    assert wait_for(read.is_set) and dock._refreshing
    dock.store_select.setCurrentIndex(1)
    assert dock.book is not book and not dock._refreshing
    let_go.set()
    assert wait_for(lambda: not dock._running and not dock._queue) and not dock._refreshing


def test_records_not_saved_are_kept_sent_again_and_never_twice(plugin, monkeypatch):
    """Records not saved: kept in 送信待ち when the save fails, even with another form open; sent again with the same id."""
    from mikage.core.obs.book import ObservationBook
    from mikage.core.obs.drafts import OutboxDrafts

    p, iface, dock, layers, tmp_path = plugin
    book = dock.book
    real_save = book.store.save

    def refuse(records):
        raise OSError("ネットワークに接続できません")

    monkeypatch.setattr(book.store, "save", refuse)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.note_input.setText("一つ目")
    dock.submit()
    assert dock.form.isVisible() and dock.note_input.text() == "一つ目"
    assert dock.drafts_button.isVisible() and dock.drafts_button.text() == "送信待ち 1 件…"
    first = book.drafts()[0]
    assert first.record.object_name == "あおば" and "ネットワーク" in first.reason
    # The same list as the status bar's: the outbox of the offline work.
    assert p.offline.work.counts() == {"draft": 1} and p.offline.button.text() == "送信待ち 1 件"
    # Sent again from the form: the same record (not a second one), still failing.
    dock.submit()
    assert [d.id for d in book.drafts()] == [first.id]
    # Given up in the form (Esc): still kept; another one failing is kept beside it.
    dock.close_form()
    dock.map_clicked(139.71, 35.61, None)
    dock.object_input.setText("いなづま")
    dock.kind_input.setText("船舶")
    dock.note_input.setText("二つ目")
    dock.submit()
    assert len(book.drafts()) == 2 and dock.drafts_button.text() == "送信待ち 2 件…"
    dock.close_form()
    # Kept in the offline work's file: another book of the same store (QGIS started again) has them.
    again = ObservationBook(book.store, book.area_store, book.taxonomy_store, book.vocabulary, prefs=obs_prefs.SettingsPrefs(),
                            drafts=OutboxDrafts(p.offline.work))
    assert [d.record.note for d in again.drafts()] == ["一つ目", "二つ目"]
    # The network is back: one opened in the form and saved, the other sent from the list.
    monkeypatch.setattr(book.store, "save", real_save)
    dialog = dock.open_drafts()
    assert dialog is p.offline.dialog and dialog.tree.topLevelItemCount() == 2
    assert all(dialog.tree.topLevelItem(i).text(4).startswith("保存に失敗") for i in range(2))
    assert dock.open_draft(first.id) and dock.note_input.text() == "一つ目"
    dock.submit()
    assert [o.id for o in book.living()] == [first.id]
    assert len(book.drafts()) == 1 and dialog.tree.topLevelItemCount() == 1
    reports = []
    dialog.controller.upload(then=reports.append)
    assert wait_for(lambda: reports and not p.offline.uploading)
    assert reports[0].sent == {"observation": 1} and p.offline.work.total() == 0
    assert wait_for(lambda: sorted(o.note for o in dock.book.living()) == ["一つ目", "二つ目"])
    assert not dock.drafts_button.isVisible() and not p.offline.button.isVisible()


@pytest.fixture
def bare(tmp_path):
    """The plugin with no image open: nothing chosen in 「観測記録」."""
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")

    iface = FakeIface()
    p = small_plugin(iface, Observations)
    p.initGui()
    dock = p.api.observation_dock
    dock.show()
    yield p, iface, dock, tmp_path
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def _listed(image_id: str, day: int):
    from mikage.core.listed_image import ListedImage

    return ListedImage(image_id, image_id, ms(day), [139.6, 35.5, 139.8, 35.7])


def _idle(dock) -> bool:
    """Only the note shown: no list, no form, no recording (the image row and ＋ stay)."""
    return (dock.idle_note.isVisible() and not dock.work_area.isVisible() and not dock.table.isVisible() and not dock.class_filter_row.isVisible()
            and not dock.form.isVisible() and not dock.record_button.isVisible()
            and dock.list_button.isVisible() and not dock.active)


def test_with_no_image_chosen_only_a_note_is_shown_and_the_records_are_not_read(bare):
    """
    tsudo 2026-11-10: with no image chosen the dock showed empty lists (every
    record read for 「対象物」) and could be worked on: now only a note, and the
    records are read once an image is chosen (or something asks for them all).
    """
    p, iface, dock, tmp_path = bare
    book = dock.book
    assert book.current is None and not book.loaded
    assert _idle(dock) and "ここに記録の一覧と入力欄を表示" in dock.idle_note.text() and not dock.only.isEnabled()
    # Nothing to record on: R and A say so (in the note).
    dock.set_active(True)
    dock.set_area_mode(True)
    assert not dock.active and not dock.area_mode and "画像なし" not in dock.idle_note.text()
    # 「再読み込み」 (and the work kept offline sent) leaves them unread too.
    dock.reload()
    assert not book.loaded and dock.overlay.scene_.marks == []
    # 「ファイルなしで記録」 from the catalog: the image chosen, its list and the recording shown, the records read.
    dock.list_catalog_images([_listed("IMG1", 1)])
    assert book.loaded and book.current.id == "IMG1"
    assert dock.work_area.isVisible() and dock.table.isVisible() and not dock.idle_note.isVisible() and dock.only.isEnabled()
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert [o.object_name for o in book.living()] == ["あおば"]
    # A form open and recording on, then the image taken off the list: all of it ends, the note again.
    dock.map_clicked(139.71, 35.61, None)
    assert dock.form.isVisible() and dock.active
    dock._unlist()
    assert book.current is None and _idle(dock) and dock.pending is None
    assert iface.canvas.mapTool() is not dock.tool


def test_what_uses_every_record_reads_them_when_none_is_chosen(bare):
    """書き出し, 分類体系, scripts…: the records not read (no image chosen) are read for them, then they go on."""
    p, iface, dock, tmp_path = bare
    dock.list_catalog_images([_listed("IMG1", 1)])
    dock.set_active(True)
    for name, lon in (("あおば", 139.7), ("いぶき", 139.75)):
        dock.map_clicked(lon, 35.6, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
    dock._unlist()
    dock.reset_stores()  # as in a later session: the store's records not read
    assert _idle(dock) and not dock.book.loaded
    # The local store reads at once: 書き出し counts them.
    export = dock.open_export()
    assert dock.book.loaded and export.count_label.text() == "該当する記録 2 件"
    export.close()
    dock.reset_stores()
    assert len(p.api.observations()) == 2 and dock.book.loaded
    dock.reset_stores()
    assert len(dock.read_now().records) == 2
    assert _idle(dock)


def test_an_esri_store_is_not_asked_until_an_image_is_chosen(bare):
    p, iface, dock, tmp_path = bare
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    assert dock.store_set.remote and _idle(dock)

    def queries() -> int:
        return sum(1 for url, _form in fake.asked if url == URL + "/query")

    APP.processEvents()
    assert queries() == 0 and not dock.book.loaded
    dock.list_catalog_images([_listed("IMG1", 1)])
    assert wait_for(lambda: dock.book.loaded) and queries() > 0
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("共有の対象物")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert wait_for(lambda: len(layer.rows) == 1)
    assert wait_for(lambda: not dock._running and not dock._queue)
    dock._unlist()
    dock.reset_stores()
    # The image left starts a quiet read of others' records (他の人の記録の取得) on the store as it was: let it end first.
    # (On GitHub's slower machines its query came after `asked` was counted, every run, 2026-12-18.)
    assert wait_for(lambda: not dock._running and not dock._queue)
    asked = queries()
    APP.processEvents()
    assert _idle(dock) and not dock.book.loaded and queries() == asked
    # 書き出し: read in a task, counted once read (a shared store: from today by default, so this image's period here).
    export = dock.open_export()
    export.start_edit.setDateTime(QDateTime.fromMSecsSinceEpoch(ms(1) - 3_600_000))
    assert export.count_label.text() in ("観測記録を取得中…", "該当する記録 1 件")
    assert wait_for(lambda: export.count_label.text() == "該当する記録 1 件")
    export.close()
    # The classification editor: its tree once read (a class's records are renamed with it).
    dock.reset_stores()
    taxonomy = p.docks["SatObsTaxonomy"]
    dock.edit_taxonomy(None)
    # (Read in a task: 「観測記録を取得中…」 with an empty tree until then.)
    assert taxonomy.isVisible() and (taxonomy.note.text() == "観測記録を取得中…") == (taxonomy.tree.topLevelItemCount() == 0)
    assert wait_for(lambda: dock.book.loaded) and wait_for(lambda: taxonomy.tree.topLevelItemCount() > 0)
    # (A shared store: the counts are of the records read, around the images opened.)
    assert taxonomy.note.text().startswith("保存先: ") and taxonomy.note.text().endswith("分類（対象物と記録の数は取得した分だけ: 開いた画像とその周辺）")


@pytest.mark.parametrize("configured", [["船舶"], []])
def test_the_classification_that_cannot_be_read_says_why(bare, configured):
    """The configured classes shown for the store's without a word, or an empty tree 「分類なし」 (tsudo 2026-12-28, 一覧の中に理由を出す)."""
    p, _iface, dock, tmp_path = bare
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    book = dock.book
    book.vocabulary = replace(book.vocabulary, taxonomy=[t for t in book.vocabulary.taxonomy if t.path[0] in configured])
    book._taxonomy = list(book.vocabulary.taxonomy)
    down = [True]
    load = book.taxonomy_store.load

    def reading():
        if down[0]:
            raise EsriError("停止中")
        return load()

    book.taxonomy_store.load = reading
    taxonomy = p.docks["SatObsTaxonomy"]
    dock.edit_taxonomy(None)
    assert taxonomy.tree.empty.shown_text() == "分類体系を取得中…"
    assert wait_for(lambda: dock.book.loaded and not dock._running and not dock._queue)
    assert taxonomy.note.text().startswith("分類体系の取得に失敗: 停止中") and "設定ファイルの分類を表示中" in taxonomy.note.text()
    assert (taxonomy.tree.topLevelItemCount() > 0) == bool(configured)
    assert taxonomy.tree.empty.shown_text() == ("" if configured else "分類体系の取得に失敗: 停止中（「最新を取得」で再取得）")
    # 「最新を取得」, the server back.
    down[0] = False
    taxonomy.reload_button.click()
    assert wait_for(lambda: taxonomy.note.text().startswith("保存先: "))
    taxonomy.query.setText("ない分類")
    assert taxonomy.tree.topLevelItemCount() == 0
    assert taxonomy.tree.empty.shown_text() == ("該当する分類なし（全 %d 件）。絞り込み中: 「ない分類」" % len(book.taxonomy()) if configured else
                                           "分類の登録なし（「＋ 大分類」で追加）")


def test_the_export_of_a_shared_store_reads_again_when_opened_again(bare):
    p, iface, dock, tmp_path = bare
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    dock.list_catalog_images([_listed("IMG1", 1)])
    assert wait_for(lambda: dock.book.loaded and not dock._running and not dock._queue)
    dock.set_active(True)

    def record(name, lon):
        dock.map_clicked(lon, 35.6, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
        assert wait_for(lambda: name in [r["attributes"]["OBJECT_NAME"] for r in layer.rows] and not dock.sending_ids())
        assert wait_for(lambda: not dock._running and not dock._queue)

    def counted(n):
        export = dock.open_export()
        export.start_edit.setDateTime(QDateTime.fromMSecsSinceEpoch(ms(1) - 3_600_000))
        assert wait_for(lambda: export.count_label.text() == f"該当する記録 {n} 件"), export.count_label.text()
        return export

    record("あおば", 139.7)
    counted(1).close()
    # Recorded since: the same period opened again counts it (not the records read before).
    record("いぶき", 139.75)
    export = counted(2)
    # A question left unanswered for a store left (the dock drops its answer): not 「取得中…」 for good.
    export._read, export._asking = (None, []), (object(), None)
    export.count()
    assert wait_for(lambda: export.count_label.text() == "該当する記録 2 件"), export.count_label.text()
    export.close()


def test_a_background_map_is_not_an_image(bare):
    """
    tsudo 2026-11-11: with only a background map (tiles) in the project the
    dock listed it as 「日時不明  {y}.png」, chose it, showed the lists and read
    every record. Tiles, WMS and map services are not images; the note stays.
    """
    from mikage.qgis_io.obs_images import open_images

    p, iface, dock, tmp_path = bare
    project = QgsProject.instance()
    tiles = QgsRasterLayer("type=xyz&url=https://example.com/xyz/std/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmax=18&zmin=2", "地理院地図", "wms")
    assert tiles.isValid()
    project.addMapLayer(tiles)
    dock.refresh_images()
    assert open_images() == [] and dock.book.images == [] and dock.image_select.count() == 0
    assert _idle(dock) and not dock.book.loaded
    # The background map chosen in the layers panel: still no image.
    iface.setActiveLayer(tiles)
    assert dock.book.current is None and _idle(dock)
    # An image opened over it: that one only.
    image = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
    project.addMapLayer(image)
    assert [i.name for i in dock.book.images] == ["d1.tif"] and dock.book.current.layer_id == image.id()
    assert dock.work_area.isVisible() and dock.book.loaded
    # A catalog image that a server draws (its id set when opened) is still one.
    served = QgsRasterLayer("type=xyz&url=https://example.com/img/%7Bz%7D/%7Bx%7D/%7By%7D.png", "S1", "wms")
    served.setCustomProperty(IMAGE_ID, "S1")
    project.addMapLayer(served)
    assert sorted(i.id for i in dock.book.images) == ["S1", "d1.tif"]


# ---- 操作性点検 (tsudo 2026-11-23): which raster is the image, the image seen, the form and the list ----------------


def test_a_background_geotiff_is_not_an_image_unless_made_one(bare):
    """
    操作性点検 1: a GeoTIFF without a time (a background map) was the image
    recorded on (「日時不明 basemap.tif」), reached by ▶ and hidden by
    「この画像のみ」. Now an image is one from the catalog, one whose time can
    be read, or one made so in the layer panel (「観測記録の画像にする」).
    """
    p, iface, dock, tmp_path = bare
    book = dock.book
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    base = QgsRasterLayer(geotiff(tmp_path / "basemap.tif"), "背景地図")
    project.addMapLayer(base)
    assert book.images == [] and book.current is None and _idle(dock)
    iface.setActiveLayer(base)
    assert book.current is None and not dock.record_on_action.isChecked()
    # The right-click entry is on the rasters it applies to.
    assert (dock.record_on_action, QgsMapLayerType.RasterLayer) in iface.layer_actions
    assert base in iface.layer_action_layers[id(dock.record_on_action)]
    # An image over it: that one only; 「この画像のみ」 leaves the background as it is.
    image = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
    project.addMapLayer(image)
    assert [i.name for i in book.images] == ["d1.tif"] and book.current.layer_id == image.id()
    iface.setActiveLayer(base)
    assert book.current.layer_id == image.id()
    dock.only.setChecked(True)
    assert root.findLayer(base.id()).itemVisibilityChecked() and root.findLayer(image.id()).itemVisibilityChecked()
    dock.only.setChecked(False)
    # Made an image: listed without a time (to type one), and recorded on.
    dock.record_on_action.trigger()
    assert dock.record_on_action.isChecked() and [i.name for i in book.images] == ["d1.tif", "背景地図"]  # (its layer's name: R12)
    assert book.current.layer_id == base.id() and book.current.time is None and dock.time_row.isVisible()
    # And a background again.
    dock.record_on_action.trigger()
    assert [i.name for i in book.images] == ["d1.tif"] and book.current.layer_id == image.id()
    # An image with a time made a background.
    iface.setActiveLayer(image)
    assert dock.record_on_action.isChecked()
    dock.record_on_action.trigger()
    assert book.images == [] and book.current is None


def test_files_of_the_same_name_are_told_apart_by_their_layers(bare):
    """Two files of one name in different folders: told apart by their layers' names (shown for them: 操作性点検の再検証 R12)."""
    p, iface, dock, tmp_path = bare
    project = QgsProject.instance()
    for folder, name in (("x", "東京湾 A"), ("y", "東京湾 B")):
        (tmp_path / folder).mkdir()
        project.addMapLayer(QgsRasterLayer(geotiff(tmp_path / folder / "scene.tif", "2026-10-01T01:00:00Z"), name))
    texts = sorted(dock.image_select.itemText(i) for i in range(dock.image_select.count()))
    assert len(texts) == 2 and texts[0].endswith("  東京湾 A") and texts[1].endswith("  東京湾 B")


def test_the_image_recorded_on_is_drawn_over_the_others(plugin, tmp_path):
    """
    操作性点検 10: ◀ ▶ (or the layer panel) changed the image recorded on while
    another image was drawn over it. Now it comes over those that cover it.
    """
    from qgis.PyQt.QtCore import QCoreApplication

    p, iface, dock, layers, _ = plugin
    book = dock.book
    project = QgsProject.instance()
    root = project.layerTreeRoot()

    def order() -> list:
        QCoreApplication.processEvents()
        return [layer.id() for layer in root.layerOrder()]

    def above(a, b) -> bool:
        now = order()
        return now.index(a.id()) < now.index(b.id())

    for step, layer in ((1, layers[1]), (1, layers[2]), (-2, layers[0])):
        dock.step(step)
        assert book.current.layer_id == layer.id() and iface.activeLayer() is layer
        assert all(above(layer, other) for other in layers if other is not layer)
    # Chosen in the layers panel: the same.
    iface.setActiveLayer(layers[2])
    assert all(above(layers[2], other) for other in layers[:2])
    # 「この画像のみ」 (the others hidden): nothing moves.
    dock.only.setChecked(True)
    before = order()
    dock.step(-1)
    assert order() == before
    dock.only.setChecked(False)
    # An image elsewhere (not under another): nothing moves.
    far = QgsRasterLayer(geotiff(tmp_path / "far.tif", "2026-10-04T01:00:00Z", west=141.0), "far")
    project.addMapLayer(far, False)
    root.addLayer(far)  # (at the bottom)
    before = order()
    dock.go_to("far.tif")
    assert book.current.layer_id == far.id() and order() == before
    # A custom layer order (「レイヤ順序」): that order changes, not the tree.
    root.setHasCustomLayerOrder(True)
    tree = root.findLayerIds()
    dock.go_to("d1.tif")
    assert root.findLayerIds() == tree and all(above(layers[0], other) for other in layers[1:])
    root.setHasCustomLayerOrder(False)
    # Images in groups of one's own (操作性点検の再検証 I4): the image's group comes up, the image stays in it.
    a, b = root.insertGroup(0, "作業 A"), root.insertGroup(1, "作業 B")
    for layer, group in ((layers[0], a), (layers[1], b)):
        node = root.findLayer(layer.id())
        group.insertChildNode(0, node.clone())
        node.parent().removeChildNode(node)
    dock.go_to("d1.tif")
    assert above(layers[0], layers[1])
    dock.go_to("d2.tif")
    assert root.findLayer(layers[1].id()).parent().name() == "作業 B" and root.findLayer(layers[0].id()).parent().name() == "作業 A"
    assert above(layers[1], layers[0]) and [n.name() for n in root.children()][:2] == ["作業 B", "作業 A"]
    assert set(project.mapLayers()) >= {x.id() for x in layers}


def test_something_typed_is_asked_about_before_the_image_changes(plugin, monkeypatch):
    """
    操作性点検 2: the form closed without a word when another image was chosen.
    Now 保存 (on the form's image), 破棄 or 元の画像に戻る is asked, only when
    something was typed.
    """
    p, iface, dock, layers, _ = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    asked = []
    answer = ["back"]
    monkeypatch.setattr(dock, "ask_unsaved", lambda title, name, back: asked.append((title, name, back)) or answer[0])
    dock.set_active(True)
    # Opened, nothing typed: the image changes as before.
    dock.map_clicked(139.7, 35.6, None)
    dock.step(1)
    assert asked == [] and not dock.form.isVisible() and book.current.name == "d2.tif"
    dock.step(-1)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    # 元の画像に戻る: by ◀ ▶, the image chooser and the layers panel alike.
    dock.step(1)
    assert asked == [("新規の記録", "d1.tif", True)]
    assert book.current.name == "d1.tif" and iface.activeLayer() is layers[0] and dock.form.isVisible() and dock.object_input.text() == "あおば"
    dock.image_select.setCurrentIndex(2)
    dock.image_select.activated.emit(2)
    assert len(asked) == 2 and book.current.name == "d1.tif" and dock.image_select.currentIndex() == 0
    # (the layer panel: asked once QGIS is done with the change)
    iface.setActiveLayer(layers[1])
    assert len(asked) == 2
    assert wait_for(lambda: len(asked) == 3)
    assert book.current.name == "d1.tif" and iface.activeLayer() is layers[0] and dock.form.isVisible()
    # 保存: recorded on the form's image, then on to the other.
    dock.kind_input.setText("船舶 > 護衛艦")
    answer[0] = "save"
    iface.setActiveLayer(layers[2])
    assert wait_for(lambda: len(asked) == 4)
    [a] = book.living()
    assert (a.object_name, a.image_name) == ("あおば", "d1.tif")
    assert book.current.name == "d3.tif" and not dock.form.isVisible()
    # 破棄: nothing recorded, on to the other.
    dock.map_clicked(139.72, 35.62, None)
    dock.object_input.setText("はるな")
    answer[0] = "discard"
    dock.step(-1)
    assert [o.object_name for o in book.living()] == ["あおば"] and book.current.name == "d2.tif" and not dock.form.isVisible()
    # ◀ on the first image, ▶ on the last, the image chosen again: nothing changes, the form being typed stays.
    dock.step(-1)
    dock.map_clicked(139.72, 35.62, None)
    dock.object_input.setText("こんごう")
    asked.clear()
    dock.step(-1)
    dock.image_select.activated.emit(dock.image_select.currentIndex())
    assert asked == [] and book.current.name == "d1.tif" and dock.form.isVisible() and dock.object_input.text() == "こんごう"


def test_something_typed_is_asked_about_before_the_form_goes_otherwise(plugin, monkeypatch):
    """
    操作性点検の再検証 R2〜R7 (tsudo 2026-11-23): a click elsewhere on the map, a
    record's mark, a row of the list, 「クリック記録」 off, 確認・不可範囲 and
    連続 let the form go without a word. Now 保存・破棄・入力に戻る is asked,
    only when something was typed; another map tool keeps the form.
    """
    p, iface, dock, layers, _ = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    asked = []
    answer = ["back"]
    monkeypatch.setattr(dock, "ask_leave", lambda title, doing: asked.append(doing) or answer[0])
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶 > 護衛艦")
    dock.submit()
    [a] = book.living()
    mark = next(m for m in dock.scene().marks if m.key == a.id)
    # Nothing typed: as before, nothing asked.
    dock.map_clicked(139.72, 35.62, None)
    dock.map_clicked(139.74, 35.64, None)
    assert asked == [] and dock.pending[:2] == (139.74, 35.64)
    dock.object_input.setText("はるな")

    def kept() -> bool:
        return dock.form.isVisible() and dock.object_input.text() == "はるな" and dock.pending[:2] == (139.74, 35.64)

    # 入力に戻る: nothing else done, the form as typed.
    dock.map_clicked(139.76, 35.66, None)
    assert asked[-1] == "別の場所に記録する" and kept()
    dock.map_clicked(mark.lon, mark.lat, mark)
    assert asked[-1] == "「あおば」を開く" and kept()
    dock._open_row(a, editing=a)
    assert asked[-1] == "「あおば」を開く" and kept()
    dock.record_button.click()
    assert asked[-1] == "クリック記録を停止する" and kept() and dock.active and dock.record_button.isChecked()
    dock.unseen_area_button.click()
    assert asked[-1] == "不可範囲の記録に切り替える" and kept() and not dock.area_mode and not dock.unseen_area_button.isChecked()
    dock.stamp_button.trigger()
    assert asked[-1] == "「連続」に切り替える" and kept() and not dock.many.mode and not dock.stamp_button.isChecked()
    assert len(asked) == 6 and len(book.living()) == 1
    # 保存: recorded, then what was asked for (the mark's record in the form).
    dock.kind_input.setText("船舶 > 護衛艦")
    answer[0] = "save"
    dock.map_clicked(mark.lon, mark.lat, mark)
    assert sorted(o.object_name for o in book.living()) == ["あおば", "はるな"] and dock.pending[2].id == a.id
    # The same record's mark (or row) again: the form stays as typed, nothing asked.
    dock.note_input.setText("入港")
    dock.map_clicked(mark.lon, mark.lat, mark)
    dock._open_row(a, editing=a)
    assert len(asked) == 7 and dock.note_input.text() == "入港" and dock.pending[2].id == a.id
    # 破棄: nothing recorded, 「クリック記録」 stops.
    answer[0] = "discard"
    dock.record_button.click()
    assert asked[-1] == "クリック記録を停止する" and not dock.active and not dock.form.isVisible()
    assert book.record(a.id).note == ""
    # Another map tool chosen: recording stops, the form typed stays (Enter saves it).
    dock.set_active(True)
    dock.map_clicked(139.78, 35.68, None)
    dock.object_input.setText("こんごう")
    dock.kind_input.setText("船舶")
    iface.canvas.setMapTool(QgsMapToolPan(iface.canvas))
    assert not dock.active and dock.form.isVisible() and dock.object_input.text() == "こんごう" and len(asked) == 8
    dock.submit()
    assert "こんごう" in [o.object_name for o in book.living()]
    # Nothing typed: another map tool closes the form as before.
    dock.set_active(True)
    dock.map_clicked(139.79, 35.69, None)
    iface.canvas.setMapTool(QgsMapToolPan(iface.canvas))
    assert not dock.active and not dock.form.isVisible() and len(asked) == 8




def test_nothing_is_asked_about_a_form_unchanged_after_the_list_is_drawn_again(plugin, monkeypatch):
    """
    tsudo 2026-11-28: 保存・破棄・入力に戻る was asked with nothing changed in the form. The list drawn again (a
    record read, the map moved, a refresh) set the form's values at opening to its count of rows (the same name,
    since 2026-11-26), so every form looked typed.
    """
    p, iface, dock, layers, _ = plugin
    book = dock.book
    asked = []
    monkeypatch.setattr(dock, "ask_leave", lambda title, doing: asked.append(doing) or "back")
    monkeypatch.setattr(dock, "ask_unsaved", lambda title, name, back: asked.append(name) or "back")
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.submit()
    [a] = book.living()
    for open_it in (lambda: dock.map_clicked(139.72, 35.62, None), lambda: dock.open_form(a.lon, a.lat, editing=a)):
        open_it()
        dock.render()
        dock.map_clicked(139.74, 35.64, None)
        dock.render()
        dock.step(1)
        dock.step(-1)
        assert asked == []
    # Something typed: asked as before.
    dock.map_clicked(139.76, 35.66, None)
    dock.object_input.setText("はるな")
    dock.render()
    dock.map_clicked(139.78, 35.68, None)
    assert asked == ["別の場所に記録する"]


def wheel(widget, steps: int = -1) -> None:
    """A turn of the mouse wheel over `widget` (down: negative), as the pointer passes over it while the dock scrolls."""
    from qgis.PyQt.QtCore import QPointF
    from qgis.PyQt.QtGui import QWheelEvent

    at = QPointF(5, 5)
    QApplication.sendEvent(widget, QWheelEvent(at, QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, 120 * steps),
                                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


def test_the_wheel_scrolls_the_dock_and_leaves_the_form_as_it_was(plugin, monkeypatch):
    """
    tsudo 2026-12-02 (「未だに、内容を更新してないのに、更新破棄確認が出る」): scrolling the dock down to the form with the
    wheel turned 「確度」 (or the image, the points) under the pointer, so the form looked typed and 保存・破棄 was asked.
    The wheel now scrolls the dock; a choice takes it only once clicked (ui/wheel_guard.py).
    """
    p, iface, dock, layers, _ = plugin
    book = dock.book
    asked = []
    monkeypatch.setattr(dock, "ask_leave", lambda title, doing: asked.append(doing) or "back")
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.submit()
    [a] = book.living()
    dock.map_clicked(a.lon, a.lat, next(m for m in dock.scene().marks if m.key == a.id))
    assert dock.pending[2].id == a.id and not dock.confidence_select.hasFocus()
    for widget in (dock.confidence_select, dock.image_select, dock.points_select):
        before = widget.currentIndex()
        wheel(widget)
        wheel(widget, 1)
        wheel(widget)
        assert widget.currentIndex() == before, widget
    assert book.current.name == "d1.tif" and not dock._typed()
    dock.map_clicked(139.74, 35.64, None)
    assert asked == [] and dock.pending[2] is None


def test_leaving_the_name_as_it_was_keeps_the_kind_and_activity(plugin, monkeypatch):
    """
    tsudo 2026-12-02 (更新破棄確認): a record opened, 「対象物」 clicked and left (or Enter in it) put in the kind and activity of
    the thing's latest record, so the record looked changed (and would have been). Only a name changed (or a candidate
    chosen) brings them now.
    """
    p, iface, dock, layers, _ = plugin
    offer(dock.book, "船舶 > 護衛艦", "船舶 > 補給艦")
    book = dock.book
    asked = []
    monkeypatch.setattr(dock, "ask_leave", lambda title, doing: asked.append(doing) or "back")
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.submit()
    [a] = book.living()
    dock.step(1)
    dock.map_clicked(139.71, 35.61, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶 > 護衛艦")
    dock.activity_input.setText("航行")
    dock.submit()
    dock.step(-1)
    dock.open_form(a.lon, a.lat, editing=a)
    dock.object_input.editingFinished.emit()
    assert (dock.kind_input.text(), dock.activity_input.text()) == ("船舶", "") and not dock._typed()
    dock.map_clicked(139.74, 35.64, None)
    assert asked == []
    # A name typed: its thing's kind and activity, as before; the kind changed by hand stays when 「対象物」 is left.
    dock.object_input.setText("あおば")
    dock.object_input.textEdited.emit("あおば")
    assert (dock.kind_input.text(), dock.activity_input.text()) == ("船舶 > 護衛艦", "航行")
    dock.kind_input.setText("船舶 > 補給艦")
    dock.object_input.editingFinished.emit()
    assert dock.kind_input.text() == "船舶 > 補給艦"
    # The thing chosen (a candidate, an individual's button): its kind again, the name being the same.
    dock.object_input.setText("あおば")
    dock._object_typed(chosen=True)
    assert dock.kind_input.text() == "船舶 > 護衛艦"


def test_the_records_chosen_in_the_list_are_edged_in_yellow_on_the_map(plugin):
    """
    tsudo 2026-12-02 「観測記録ドックでどれを選んでいるか、マップ上でわかりにくい（特にポリゴン）」: the rows chosen (several
    too, a thing carried over too) and the record open in the form are drawn chosen (a yellow edge, over the others).
    """
    from qgis.PyQt.QtGui import QColor, QImage, QPainter

    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    dock.set_points(3)
    for x in (139.70, 139.73, 139.76):
        # Rear, front, a side: a ship 160 m long, 30 m wide (an outline on the map).
        dock.map_clicked(x, 35.5993, None)
        dock.map_clicked(x, 35.6007, None)
        dock.map_clicked(x + 0.00016, 35.60, None)
        dock.object_input.setText(f"船{x:.2f}")
        dock.kind_input.setText("船舶")
        dock.submit()
    dock.set_points(1)
    a, b, c = sorted(book.living(), key=lambda o: o.lon)
    assert a.width and a.length

    def chosen() -> set:
        QApplication.processEvents()
        return {m.key for m in dock.scene().marks if m.chosen}

    assert chosen() == set()
    # A row chosen (opened in the form), then several with Ctrl.
    dock.show_row(f"o:{a.id}")
    assert chosen() == {a.id}
    flags = QItemSelectionModel.SelectionFlag
    dock.table.selectionModel().select(dock.table.model().index(dock._row_keys.index(f"o:{c.id}"), 0), flags.Select | flags.Rows)
    assert chosen() == {a.id, c.id}
    # The map drawn again with them (the overlay's picture: the chosen outline edged in QGIS's selection colour).
    assert {m.key for m in dock.overlay.scene_.marks if m.chosen} == {a.id, c.id}
    from qgis.core import QgsRectangle

    dock.canvas.resize(800, 300)
    dock.canvas.setExtent(QgsRectangle(139.69, 35.59, 139.77, 35.61))
    dock.canvas.refresh()
    image = QImage(dock.canvas.width(), dock.canvas.height(), QImage.Format.Format_ARGB32)
    image.fill(QColor("black"))
    painter = QPainter(image)
    dock.overlay.paint(painter)
    painter.end()
    yellow = QColor(dock.canvas.selectionColor()).name()

    def edged(o) -> bool:
        at = dock.overlay.to_pixel(o.lon, o.lat)
        return any(QColor(image.pixel(round(at.x()) + dx, round(at.y()) + dy)).name() == yellow
                   for dx in range(-25, 26) for dy in range(-25, 26)
                   if 0 <= round(at.x()) + dx < image.width() and 0 <= round(at.y()) + dy < image.height())

    assert edged(a) and edged(c) and not edged(b)
    # The record open in the form is chosen though its row is not.
    dock.table.clearSelection()
    dock.open_form(b.lon, b.lat, editing=b)
    assert chosen() == {b.id}
    dock.close_form()
    assert chosen() == set()
    # A thing carried over, chosen by its row on the next image.
    dock.step(1)
    dock.show_row(f"c:{a.object_id}")
    assert {m.key for m in dock.scene().marks if m.chosen and m.role == "ghost"} == {a.id}


def test_the_labels_size_is_the_settings_files(plugin, tmp_path):
    """`observationMap.labelSize` (tsudo 2026-12-02: 大きく、コンフィグで): 12 pt unless set; the map painted anew when it changes."""
    import json as _json

    p, iface, dock, layers, _ = plugin
    assert dock.overlay._painter.label_size == 12 and dock.overlay._painter._bold.pointSizeF() == 12
    path = tmp_path / "config.json"
    path.write_text(_json.dumps({"observationMap": {"labelSize": 16}}), encoding="utf-8")
    settings.set_config_source(str(path))
    p.context.reload()
    assert dock.overlay._painter.label_size == 16 and dock.overlay._live_painter.label_size == 16
    # The report's map keeps its own (9 pt, times its scale).
    from mikage.ui.obs_overlay import ScenePainter

    assert ScenePainter(lambda lon, lat: None).label_size == 9


def test_a_form_kept_in_the_drafts_is_asked_about_only_when_changed(plugin, monkeypatch):
    """
    tsudo 2026-11-28: a form that came back after its save failed (kept in 「保存できなかった観測記録」), or opened
    from that list, asked 保存・破棄・入力に戻る at the next click elsewhere, nothing changed since. Now only when
    something was changed in it; closed unchanged, it stays in the list.
    """
    p, iface, dock, layers, _ = plugin
    book = dock.book
    asked = []
    monkeypatch.setattr(dock, "ask_leave", lambda title, doing: asked.append(doing) or "discard")

    def refuse(records):
        raise OSError("ネットワークに接続できません")

    real_save = book.store.save
    monkeypatch.setattr(book.store, "save", refuse)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.note_input.setText("入港")
    dock.submit()
    assert dock.form.isVisible() and dock.note_input.text() == "入港"
    [kept] = book.drafts()
    # Nothing changed since it came back: nothing asked, it stays in the list.
    dock.map_clicked(139.72, 35.62, None)
    assert asked == [] and dock.pending[:2] == (139.72, 35.62) and dock.object_input.text() == ""
    assert [d.id for d in book.drafts()] == [kept.id]
    # Opened from the list: the same.
    dock.close_form()
    assert dock.open_draft(kept.id) and dock.note_input.text() == "入港"
    dock.map_clicked(139.74, 35.64, None)
    assert asked == [] and [d.id for d in book.drafts()] == [kept.id]
    # Changed in the form: asked, as any form typed.
    dock.close_form()
    assert dock.open_draft(kept.id)
    dock.note_input.setText("入港直後")
    dock.map_clicked(139.76, 35.66, None)
    assert asked == ["別の場所に記録する"]
    # Not kept anywhere (refused before a draft was made): asked, nothing changed since.
    monkeypatch.setattr(book.store, "save", real_save)
    book.drop_draft(kept.id)
    monkeypatch.setattr(type(book), "submit", lambda self, *a, **k: None)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("はるな")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert dock.form.isVisible() and dock.object_input.text() == "はるな" and book.drafts() == []
    dock.map_clicked(139.72, 35.62, None)
    assert asked == ["別の場所に記録する", "別の場所に記録する"]


def test_a_form_typed_when_its_image_is_closed_is_kept_then_asked_about(plugin, monkeypatch):
    """
    tsudo 2026-11-28: the image closed (the layer removed with no other chosen, 「前の画像を閉じる」, a new project)
    with something typed in its form: the form closed without a word and what was typed was lost. Now it is kept in
    「保存できなかった観測記録」 at once (QGIS quit before the question: still there, not sent by itself), then
    保存 or 破棄 is asked, as when another image is chosen (F10).
    """
    p, iface, dock, layers, tmp_path = plugin
    book = dock.book
    project = QgsProject.instance()
    asked, answer = [], ["discard"]
    monkeypatch.setattr(dock, "ask_unsaved", lambda title, name, back: asked.append((title, name, back)) or answer[0])
    dock.set_active(True)
    on = book.current
    layer = next(x for x in layers if x.id() in on.layer_ids)
    source = layer.source()
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.note_input.setText("入港")
    # Another image closed: the form stays as typed.
    project.removeMapLayers([next(x for x in layers if x is not layer).id()])
    assert dock.form.isVisible() and dock.object_input.text() == "あおば" and book.drafts() == []

    def close_it(layer):
        name = next(i.name for i in book.images if i.id == on.id)  # (a layer's name for an image not from the catalog)
        project.removeMapLayers([layer.id()])
        # Kept before anything is asked.
        assert not dock.form.isVisible() and asked == []
        [kept] = book.drafts()
        assert (kept.record.object_name, kept.record.image_id) == ("あおば", on.id) and kept.needs_check and "画像を閉じた" in kept.reason
        assert p.offline.work.counts() == {"draft": 1}
        assert wait_for(lambda: asked)
        assert asked.pop() == ("新規の記録", name, False)

    # 破棄: nothing kept, nothing recorded.
    close_it(layer)
    assert book.drafts() == [] and book.living() == []

    def open_again():
        again = QgsRasterLayer(source, "again")
        project.addMapLayers([again])
        iface.setActiveLayer(again)
        dock.set_active(True)
        dock.map_clicked(139.7, 35.6, None)
        dock.object_input.setText("あおば")
        dock.kind_input.setText("船舶")
        return again

    # 保存: recorded on the image closed.
    answer[0] = "save"
    again = open_again()
    dock.note_input.setText("入港")
    close_it(again)
    assert [(o.object_name, o.note, o.image_id) for o in book.living()] == [("あおば", "入港", on.id)] and book.drafts() == []
    # A number that cannot be read: kept, said (put right in the form from the list).
    again = open_again()
    dock.length_input.setText("百")
    close_it(again)
    assert len(book.living()) == 1 and [d.values["length"] for d in book.drafts()] == ["百"]
    assert "数値が読み込み不可" in dock.status.text()
    # Nothing typed: closed with its image, nothing kept, nothing asked.
    for d in book.drafts():
        book.drop_draft(d.id)
    again = QgsRasterLayer(source, "again")
    project.addMapLayers([again])
    iface.setActiveLayer(again)
    dock.set_active(True)
    dock.map_clicked(139.72, 35.62, None)
    project.removeMapLayers([again.id()])
    wait_for(lambda: False, 100)
    assert not dock.form.isVisible() and book.drafts() == [] and asked == []

def test_another_store_chosen_asks_about_something_typed_first(plugin, tmp_path, monkeypatch):
    """操作性点検の再検証 R6: the store switched in the dock let the form go without a word."""
    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    assert dock.store_select.currentText() == "共有" and wait_for(lambda: dock.book.loaded)
    asked = []
    answer = ["back"]
    monkeypatch.setattr(dock, "ask_leave", lambda title, doing: asked.append(doing) or answer[0])
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.store_select.setCurrentIndex(1)
    assert asked == ["保存先を「ローカル」に切り替える"]
    assert dock.store_select.currentText() == "共有" and dock.book.label == "共有" and dock.object_input.text() == "あおば"
    answer[0] = "discard"
    dock.store_select.setCurrentIndex(1)
    assert len(asked) == 2 and dock.book.label == "ローカル" and not dock.form.isVisible()
    # Nothing typed: switched as before.
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.store_select.setCurrentIndex(0)
    assert len(asked) == 2 and dock.book.label == "共有"


def test_a_tab_over_the_dock_keeps_the_form_and_recording(plugin):
    """
    操作性点検の再検証 R1 (tsudo 2026-11-23): another tab of the right side
    (画像補正…) opened over the dock closed the form and stopped 「クリック記録」.
    Now they stay; closing the dock ends them.
    """
    p, iface, dock, layers, _ = plugin
    window = iface.window
    window.show()
    other = QDockWidget("画像補正", window)
    other.setObjectName("other")
    other.setWidget(QLabel("画像補正"))
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, other)
    window.tabifyDockWidget(dock, other)
    dock.show()
    dock.raise_()
    QApplication.processEvents()
    try:
        dock.set_active(True)
        dock.map_clicked(139.7, 35.6, None)
        dock.object_input.setText("あおば")
        hidden = []
        dock.visibilityChanged.connect(lambda shown: hidden.append(not shown))
        other.raise_()
        QApplication.processEvents()
        assert wait_for(lambda: hidden == [True])
        assert not dock.isHidden() and dock.active and dock.pending is not None and dock.object_input.text() == "あおば"
        # A click on the map: the form's tab comes forward.
        dock.object_input.clear()
        dock.map_clicked(139.71, 35.61, None)
        QApplication.processEvents()
        assert wait_for(lambda: hidden[-1] is False) and dock.pending[:2] == (139.71, 35.61)
        # Closed: recording and the form end.
        dock.close()
        QApplication.processEvents()
        assert not dock.active and dock.pending is None
    finally:
        window.removeDockWidget(other)
        other.deleteLater()
        window.hide()


def test_a_duplicate_of_a_catalog_layer_keeps_its_time(plugin, tmp_path):
    """操作性点検の再検証 R11: a duplicate of the catalog's layer had no time (00:00 from its file name), the image's too."""
    p, iface, dock, layers, _ = plugin
    project = QgsProject.instance()
    project.removeMapLayers([x.id() for x in layers])
    when = int(datetime(2026, 11, 20, 0, 30, tzinfo=timezone.utc).timestamp() * 1000)
    layer = image_layer(geotiff(tmp_path / "OPTX2_20261120_0930.tif", name_only=True), "OPTX2_20261120_0930", image_id="REC-1", time=when)
    project.addMapLayer(layer)
    copy = layer.clone()
    copy.temporalProperties().setIsActive(False)  # as QGIS's 「レイヤーの複製」 makes it
    project.addMapLayer(copy)
    [image] = dock.book.images
    assert image.id == "REC-1" and image.time == when and image.origin == "layer" and len(image.layer_ids) == 2
    project.removeMapLayer(layer.id())
    [image] = dock.book.images
    assert image.time == when and image.layer_ids == (copy.id(),)


def test_an_image_of_ones_own_is_shown_by_its_layer_name(plugin, tmp_path):
    """操作性点検の再検証 R12: a GeoTIFF of one's own was shown by its file name, not the name given to its layer."""
    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert [i.name for i in book.images] == ["d1.tif", "d2.tif", "d3.tif"]  # (named as QGIS names them: the file's)
    root = QgsProject.instance().layerTreeRoot()
    root.findLayer(layers[1].id()).setName("港湾図（10月2日）")
    assert [(i.id, i.name) for i in book.images] == [("d1.tif", "d1.tif"), ("d2.tif", "港湾図（10月2日）"), ("d3.tif", "d3.tif")]
    assert dock.image_select.itemText(1).endswith("港湾図（10月2日）") or "港湾図（10月2日）" in dock.image_select.itemText(1)
    dock.step(1)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶")
    dock.submit()
    [a] = book.living()
    assert (a.image_id, a.image_name) == ("d2.tif", "港湾図（10月2日）")


def test_the_form_image_being_removed_is_not_offered_to_go_back_to(plugin, monkeypatch):
    """操作性点検の再検証 F10: the image's layer removed with something typed: 保存 or 破棄, not 元の画像に戻る."""
    p, iface, dock, layers, _ = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    asked = []
    monkeypatch.setattr(dock, "ask_unsaved", lambda title, name, back: asked.append((name, back)) or "save")
    dock.set_active(True)
    assert book.current.name == "d1.tif"
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("船舶 > 護衛艦")
    project = QgsProject.instance()

    root = project.layerTreeRoot()

    def choose_another(*_args):
        # As QGIS's layer panel does: another layer chosen while the node is still there (Qt moves the current row first).
        iface.setActiveLayer(layers[1])

    root.willRemoveChildren.connect(choose_another)
    try:
        project.removeMapLayer(layers[0].id())
    finally:
        root.willRemoveChildren.disconnect(choose_another)
    assert wait_for(lambda: asked)
    assert asked == [("d1.tif", False)]
    [a] = book.living()
    assert (a.object_name, a.image_name) == ("あおば", "d1.tif") and book.current.name == "d2.tif" and not dock.form.isVisible()


def test_a_record_opened_from_its_mark_is_chosen_in_the_list(plugin):
    """操作性点検 4: a mark clicked opened its form, but its row was not chosen in the list."""
    p, iface, dock, layers, _ = plugin
    offer(dock.book, "船舶 > 護衛艦")
    book = dock.book
    dock.set_active(True)
    for name, lat in (("あおば", 35.6), ("はるな", 35.65)):
        dock.map_clicked(139.7, lat, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶 > 護衛艦")
        dock.submit()
    second = next(o for o in book.living() if o.object_name == "はるな")
    dock.table.clearSelection()
    mark = next(m for m in dock.scene().marks if m.key == second.id)
    dock.map_clicked(mark.lon, mark.lat, mark)
    rows = {i.row() for i in dock.table.selectionModel().selectedRows()}
    assert dock.form.isVisible() and dock.object_input.text() == "はるな"
    assert [dock._row_keys[r] for r in rows] == [f"o:{second.id}"]


def test_the_form_leaves_no_blank_for_the_rows_it_hides(plugin):
    """「基本」 and 「詳細」: the rows hidden (建物, 組織, 出どころ, 備考's proposals…) take no room (Qt 5 kept 6 px for each:
    42 px above 備考, 2026-11-30); 長さ・幅・向き are always on 「詳細」 (tsudo 2026-12-01: the form in tabs)."""
    p, iface, dock, layers, _ = plugin
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    basic, detail = dock.basic_page.layout(), dock.detail_page.layout()

    def row_of(form, widget) -> int:
        return form.getWidgetPosition(widget)[0]

    def label_row(form, text) -> int:
        return next(r for r in range(form.rowCount())
                    if (item := form.itemAt(r, QFormLayout.ItemRole.LabelRole)) is not None and item.widget().text() == text)

    # 「基本」: what a record needs, 備考 under 確度.
    assert dock.form_tabs.currentWidget() is dock.basic_page
    assert label_row(basic, "備考") == label_row(basic, "確度") + 1
    assert row_of(basic, dock.length_input) == row_of(basic, dock.quantity_row) == -1
    # 「詳細」: 数量 then 長さ・幅・向き; 建物 and 出どころ (none here) take no row.
    assert row_of(detail, dock.origin_text) == row_of(detail, dock.building_row) == -1
    assert row_of(detail, dock.quantity_row) < row_of(detail, dock.length_input) < row_of(detail, dock.width_input) \
        < row_of(detail, dock.heading_input)
    assert dock.form_tabs.tabText(1) == "詳細"
    dock.close_form()
    dock.open_form(139.7, 35.6, measured=(42.0, 90.0))
    assert dock.form_tabs.tabText(1) == "詳細 2" and detail.labelForField(dock.length_input) is dock.length_label
    # A number that cannot be read: said under the tabs, 「詳細」 brought to the front.
    dock.width_input.setText("広い")
    dock.submit()
    assert dock.form.isVisible() and dock.form_tabs.currentWidget() is dock.detail_page
    assert dock.measure_note.isVisibleTo(dock.form) and dock.measure_note.text() == "幅（m）は数字で入力（「広い」は読み込み不可）"

