"""
The image catalog and the notices in QGIS (the viewer's catalog.spec.ts,
catalog-similar.spec.ts and catalog-watch.spec.ts, as far as they go):
searching, the list and its footprints, opening a local image through
`pathMappings`, 「類似画像の検索…」 from a layer, the list as a layer, and
watches turning new images into notices. Every service is a fake.
"""
import json
import time
from datetime import date, timedelta

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QPoint, Qt, QTimer  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.catalog.query import EMPTY_SEARCH  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.prefs import images as image_prefs  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

IMAGES = "https://example.com/arcgis/rest/services/Images/FeatureServer/0"
TYPES = {"IMG_ID": "esriFieldTypeString", "ACQ": "esriFieldTypeDate", "SENSOR": "esriFieldTypeString",
         "OFF_NADIR": "esriFieldTypeDouble", "AZ": "esriFieldTypeDouble", "PATH": "esriFieldTypeString"}
DAY = 86400000


def ring(x0, y0, x1, y1):
    # Clockwise, as Esri polygons have their outer rings.
    return {"rings": [[[x0, y0], [x0, y1], [x1, y1], [x1, y0], [x0, y0]]]}


@pytest.fixture
def plugin(tmp_path, monkeypatch, request):
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    config = {
        "imageCatalogs": [{"label": "衛星画像", "url": IMAGES, "fields": {
            "id": "IMG_ID", "acquired": "ACQ", "sensor": "SENSOR", "angle": "OFF_NADIR", "azimuth": "AZ", "source": "PATH"},
            # A record whose path is a folder: its images by sensor.
            "imagePatterns": {"S1": "^PAN/.*_P\\.tif$", "*": "\\.jp2$"}}],
        "pathMappings": [{"prefix": "\\\\nas\\images", "label": "画像サーバー"}],
        "watchInterval": 30,
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    fake = FakeEsri()
    layer = fake.add_layer(IMAGES, FakeLayer(TYPES, "esriGeometryPolygon"))
    now = time.time() * 1000
    layer.add({"IMG_ID": "A", "ACQ": now - 10 * DAY, "SENSOR": "S1", "OFF_NADIR": 10, "AZ": 100, "PATH": "\\\\nas\\images\\2026\\a.tif"},
              ring(139.6, 35.5, 139.8, 35.7))
    layer.add({"IMG_ID": "B", "ACQ": now - 20 * DAY, "SENSOR": "S1", "OFF_NADIR": 12, "AZ": 110, "PATH": "https://x.example/b.tif"},
              ring(139.65, 35.5, 139.8, 35.7))
    layer.add({"IMG_ID": "C", "ACQ": now - 15 * DAY, "SENSOR": "S2", "OFF_NADIR": 30, "AZ": 300, "PATH": None},
              ring(139.7, 35.6, 139.75, 35.65))
    folder = tmp_path / "nas"
    (folder / "2026").mkdir(parents=True)
    geotiff(folder / "2026" / "A.TIF")

    iface = FakeIface()
    iface.canvas.setDestinationCrs(QgsProject.instance().crs())
    p = small_plugin(iface, Images, Observations, request=request)
    # The docks open at start read their catalogs right away.
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p.initGui()
    # Each test opens the docks it uses.
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    # The dock starts with 撮像日時 昨日〜今日 (test_the_period_starts_as_yesterday_to_today); the images here are
    # 10 to 20 days old, so searched over every day.
    today = date.today()
    assert (p.api.image_catalog.acquired_from.text(), p.api.image_catalog.acquired_to.text()) == (
        (today - timedelta(days=1)).isoformat(), today.isoformat())
    p.api.image_catalog.acquired_from.clear()
    p.api.image_catalog.acquired_to.clear()
    yield p, iface, folder, fake, layer
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def searched(dock):
    dock.show()
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.model.rowCount() > 0)


def test_the_period_starts_as_yesterday_to_today(plugin):
    """
    撮像日時 is 昨日〜今日 (this PC's days) when the dock is made (tsudo 2026-12-02 「撮像時間をデフォルトで昨日から今日
    とかで」): yesterday's and today's images are listed, the day before yesterday's not.
    """
    p, _iface, _folder, _fake, layer = plugin
    dock = p.api.image_catalog
    now = time.time() * 1000
    for name, days in (("TODAY", 0), ("YESTERDAY", 1), ("BEFORE", 2)):
        layer.add({"IMG_ID": name, "ACQ": now - days * DAY, "SENSOR": "S1", "OFF_NADIR": 10, "AZ": 100, "PATH": None},
                  ring(139.6, 35.5, 139.8, 35.7))
    dock.yesterday_to_today()
    today = date.today()
    assert (dock.acquired_from.text(), dock.acquired_to.text()) == ((today - timedelta(days=1)).isoformat(), today.isoformat())
    searched(dock)
    assert sorted(r.id for r in dock.model.records) == ["TODAY", "YESTERDAY"]


def test_the_dock_open_at_start_does_not_say_there_is_no_catalog(plugin):
    """
    The docks are made before the settings file is read: 「画像カタログなし（管理者に連絡: imageCatalogs）」
    stayed beside the filled list of catalogs until the first search.
    """
    p, *_ = plugin
    dock = p.docks["SatObsImageCatalog"]
    assert dock.catalog_box.count() == 1 and dock.status.text() == ""
    # Said when there is none, and taken away again once there is one.
    kept = p.api.config.image_catalogs
    p.api.config.image_catalogs = []
    dock._config_changed()
    assert dock.status.text() == "画像カタログなし（管理者に連絡: imageCatalogs）"
    p.api.config.image_catalogs = kept
    dock._config_changed()
    assert dock.status.text() == ""


def test_search_list_footprints_and_sorting(plugin):
    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    # As the service orders them (the fake keeps its own order).
    assert [r.id for r in dock.records] == ["A", "B", "C"]
    assert dock.status.text() == "3 件"
    headings = [dock.model.headerData(i, Qt.Orientation.Horizontal) for i in range(dock.model.columnCount())]
    assert headings == ["画像 ID", "撮像日時", "センサー", "角度", "方位角", "場所"]
    assert [dock.model.index(r, 5).data() for r in range(3)] == ["ローカル", "COG", "なし"]
    # A heading sorts; empty values stay last.
    dock.table.sortByColumn(5, Qt.SortOrder.DescendingOrder)
    assert [r.id for r in dock.records][-1] == "C"
    dock.table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
    assert [r.id for r in dock.records] == ["C", "B", "A"]
    # The footprints are drawn; a click on the map chooses (Ctrl adds), and the list follows.
    assert dock.overlay is not None and dock.overlay.all.numberOfVertices() > 0
    dock._picked(139.72, 35.62, 0.001, False)
    assert [r.id for r in dock.chosen()] == ["C"]
    dock._picked(139.61, 35.55, 0.001, True)
    assert sorted(r.id for r in dock.chosen()) == ["A", "C"]
    assert dock.overlay.chosen.numberOfVertices() > 0
    dock.copy_paths()
    from qgis.PyQt.QtWidgets import QApplication

    assert QApplication.clipboard().text() == "\\\\nas\\images\\2026\\a.tif"
    # The search asks for the newest first, with the count.
    asked = [form for url, form in fake.asked if url.endswith("/query") and "returnDistinctValues" not in form]
    assert asked[0]["returnCountOnly"] == "true" and asked[1]["orderByFields"] == "ACQ DESC, OBJECTID DESC"
    # All of them read: no 「続きを読む」.
    assert not dock.more_button.isVisibleTo(dock)


def test_the_search_button_lists_the_images_with_no_python_error(plugin):
    """
    「検索」 clicked: its clicked's checked=False once landed in search's `searched` (the callback of ミカゲと話す,
    2026-11-28), and the end of every search clicked so raised TypeError (logged 「結果の表示で失敗」; a failed
    search the same).
    """
    from qgis.core import QgsApplication

    p, _iface, _folder, fake, _ = plugin
    dock = p.api.image_catalog
    dock.show()
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    logged = []

    def log(message, *_args):
        logged.append(message)

    QgsApplication.messageLog().messageReceived.connect(log)
    try:
        dock.search_button.click()
        assert wait_for(lambda: dock.search_button.isEnabled() and dock.model.rowCount() == 3)
        wait_for(lambda: False, 50)
        # Failed (the server's error) the same: said, nothing raised.
        from mikage.core.esri import EsriError

        def down(_url, _form):
            raise EsriError("down")

        fake.answer = down
        dock.search_button.click()
        assert wait_for(lambda: dock.search_button.isEnabled() and "失敗" in dock.status.text()), dock.status.text()
        wait_for(lambda: False, 50)
    finally:
        QgsApplication.messageLog().messageReceived.disconnect(log)
    assert not [m for m in logged if "結果の表示で失敗" in m or "Traceback" in m], logged


def test_read_more_adds_the_next_images_of_the_search_as_it_was(plugin, tmp_path):
    """「続きを読む」: `maxResults` at a time, newest first, the search's area and conditions kept, the rows chosen and the order too."""
    p, iface, folder, fake, layer = plugin
    layer.ordered = True
    now = time.time() * 1000
    for i in range(4):
        layer.add({"IMG_ID": f"OLD{i}", "ACQ": now - (30 + i) * DAY, "SENSOR": "S1", "OFF_NADIR": 11, "AZ": 105,
                   "PATH": f"https://x.example/old{i}.tif"}, ring(139.6, 35.5, 139.8, 35.7))
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["imageCatalogs"][0]["maxResults"] = 3
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    dock = p.api.image_catalog
    searched(dock)
    assert [r.id for r in dock.records] == ["A", "C", "B"]
    assert dock.status.text() == "7 件中 新しい 3 件"
    assert dock.more_button.isVisibleTo(dock) and dock.more_button.text() == "続きを取得（次の 3 件）"
    # The form changed since (the map's extent now, a sensor): the 続き is still of the search listed.
    dock.area_box.setCurrentIndex(dock.area_box.findData("extent"))
    dock.more.set_open(True)
    dock.sensor_box.setEditText("S2")
    dock.choose([r for r in dock.records if r.id == "C"])
    asked = len(fake.asked)
    dock.read_more()
    assert wait_for(lambda: dock.more_button.isEnabled() and len(dock.records) == 6)
    assert [r.id for r in dock.records] == ["A", "C", "B", "OLD0", "OLD1", "OLD2"]
    assert [r.id for r in dock.chosen()] == ["C"]
    assert dock.status.text() == "7 件中 新しい 6 件" and dock.more_button.text() == "続きを取得（次の 1 件）"
    pages = [form for url, form in fake.asked[asked:] if "resultOffset" in form]
    assert [f["resultOffset"] for f in pages] == ["3"] and "geometry" not in pages[0] and "S2" not in pages[0]["where"]
    assert dock.overlay is not None and dock.overlay.all.numberOfVertices() > 0
    # Sorted by a heading: the rows chosen follow their images, and the next ones go in that order.
    dock.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    assert [r.id for r in dock.chosen()] == ["C"]
    dock.read_more()
    assert wait_for(lambda: dock.more_button.isEnabled() and len(dock.records) == 7)
    assert [r.id for r in dock.records] == ["A", "B", "C", "OLD0", "OLD1", "OLD2", "OLD3"]
    assert [r.id for r in dock.chosen()] == ["C"]
    assert dock.status.text() == "7 件" and not dock.more_button.isVisibleTo(dock)
    # 「類似画像の検索」 reads on too, ranking all the candidates read.
    dock.clear_more()
    dock.more.set_open(False)
    dock.find_similar(next(r for r in dock.records if r.id == "A"), p.context.config.image_catalogs[0])
    assert wait_for(lambda: dock.status.text().startswith("類似画像 ") and dock.more_button.isEnabled())
    # Candidates (S1, angle 5–15°, azimuth 80–120°): A, B, OLD0–3; the newest 3 read, A itself left out (OLD0 covers it all).
    assert [r.id for r in dock.records] == ["OLD0", "B"] and dock.status.text() == "類似画像 2 件（候補 6 件中 新しい 3 件から）"
    dock.read_more()
    assert wait_for(lambda: dock.more_button.isEnabled() and len(dock.records) == 5)
    assert sorted(r.id for r in dock.records) == ["B", "OLD0", "OLD1", "OLD2", "OLD3"]
    assert dock.status.text() == "類似画像 5 件" and not dock.more_button.isVisibleTo(dock)
    # A list that is not a search (an event's images) has no 続き.
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    dock.normal_search()
    assert wait_for(lambda: dock.more_button.isVisibleTo(dock))
    dock.show_records(p.context.config.image_catalogs[0], dock.records[:1])
    assert not dock.more_button.isVisibleTo(dock)


def test_the_footprints_filled_as_outlines_or_hidden(plugin):
    """「フットプリント」 (tsudo, 2026-11-09: filled footprints made the image under them hard to see)."""
    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    # Outlines unless chosen otherwise.
    assert dock.footprint_box.currentData() == "outline" and image_prefs.footprint_style() == "outline"
    searched(dock)
    overlay = dock.overlay
    assert overlay.style == "outline"
    assert overlay.all.numberOfVertices() > 0 and overlay.all.fillColor().alpha() == 0
    dock._picked(139.61, 35.55, 0.001, False)
    assert [r.id for r in dock.chosen()] == ["A"]
    assert overlay.chosen.numberOfVertices() > 0 and overlay.chosen.fillColor().alpha() == 0
    # The id above the footprint's top corner (35.7), not over the middle of the image.
    [label] = overlay.labels
    assert label._text == "A" and label._map_point.y() == pytest.approx(35.7) and label._offset_y < 0
    assert label._map_point.x() == pytest.approx(139.7)
    # Filled: as before, the id in the middle.
    dock.footprint_box.setCurrentIndex(dock.footprint_box.findData("fill"))
    assert image_prefs.footprint_style() == "fill" and overlay.style == "fill"
    assert overlay.all.fillColor().alpha() > 0 and overlay.chosen.fillColor().alpha() > 0
    assert overlay.chosen.numberOfVertices() > 0
    [label] = overlay.labels
    assert 35.5 < label._map_point.y() < 35.7
    # Hidden: nothing on the map, the choice and a click on the map still work.
    dock.set_footprint_style("hidden")
    assert dock.footprint_box.currentData() == "hidden" and image_prefs.footprint_style() == "hidden"
    assert overlay.all.numberOfVertices() == overlay.chosen.numberOfVertices() == 0 and overlay.labels == []
    assert [r.id for r in dock.chosen()] == ["A"]
    dock._picked(139.72, 35.62, 0.001, True)
    assert sorted(r.id for r in dock.chosen()) == ["A", "C"] and overlay.chosen.numberOfVertices() == 0
    # The area drawn for the search stays (a frame).
    dock.set_drawn([[139.71, 35.61], [139.74, 35.61], [139.74, 35.64], [139.71, 35.61]])
    assert overlay.area.numberOfVertices() > 0 and overlay.area.fillColor().alpha() == 0
    # Shown again: the choice drawn again; the dock opened again keeps the style.
    dock.set_footprint_style("outline")
    assert overlay.all.numberOfVertices() > 0 and overlay.chosen.numberOfVertices() > 0 and len(overlay.labels) == 2
    dock.set_footprint_style("hidden")
    dock.hide()
    assert dock.overlay is None
    dock.show()
    assert dock.overlay.style == "hidden" and dock.overlay.all.numberOfVertices() == 0


def test_a_local_image_opens_through_the_folder_chosen_and_finds_similar_images(plugin, monkeypatch):
    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    asked = []
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: asked.append(mapping.prefix) or str(folder))
    [layer] = dock.open_records([r for r in dock.records if r.id == "A"])
    assert asked == ["\\\\nas\\images"] and image_prefs.path_folder("\\\\nas\\images") == str(folder)
    assert layer.isValid() and layer.source().endswith("A.TIF")
    assert layer.customProperty(IMAGE_ID) == "A" and layer.customProperty("satobs/catalog") == "衛星画像"
    assert layer.customProperty("satobs/sensorAzimuth") == 100 and layer.customProperty("satobs/sensorElevation") > 0
    assert "撮像日時" in layer.metadata().abstract()
    # Opened again: the folder is remembered.
    dock.open_records([r for r in dock.records if r.id == "A"])
    assert asked == ["\\\\nas\\images"]
    # An image without a place says why.
    assert dock.open_records([r for r in dock.records if r.id == "C"]) == []
    assert "C の画像の場所が分からない［E501］" in dock.status.text()
    # The layer's right-click menu has 「類似画像の検索…」.
    assert layer in iface.layer_action_layers[id(p.similar_action)]
    iface.setActiveLayer(layer)
    p.similar_action.trigger()
    assert wait_for(lambda: dock.status.text().startswith("類似画像 "))
    # Same sensor, angle ±5°, azimuth ±20°: B only (C is another sensor); 重なり shown.
    assert [r.id for r in dock.records] == ["B"]
    assert dock.model.headerData(dock.model.columnCount() - 1, Qt.Orientation.Horizontal) == "重なり"
    assert dock.model.index(0, dock.model.columnCount() - 1).data() == "75%"
    assert dock.overlay.reference.numberOfVertices() > 0
    assert image_prefs.similar_tolerance()["angle"] == 5
    dock.normal_search()
    assert wait_for(lambda: dock.status.text() == "3 件") and dock.similar.isHidden()
    # Forgetting the folders: in 「設定…」 (tsudo 2026-11-19: the dock's button became 「フォルダを開く」).
    from mikage.ui.settings_dialog import SettingsDialog

    assert "folders" not in dock.buttons
    dialog = SettingsDialog(p.context)
    assert f"//nas/images → {folder}" in dialog.folders.text() and dialog.clear_folders.isEnabled()
    dialog.clear_folders.click()
    assert image_prefs.path_folder("\\\\nas\\images") is None
    assert dialog.folders.text().startswith("なし") and not dialog.clear_folders.isEnabled()
    dialog.close()


def test_the_extent_by_default_and_an_area_drawn_on_the_map(plugin, monkeypatch):
    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    assert dock.area_box.currentData() == "extent"
    dock.show()
    # 「描いた範囲」 without one starts drawing.
    dock._area_chosen(dock.area_box.findData("drawn"))
    assert dock.draw_button.isChecked() and iface.canvas.mapTool() is dock.draw_tool
    # Corners clicked (map units are degrees here), then closed: only C lies inside.
    from qgis.core import QgsPointXY

    dock.draw_tool.points = [QgsPointXY(139.71, 35.61), QgsPointXY(139.74, 35.61), QgsPointXY(139.74, 35.64)]
    dock.draw_tool.finish()
    assert dock.area_box.currentData() == "drawn" and not dock.draw_button.isChecked()
    assert len(dock.drawn) == 1 and dock.drawn[0][0] == dock.drawn[0][-1] and len(dock.drawn[0]) == 4
    assert dock.overlay.area.numberOfVertices() > 0
    fake.asked.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    form = next(f for u, f in fake.asked if u.endswith("/query") and "returnCountOnly" not in f)
    assert form["geometryType"] == "esriGeometryPolygon" and json.loads(form["geometry"])["rings"][0][0] == [139.71, 35.61]
    # The watch dialog offers the area drawn first.
    from mikage.ui.watch_dialog import WatchDialog

    dialog = WatchDialog(p.api.config.image_catalogs[0], EMPTY_SEARCH, iface.canvas, None, None, dock.drawn)
    assert dialog.area.currentData() == "drawn" and dialog.areas()[0]["kind"] == "polygon"
    # Forgotten: back to the extent.
    dock.set_drawn(None)
    assert dock.area_box.currentData() == "extent" and dock.overlay.area.numberOfVertices() == 0


def test_an_area_of_several_parts_is_searched_over_every_part(plugin):
    """
    文で操作's 画像検索 of an area of interest apart in several places (tsudo 2026-12-03 「関心地域、マルチポリゴン対応できない
    かな」): every part handed to the catalog, searched as one Esri polygon, shown and saved with all of them.
    """
    from types import SimpleNamespace

    from mikage.ui.command_runs import place_corners

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    dock.show()
    near = [[139.71, 35.61], [139.74, 35.61], [139.74, 35.64], [139.71, 35.61]]
    far = [[140.0, 35.0], [140.1, 35.0], [140.1, 35.1], [140.0, 35.0]]
    place = SimpleNamespace(kind="範囲", rings=[near, far])
    corners = place_corners(place)
    assert corners == [near, far]
    fake.asked.clear()
    dock.search_area_period("", "", corners)
    assert dock.area_box.currentData() == "drawn" and len(dock.drawn) == 2
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    form = next(f for u, f in fake.asked if u.endswith("/query") and "returnCountOnly" not in f)
    rings = json.loads(form["geometry"])["rings"]
    assert len(rings) == 2 and {tuple(r[0]) for r in rings} == {(139.71, 35.61), (140.0, 35.0)}
    assert dock.overlay.area.numberOfVertices() >= 8
    # The search behind the screen (ミカゲと話す) takes them too.
    area = dock.corners_area(corners)
    assert len(area["rings"]) == 2
    dock.set_drawn(None)


def test_the_polygon_shows_while_it_is_drawn(plugin):
    """
    tsudo 2026-11-19: drawing the search's area showed nothing until the
    double click. The corners clicked and the shape up to the mouse show now,
    and the double click closes it on its last release (the map does not move).
    """
    from qgis.core import QgsRectangle
    from qgis.gui import QgsMapMouseEvent
    from qgis.PyQt.QtCore import QEvent, QPoint

    p, iface, *_ = plugin
    dock = p.api.image_catalog
    dock.show()
    canvas = iface.canvas
    canvas.setExtent(QgsRectangle(139.6, 35.5, 139.9, 35.8))
    dock.draw_button.setChecked(True)
    tool = dock.draw_tool

    def mouse(kind, x, y, button=Qt.MouseButton.LeftButton):
        return QgsMapMouseEvent(canvas, kind, QPoint(x, y), button, button)

    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 200, 200))
    assert tool.corners.isVisible() and tool.corners.numberOfVertices() == 1
    tool.canvasMoveEvent(mouse(QEvent.Type.MouseMove, 400, 200, Qt.MouseButton.NoButton))
    assert tool.band.isVisible() and tool.band.numberOfVertices() >= 2
    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 400, 200))
    tool.canvasMoveEvent(mouse(QEvent.Type.MouseMove, 400, 400, Qt.MouseButton.NoButton))
    assert tool.band.isVisible() and tool.corners.numberOfVertices() == 2
    # The double click: its first click added the last corner; its last release closes the polygon, then the tool
    # gives the map back (closed on the double click, that release went to the pan tool, which moved the map there).
    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 400, 400))
    tool.canvasDoubleClickEvent(mouse(QEvent.Type.MouseButtonDblClick, 400, 400))
    assert canvas.mapTool() is tool and dock.drawn is None
    tool.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 400, 400))
    assert canvas.mapTool() is not tool
    assert dock.area_box.currentData() == "drawn" and len(dock.drawn) == 1 and len(dock.drawn[0]) == 4
    assert tool.points == [] and not tool.band.isVisible() and not tool.corners.isVisible()
    assert dock.overlay.area.isVisible()

    # A tool that stays on (as elsewhere): the double click's last release starts no new polygon.
    from mikage.ui.catalog_overlay import DrawTool

    drawn = []
    other = DrawTool(canvas, drawn.append)
    canvas.setMapTool(other)
    for x, y in ((200, 200), (400, 200), (400, 400)):
        other.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, x, y))
    other.canvasDoubleClickEvent(mouse(QEvent.Type.MouseButtonDblClick, 400, 400))
    other.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 400, 400))
    assert len(drawn) == 1 and len(drawn[0]) == 3 and other.points == [] and not other.corners.isVisible()
    other.canvasReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, 300, 300))
    assert len(other.points) == 1
    canvas.unsetMapTool(other)
    other.remove()


def test_an_area_drawn_is_saved_and_chosen_again_later(plugin, monkeypatch):
    """tsudo 2026-11-19: the area drawn kept, and chosen from 「保存した範囲」 for later searches."""
    from qgis.core import QgsPointXY, QgsRectangle
    from mikage.ui.catalog_parts import saved_areas as saved_part

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    dock.show()
    # 「保存…」 only beside an area drawn; no saved area yet.
    assert not dock.save_area_button.isVisibleTo(dock) and not dock.saved_row.isVisibleTo(dock)
    dock.area_box.setCurrentIndex(dock.area_box.findData("saved"))
    dock._area_chosen(dock.area_box.currentIndex())
    assert dock.saved_row.isVisibleTo(dock) and not dock.saved_box.isEnabled() and dock.area() is None
    dock.search()
    assert "保存した範囲なし" in dock.status.text()

    dock.draw_tool.points = [QgsPointXY(139.71, 35.61), QgsPointXY(139.74, 35.61), QgsPointXY(139.74, 35.64)]
    dock.draw_tool.finish()
    assert dock.save_area_button.isVisibleTo(dock) and dock.save_area_button.isEnabled()
    monkeypatch.setattr(saved_part.QInputDialog, "getText", staticmethod(lambda *a: ("東京湾", True)))
    dock.ask_save_area()
    assert dock.area_box.currentData() == "saved" and dock.saved_box.currentText() == "東京湾"
    assert [a.name for a in image_prefs.saved_areas()] == ["東京湾"]
    # The search goes over it.
    fake.asked.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    form = next(f for u, f in fake.asked if u.endswith("/query") and "returnCountOnly" not in f)
    assert form["geometryType"] == "esriGeometryPolygon" and json.loads(form["geometry"])["rings"][0][0] == [139.71, 35.61]

    # Another area drawn and saved; the same name again asks before replacing.
    dock.set_drawn([[135.1, 34.6], [135.3, 34.6], [135.3, 34.7]])
    monkeypatch.setattr(saved_part.QInputDialog, "getText", staticmethod(lambda *a: ("大阪湾", True)))
    dock.ask_save_area()
    assert [dock.saved_box.itemText(i) for i in range(dock.saved_box.count())] == ["大阪湾", "東京湾"]
    asked = []
    monkeypatch.setattr(saved_part, "ask_no", lambda parent, title, text, **_k: asked.append(text) or False)
    dock.set_drawn([[135.0, 34.0], [135.1, 34.0], [135.1, 34.1]])
    dock.ask_save_area()
    assert asked and "大阪湾" in asked[0] and image_prefs.saved_areas()[0].rings[0][0] == (135.1, 34.6)

    # The area forgotten in the dock: a new dock (QGIS started again) still offers the saved ones.
    dock.set_drawn(None)
    dock._fill_saved_areas()
    tokyo = dock.saved_box.findText("東京湾")
    dock.area_box.setCurrentIndex(dock.area_box.findData("saved"))
    # Choosing one far from the map's view moves the map there; it is drawn on the map.
    iface.canvas.setExtent(QgsRectangle(0, 0, 1, 1))
    dock.saved_box.setCurrentIndex(tokyo)
    dock._saved_chosen(move=True)
    assert iface.canvas.extent().contains(QgsPointXY(139.72, 35.62))
    assert dock.overlay.area.numberOfVertices() > 0 and dock.drawn_shape()[0][0] == [139.71, 35.61]
    # The watch dialog gets it as the area drawn.
    seen = []
    dock.watch_requested = lambda catalog, types, conditions, drawn, **where: seen.append((drawn, where))
    dock._watch()
    assert seen and seen[0][0][0][0] == [139.71, 35.61] and seen[0][1]["area"] == "drawn"

    # Renamed; a name another area has is refused.
    assert dock.rename_saved_area("大阪湾") and dock.saved_box.currentText() == "東京湾"
    assert dock.rename_saved_area("東京湾（北）") is None and dock.saved_box.currentText() == "東京湾（北）"
    # A view keeps the saved area chosen.
    dock.views.save("北")
    dock.saved_box.setCurrentIndex(dock.saved_box.findText("大阪湾"))
    dock.area_box.setCurrentIndex(dock.area_box.findData("extent"))
    dock.views.choose("北")
    assert dock.area_box.currentData() == "saved" and dock.saved_box.currentText() == "東京湾（北）"
    # Deleted (asked first).
    monkeypatch.setattr(saved_part, "ask_no", lambda parent, title, text, **_k: True)
    dock.ask_delete_saved_area()
    assert [a.name for a in image_prefs.saved_areas()] == ["大阪湾"] and dock.saved_box.currentText() == "大阪湾"
    dock.delete_saved_area()
    assert image_prefs.saved_areas() == [] and not dock.saved_box.isEnabled() and dock.area() is None


def test_the_list_as_a_layer_with_its_time(plugin):
    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    layer = dock.add_layer()
    assert layer.featureCount() == 3 and layer.name() == "画像カタログ 衛星画像"
    assert layer.temporalProperties().isActive() and layer.temporalProperties().startField() == "ACQ"
    assert {f["IMG_ID"] for f in layer.getFeatures()} == {"A", "B", "C"}


def test_watches_notify_new_images_only(plugin, monkeypatch):
    p, iface, folder, fake, images = plugin
    notices = p.api.notices
    catalog = p.api.config.image_catalogs[0]
    # The check QGIS's start asks for (QTimer.singleShot(0)) done first, with no watch yet: run after the watch is
    # added, it checked it too and its 「確認済み」 could come after the watch's own 「条件に合う画像 2 件」.
    APP.processEvents()
    watch = notices.add_watch(catalog, TYPES, EMPTY_SEARCH.with_(sensor="S1"), [], "S1 の新着")
    # The first check lists every image already there (tsudo, 2026-11-18), read: not announced as new.
    assert wait_for(lambda: notices.notices.topLevelItemCount() == 2 and not notices.store().watch(watch.id).past)
    listed = notices.store().notices()
    assert sorted(n.image_id for n in listed) == ["A", "B"] and all(n.read and n.earlier for n in listed)
    assert notices.notices.topLevelItem(0).text(0) == "設定前から" and p.notices_action.text() == "通知"
    assert sorted(notices.store().watch(watch.id).seen) == ["A", "B"]
    assert "条件に合う画像 2 件" in notices.status.text()
    now = time.time() * 1000
    images.add({"IMG_ID": "D", "ACQ": now - DAY, "SENSOR": "S1", "OFF_NADIR": 5, "AZ": 90, "PATH": "https://x.example/d.tif"}, ring(139, 35, 140, 36))
    images.add({"IMG_ID": "E", "ACQ": now - DAY, "SENSOR": "S2", "PATH": None}, ring(139, 35, 140, 36))
    notices.check(force=True)
    assert wait_for(lambda: notices.notices.topLevelItemCount() == 3)
    assert notices.notices.topLevelItem(0).text(2) == "D" and notices.notices.topLevelItem(0).text(0) != "設定前から"
    assert p.notices_action.text() == "通知（1）"
    # Checked again: nothing new.
    notices.check(force=True)
    assert wait_for(lambda: not notices._checking)
    assert len(notices.store().notices()) == 3
    # Moving to it marks it read.
    notices.notices.topLevelItem(0).setSelected(True)
    notices.zoom_to_chosen()
    assert p.notices_action.text() == "通知"
    # Off, renamed and deleted.
    item = notices.watches.topLevelItem(0)
    item.setCheckState(0, Qt.CheckState.Unchecked)
    assert not notices.store().watch(watch.id).enabled
    notices.watches.setCurrentItem(item)
    notices.notices.clearSelection()
    monkeypatch.setattr("mikage.ui.notices_dock.ask_no", lambda *a, **k: False)
    notices.delete_chosen_watch()
    assert len(notices.store().watches()) == 1
    monkeypatch.setattr("mikage.ui.notices_dock.ask_no", lambda *a, **k: True)
    notices.delete_chosen_watch()
    assert notices.store().watches() == [] and notices.store().notices() == []


def test_a_check_asked_for_while_one_runs_is_not_lost(plugin, monkeypatch):
    """The cause of the old flakiness: 「確認」 asked for while a check was ending was dropped."""
    import threading

    from mikage.ui import notices_dock

    p, iface, folder, fake, images = plugin
    notices = p.api.notices
    watch = notices.add_watch(p.api.config.image_catalogs[0], TYPES, EMPTY_SEARCH.with_(sensor="S1"), [], "S1 の新着")
    assert wait_for(lambda: notices.store().watch(watch.id).last_checked is not None and not notices._checking)
    # A check that has asked the catalog and not yet ended …
    asked = threading.Event()
    release = threading.Event()
    real = notices_dock.check_due

    def held(*args, **kwargs):
        added = real(*args, **kwargs)
        asked.set()
        release.wait(10)
        return added

    monkeypatch.setattr(notices_dock, "check_due", held)
    notices.check(force=True)
    assert wait_for(asked.is_set)
    # … when a new image comes and 「確認」 is asked for again.
    images.add({"IMG_ID": "D", "ACQ": time.time() * 1000 - DAY, "SENSOR": "S1", "PATH": None}, ring(139, 35, 140, 36))
    notices.check(force=True)
    release.set()
    assert wait_for(lambda: notices.notices.topLevelItemCount() == 3)  # A and B there before, D new
    assert notices.notices.topLevelItem(0).text(2) == "D"


def test_a_point_watch_and_the_plan_reminders(plugin, monkeypatch):
    p, iface, folder, fake, images = plugin
    notices = p.api.notices
    from mikage.ui import notices_dock

    class Accept:
        def __init__(self, lon, lat, catalogs, watches, parent):
            self.name = type("N", (), {"text": lambda self: "東京湾"})()
            self._watches = watches

        def exec(self):
            return notices_dock.QDialog.DialogCode.Accepted

        def chosen_watch(self):
            return self._watches[0].id if self._watches else None

        def chosen_catalog(self):
            return p.api.config.image_catalogs[0]

    monkeypatch.setattr(notices_dock, "PointWatchDialog", Accept)
    notices.watch_point(139.7, 35.6)
    assert wait_for(lambda: notices.store().watches() and notices.store().watches()[0].last_checked is not None)
    [watch] = notices.store().watches()
    assert watch.name == "東京湾" and watch.areas == [{"kind": "points", "points": [[139.7, 35.6]]}]
    # Another point added to it: the images there already are noted first.
    notices.watch_point(10.5, 10.5)
    assert wait_for(lambda: len(notices.store().watch(watch.id).areas[0]["points"]) == 2)
    # A reminder of the imaging plan becomes a notice.
    from mikage.core.plan.remind import PlanReminder

    r = PlanReminder("x|1", time.time() * 1000 + 600000, time.time() * 1000, "OPT-1", "東京", 10.0, [[[139, 35], [139, 36], [140, 36], [139, 35]]])
    notices.add_plan_notice(r, "10/23 10:00 OPT-1 が撮像（あと 10 分）・東京・オフナディア角 10°")
    item = notices.notices.topLevelItem(0)
    assert item.text(1) == "撮像計画" and item.text(2).startswith("10/23 10:00 OPT-1")
    assert p.notices_action.text() == "通知（1）"


def test_closing_the_docks_cancels_their_tasks(plugin):
    p, iface, folder, fake, images = plugin
    for dock in (p.api.image_catalog, p.api.notices):
        ended = []

        def work(task):
            while not task.isCanceled():
                time.sleep(0.01)
            task.check()

        dock._start("止まらない作業", work, lambda r: ended.append("done"), lambda m: ended.append(m))
        dock.close_down()
        assert wait_for(lambda: ended, 5000)
        assert ended == ["取消"]


def _layer(kind: str, crs: str, wkts) -> "QgsVectorLayer":
    from qgis.core import QgsFeature, QgsGeometry, QgsVectorLayer

    layer = QgsVectorLayer(f"{kind}?crs={crs}", "範囲", "memory")
    features = []
    for wkt in wkts:
        f = QgsFeature(layer.fields())
        f.setGeometry(QgsGeometry.fromWkt(wkt))
        features.append(f)
    layer.dataProvider().addFeatures(features)
    QgsProject.instance().addMapLayer(layer)
    return layer


def _asked_shape(fake):
    form = next(f for u, f in fake.asked if u.endswith("/query") and "returnCountOnly" not in f)
    return form["geometryType"], json.loads(form["geometry"])


def test_searching_over_a_layers_geometry_as_it_is(plugin):
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    dock.show()
    # A triangle in Web Mercator over C only; and a second polygon overlapping it: joined into one.
    to_3857 = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), QgsCoordinateReferenceSystem("EPSG:3857"), QgsProject.instance())

    def mercator(wkt):
        g = QgsGeometry.fromWkt(wkt)
        g.transform(to_3857)
        return g.asWkt()

    polygons = _layer("Polygon", "EPSG:3857", [mercator("POLYGON((139.71 35.61, 139.74 35.61, 139.74 35.64, 139.71 35.61))"),
                                               mercator("POLYGON((139.72 35.61, 139.73 35.61, 139.73 35.60, 139.72 35.61))")])
    # 「レイヤー」 chosen: the active layer is taken, and the row with the layer shows.
    iface.setActiveLayer(polygons)
    i = dock.area_box.findData("layer")
    dock.area_box.setCurrentIndex(i)
    dock._area_chosen(i)
    assert dock.area_layer.currentLayer() is polygons and not dock.layer_row.isHidden()
    fake.asked.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    kind, shape = _asked_shape(fake)
    assert kind == "esriGeometryPolygon" and len(shape["rings"]) == 1
    ring = shape["rings"][0]
    # The shape itself in WGS 84 (not its extent): the union's corners, the outer ring clockwise.
    assert ring[0] == ring[-1] and len(ring) > 5
    assert any(abs(x - 139.71) < 1e-6 and abs(y - 35.61) < 1e-6 for x, y in ring)
    assert any(abs(x - 139.73) < 1e-6 and abs(y - 35.60) < 1e-6 for x, y in ring)
    assert sum(ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1] for i in range(len(ring) - 1)) < 0
    assert {r.id for r in dock.records} == {"A", "B", "C"}

    # Only the chosen features: none chosen says so and asks nothing.
    dock.selected_only.setChecked(True)
    fake.asked.clear()
    dock.search()
    assert dock.status.text() == "「範囲」に選択地物なし" and not fake.asked
    polygons.selectByIds([next(polygons.getFeatures()).id()])
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    assert len(_asked_shape(fake)[1]["rings"][0]) == 4

    # A line layer: a polyline; a point layer: a multipoint.
    lines = _layer("LineString", "EPSG:4326", ["LINESTRING(139.71 35.62, 139.74 35.63)", "LINESTRING(139.60 35.52, 139.61 35.53)"])
    dock.use_layer(lines)
    fake.asked.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    kind, shape = _asked_shape(fake)
    assert kind == "esriGeometryPolyline" and sorted(shape["paths"]) == [[[139.6, 35.52], [139.61, 35.53]], [[139.71, 35.62], [139.74, 35.63]]]
    points = _layer("Point", "EPSG:4326", ["POINT(139.72 35.62)", "POINT(139.79 35.69)"])
    dock.use_layer(points)
    fake.asked.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    kind, shape = _asked_shape(fake)
    assert kind == "esriGeometryMultipoint" and shape["points"] == [[139.72, 35.62], [139.79, 35.69]]

    # The layer removed: nothing chosen, and the search says so.
    QgsProject.instance().removeMapLayer(points.id())
    dock.area_layer.setLayer(None)
    fake.asked.clear()
    dock.search()
    assert dock.status.text() == "範囲のレイヤーが未選択" and not fake.asked
    # Back to the extent: the layer row hides.
    dock.area_box.setCurrentIndex(dock.area_box.findData("extent"))
    assert dock.layer_row.isHidden()


def test_a_watch_over_a_layers_shape_keeps_a_copy_taken_again_on_request(plugin, monkeypatch):
    from qgis.core import QgsFeature, QgsGeometry

    from mikage.ui import notices_dock, watch_dialog

    p, iface, folder, fake, images = plugin
    notices, dock = p.api.notices, p.api.image_catalog
    dock.show()
    harbor = _layer("Polygon", "EPSG:4326", ["POLYGON((10 10, 11 10, 11 11, 10 10))", "POLYGON((10.5 10, 11.5 10, 11.5 10.5, 10.5 10))"])
    harbor.setName("港湾")

    class Auto:
        """The dialog as it is, OK pressed."""

        def __init__(self, cls):
            self.cls, self.shown = cls, []

        def __call__(self, *args, **kwargs):
            dialog = self.cls(*args, **kwargs)
            dialog.exec = lambda: (dialog.accept(), dialog.result())[1]
            self.shown.append(dialog)
            return dialog

    watching = Auto(watch_dialog.WatchDialog)
    monkeypatch.setattr(notices_dock, "WatchDialog", watching)
    # Searching over the layer, 「この条件で監視…」 offers it (with 選択地物のみ as searched).
    dock.use_layer(harbor)
    dock._watch()
    assert wait_for(lambda: notices.store().watches() and notices.store().watches()[0].last_checked is not None)
    dialog = watching.shown[0]
    assert dialog.area.currentData() == "layer" and dialog.choice.layer.currentLayer() is harbor and not dialog.choice.selected_only.isChecked()
    assert "今の地物 2 件の形を監視に写して保存" in dialog.choice.note.text()
    [watch] = notices.store().watches()
    # The two polygons joined into one ring, copied; the layer it came from by name and id (no source).
    assert [a["kind"] for a in watch.areas] == ["polygon"] and len(watch.areas[0]["rings"]) == 1
    assert watch.area_layer == {"name": "港湾", "id": harbor.id(), "kind": "polygon", "features": 2, "selectedOnly": False}
    assert watch.seen == []
    assert "レイヤー「港湾」（2 地物）" in notices.watches.topLevelItem(0).text(1)

    # The layer edited later: the watch keeps the shape it had.
    far = QgsFeature(harbor.fields())
    far.setGeometry(QgsGeometry.fromWkt("POLYGON((30 30, 31 30, 31 31, 30 30))"))
    harbor.dataProvider().addFeatures([far])
    now = time.time() * 1000
    images.add({"IMG_ID": "D", "ACQ": now - DAY, "SENSOR": "S1", "PATH": None}, ring(10.2, 10.1, 10.4, 10.3))
    images.add({"IMG_ID": "E", "ACQ": now - DAY, "SENSOR": "S1", "PATH": None}, ring(30.2, 30.1, 30.4, 30.3))
    fake.asked.clear()
    notices.check(force=True)
    assert wait_for(lambda: notices.notices.topLevelItemCount() == 1)
    assert notices.notices.topLevelItem(0).text(2) == "D"
    _, shape = _asked_shape(fake)
    assert len(shape["rings"]) == 1
    assert notices.store().watch(watch.id).area_layer["name"] == "港湾"

    # 「範囲の変更…」: the layer's shape taken again (the same layer offered); what is there already is not notified,
    # but listed (read, 「設定前から」) by the check that follows.
    changing = Auto(watch_dialog.WatchAreaDialog)
    monkeypatch.setattr(notices_dock, "WatchAreaDialog", changing)
    notices.watches.setCurrentItem(notices.watches.topLevelItem(0))
    notices.change_chosen_area()
    assert wait_for(lambda: len(notices.store().watch(watch.id).areas[0]["rings"]) == 2)
    dialog = changing.shown[0]
    assert dialog.area.currentData() == "layer" and dialog.choice.layer.currentLayer() is harbor
    assert "E" in notices.store().watch(watch.id).seen and notices.store().watch(watch.id).area_layer["features"] == 3
    assert wait_for(lambda: notices.notices.topLevelItemCount() == 2 and not notices._checking)
    e = next(n for n in notices.store().notices() if n.image_id == "E")
    assert e.read and e.earlier and notices.store().watch(watch.id).past is None
    images.add({"IMG_ID": "F", "ACQ": now - DAY, "SENSOR": "S1", "PATH": None}, ring(30.5, 30.1, 30.6, 30.2))
    notices.check(force=True)
    assert wait_for(lambda: notices.notices.topLevelItemCount() == 3)
    assert {notices.notices.topLevelItem(i).text(2) for i in range(3)} == {"D", "E", "F"}

    # Only the chosen features with none chosen: not accepted, and the dialog says why.
    catalog = p.api.config.image_catalogs[0]
    dialog = watch_dialog.WatchDialog(catalog, EMPTY_SEARCH, iface.canvas, harbor, None, None, "layer", True)
    dialog.accept()
    assert dialog.result() != dialog.DialogCode.Accepted and dialog.choice.note.text() == "「港湾」に選択地物なし"
    harbor.selectByIds([next(harbor.getFeatures()).id()])
    dialog.accept()
    areas, origin = dialog.chosen()
    assert dialog.result() == dialog.DialogCode.Accepted and origin["selectedOnly"] and origin["features"] == 1
    # The active layer with chosen features: offered with 選択地物のみ (as 「選択中の地物」 was).
    dialog = watch_dialog.WatchDialog(catalog, EMPTY_SEARCH, iface.canvas, harbor, None)
    assert dialog.area.currentData() == "extent" and dialog.choice.selected_only.isChecked()
    assert [dialog.area.itemData(i) for i in range(dialog.area.count())] == ["extent", "layer", "none"]
    # A line layer: lines.
    lines = _layer("LineString", "EPSG:4326", ["LINESTRING(20 20, 21 21)"])
    dialog.choice.layer.setLayer(lines)
    dialog.area.setCurrentIndex(dialog.area.findData("layer"))
    assert not dialog.choice.selected_only.isChecked()
    areas, origin = dialog.choice.chosen()
    assert areas == [{"kind": "lines", "paths": [[[20.0, 20.0], [21.0, 21.0]]]}] and origin["kind"] == "lines"

    # The layer gone from the project: 「範囲の変更…」 says so and asks for another.
    QgsProject.instance().removeMapLayer(harbor.id())
    dialog = watch_dialog.WatchAreaDialog(notices.store().watch(watch.id), iface.canvas)
    assert dialog.area.currentData() == "layer" and dialog.choice.layer.currentLayer() is None
    assert dialog.choice.note.text() == "元のレイヤー「港湾」がプロジェクトになし。取り直すレイヤーを選択"
    dialog.accept()
    assert dialog.result() != dialog.DialogCode.Accepted and dialog.choice.note.text() == "範囲のレイヤーが未選択"


def test_days_and_angles_typed_in_other_ways_are_read_or_stop_the_search(plugin):
    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    dock.show()
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))

    def where():
        return next(f for u, f in fake.asked if u.endswith("/query") and "returnCountOnly" not in f)["where"]

    # 2026/11/9 and full-width digits are days too: the condition is asked (before, it was quietly left out).
    dock.acquired_from.setText("２０２６／１０／１")
    dock.acquired_to.setText("20261109")
    dock.more.set_open(True)
    dock.max_angle.setText("３０°")
    fake.asked.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    asked = where()
    assert "ACQ >= TIMESTAMP" in asked and "ACQ < TIMESTAMP" in asked and "OFF_NADIR <= 30" in asked
    # What can't be read stops the search and says which box: nothing is asked.
    for box, text, said in ((dock.acquired_to, "2026-02-30", "撮像日時の「2026-02-30」は読めない。日付は 2026-11-09、時刻もなら 2026-11-09 10:30 の形で入力"),
                            (dock.max_angle, "三十", "角度の「三十」は読めない。数字で入力")):
        before = box.text()
        box.setText(text)
        fake.asked.clear()
        dock.search()
        assert dock.status.text() == said and not fake.asked
        box.setText(before)
    # A closed 詳細条件 is read too (tsudo 2026-11-28): its heading says what is set, 「クリア」 empties it.
    dock.more.set_open(False)
    assert dock.more.title() == "詳細条件（角度 30° まで）"
    dock.max_angle.setText("三十")
    assert dock.input_problem() == "角度の「三十」は読めない。数字で入力" and dock.more.title() == "詳細条件（角度）"
    dock.clear_more()
    assert dock.input_problem() is None and dock.more.title() == "詳細条件" and dock.conditions().max_angle is None
    dock.more.set_open(True)
    assert dock.more.title() == "詳細条件"
    dock.more.set_open(False)
    dock.acquired_from.clear()
    dock.acquired_to.clear()


def test_the_period_takes_times_to_the_minute(plugin):
    from datetime import datetime

    from mikage.core.util import utc_text

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    dock.show()
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))

    def where():
        return next(f for u, f in fake.asked if u.endswith("/query") and "returnCountOnly" not in f)["where"]

    def ms(*args):
        return datetime(*args).timestamp() * 1000

    # A day and a time; the end a time alone, on the start's day (〜 12:00 takes in 12:00:59).
    dock.acquired_from.setText("2026/11/9 10:30")
    dock.acquired_to.setText("１２：００")
    assert dock.conditions().acquired_from == "2026-11-09 10:30" and dock.conditions().acquired_to == "2026-11-09 12:00"
    fake.asked.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
    asked = where()
    assert f"ACQ >= TIMESTAMP '{utc_text(ms(2026, 11, 9, 10, 30))}'" in asked
    assert f"ACQ < TIMESTAMP '{utc_text(ms(2026, 11, 9, 12, 1))}'" in asked
    # The 詳細条件 periods take times too.
    dock.more.set_open(True)
    dock.registered_from.setText("2026-11-01 9:00")
    dock.system_to.setText("2026-11-08T23:30")
    c = dock.conditions()
    assert (c.registered_from, c.system_registered_to) == ("2026-11-01 09:00", "2026-11-08 23:30")
    # A time alone needs a day on the left; a time that is not one stops the search.
    for start, end, said in (("", "12:00", "撮像日時の「12:00」は読めない。時刻だけなら左に日付を入力"),
                             ("2026-11-09 25:00", "", "撮像日時の「2026-11-09 25:00」は読めない。日付は 2026-11-09、時刻もなら 2026-11-09 10:30 の形で入力")):
        dock.acquired_from.setText(start)
        dock.acquired_to.setText(end)
        fake.asked.clear()
        dock.search()
        assert dock.status.text() == said and not fake.asked
    assert "2026-11-09 10:30" in dock.acquired_from.toolTip() and dock.acquired_to.placeholderText() == "YYYY-MM-DD [hh:mm]"
    for box in (dock.acquired_from, dock.acquired_to, dock.registered_from, dock.registered_to, dock.system_from, dock.system_to):
        box.clear()
    dock.more.set_open(False)


def test_the_options_heading_says_them_and_the_list_menu_has_the_rest(plugin):
    """点検 9 (tsudo 2026-11-28): the options in 「開き方と表示」, said in its closed heading; 「その他」 in the right-click menu too."""
    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    fold, zoom, style = dock.options_fold, dock.zoom_opened.isChecked(), dock.footprint_box.currentIndex()
    fold.set_open(False)
    dock.zoom_opened.setChecked(True)
    dock.footprint_box.setCurrentIndex(dock.footprint_box.findData("outline"))
    assert fold.full_title() == "開き方と表示"  # the first ones: nothing to say
    dock.zoom_opened.setChecked(False)
    dock.footprint_box.setCurrentIndex(dock.footprint_box.findData("fill"))
    # (full_title: the dock may be narrower than the heading, which then ends 「…）」)
    assert fold.full_title() == "開き方と表示（移動しない・塗りつぶし）"
    assert fold.title().startswith("開き方と表示（移動しない")
    fold.set_open(True)
    assert fold.title() == fold.full_title() == "開き方と表示"
    dock.zoom_opened.setChecked(zoom)
    dock.footprint_box.setCurrentIndex(style)
    dock._list_menu(QPoint(1, 1))
    texts = [a.text() for a in dock._menu.actions() if not a.isSeparator()]
    assert texts[:2] == ["開く", "範囲へ移動"] and "パスをコピー" in texts and "ファイルなしで記録" not in texts
    dock._menu.hide()


def test_a_record_whose_path_is_a_folder_opens_the_images_its_sensor_names(plugin, monkeypatch):
    from mikage.core.catalog.search import record_of
    from mikage.qgis_io.catalog_io import IMAGE_FILE
    from mikage.qgis_io.obs_images import open_images

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    scene = folder / "2026" / "Scene_D"
    for rel in ("PAN/b_P.TIF", "PAN/a_P.tif", "PAN/sub/c_P.tif", "MS/a_M.tif", "PAN/a_P.tif.aux.xml"):
        (scene / rel).parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".xml"):
            (scene / rel).write_text("<PAMDataset/>")
        else:
            geotiff(scene / rel)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    catalog = dock._shown_catalog
    record = record_of({"attributes": {"IMG_ID": "D", "SENSOR": "S1", "PATH": "\\\\nas\\images\\2026\\scene_d"}}, catalog.fields)
    asked = []
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: asked.append((r.id, files, more)) or files[:2])
    layers = dock.open_records([record])
    # S1's pattern: the PAN images at any depth (not MS, nor the .aux.xml), in natural order; the two chosen open.
    assert asked == [("D", ["PAN/a_P.tif", "PAN/b_P.TIF", "PAN/sub/c_P.tif"], False)]
    assert [l.name() for l in layers] == ["PAN/a_P.tif", "PAN/b_P.TIF"]
    assert all(l.isValid() and l.customProperty(IMAGE_ID) == "D" for l in layers)
    assert [l.customProperty(IMAGE_FILE) for l in layers] == ["PAN/a_P.tif", "PAN/b_P.TIF"]
    group = QgsProject.instance().layerTreeRoot().findGroup("D")
    assert group is not None and [n.layerId() for n in group.findLayers()] == [l.id() for l in layers]
    # 「観測記録」: one image of the record (tsudo 2026-11-09: recorded per record, not per file), named by its id (2026-11-10).
    [image] = [i for i in open_images() if i.id == "D"]
    assert image.name == "D" and image.layer_ids == tuple(l.id() for l in layers)
    # Cancelled: nothing opens.
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: None)
    assert dock.open_records([record]) == []
    # Another sensor: the `*` pattern (.jp2), none here, so the reason is shown.
    other = record_of({"attributes": {"IMG_ID": "E", "SENSOR": "S7", "PATH": "\\\\nas\\images\\2026\\scene_d"}}, catalog.fields)
    assert dock.open_records([other]) == []
    assert "E のフォルダ" in dock.status.text() and "画像なし" in dock.status.text()
    # One image only: opened without asking, by itself (no group), named by the record's id (tsudo 2026-11-10).
    (scene / "only").mkdir()
    geotiff(scene / "only" / "x.jp2")
    one = record_of({"attributes": {"IMG_ID": "F", "SENSOR": "S7", "PATH": "\\\\nas\\images\\2026\\scene_d\\only"}}, catalog.fields)
    asked.clear()
    [layer] = dock.open_records([one])
    assert layer.name() == "F" and layer.customProperty(IMAGE_FILE) == "x.jp2"
    assert QgsProject.instance().layerTreeRoot().findGroup("F") is None
    assert [(i.name, i.layer_ids) for i in open_images() if i.id == "F"] == [("F", (layer.id(),))]


def test_close_previous_closes_the_images_opened_before_once_the_next_are_open(plugin, monkeypatch):
    """tsudo 2026-11-10: looking through the list one image after another, the image opened before closes (kept per user)."""
    from qgis.core import QgsFeature, QgsVectorLayer
    from mikage.core.catalog.search import record_of
    from mikage.qgis_io.ai_results_io import RESULTS_OF
    from mikage.qgis_io.catalog_io import RECORD_GROUP
    from mikage.qgis_io.obs_images import open_images

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    catalog = dock._shown_catalog
    scene = folder / "2026" / "Scene_G"
    for rel in ("PAN/a_P.tif", "PAN/b_P.tif"):
        (scene / rel).parent.mkdir(parents=True, exist_ok=True)
        geotiff(scene / rel)
    a = next(r for r in dock.records if r.id == "A")
    g = record_of({"attributes": {"IMG_ID": "G", "SENSOR": "S1", "PATH": "\\\\nas\\images\\2026\\scene_g"}}, catalog.fields)

    def a_as(image_id: str):
        """Another catalog image of the same file (an image open is chosen, not added twice: each opening here is another id)."""
        return record_of({"attributes": {"IMG_ID": image_id, "SENSOR": "S1", "PATH": "\\\\nas\\images\\2026\\a.tif"}}, catalog.fields)

    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: files)
    # A record of one file: its layer and its image in 観測記録 are named by its id (tsudo 2026-11-10: not by the file).
    # On as it starts (tsudo 2026-12-02: 「デフォルトチェックで」); off here first.
    assert dock.close_previous.isChecked() and not dock.close_previous.isHidden() and image_prefs.close_previous()
    dock.close_previous.setChecked(False)
    assert not image_prefs.close_previous()
    [first] = dock.open_records([a])
    assert first.name() == "A" and [(i.id, i.name) for i in open_images()] == [("A", "A")]
    # The same image again: its layer, not a second one (操作性点検 3, tsudo 2026-11-23).
    assert dock.open_records([a]) == [first] and len(project.mapLayers()) == 1 and "開いている画像" in dock.status.text()
    # Off: the images stay.
    [second] = dock.open_records([a_as("A2")])
    assert {first.id(), second.id()} <= set(project.mapLayers())
    # On: the next opens, then those opened since it was on close (the one opened before it was turned on stays).
    dock.close_previous.setChecked(True)
    assert image_prefs.close_previous()
    tiles = dock.open_records([g])
    assert [l.name() for l in tiles] == ["PAN/a_P.tif", "PAN/b_P.tif"] and first.id() in project.mapLayers()
    tile_ids = [t.id() for t in tiles]
    group = root.findGroup("G")
    assert group is not None and group.customProperty(RECORD_GROUP) == "G"
    # Its AI results (tsudo 2026-11-26): the external ones QGIS put in the group (above the file chosen), its detection at the top.
    results = QgsVectorLayer("Point?crs=EPSG:4326", "外部 AI 結果 船舶検出（G）", "memory")
    results.setCustomProperty(RESULTS_OF, "G")
    project.addMapLayer(results, False)
    group.insertLayer(0, results)
    detected = QgsVectorLayer("Polygon?crs=EPSG:4326&field=class:string&field=score:double&field=image_id:string&field=model:string"
                              "&field=detected_at:datetime", "物体検出（船舶）", "memory")
    f = QgsFeature(detected.fields())
    f["image_id"] = "G"
    detected.dataProvider().addFeatures([f])
    project.addMapLayer(detected)
    ai_ids = [results.id(), detected.id()]
    [third] = dock.open_records([a_as("A3")])
    # The folder record's layers went, its AI results and its group with them; the new image is there.
    third_id = third.id()
    assert all(project.mapLayer(i) is None for i in tile_ids + ai_ids) and root.findGroup("G") is None
    assert {third_id, first.id(), second.id()} <= set(project.mapLayers())
    # Nothing opened (no place): what was opened stays.
    assert dock.open_records([r for r in dock.records if r.id == "C"]) == []
    assert third_id in project.mapLayers()
    # One of a folder's images opened by itself: named by the record's id, not grouped; the one before closes.
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: files[1:])
    [one] = dock.open_records([g])
    assert one.name() == "G" and root.findGroup("G") is None and project.mapLayer(third_id) is None
    # Off again: nothing closes, and turning it on later does not close what was opened while it was off.
    dock.close_previous.setChecked(False)
    assert not image_prefs.close_previous()
    [fourth] = dock.open_records([a_as("A4")])
    dock.close_previous.setChecked(True)
    [fifth] = dock.open_records([a_as("A5")])
    assert {one.id(), fourth.id(), fifth.id()} <= set(project.mapLayers())
    # A layer taken out by hand meanwhile: nothing to close, nothing breaks.
    one_id = one.id()
    project.removeMapLayer(fifth.id())
    [sixth] = dock.open_records([a_as("A6")])
    assert {sixth.id(), fourth.id(), one_id} <= set(project.mapLayers())
    # A catalog without image files: the option for 「ファイルなしで記録」 (tsudo 2026-11-25), unless the role may not record.
    catalog.image_files = False
    dock._show_file_buttons()
    assert not dock.close_previous.isHidden()
    monkeypatch.setattr(dock, "allows", lambda key: key != "catalog.record")
    dock._show_file_buttons()
    assert dock.close_previous.isHidden()
    monkeypatch.undo()
    catalog.image_files = True
    dock._show_file_buttons()
    assert not dock.close_previous.isHidden()


def test_the_map_goes_to_the_images_opened_all_of_them_when_several(plugin, monkeypatch):
    """tsudo 2026-11-10: opening from the catalog moves and zooms the map to the opened files (the box around all of them)."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsRectangle
    from mikage.core.catalog.search import record_of

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    canvas = iface.canvas
    # The map in another CRS than the images: their extents are shown in the map's.
    mercator = QgsCoordinateReferenceSystem("EPSG:3857")
    canvas.setDestinationCrs(mercator)
    to_map = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), mercator, QgsProject.instance())

    def shown(west, south, east, north):
        box = to_map.transformBoundingBox(QgsRectangle(west, south, east, north))
        extent = canvas.extent()
        # The whole box in view, and the view not much larger than it (a small margin around).
        assert extent.contains(box), (extent.toString(), box.toString())
        assert extent.width() < box.width() * 1.6 or extent.height() < box.height() * 1.6, (extent.toString(), box.toString())

    far = QgsRectangle(-1e6, -1e6, -9e5, -9e5)
    canvas.setExtent(far)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    assert dock.zoom_opened.isChecked() and not dock.zoom_opened.isHidden() and image_prefs.zoom_to_opened()
    # One image (A.TIF: 139.6–139.8, 35.5–35.7).
    a = next(r for r in dock.records if r.id == "A")
    [layer] = dock.open_records([a])
    shown(139.6, 35.5, 139.8, 35.7)
    # A folder record of files in different places: the box around all of those opened.
    catalog = dock._shown_catalog
    scene = folder / "2026" / "Scene_Z"
    (scene / "PAN").mkdir(parents=True)
    geotiff(scene / "PAN" / "a_P.tif", west=140.0)
    geotiff(scene / "PAN" / "b_P.tif", west=140.5)
    geotiff(scene / "PAN" / "c_P.tif", west=141.5)
    z = record_of({"attributes": {"IMG_ID": "Z", "SENSOR": "S1", "PATH": "\\\\nas\\images\\2026\\scene_z"}}, catalog.fields)
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: files[:2])
    assert len(dock.open_records([z])) == 2
    shown(140.0, 35.5, 140.7, 35.7)
    # Several records at once: around all of them.
    canvas.setExtent(far)
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: files[2:])
    assert len(dock.open_records([a, z])) == 2
    shown(139.6, 35.5, 141.7, 35.7)
    # Nothing opened: the map stays where it is.
    canvas.setExtent(far)
    before = canvas.extent()
    assert dock.open_records([r for r in dock.records if r.id == "C"]) == []
    assert canvas.extent() == before
    # Off (kept for the PC): the map is not moved.
    dock.zoom_opened.setChecked(False)
    assert not image_prefs.zoom_to_opened()
    assert len(dock.open_records([a])) == 1
    assert canvas.extent() == before
    dock.zoom_opened.setChecked(True)
    assert image_prefs.zoom_to_opened()
    # A catalog without image files has no 開く, so no such option either.
    catalog.image_files = False
    dock._show_file_buttons()
    assert dock.zoom_opened.isHidden()
    catalog.image_files = True
    dock._show_file_buttons()


def test_layers_extent_takes_each_layer_from_its_own_crs(tmp_path):
    """catalog_io.layers_extent: the box around layers in the map's CRS; a layer without a CRS as it is; None for none."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsRasterLayer, QgsRectangle
    from osgeo import gdal

    from mikage.qgis_io.catalog_io import layers_extent

    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    mercator = QgsCoordinateReferenceSystem("EPSG:3857")
    a = QgsRasterLayer(geotiff(tmp_path / "a.tif"), "a", "gdal")
    b = QgsRasterLayer(geotiff(tmp_path / "b.tif", west=140.0), "b", "gdal")
    assert a.isValid() and b.isValid()
    assert layers_extent([], wgs84) is None
    box = layers_extent([a, b], wgs84)
    assert [round(v, 6) for v in (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum())] == [139.6, 35.5, 140.2, 35.7]
    expected = QgsCoordinateTransform(wgs84, mercator, QgsProject.instance()).transformBoundingBox(QgsRectangle(139.6, 35.5, 140.2, 35.7))
    box = layers_extent([a, b], mercator)
    assert abs(box.xMinimum() - expected.xMinimum()) < 1 and abs(box.yMaximum() - expected.yMaximum()) < 1
    # An image without a georeference: in its pixels, as QGIS draws it.
    plain = tmp_path / "plain.tif"
    ds = gdal.GetDriverByName("GTiff").Create(str(plain), 30, 10, 1, gdal.GDT_Byte)
    ds = None
    c = QgsRasterLayer(str(plain), "c", "gdal")
    assert c.isValid()
    box = layers_extent([c], mercator)
    assert (box.width(), box.height()) == (30, 10)


def test_a_rewritten_path_is_opened_when_it_is_there_and_the_path_as_written_otherwise(tmp_path):
    """`pathMappings` `pattern` / `to`: //(host)/(any folders)/(image ID) → (drive):/(image ID), else the path as written."""
    from mikage.core.catalog import catalog_of
    from mikage.core.catalog.paths import PathError, path_mappings_of
    from mikage.core.catalog.search import record_of
    from mikage.qgis_io.catalog_io import locate_record

    QgsSettings().remove("mikage")
    local, nas = tmp_path / "local", tmp_path / "nas"
    for rel in ("local/SCENE_X/PAN/a.tif", "local/SCENE_Z/notes.txt", "local/b.tif",
                "nas/2026/11/SCENE_Y/a.tif", "nas/2026/11/SCENE_Z/a.tif", "nas/2026/11/b.tif"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".tif"):
            geotiff(tmp_path / rel)
        else:
            (tmp_path / rel).write_text("")
    problems = []
    mappings = path_mappings_of([
        {"pattern": "^//[^/]+/(?:[^/]+/)*([^/]+)$", "to": local.as_posix() + "/$1", "label": "手元の複製"},
        {"prefix": "\\\\nas\\images", "label": "画像サーバー"},
    ], problems)
    assert not problems
    image_prefs.set_path_folder("\\\\nas\\images", str(nas))
    catalog = catalog_of({"url": IMAGES, "fields": {"id": "IMG_ID", "source": "PATH"}}, problems, 0)

    def where(path):
        record = record_of({"attributes": {"IMG_ID": "R", "PATH": path}}, catalog.fields)
        return locate_record(record, catalog, mappings, lambda mapping: pytest.fail("no folder to choose"))

    # There: the copy opens (a folder with its images, a file), however deep the path was.
    found = where("\\\\NAS\\images\\2026\\11\\SCENE_X")
    assert found.place == (local / "SCENE_X").as_posix() and found.files == ["PAN/a.tif"]
    assert where("\\\\nas\\images\\2026\\11\\b.tif").place == (local / "b.tif").as_posix()
    # Written as //host/… (a protocol-relative URL otherwise): the copy too.
    assert where("//nas/images/2026/11/SCENE_X").place == (local / "SCENE_X").as_posix()
    # Not there, or a folder without images: the path as written (here through the folder chosen for the NAS).
    assert where("\\\\nas\\images\\2026\\11\\SCENE_Y").place == str(nas / "2026" / "11" / "SCENE_Y")
    found = where("\\\\nas\\images\\2026\\11\\SCENE_Z")
    assert found.place == str(nas / "2026" / "11" / "SCENE_Z") and found.files == ["a.tif"]
    url = where("//nas/images/2026/11/SCENE_Y")
    assert url.is_url and url.place == "https://nas/images/2026/11/SCENE_Y"
    # Nowhere: both are in the reason.
    with pytest.raises(PathError) as e:
        where("\\\\nas\\images\\2026\\11\\SCENE_W")
    assert "2026/11/SCENE_W なし" in str(e.value) and f"読み替え先も: {(local / 'SCENE_W').as_posix()} なし" in str(e.value)
    with pytest.raises(PathError, match="SCENE_Z に画像なし"):
        where("\\\\nas\\images\\SCENE_Z")


def test_a_rewrite_with_overviews_beside_marks_where_it_found_the_images(tmp_path):
    """`overviewsBeside` (tsudo 2026-11-26): the images a rewrite found get their .ovr beside them; others do not."""
    from mikage.core.catalog import catalog_of
    from mikage.core.catalog.paths import path_mappings_of
    from mikage.core.catalog.search import record_of
    from mikage.qgis_io import overviews_io
    from mikage.qgis_io.catalog_io import locate_record

    shared, plain, nas = tmp_path / "shared", tmp_path / "plain", tmp_path / "nas"
    for rel in ("shared/S1/PAN/a.tif", "shared/s2.tif", "plain/P1.tif", "nas/S9.tif"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        geotiff(tmp_path / rel)
    problems = []
    mappings = path_mappings_of([
        {"pattern": "^//nas/img/(S[^/]*)$", "to": shared.as_posix() + "/$1", "overviewsBeside": True},
        {"pattern": "^//nas/img/(P[^/]*)$", "to": plain.as_posix() + "/$1"},
        {"prefix": "\\\\nas\\img", "label": "NAS"},
    ], problems)
    assert not problems
    QgsSettings().remove("mikage")
    image_prefs.set_path_folder("\\\\nas\\img", str(nas))
    catalog = catalog_of({"url": IMAGES, "fields": {"id": "IMG_ID", "source": "PATH"}}, problems, 0)

    def where(path):
        record = record_of({"attributes": {"IMG_ID": "R", "PATH": path}}, catalog.fields)
        return locate_record(record, catalog, mappings, lambda mapping: pytest.fail("no folder to choose"))

    overviews_io._beside.clear()
    try:
        assert not overviews_io.beside_wanted(str(shared / "S1" / "PAN" / "a.tif"))
        # A folder record: the images below it; a file: itself.
        assert where("\\\\nas\\img\\S1").files == ["PAN/a.tif"]
        assert overviews_io.beside_wanted(str(shared / "S1" / "PAN" / "a.tif"))
        assert where("\\\\nas\\img\\s2.tif").place == (shared / "s2.tif").as_posix()
        assert overviews_io.beside_wanted(str(shared / "s2.tif"))
        # Not the folder's neighbours, nor what a rewrite without it found, nor the path as written.
        assert not overviews_io.beside_wanted(str(shared / "s2.tif.bak")) and not overviews_io.beside_wanted(str(shared / "S10"))
        assert where("\\\\nas\\img\\P1.tif").place == (plain / "P1.tif").as_posix()
        assert where("\\\\nas\\img\\S9.tif").place == str(nas / "S9.tif")
        assert not overviews_io.beside_wanted(str(plain / "P1.tif")) and not overviews_io.beside_wanted(str(nas / "S9.tif"))
    finally:
        overviews_io._beside.clear()


def test_open_folders_shows_the_folder_of_the_chosen_images_the_rewritten_one_first(plugin, tmp_path, monkeypatch):
    """
    「フォルダを開く」 (tsudo 2026-11-19, instead of 「フォルダの対応を消去」): the
    folder of the image in Explorer (a file selected in it), where the
    rewrite of `pathMappings` takes it when that is there, else as written.
    """
    from mikage.core.catalog.search import record_of

    p, iface, folder, fake, _ = plugin
    dock = p.api.image_catalog
    searched(dock)
    button = dock.image_actions["folder"]
    assert button.text() == "フォルダを開く" and not button.isEnabled()
    assert [k for k in dock.image_actions][:5] == ["open", "record", "zoom", "copy", "folder"]
    # Under the list only 開く・範囲へ移動・地図で選択・その他 (tsudo 2026-11-28); 「フォルダを開く」 is in その他's menu.
    assert list(dock.buttons) == ["open", "record", "zoom", "pick", "more"] and button in dock.more_menu.actions()
    shown = []
    monkeypatch.setattr(dock, "show_folder", lambda f, file=None: shown.append((f, file)) or True)
    asked = []
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: asked.append(mapping.prefix) or str(folder))
    a = next(r for r in dock.records if r.id == "A")
    dock.choose([a])
    assert button.isEnabled()
    button.trigger()
    # A file as written: its folder, the file selected; the NAS prefix's folder chosen first (as 「開く」) and kept.
    assert asked == ["\\\\nas\\images"] and image_prefs.path_folder("\\\\nas\\images") == str(folder)
    assert shown == [(str(folder / "2026"), str(folder / "2026" / "A.TIF"))]
    assert dock.status.text() == f"フォルダを開く: {folder / '2026'}"
    # A URL or no place: why; the others still open (each folder once).
    shown.clear()
    assert len(dock.open_folders(dock.records)) == 1
    assert shown == [(str(folder / "2026"), str(folder / "2026" / "A.TIF"))]
    assert "2 件は開けない" in dock.status.text() and "C の画像の場所が分からない［E501］" in dock.status.text()
    shown.clear()
    dock.open_folders([next(r for r in dock.records if r.id == "B")])
    assert shown == [] and dock.status.text() == "B の画像は URL（https://x.example/b.tif）。開けるフォルダなし"

    # A rewrite (//(host)/…/(id) → a copy here): its place when it is there (a folder: itself, no images needed).
    local = tmp_path / "local"
    (local / "SCENE_D").mkdir(parents=True)
    geotiff(local / "e.tif")
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["pathMappings"].insert(0, {"pattern": "^//nas/images/(?:[^/]+/)*([^/]+)$", "to": local.as_posix() + "/$1", "label": "手元の複製"})
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert p.api.problems == []
    catalog = dock._shown_catalog

    def record(i, at):
        return record_of({"attributes": {"IMG_ID": i, "SENSOR": "S1", "PATH": at}}, catalog.fields)

    shown.clear()
    found = dock.open_folders([record("D", "\\\\nas\\images\\2026\\SCENE_D"), record("E", "//nas/images/2026/11/e.tif")])
    assert shown == [((local / "SCENE_D").as_posix(), None), (local.as_posix(), (local / "e.tif").as_posix())]
    assert [f.rewritten for f in found] == [True, True] and dock.status.text() == "フォルダ 2 件を開く"
    shown.clear()
    dock.open_folders([record("D", "\\\\nas\\images\\2026\\SCENE_D")])
    assert dock.status.text() == f"フォルダを開く: {(local / 'SCENE_D').as_posix()}（読み替え先）"
    # Not there: the path as written (A's file in the NAS folder chosen).
    shown.clear()
    dock.open_folders([a])
    assert shown == [(str(folder / "2026"), str(folder / "2026" / "A.TIF"))] and "読み替え先" not in dock.status.text()
    # Nowhere: both in the reason.
    shown.clear()
    dock.open_folders([record("W", "\\\\nas\\images\\2026\\scene_w")])
    assert shown == [] and "2026/scene_w なし" in dock.status.text() and f"読み替え先も: {(local / 'scene_w').as_posix()} なし" in dock.status.text()
    # Many folders: the first five windows only.
    for i in range(7):
        (local / f"S{i}").mkdir()
    shown.clear()
    dock.open_folders([record(f"S{i}", f"//nas/images/S{i}") for i in range(7)])
    assert len(shown) == 5 and dock.status.text() == "フォルダ 5 件を開く（先頭の 5 件）"
    # No folder chosen for the prefix: nothing opens.
    image_prefs.clear_path_folders()
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: None)
    shown.clear()
    assert dock.open_folders([a]) == [] and shown == []


def test_show_folder_asks_explorer_to_select_the_file(monkeypatch):
    """Windows: `explorer /select,"file"` (a file), `explorer folder` (a folder); elsewhere the desktop opens the folder."""
    from mikage.qgis_io import file_manager

    ran, opened = [], []
    monkeypatch.setattr(file_manager.subprocess, "Popen", lambda args, **kw: ran.append(args))
    monkeypatch.setattr(file_manager.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    monkeypatch.setattr(file_manager.sys, "platform", "win32")
    monkeypatch.setattr(file_manager.os.path, "normpath", lambda p: p.replace("/", "\\"))
    assert file_manager.show_folder("D:/ID", "D:/ID/a b.tif")
    assert file_manager.show_folder("//nas/x/ID")
    assert ran == ['explorer /select,"D:\\ID\\a b.tif"', ["explorer", "\\\\nas\\x\\ID"]] and opened == []
    monkeypatch.setattr(file_manager.sys, "platform", "linux")
    ran.clear()
    assert file_manager.show_folder("/data/ID", "/data/ID/a.tif")
    assert ran == [] and opened == ["/data/ID"]


def test_the_dialog_choosing_a_records_images():
    from mikage.ui.image_files_dialog import ImageFilesDialog

    dialog = ImageFilesDialog("D", ["PAN/a.tif", "PAN/b.tif", "MS/a.tif", "c.tif"], more=True)
    # The file's name first, then its path below the folder (2026-11-16).
    assert [dialog.list.headerItem().text(i) for i in range(2)] == ["ファイル名", "パス"]
    rows = [dialog.list.topLevelItem(i) for i in range(4)]
    assert [(r.text(0), r.text(1)) for r in rows] == [("a.tif", "PAN/a.tif"), ("b.tif", "PAN/b.tif"), ("a.tif", "MS/a.tif"), ("c.tif", "c.tif")]
    rows[3].setCheckState(0, Qt.CheckState.Unchecked)
    assert dialog.chosen() == ["PAN/a.tif", "PAN/b.tif", "MS/a.tif"]
    dialog.filter.setText("ms/")
    dialog._set_shown(Qt.CheckState.Unchecked)
    assert dialog.chosen() == ["PAN/a.tif", "PAN/b.tif"]
    dialog.filter.setText("")
    dialog._set_shown(Qt.CheckState.Unchecked)
    assert dialog.chosen() == [] and not dialog.buttons.button(dialog.buttons.StandardButton.Ok).isEnabled()


def test_a_double_click_in_the_dialog_opens_that_image_alone():
    from qgis.PyQt.QtTest import QTest
    from qgis.PyQt.QtWidgets import QDialog

    from mikage.ui.image_files_dialog import ImageFilesDialog

    dialog = ImageFilesDialog("D", ["PAN/a.tif", "PAN/b.tif", "MS/a.tif"])
    dialog.list.topLevelItem(2).setCheckState(0, Qt.CheckState.Unchecked)  # whatever is checked
    dialog.show()
    QTest.qWaitForWindowExposed(dialog)
    at = dialog.list.visualItemRect(dialog.list.topLevelItem(2)).center()
    # What a window system sends for a double click: press, release, then the double click.
    QTest.mouseClick(dialog.list.viewport(), Qt.MouseButton.LeftButton, pos=at)
    QTest.mouseDClick(dialog.list.viewport(), Qt.MouseButton.LeftButton, pos=at)
    assert dialog.result() == QDialog.DialogCode.Accepted and not dialog.isVisible()
    assert dialog.chosen() == ["MS/a.tif"]


def test_a_long_look_in_a_folder_keeps_qgis_answering_and_can_be_cancelled(tmp_path):
    """#76: the folder is looked through off the main thread; cancelling the window stops waiting."""
    import threading

    from qgis.PyQt.QtWidgets import QApplication, QProgressDialog

    from mikage.core.catalog.images import FolderImages
    from mikage.qgis_io.catalog_io import Cancelled, scan_folder

    assert scan_folder(str(tmp_path), ["x"], find=lambda folder, patterns, cancelled: FolderImages(["a.tif"])).files == ["a.tif"]
    release = threading.Event()

    def slow(folder, patterns, cancelled):
        release.wait(5)
        return FolderImages([], stopped="取消" if cancelled() else "")

    def cancel_soon():
        for w in QApplication.topLevelWidgets():
            if isinstance(w, QProgressDialog) and w.isVisible():
                w.cancel()
                return
        QTimer.singleShot(20, cancel_soon)

    QTimer.singleShot(50, cancel_soon)
    with pytest.raises(Cancelled):
        scan_folder(str(tmp_path), ["x"], find=slow, wait_before_dialog=0.01)
    release.set()


def test_the_list_says_who_works_each_image_and_shows_the_unworked_only(plugin, tmp_path):
    """分担 column (`assignments`): 未着手 / 作業中（名前） / 完了, and 「未着手のみ」."""
    from mikage.core.obs.assignments import assignment_source_of, take

    p, iface, folder, fake, _ = plugin
    work_url = "https://x/arcgis/rest/services/Work/FeatureServer/0"
    s, d = "esriFieldTypeString", "esriFieldTypeDate"
    fake.add_layer(work_url, FakeLayer({"IMAGE_ID": s, "IMAGE_NAME": s, "IMAGE_TIME": d, "ASSIGNEE": s, "STATUS": s, "NOTE": s,
                                        "TAKEN_AT": d, "DONE_AT": d}, ""))
    take(EsriClient(fake), assignment_source_of(work_url, []), "B", "鈴木", 1000)
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["assignments"] = work_url
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    dock = p.api.image_catalog
    searched(dock)
    headings = [dock.model.headerData(i, Qt.Orientation.Horizontal) for i in range(dock.model.columnCount())]
    assert headings[:2] == ["画像 ID", "分担"]
    column = 1
    assert wait_for(lambda: dock.model.index(0, column).data() != "…")
    cells = {r.id: dock.model.index(i, column).data() for i, r in enumerate(dock.records)}
    assert cells == {"A": "未着手", "B": "作業中（鈴木）", "C": "未着手"}
    assert dock.unworked_only.isVisibleTo(dock)
    dock.unworked_only.setChecked(True)
    hidden = {r.id for i, r in enumerate(dock.records) if dock.table.isRowHidden(i)}
    assert hidden == {"B"}
    # Sorting keeps the filter on the right rows.
    dock.table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
    assert {r.id for i, r in enumerate(dock.records) if dock.table.isRowHidden(i)} == {"B"}
    # Someone takes A: read again (every minute; asked here).
    take(EsriClient(fake), assignment_source_of(work_url, []), "A", "田中", 2000)
    dock.load_work()
    assert wait_for(lambda: {r.id for i, r in enumerate(dock.records) if dock.table.isRowHidden(i)} == {"A", "B"})
    dock.unworked_only.setChecked(False)
    assert not any(dock.table.isRowHidden(i) for i in range(len(dock.records)))
    # Taken (or 完了) in 観測記録: that row read again at once (操作性点検 7, tsudo 2026-11-23), not at the next search.
    take(EsriClient(fake), assignment_source_of(work_url, []), "C", "田中", 3000)
    dock.work_changed("C")
    assert wait_for(lambda: {r.id: dock.model.index(i, column).data() for i, r in enumerate(dock.records)}["C"] == "作業中（田中）")
    dock.work_changed("not listed")  # (nothing asked)


def test_the_free_word_box_of_a_catalog_with_keyword_fields(plugin, tmp_path):
    """「フリーワード」: the image id and `fields.keywords`, Enter searches, partly in any of them; views and watches keep it."""
    p, iface, folder, fake, layer = plugin
    dock = p.api.image_catalog
    dock.show()
    # The catalog of the settings file has no keyword fields: the box looks in the image id alone (tsudo 2026-11-18).
    assert dock.keyword.isVisibleTo(dock) and dock.keyword_label.isVisibleTo(dock)
    assert dock.keyword.placeholderText() == "画像 ID に部分一致"
    layer.types["NOTE"] = "esriFieldTypeString"
    for row, note in zip(layer.rows, ["横須賀港 定期観測", "横須賀港 臨時観測（ＥＶ０１）", "東京港 臨時"]):
        row["attributes"]["NOTE"] = note
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["imageCatalogs"][0]["fields"]["keywords"] = ["NOTE", "IMG_ID"]
    config["imageCatalogs"][0]["columns"] = [{"field": "NOTE", "label": "備考"}]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert p.api.problems == []
    assert dock.keyword.isVisibleTo(dock) and dock.keyword_label.isVisibleTo(dock)
    assert dock.keyword.placeholderText() == "備考・画像 ID に部分一致"
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))

    def found(text):
        dock.keyword.setText(text)
        dock.model.set_records(dock.catalog(), [])
        dock.keyword.returnPressed.emit()
        assert wait_for(lambda: dock.search_button.isEnabled() and dock.status.text().endswith("件"))
        return sorted(r.id for r in dock.records)

    assert found("臨時") == ["B", "C"]
    assert found("ev01 横須賀") == ["B"]
    assert found("x' OR '1'='1") == []
    assert found("") == ["A", "B", "C"]
    # The query asked: each word in either attribute, the word a value. (Not the sensors' list read again after
    # the settings file, which may end after the search.)
    def asked_where():
        return [form["where"] for url, form in fake.asked
                if url.endswith("/query") and "returnCountOnly" not in form and "returnDistinctValues" not in form][-1]

    found("臨時")
    assert asked_where() == "(UPPER(NOTE) LIKE '%臨時%' ESCAPE '\\' OR UPPER(IMG_ID) LIKE '%臨時%' ESCAPE '\\')"
    found("o'k")
    assert asked_where().startswith("(UPPER(NOTE) LIKE '%O''K%' ESCAPE '\\' OR ")
    # A view keeps the word; 「この条件で監視…」 gets it.
    dock.keyword.setText("臨時")
    state = dock.views.state()
    dock.keyword.setText("")
    dock.views.apply(state)
    assert dock.keyword.text() == "臨時"
    asked = []
    dock.watch_requested = lambda catalog, types, conditions, drawn, **where: asked.append(conditions)
    dock._watch()
    assert asked and asked[0].keyword == "臨時"
    # Another settings file without keyword fields: the image id alone.
    del config["imageCatalogs"][0]["fields"]["keywords"]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert dock.keyword.isVisibleTo(dock) and dock.keyword.placeholderText() == "画像 ID に部分一致"
    assert found("b") == ["B"]
    assert asked_where() == "(UPPER(IMG_ID) LIKE '%B%' ESCAPE '\\' OR UPPER(IMG_ID) LIKE '%Ｂ%' ESCAPE '\\')"
    # Without an image id either: the box goes, and the word is not asked.
    del config["imageCatalogs"][0]["fields"]["id"]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert not dock.keyword.isVisibleTo(dock) and dock.conditions().keyword == ""


def _in_view(iface, box) -> bool:
    from qgis.core import QgsRectangle

    from mikage.qgis_io.geometry import to_wgs84

    view = to_wgs84(iface.canvas.mapSettings().destinationCrs()).transformBoundingBox(iface.canvas.extent())
    return view.contains(QgsRectangle(*box))


def test_images_without_their_files_are_recorded_on_from_the_catalog(plugin):
    """
    「ファイルなしで記録」 (tsudo, 2026-11-09: the raw data in another system
    only, the catalog here): the catalog's id, time and footprint into
    観測記録, without typing them; offered when an image cannot be opened.
    """
    from qgis.PyQt.QtWidgets import QPushButton

    from mikage.core.obs.book import FormValues
    from mikage.core.util import ms_of

    p, iface, folder, fake, _ = plugin
    dock, obs = p.api.image_catalog, p.api.observation_dock
    searched(dock)
    # Images recorded on one after another without files, all kept (「前の画像を閉じる」 is on as it starts).
    dock.close_previous.setChecked(False)
    # A usual catalog: 「開く」 as before.
    assert dock.buttons["open"].isVisibleTo(dock) and not dock.buttons["record"].isVisibleTo(dock)
    # C has no place: the reason, with 「ファイルなしで記録」 beside it.
    c = next(r for r in dock.records if r.id == "C")
    iface.canvas.setExtent(iface.canvas.fullExtent())
    assert dock.open_records([c]) == []
    widget = dock.unopened_message
    assert "C の画像の場所が分からない［E501］" in dock.status.text() and any(w is widget for w in iface.bar.items())
    [button] = [b for b in widget.findChildren(QPushButton) if b.text() == "ファイルなしで記録"]
    button.click()
    image = obs.book.current
    assert (image.id, image.name, image.file, image.time) == ("C", "C", False, ms_of(c.acquired))
    assert image.box == pytest.approx([139.7, 35.6, 139.75, 35.65])
    assert obs.isVisible() and not any(w is widget for w in iface.bar.items())
    assert obs.image_select.currentText().endswith("C（S2・ファイルなし）")  # its sensor: the records' 衛星名
    # The map at its footprint; recorded on the background map, with the catalog's id and time.
    assert _in_view(iface, image.box)
    rec = obs.book.submit(139.72, 35.62, FormValues(object="船 1", kind="船舶"))
    assert (rec.image_id, rec.image_name, rec.image_time) == ("C", "C", ms_of(c.acquired))
    # Several at once: the first one chosen in the list is recorded on; ◀ ▶ moves the map to the next when it is out of view.
    dock.choose([r for r in dock.records if r.id in ("A", "B")])
    entry = dock.record_without_files()
    assert entry.id == "A" and dock.status.text().startswith("2 件を観測記録へ（ファイルなし）")
    assert {i.id for i in obs.book.images if not i.file} == {"A", "B", "C"}
    from qgis.core import QgsRectangle

    from mikage.qgis_io.geometry import from_wgs84

    def look_far_away():
        crs = iface.canvas.mapSettings().destinationCrs()
        iface.canvas.setExtent(from_wgs84(crs).transformBoundingBox(QgsRectangle(0, 0, 1, 1)))
        assert not _in_view(iface, [139.6, 35.5, 139.8, 35.7])

    look_far_away()
    stepped = obs.step(-1) if obs.book.images.index(obs.book.current) > 0 else obs.step(1)
    assert stepped.id in ("B", "C") and _in_view(iface, stepped.box)
    # In view already: the map stays where it is.
    iface.canvas.setExtent(from_wgs84(iface.canvas.mapSettings().destinationCrs()).transformBoundingBox(QgsRectangle(139, 35, 141, 37)))
    before = iface.canvas.extent()
    obs.step(1)
    assert iface.canvas.extent() == before
    # Without an id: nothing to list.
    assert dock.record_without_files([]) is None and dock.status.text().startswith("画像 ID のある画像を一覧で選択")


def test_a_catalog_without_image_files_records_instead_of_opening(plugin, tmp_path, monkeypatch):
    """`imageFiles: false`: no 「開く」 (nor paths, folders, 場所); 「ファイルなしで記録」 always, a double click and the notices too."""
    p, iface, folder, fake, images = plugin
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["imageCatalogs"][0]["imageFiles"] = False
    del config["imageCatalogs"][0]["fields"]["source"]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert p.api.problems == []
    dock, obs = p.api.image_catalog, p.api.observation_dock
    searched(dock)
    headings = [dock.model.headerData(i, Qt.Orientation.Horizontal) for i in range(dock.model.columnCount())]
    assert headings == ["画像 ID", "撮像日時", "センサー", "角度", "方位角"]
    for key in ("open", "copy", "folder"):
        assert not dock.image_actions[key].isVisible(), key
    assert not dock.buttons["open"].isVisibleTo(dock) and dock.buttons["record"].isVisibleTo(dock)
    a = next(r for r in dock.records if r.id == "A")
    assert dock.buttons["record"].isEnabled() is False
    dock.choose([a])
    assert dock.buttons["record"].isEnabled()
    # A double click (and 「開く」 asked by a script) records without the file; no layer is added.
    dock._activated(a)
    assert obs.book.current.id == "A" and not obs.book.current.file
    assert dock.open_records([next(r for r in dock.records if r.id == "B")]) == [] and obs.book.current.id == "B"
    from qgis.core import QgsRasterLayer

    assert not any(isinstance(layer, QgsRasterLayer) for layer in QgsProject.instance().mapLayers().values())
    # A new image noticed: 「開く」 in 通知 records it without its file too.
    notices = p.api.notices
    watch = notices.add_watch(p.api.config.image_catalogs[0], TYPES, EMPTY_SEARCH, [], "新着")
    assert wait_for(lambda: notices.store().watch(watch.id).last_checked is not None and not notices._checking)
    now = time.time() * 1000
    images.add({"IMG_ID": "D", "ACQ": now - DAY, "SENSOR": "S1"}, ring(139, 35, 140, 36))
    notices.check(force=True)
    assert wait_for(lambda: any(n.image_id == "D" for n in notices.store().notices()))
    notice = next(n for n in notices.store().notices() if n.image_id == "D")
    assert notices.open_notices([notice]) == []
    assert obs.book.current.id == "D" and obs.book.current.box == pytest.approx([139, 35, 140, 36])
    # Back to a catalog with files: 「開く」 again.
    config["imageCatalogs"][0]["imageFiles"] = True
    config["imageCatalogs"][0]["fields"]["source"] = "PATH"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert dock.buttons["open"].isVisibleTo(dock) and not dock.buttons["record"].isVisibleTo(dock)


def _footprints(obs) -> list[str]:
    """The images of the layers 「ファイルなしの画像」 on the map (one each), as the list is now."""
    from mikage.qgis_io.listed_layers import listed_image_of

    project = QgsProject.instance()
    return sorted(listed_image_of(project.mapLayer(i)) for i in obs.footprints.layer_ids() if project.mapLayer(i) is not None)


def test_close_previous_takes_the_images_recorded_without_files_off_the_list(plugin, tmp_path):
    """
    tsudo 2026-11-25 (画像ファイルなしの画像カタログの画像も、前の画像を消すを利かしてほしい): in a
    catalog without image files, 「前の画像を閉じる」 takes the images recorded here without their
    files before off 観測記録's list once the next are on it, their footprints' layers with them; their records stay.
    """
    from mikage.core.obs.book import FormValues

    p, iface, folder, fake, images = plugin
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["imageCatalogs"][0]["imageFiles"] = False
    del config["imageCatalogs"][0]["fields"]["source"]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    dock, obs = p.api.image_catalog, p.api.observation_dock
    searched(dock)
    # In 「開き方と表示」 (closed: its heading says the options, those of a catalog without files only), on as it starts
    # (tsudo 2026-12-02); turned off here first.
    assert dock.close_previous.isVisibleTo(dock.options_fold.body) and dock.close_previous.isChecked()
    assert dock.options_fold.is_open() or "移動" not in dock.options_fold.title()
    dock.close_previous.setChecked(False)
    assert "前を閉じない" in dock.options_fold.title()
    a, b, c = (next(r for r in dock.records if r.id == i) for i in "ABC")

    def listed():
        return sorted(i.id for i in obs.book.listed)

    # Off: they add up, as before.
    dock.record_without_files([a])
    dock.record_without_files([b])
    assert listed() == ["A", "B"] and _footprints(obs) == ["A", "B"]
    # On: those listed before it was turned on stay.
    dock.close_previous.setChecked(True)
    assert image_prefs.close_previous()
    dock.record_without_files([c])
    assert listed() == ["A", "B", "C"] and obs.book.current.id == "C"
    rec = obs.book.submit(139.72, 35.62, FormValues(object="船 1", kind="船舶"))
    assert rec.image_id == "C"
    # The next one (a double click too): C goes off the list and off the map; its record stays.
    dock._activated(a)
    assert listed() == ["A", "B"] and obs.book.current.id == "A" and _footprints(obs) == ["A", "B"]
    assert "前の C は一覧から除外（記録は残る）" in obs.status.text()
    assert any(o.id == rec.id for o in obs.book.records)
    assert "C" in [i.id for i in obs.book.recorded_images()]
    # Several at once: the one before goes, these stay together (◀ ▶ through them).
    dock.record_without_files([b, c])
    assert listed() == ["B", "C"] and obs.book.current.id == "B" and _footprints(obs) == ["B", "C"]
    # One of them again: it stays (listed anew), the other goes.
    dock.record_without_files([b])
    assert listed() == ["B"] and obs.book.current.id == "B"
    dock.record_without_files([a])
    assert listed() == ["A"] and _footprints(obs) == ["A"]
    # Taken off by hand meanwhile: nothing breaks.
    obs.book.unlist_images(["A"])
    dock.record_without_files([b])
    assert listed() == ["B"]
    # Off again: nothing goes, and turning it on later does not take off what was listed while it was off.
    dock.close_previous.setChecked(False)
    dock.record_without_files([c])
    dock.close_previous.setChecked(True)
    dock.record_without_files([a])
    assert listed() == ["A", "B", "C"]
    # Nothing listed (no image chosen): nothing goes.
    assert dock.record_without_files([]) is None and listed() == ["A", "B", "C"]


def test_close_previous_closes_both_the_images_opened_and_those_recorded_without_files(plugin, monkeypatch):
    """
    A usual catalog: an image recorded without its files from the message (it could not be opened)
    is 「前の画像」 too: the image opened before closes then, and it goes off the list once the next opens.
    """
    from qgis.PyQt.QtWidgets import QPushButton

    p, iface, folder, fake, _ = plugin
    dock, obs = p.api.image_catalog, p.api.observation_dock
    searched(dock)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    project = QgsProject.instance()
    a, c = (next(r for r in dock.records if r.id == i) for i in "AC")
    dock.close_previous.setChecked(True)
    [first] = dock.open_records([a])
    first_id = first.id()
    # C has no place: recorded without its file from the message; A closes.
    assert dock.open_records([c]) == [] and first_id in project.mapLayers()
    [button] = [b for b in dock.unopened_message.findChildren(QPushButton) if b.text() == "ファイルなしで記録"]
    button.click()
    assert obs.book.current.id == "C" and project.mapLayer(first_id) is None
    assert [i.id for i in obs.book.listed] == ["C"] and _footprints(obs) == ["C"]
    # The next opened with its file: C goes off the list (its footprint too).
    [second] = dock.open_records([a])
    assert second.id() in project.mapLayers() and obs.book.listed == [] and _footprints(obs) == []
    # Off: an image recorded without its file stays when the next opens.
    dock.close_previous.setChecked(False)
    dock.record_without_files([c])
    [third] = dock.open_records([next(r for r in dock.records if r.id == "A")])
    assert [i.id for i in obs.book.listed] == ["C"] and third.id() in project.mapLayers()


def test_a_practice_only_catalog_is_shown_in_production_to_instructors_only(plugin, tmp_path):
    """
    imageCatalogs[].mode "training" (tsudo 2026-11-23): not in production, but 判読練習の指導者 open
    its images there (their exercises are made in production), as 「〇〇（練習用）」, not watched.
    """
    p, iface, *_ = plugin
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    practice = IMAGES.replace("/Images/", "/TrainingImages/")
    config["imageCatalogs"] += [{"label": "練習用の画像", "url": practice, "mode": "training", "fields": {"id": "IMG_ID", "source": "PATH"}},
                                {"label": "共通の画像", "url": IMAGES.replace("/Images/", "/Both/"), "mode": "both",
                                 "fields": {"id": "IMG_ID", "source": "PATH"}}]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    dock = p.docks["SatObsImageCatalog"]

    def listed():
        return [dock.catalog_box.itemText(i) for i in range(dock.catalog_box.count())]

    # No role chosen yet: not shown (the other features are, but the administrators').
    assert listed() == ["すべてのカタログ", "衛星画像", "共通の画像"]
    assert [c.label for c in p.api.config.practice_catalogs] == ["練習用の画像"]
    p.role_keeper.choose(["INSTRUCTOR"])
    # (Not in 「すべてのカタログ」: production's catalogs only.)
    assert listed() == ["すべてのカタログ", "衛星画像", "共通の画像", "練習用の画像（練習用）"]
    assert [c.label for c in dock.entries()[0].catalogs] == ["衛星画像", "共通の画像"]
    dock.catalog_box.setCurrentIndex(3)
    assert dock.catalog().url == practice and not dock.image_actions["watch"].isVisible()
    assert any(c.url == practice for c in dock.catalogs())  # (opened by image id too)
    dock.catalog_box.setCurrentIndex(1)
    assert dock.image_actions["watch"].isVisible()
    # Their sign-in chosen as the others'.
    assert [s.label for s in p.context.services() if s.role == "画像カタログ"] == ["衛星画像", "共通の画像", "練習用の画像（練習用）"]
    p.role_keeper.choose(["OBSERVER"])
    assert listed() == ["すべてのカタログ", "衛星画像", "共通の画像"]
