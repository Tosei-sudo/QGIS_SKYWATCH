"""The settings file's `layers` added when QGIS starts with an empty project (and from the menu)."""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings, QgsVectorLayer  # noqa: E402

from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.prefs import maps as map_prefs  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.features.maps import Maps  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402


@pytest.fixture
def config(tmp_path):
    QgsSettings().remove("mikage")
    QgsProject.instance().clear()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "stations.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "A"}, "geometry": {"type": "Point", "coordinates": [139.7, 35.6]}}]}), encoding="utf-8")
    geotiff(tmp_path / "ortho.tif")
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"layers": [
        {"type": "cog", "url": "./ortho.tif"},
        {"type": "file", "url": "./data/stations.geojson"},
        {"type": "file", "url": "./data/missing.geojson"},
    ]}), encoding="utf-8")
    settings.set_config_source(str(path))
    yield path
    QgsProject.instance().clear()
    QgsSettings().remove("mikage")


def start():
    iface = FakeIface()
    plugin = small_plugin(iface, Maps)
    plugin.initGui()
    return plugin, iface


def names():
    return [l.layer().name() for l in QgsProject.instance().layerTreeRoot().findLayers()]


def test_added_to_an_empty_project_the_first_at_the_bottom(config):
    plugin, iface = start()
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 2)
    # The layer tree lists the top first: the first entry ends at the bottom.
    assert names() == ["stations.geojson", "ortho.tif"]
    # The entry that cannot be opened says why; the others are added.
    seen = []
    plugin.startup_layers._finished = lambda layers, problems: seen.append(problems)
    plugin.startup_layers.add()
    assert wait_for(lambda: seen)
    assert any(p.startswith("missing.geojson（file）の読み込みに失敗") for p in seen[0])
    plugin.unload()


def test_visible_false_is_added_unchecked(config):
    entries = json.loads(config.read_text(encoding="utf-8"))
    entries["layers"][1]["visible"] = False
    config.write_text(json.dumps(entries), encoding="utf-8")
    plugin, iface = start()
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 2)
    shown = {l.layer().name(): l.isVisible() for l in QgsProject.instance().layerTreeRoot().findLayers()}
    assert shown == {"stations.geojson": False, "ortho.tif": True}
    # 「設定ファイルのレイヤーを追加」 adds it unchecked too.
    plugin.startup_layers.add()
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 4)
    assert [(l.layer().name(), l.isVisible()) for l in QgsProject.instance().layerTreeRoot().findLayers()] == [
        ("stations.geojson", False), ("ortho.tif", True), ("stations.geojson", False), ("ortho.tif", True)]
    plugin.unload()


def test_added_on_its_own_leaves_the_project_unchanged(config):
    """QGIS does not ask 「現在のプロジェクトを保存しますか」 because of what the plugin added on its own."""
    from qgis.PyQt.QtCore import QTimer

    entries = json.loads(config.read_text(encoding="utf-8"))
    entries.update({"baseMaps": [{"id": "t", "label": "T", "url": "./tiles/{z}/{x}/{y}.png"}], "defaultBaseMap": "t"})
    config.write_text(json.dumps(entries), encoding="utf-8")
    project = QgsProject.instance()

    # As the QGIS window does: changed at once when the layer panel gets a layer (QgisApp::markDirty), and again a
    # moment later when the map bridge sets the project's CRS from the first layer.
    def mark(*_):
        project.setDirty(True)
        QTimer.singleShot(0, lambda: project.setDirty(True))

    project.layerTreeRoot().addedChildren.connect(mark)
    try:
        plugin, iface = start()
        assert wait_for(lambda: len(project.mapLayers()) == 3)
        wait_for(lambda: False, 300)
        assert not project.isDirty()
        # In a new project too.
        project.clear()
        iface.newProjectCreated.emit()
        assert wait_for(lambda: len(project.mapLayers()) == 3)
        wait_for(lambda: False, 300)
        assert not project.isDirty()
        # 「設定ファイルのレイヤーを追加」 is the person's change: QGIS asks to save it.
        plugin.startup_layers.add()
        assert wait_for(lambda: len(project.mapLayers()) == 5)
        wait_for(lambda: False, 300)
        assert project.isDirty()
        plugin.unload()
    finally:
        project.layerTreeRoot().addedChildren.disconnect(mark)


@pytest.mark.parametrize("turns", [0, 1, 2, 5])
def test_the_base_map_and_the_layers_ending_close_together_leave_it_unchanged(config, monkeypatch, turns):
    """
    The base map's task and the startup layers' end `turns` turns of the event loop apart: the second one sees the
    project changed by QGIS's marks of the first one's layers, and it is still the plugin's own (it was left
    changed one turn apart, and QGIS asked to save it: seen in the full test runs, 2026-11-20).
    """
    from qgis.PyQt.QtCore import QCoreApplication, QTimer

    from mikage.core.basemaps import BaseMapConfig
    from mikage.qgis_io import basemap_layer, startup_layers

    project = QgsProject.instance()

    def mark(*_):  # as QGIS does (QgisApp::markDirty, and the map bridge a turn later)
        project.setDirty(True)
        QTimer.singleShot(0, lambda: project.setDirty(True))

    dones = {}
    monkeypatch.setattr(startup_layers, "run_task", lambda description, work, done, failed=None: dones.setdefault("layers", done))
    monkeypatch.setattr(basemap_layer, "run_task", lambda description, work, done, failed=None: dones.setdefault("base", done))
    entry = startup_layers.StartupLayer(type="file", url="./data/stations.geojson")
    startup_layers.add_startup_layers([entry], str(config), lambda *_: None, unchanged=True)
    base = BaseMapConfig(id="t", label="T", type="xyz", url="./tiles/{z}/{x}/{y}.png")
    basemap_layer.switch_base_map(base, str(config), lambda *_: None, unchanged=True)
    project.setDirty(False)
    project.layerTreeRoot().addedChildren.connect(mark)
    try:
        dones["layers"](([(QgsVectorLayer("Point?crs=EPSG:4326", "stations", "memory"), entry)], []))

        def base_later(n):
            if n:
                QTimer.singleShot(0, lambda: base_later(n - 1))
            else:
                dones["base"]((QgsVectorLayer("Point?crs=EPSG:4326", "T", "memory"), []))

        base_later(turns)
        for _ in range(50):
            QCoreApplication.processEvents()
        assert len(project.mapLayers()) == 2
        assert not project.isDirty()
    finally:
        project.layerTreeRoot().addedChildren.disconnect(mark)


def test_added_to_each_new_project(config):
    plugin, iface = start()
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 2)
    # 「新規プロジェクト」: QGIS clears the project, then says so.
    QgsProject.instance().clear()
    iface.newProjectCreated.emit()
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 2)
    assert names() == ["stations.geojson", "ortho.tif"]
    # Turned off: a new project stays empty.
    map_prefs.set_startup_layers_on(False)
    QgsProject.instance().clear()
    iface.newProjectCreated.emit()
    wait_for(lambda: False, 500)
    assert QgsProject.instance().mapLayers() == {}
    plugin.unload()


def test_added_beside_the_plugins_base_map(config):
    from mikage.qgis_io.basemap_layer import PROPERTY, put_base_map

    # 「背景地図」's defaultBaseMap may be shown before the layers are read.
    base = QgsVectorLayer("Point?crs=EPSG:4326", "base", "memory")
    base.setCustomProperty(PROPERTY, "osm")
    put_base_map(base)
    plugin, iface = start()
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 3)
    assert names() == ["stations.geojson", "ortho.tif", "base"]
    plugin.unload()


def test_not_added_to_a_project_with_layers_nor_when_turned_off(config):
    QgsProject.instance().addMapLayer(QgsVectorLayer("Point?crs=EPSG:4326", "mine", "memory"))
    plugin, iface = start()
    wait_for(lambda: False, 500)
    assert names() == ["mine"]
    # 「設定ファイルのレイヤーを追加」 adds them anyway.
    plugin.startup_layers.add()
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 3)
    assert names() == ["stations.geojson", "ortho.tif", "mine"]
    plugin.unload()
    QgsProject.instance().clear()
    map_prefs.set_startup_layers_on(False)
    plugin, iface = start()
    wait_for(lambda: False, 500)
    assert QgsProject.instance().mapLayers() == {}
    plugin.unload()


@pytest.fixture
def esri(tmp_path):
    """The mock ArcGIS server (core/training/server.py) with its sample services, one asking for a token."""
    import threading
    from http.server import ThreadingHTTPServer

    from mikage.tests.test_mock_esri import mock_esri, sample

    files = tmp_path / "files"
    files.mkdir()
    servers = []
    for token in (None, "secret"):
        store = mock_esri.Store(str(tmp_path / f"mock{len(servers)}.sqlite"))
        service = mock_esri.Service(store, token=token, log=lambda *_: None)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(service, str(files), quiet=True))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        mock_esri.load_services(store, sample.services(str(files), base))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append((httpd, base + "/arcgis/rest/services"))
    QgsSettings().remove("mikage")
    QgsProject.instance().clear()
    yield [rest for _, rest in servers]
    QgsProject.instance().clear()
    QgsSettings().remove("mikage")
    for httpd, _ in servers:
        httpd.shutdown()
        httpd.server_close()


def test_an_esri_feature_service_by_number_name_or_url_and_why_not(esri, tmp_path):
    # (2026-12-05 tsudo: 「エスリのフィーチャーサーバー、デフォルトレイヤーに追加できなくない？」)
    rest, locked = esri
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"layers": [
        {"type": "esri", "url": f"{rest}/Observations/FeatureServer", "layer": "0"},
        {"type": "esri", "url": f"{rest}/Observations/FeatureServer/1"},
        {"type": "esri", "url": f"{rest}/Observations/FeatureServer", "layer": "不可範囲・誤検出"},
        {"type": "esri", "url": f"{rest}/Observations/FeatureServer", "layer": 0, "visible": False},
        {"type": "esri", "url": f"{rest}/Observations/FeatureServer", "layer": "points"},
        {"type": "esri", "url": f"{rest}/Observations/FeatureServer/9"},
        {"type": "esri", "url": f"{locked}/Observations/FeatureServer/0"},
    ]}), encoding="utf-8")
    settings.set_config_source(str(path))
    plugin, iface = start()
    assert plugin.context.problems == []
    seen = []
    plugin.startup_layers._finished = lambda layers, problems: seen.append(problems)
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 4)
    # By number (also as a number, or in the URL alone): the layer's own name; by name: that name.
    assert names() == ["観測記録", "不可範囲・誤検出", "分類体系", "観測記録"]
    layers = [l.layer() for l in QgsProject.instance().layerTreeRoot().findLayers()]
    assert all(l.providerType() == "arcgisfeatureserver" and l.isValid() for l in layers)
    # (The layer panel lists the top first: the name looked up is the third entry, the service's layer 2.)
    assert layers[1].source().endswith("url='" + rest + "/Observations/FeatureServer/2'")
    assert [l.isVisible() for l in QgsProject.instance().layerTreeRoot().findLayers()] == [False, True, True, True]
    # Those that cannot be opened say why.
    plugin.startup_layers.add()
    assert wait_for(lambda: seen)
    assert seen[0] == [
        "points（esri）の読み込みに失敗: サービスにこの名前のレイヤーなし（あるのは 観測記録・不可範囲・誤検出・分類体系・分類の既知の個体・観測記録の可動部・観測記録の確認）",
        "Observations 9（esri）の読み込みに失敗: サーバーが要求を受け付けない［E104］（400 レイヤーなし Observations/FeatureServer/9）",
        "Observations 0（esri）の読み込みに失敗: サインインが必要［E203］",
    ]
    plugin.unload()
