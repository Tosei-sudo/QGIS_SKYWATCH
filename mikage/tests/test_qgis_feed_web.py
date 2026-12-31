"""
新着画像（ブラウザ） in QGIS (tsudo, 2026-12-12): MIKAGE's side of the screen of the
統合データ分析 page (ui/feed_web.py): the search with MIKAGE's client, a card's
files, thumbnail and 「写っている地物」, 「MIKAGE で開く」 (前の画像を閉じる) and
「MIKAGE の地図に表示」, 判読済み (the person's rows in imageDone) and 画像の評価, and
the menu opening the page on that screen.
"""
import http.client
import json
import threading
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRasterLayer, QgsSettings  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage  # noqa: E402

from mikage.core import edit_stamp  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.analysis import Analysis  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.geometry import to_wgs84  # noqa: E402
from mikage.qgis_io.prefs import images as image_prefs  # noqa: E402
from mikage.tests.feed_page import page_search  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_map_orient import _whole_in_view, screen_way  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

IMAGES = "https://example.com/arcgis/rest/services/Images/FeatureServer/0"
PLACES = "https://example.com/arcgis/rest/services/Places/FeatureServer/0"
DONE = "https://example.com/arcgis/rest/services/Work/FeatureServer/3"
REVIEWS = "https://example.com/arcgis/rest/services/Work/FeatureServer/2"
TYPES = {"IMG_ID": "esriFieldTypeString", "ACQ": "esriFieldTypeDate", "SENSOR": "esriFieldTypeString",
         "PATH": "esriFieldTypeString", "CLOUD": "esriFieldTypeDouble", "AZ": "esriFieldTypeDouble"}
DAY = 86400000
WEEK = {"acquired": {"kind": "days", "days": 7}}


def ring(x0, y0, x1, y1):
    return {"rings": [[[x0, y0], [x0, y1], [x1, y1], [x1, y0], [x0, y0]]]}


def config_of(tmp_path, **catalog):
    return {"imageCatalogs": [{
        "label": "衛星画像", "url": IMAGES,
        "fields": {"id": "IMG_ID", "acquired": "ACQ", "sensor": "SENSOR", "source": "PATH", "azimuth": "AZ"},
        "columns": [{"field": "CLOUD", "label": "雲量"}],
        "thumbnail": {"url": str(tmp_path / "ql" / "{id}.png"), "width": 200, "height": 150},
        "footprintLayers": [{"label": "施設", "url": PLACES, "fields": ["NAME", "NAME_EN"], "format": "{NAME}（{NAME_EN}）"}],
        **catalog}]}


def write_config(tmp_path, config):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))


@pytest.fixture
def plugin(tmp_path, monkeypatch, request):
    """MIKAGE with 画像 (the fixture of the other tests of 写っている地物 too): images A (判読済み before), B and C in the catalog."""
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setattr(settings, "profile_folder", lambda: str(tmp_path / "profile"))
    write_config(tmp_path, {**config_of(tmp_path), "imageDone": DONE, "imageReviews": REVIEWS})
    (tmp_path / "ql").mkdir()
    (tmp_path / "img").mkdir()
    for image_id, color in (("A", "#ff0000"), ("B", "#00ff00")):
        picture = QImage(400, 300, QImage.Format.Format_RGB32)
        picture.fill(QColor(color))
        picture.save(str(tmp_path / "ql" / f"{image_id}.png"))
    geotiff(tmp_path / "img" / "A.tif")
    geotiff(tmp_path / "img" / "B.tif", west=140.0)
    fake = FakeEsri()
    images = fake.add_layer(IMAGES, FakeLayer(TYPES, "esriGeometryPolygon"))
    now = time.time() * 1000
    for image_id, hours, azimuth, geometry in (("A", 30, 100, ring(139.6, 35.5, 139.8, 35.7)), ("B", 20, 200, ring(140.0, 35.5, 140.2, 35.7)),
                                               ("C", 10, None, ring(139.5, 35.0, 139.55, 35.05))):
        images.add({"IMG_ID": image_id, "ACQ": now - hours * 3600000, "SENSOR": "S1", "CLOUD": 10, "AZ": azimuth,
                    "PATH": str(tmp_path / "img" / f"{image_id}.tif")}, geometry)
    places = fake.add_layer(PLACES, FakeLayer({"NAME": "esriFieldTypeString", "NAME_EN": "esriFieldTypeString"}, "esriGeometryPoint"))
    places.add({"NAME": "横須賀本港", "NAME_EN": "Yokosuka Port"}, {"x": 139.66, "y": 35.6})
    places.add({"NAME": "長浦港", "NAME_EN": None}, {"x": 139.64, "y": 35.62})
    places.add({"NAME": "館山", "NAME_EN": "Tateyama"}, {"x": 140.1, "y": 35.6})
    done = fake.add_layer(DONE, FakeLayer({"IMAGE_ID": "esriFieldTypeString", "CATALOG_NAME": "esriFieldTypeString",
                                           "SENSOR": "esriFieldTypeString", "IMAGE_TIME": "esriFieldTypeDate",
                                           "DONE_USER": "esriFieldTypeString", "DONE_AT": "esriFieldTypeDate"}, None))
    done.add({"IMAGE_ID": "A", "DONE_USER": edit_stamp.user_name(), "DONE_AT": now - DAY})
    reviews = fake.add_layer(REVIEWS, FakeLayer({k: "esriFieldTypeString" for k in (
        "REVIEW_ID", "IMAGE_ID", "NAMED_AREA_ID", "NAMED_AREA_NAME", "RATING")}, "esriGeometryPolygon"))
    reviews.add({"REVIEW_ID": "R1", "IMAGE_ID": "B", "RATING": "不可"})
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    iface.window.resize(1300, 900)
    iface.canvas.setDestinationCrs(QgsProject.instance().crs())
    p = small_plugin(iface, Images, Analysis, Observations, request=request)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    p.feed_web.thumbnail_folder = str(tmp_path / "thumbs")
    yield p, iface, fake, tmp_path
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def search(p, conditions=None):
    return {i["id"]: i for i in page_search(p.feed_web.feed, conditions or WEEK)["images"]}


def sections(p, image_id, conditions=None, keys=False):
    """
    A card's 「写っている地物」 as the page gets it, once the areas of interest are read (asked again while
    they are, as the page does): [(heading, [(text, colour)])] in order ((text, colour, key) with `keys`).
    """
    key = search(p, conditions)[image_id]["key"]
    found: dict = {}

    def ready() -> bool:
        found.update(p.feed_web.feed.details(key))
        return not found["pending"]

    assert wait_for(ready)
    return [(s["heading"], [(line["text"], line["color"], *([line.get("key")] if keys else [])) for line in s["lines"]])
            for s in found["sections"]]


def test_the_search_goes_through_mikages_client(plugin):
    p, _iface, fake, _tmp = plugin
    found = page_search(p.feed_web.feed, WEEK)
    # The oldest first (the newest at the bottom); the person's 判読済み (the same user name as editTracking's) and 画像の評価.
    assert [i["id"] for i in found["images"]] == ["A", "B", "C"]
    a, b = found["images"][:2]
    assert a["done"] and a["markable"] and b["done"] is None and a["records"] is None
    assert a["review"] is None and (b["review"]["text"], b["review"]["rating"]) == ("不可", "不可")
    assert ["雲量", "10"] in a["rows"] and a["files"] and a["thumb"] and a["details"]
    assert any(u == IMAGES + "/query" for u, _f in fake.asked)
    # The map's box narrows it.
    assert list(search(p, {**WEEK, "area": {"kind": "map", "box": [139.9, 35.4, 140.3, 35.8]}})) == ["B"]


def test_a_cards_files_thumbnail_and_features(plugin):
    p, _iface, _fake, tmp_path = plugin
    images = search(p)
    details = p.feed_web.feed.details(images["A"]["key"])
    assert details["files"] == {"names": ["A.tif"], "more": False}
    assert {s["heading"]: [line["text"] for line in s["lines"]] for s in details["sections"]} == {
        "施設（2 件）": ["横須賀本港（Yokosuka Port）", "長浦港"]}
    assert details["pending"] is False
    # A file not there: why.
    missing = p.feed_web.feed.details(images["C"]["key"])
    assert missing["files"]["names"] == [] and missing["files"]["problem"]
    status, body, kind = p.feed_web.feed.handle("GET", "/thumb", {"key": [images["B"]["key"]]}, None)
    picture = QImage()
    assert status == 200 and kind == "image/png" and picture.loadFromData(body) and picture.pixelColor(5, 5) == QColor("#00ff00")
    status, body, _kind = p.feed_web.feed.handle("GET", "/thumb", {"key": [images["C"]["key"]]}, None)
    assert status == 400 and body["error"]["message"].startswith("サムネイルは取得不可（ファイル・フォルダなし")


def test_a_card_has_the_files_the_settings_file_read_since_says(plugin):
    """tsudo 2026-12-28: 公開した設定ファイルを読み込んでも、カードの画像ファイルは前の `imagePatterns` のまま（QGIS を起動し直すまで）。"""
    from mikage.qgis_io.catalog_io import IMAGE_FILE

    p, iface, fake, tmp_path = plugin
    for rel in ("PAN/a_P.tif", "MS/a_M.tif"):
        (tmp_path / "img" / "D" / rel).parent.mkdir(parents=True, exist_ok=True)
        geotiff(tmp_path / "img" / "D" / rel)
    fake.layers[IMAGES].add({"IMG_ID": "D", "ACQ": time.time() * 1000 - 3600000, "SENSOR": "S1", "PATH": str(tmp_path / "img" / "D")},
                            ring(139.6, 35.5, 139.8, 35.7))
    feed = p.feed_web.feed
    for pattern, name in (("^PAN/", "PAN/a_P.tif"), ("^MS/", "MS/a_M.tif")):
        write_config(tmp_path, config_of(tmp_path, imagePatterns={"S1": pattern}))
        p.context.reload()
        key = search(p)["D"]["key"]
        assert feed.details(key)["files"]["names"] == [name]
        QgsProject.instance().removeAllMapLayers()
        feed.command("open", {"key": key, "files": [0]})
        assert [layer.customProperty(IMAGE_FILE) for layer in QgsProject.instance().mapLayers().values()
                if isinstance(layer, QgsRasterLayer)] == [name]


def test_open_in_mikage_closes_the_previous_and_shows_the_map(plugin):
    p, iface, _fake, _tmp = plugin
    feed = p.feed_web.feed
    images = search(p)
    feed.details(images["A"]["key"])
    done = feed.command("open", {"key": images["A"]["key"], "files": [0], "closePrevious": True})
    assert done["opened"] == 1 and "MIKAGE で表示" in done["message"]
    rasters = [layer for layer in QgsProject.instance().mapLayers().values() if isinstance(layer, QgsRasterLayer)]
    assert [layer.name() for layer in rasters] == ["A"]
    # The next one (its files not asked for: opened as the catalog dock does) closes A.
    done = feed.command("open", {"key": images["B"]["key"], "closePrevious": True})
    rasters = [layer for layer in QgsProject.instance().mapLayers().values() if isinstance(layer, QgsRasterLayer)]
    assert done["opened"] == 1 and [layer.name() for layer in rasters] == ["B"]
    # Opening is not 判読済み (the person says when).
    assert search(p)["B"]["done"] is None
    # The map moved to B.
    box = to_wgs84(iface.canvas.mapSettings().destinationCrs()).transformBoundingBox(iface.canvas.extent())
    assert box.xMinimum() < 140.1 < box.xMaximum()


@pytest.fixture
def turning(plugin):
    """The catalog dock's 「投影法を画像に合わせる」 on and its 「向き」 撮像方向が上; the project's CRS put back after."""
    p, iface, _fake, _tmp = plugin
    dock = p.api.image_catalog
    project = QgsProject.instance()
    before = project.crs()
    wgs = QgsCoordinateReferenceSystem("EPSG:4326")
    project.setCrs(wgs)
    iface.canvas.setDestinationCrs(wgs)
    dock.match_crs.setChecked(True)
    dock.orientation_box.setCurrentIndex(dock.orientation_box.findData("look"))
    yield p, iface.canvas, dock
    project.removeAllMapLayers()
    project.setCrs(before)


def test_open_in_mikage_turns_the_map_as_the_catalog_dock_says(turning):
    """tsudo 2026-12-22 (「Webから画像開くと、回転しなかったりする」): the dock's 投影法 and 向き for the images opened from the page too."""
    p, canvas, dock = turning
    feed, images = p.feed_web.feed, search(p)
    feed.details(images["A"]["key"])
    done = feed.command("open", {"key": images["A"]["key"], "files": [0], "closePrevious": True})
    # A's 方位角 100° (the satellite to the east): the look, 280°, up in the UTM zone of its middle.
    assert canvas.mapSettings().destinationCrs().authid() == "EPSG:32654"
    assert abs(screen_way(canvas, 139.7, 35.6, 280)) < 0.2
    assert done["message"] == "MIKAGE で表示（1 枚）。地図: WGS 84 / UTM zone 54N、撮像方向が上（回転 79°、カタログの方位角から）"
    _whole_in_view(canvas, (139.6, 35.5, 139.8, 35.7))
    # The next one closes A: turned for it, never north up in between.
    rotations = []
    canvas.rotationChanged.connect(rotations.append)
    try:
        feed.command("open", {"key": images["B"]["key"], "closePrevious": True})
    finally:
        canvas.rotationChanged.disconnect(rotations.append)
    assert abs(screen_way(canvas, 140.1, 35.6, 20)) < 0.2 and all(abs(r) > 1 for r in rotations), rotations
    _whole_in_view(canvas, (140.0, 35.5, 140.2, 35.7))
    # Closed: the map as it was.
    QgsProject.instance().removeMapLayers(p.feed_web.last_opened)
    assert canvas.mapSettings().destinationCrs().authid() == "EPSG:4326" and canvas.rotation() == 0
    # 「北が上」 with 投影法 off: opened as before, the map as it is.
    dock.match_crs.setChecked(False)
    dock.orientation_box.setCurrentIndex(dock.orientation_box.findData("north"))
    done = feed.command("open", {"key": images["A"]["key"], "closePrevious": True})
    assert done["message"] == "MIKAGE で表示（1 枚）" and canvas.rotation() == 0
    assert canvas.mapSettings().destinationCrs().authid() == "EPSG:4326"


def test_the_way_up_is_chosen_on_the_page_too(turning):
    """tsudo 2026-12-22 (「それはオプションとしてほしいな」, 共通の設定をWebにも出す): the catalog dock's own 向き and 投影法."""
    p, canvas, dock = turning
    feed = p.feed_web.feed
    view = feed.handle("GET", "/state", {}, None)[1]["view"]
    assert (view["orientation"], view["matchCrs"]) == ("look", True)
    assert [o["label"] for o in view["orientations"]] == [dock.orientation_box.itemText(i) for i in range(dock.orientation_box.count())]
    # Chosen on the page: the dock's too (remembered), and the next image opened as it says.
    view = feed.handle("POST", "/view", {}, {"orientation": "satellite"})[1]
    assert (view["orientation"], view["matchCrs"]) == ("satellite", True)
    assert dock.orientation_box.currentData() == "satellite" and dock.match_crs.isChecked()
    assert image_prefs.map_orientation() == "satellite"
    feed.command("open", {"key": search(p)["A"]["key"]})
    assert abs(screen_way(canvas, 139.7, 35.6, 100)) < 0.2
    feed.handle("POST", "/view", {}, {"matchCrs": False})
    assert not dock.match_crs.isChecked() and dock.orientation_box.currentData() == "satellite" and not image_prefs.match_crs()
    # Chosen in the dock: the page's as it asks again.
    dock.orientation_box.setCurrentIndex(dock.orientation_box.findData("north"))
    view = feed.handle("GET", "/view", {}, None)[1]
    assert (view["orientation"], view["matchCrs"]) == ("north", False)


def test_recording_without_files_from_the_page_turns_the_map_too(turning, tmp_path):
    p, canvas, _dock = turning
    config = config_of(tmp_path, imageFiles=False)
    del config["imageCatalogs"][0]["fields"]["source"]
    write_config(tmp_path, config)
    p.context.reload()
    feed, images = p.feed_web.feed, search(p)
    done = feed.command("record", {"key": images["A"]["key"]})
    assert done["message"].startswith("観測記録の画像一覧に追加。地図: ") and "撮像方向が上（回転 79°" in done["message"], done["message"]
    assert abs(screen_way(canvas, 139.7, 35.6, 280)) < 0.2
    _whole_in_view(canvas, (139.6, 35.5, 139.8, 35.7))
    # No 方位角 in the catalog: north up, and why.
    done = feed.command("record", {"key": images["C"]["key"]})
    assert canvas.rotation() == 0 and "北が上のまま（衛星の方位が不明" in done["message"], done["message"]


def test_show_on_mikages_map(plugin):
    p, iface, _fake, _tmp = plugin
    images = search(p)
    assert "地図に表示" in p.feed_web.feed.command("map", {"key": images["C"]["key"]})["message"]
    box = to_wgs84(iface.canvas.mapSettings().destinationCrs()).transformBoundingBox(iface.canvas.extent())
    assert box.contains(139.52, 35.02) and box.width() < 1
    # Marked 判読済み by the button, in the person's name; taken back.
    feed = p.feed_web.feed
    assert feed.handle("POST", "/done", {}, {"keys": [images["C"]["key"]], "done": True})[1]["done"][images["C"]["key"]] > 0
    assert search(p)["C"]["done"] and feed.handle("GET", "/history", {}, None)[1]["items"][0]["imageId"] in ("A", "C")
    feed.handle("POST", "/done", {}, {"keys": [images["C"]["key"]], "done": False})
    assert search(p)["C"]["done"] is None


def test_a_catalog_without_image_files_records_from_the_page(plugin, tmp_path):
    """`imageFiles: false`: 「ファイルなしで記録」 lists the image in 観測記録 (ID, time and footprint from the catalog)."""
    p, _iface, _fake, _tmp = plugin
    config = config_of(tmp_path, imageFiles=False)
    del config["imageCatalogs"][0]["fields"]["source"]
    write_config(tmp_path, config)
    p.context.reload()
    feed = p.feed_web.feed
    assert feed.handle("GET", "/state", {}, None)[1]["catalogs"][0]["withoutFiles"] is True
    images = search(p)
    assert images["B"]["files"] is False
    done = feed.command("record", {"key": images["B"]["key"]})
    obs = p.api.observation_dock
    assert done["message"] == "観測記録の画像一覧に追加" and obs.book.current.id == "B" and not obs.book.current.file
    assert obs.book.current.box == pytest.approx([140.0, 35.5, 140.2, 35.7])
    # 「MIKAGE で開く」 asked anyway: recorded the same way, nothing opened.
    feed.command("open", {"key": images["C"]["key"]})
    assert obs.book.current.id == "C" and not any(isinstance(x, QgsRasterLayer) for x in QgsProject.instance().mapLayers().values())


def test_saved_areas_and_a_layer_are_searched_over_as_they_are_now(plugin):
    """範囲「保存した範囲」「レイヤー」 (tsudo 2026-12-12 「全てほしいな」): the catalog's saved areas, a layer of QGIS (its selection)."""
    p, _iface, fake, _tmp = plugin
    web, dock = p.feed_web, p.api.image_catalog
    # An area drawn on the page saved: in the image catalog's 「保存した範囲」 too (its list read again).
    saved = web.feed.handle("POST", "/areas/save", {}, {"name": "横須賀の北", "rings": [[[139.6, 35.5], [139.7, 35.5], [139.7, 35.6]]]})[1]
    assert saved["saved"]["name"] == "横須賀の北" and [a["name"] for a in saved["areas"]["saved"]] == ["横須賀の北"]
    assert [dock.saved_box.itemText(i) for i in range(dock.saved_box.count())] == ["横須賀の北"]
    found = search(p, {**WEEK, "area": {"kind": "saved", "id": saved["saved"]["id"], "name": "横須賀の北"}})
    assert sorted(found) == ["A"]
    # A layer: every feature, or the chosen ones only (read again at each search: a new selection followed).
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsVectorLayer

    layer = QgsVectorLayer("Point?crs=EPSG:4326", "港の点", "memory")
    features = []
    for x, y in ((139.7, 35.6), (140.1, 35.6)):
        f = QgsFeature()
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        features.append(f)
    layer.dataProvider().addFeatures(features)
    QgsProject.instance().addMapLayer(layer)
    offered = web.areas()["layer"]
    assert {"id": layer.id(), "name": "港の点", "geometry": "point", "selected": 0} in offered
    area = {"kind": "layer", "id": layer.id(), "name": "港の点", "selectedOnly": True}
    with pytest.raises(Exception, match="レイヤー「港の点」に検索可能な形なし（選択した地物なし）"):
        search(p, {**WEEK, "area": area})
    assert sorted(search(p, {**WEEK, "area": {**area, "selectedOnly": False}})) == ["A", "B"]
    layer.selectByIds([next(layer.getFeatures()).id()])
    assert sorted(search(p, {**WEEK, "area": area})) == ["A"]
    QgsProject.instance().removeMapLayer(layer.id())
    with pytest.raises(Exception, match="レイヤー「港の点」なし"):
        search(p, {**WEEK, "area": area})


def test_the_menu_opens_the_page_on_its_screen(plugin, monkeypatch):
    p, iface, _fake, _tmp = plugin
    from qgis.PyQt.QtGui import QDesktopServices

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    assert p.open_feed() is True and opened[-1].endswith("/#feed")
    server = p.analysis_web.server
    got = []

    def ask():  # (as the browser: on its own; MIKAGE answers some of it on QGIS's main thread)
        c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        c.request("GET", "/mikage/feed/state", headers={"Host": f"127.0.0.1:{server.port}", "Sec-Fetch-Site": "same-origin"})
        got.append(json.loads(c.getresponse().read()))
        c.close()

    threading.Thread(target=ask, daemon=True).start()
    assert wait_for(lambda: got, 10000)
    assert got[0]["catalogs"][0]["label"] == "衛星画像" and got[0]["intervals"] == [1, 5, 10, 30, 0]
    # Without 統合データ分析 (not in this MIKAGE): why, in the message bar.
    monkeypatch.setattr(p.ports, "analysis_web", lambda: None)
    assert p.open_feed() is False and "統合データ分析" in iface.bar.currentItem().text()
