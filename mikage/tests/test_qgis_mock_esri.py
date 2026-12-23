"""
The plugin in QGIS against scripts/mock_esri over real HTTP (QGIS's network
access manager): the settings file the mock writes, the catalog search and
an image opened from it, its external AI results, the observation store with
its classification, and the mock's layers in QGIS's own ArcGIS provider.
"""
import threading
from http.server import ThreadingHTTPServer

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsSettings, QgsVectorLayer  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.network import qgis_transport  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_mock_esri import mock_esri, sample, transport  # noqa: E402


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    return str(tmp_path_factory.mktemp("mock_files"))


@pytest.fixture
def plugin(tmp_path, files, monkeypatch):
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), files, quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(files, base))
    sample.write_images(files)
    config = tmp_path / "config.mock.jsonc"
    sample.write_config(str(config), base, files)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_config_source(str(config))
    # The real network, not the tests' offline client.
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(qgis_transport(settings.auth_for)))
    from mikage import classFactory

    iface = FakeIface()
    iface.canvas.setDestinationCrs(QgsProject.instance().crs())
    p = classFactory(iface)
    p.initGui()
    assert p.api.problems == [], p.api.problems
    yield p, iface, base
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    httpd.shutdown()
    httpd.server_close()


def test_catalog_image_ai_results_and_observations_from_the_mock(plugin):
    p, iface, _ = plugin
    dock = p.api.image_catalog
    dock.show()
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    # Every day (the dock starts with 昨日〜今日; the mock's images are of the past week).
    dock.acquired_from.clear()
    dock.acquired_to.clear()
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.model.rowCount() == 6)
    newest = max(dock.records, key=lambda r: r.attributes["ACQ_TIME"])
    [layer] = dock.open_records([newest])
    assert isinstance(layer, QgsRasterLayer) and layer.isValid() and layer.width() == sample.PIXELS
    # Its external AI results: the ships and the false alarm (shown from 0.3).
    ai = p.api.ai_results
    ai.show()
    ai._layer_chosen(layer)
    assert wait_for(lambda: ai.image_id == newest.id and len(ai.rows) >= 2)
    assert {r.cls for _, r in ai.rows} >= {"ship"}
    # The observation store: its sample records and the classification with its activities.
    obs = p.api.observation_dock
    obs.show()
    obs.store_select.setCurrentIndex(obs.store_select.findText("モック観測記録"))
    assert wait_for(lambda: obs.book is not None and obs.book.loaded and obs.store_set.label == "モック観測記録")
    assert len(obs.book.records) == 2
    assert obs.book.activities_for("船舶 > 貨物船")[0] == ["入港", "出港", "停泊", "航行", "荷役"]


def test_qgis_arcgis_provider_reads_the_mock(plugin):
    _, _, base = plugin
    rest = f"{base}/arcgis/rest/services"
    catalog = QgsVectorLayer(f"crs='EPSG:4326' url='{rest}/Catalog/FeatureServer/0'", "catalog", "arcgisfeatureserver")
    assert catalog.isValid(), catalog.error().summary()
    assert catalog.featureCount() == 6
    feature = next(catalog.getFeatures())
    assert feature.geometry().area() > 0 and feature["IMG_ID"]
    points = QgsVectorLayer(f"crs='EPSG:4326' url='{rest}/Observations/FeatureServer/0'", "obs", "arcgisfeatureserver")
    assert points.isValid() and points.featureCount() == 2


def test_esri_layers_edited_in_qgis_get_who_and_when(plugin, monkeypatch):
    """A layer opened in QGIS's ArcGIS provider: features added and changed there get the tracking fields on saving."""
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY

    _, _, base = plugin
    monkeypatch.setenv("USERNAME", "qgis-user")
    url = f"{base}/arcgis/rest/services/Places/FeatureServer/0"
    layer = QgsVectorLayer(f"crs='EPSG:4326' url='{url}'", "places", "arcgisfeatureserver")
    assert layer.isValid()
    QgsProject.instance().addMapLayer(layer)
    layer.startEditing()
    feature = QgsFeature(layer.fields())
    feature["NAME"] = "新しい港"
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(139.8, 35.4)))
    assert layer.addFeature(feature)
    old = next(f for f in layer.getFeatures() if f["NAME"] == "東京港")
    layer.changeAttributeValue(old.id(), layer.fields().indexOf("NAME"), "東京港（改）")
    assert layer.commitChanges(), layer.commitErrors()

    rows = {f["attributes"]["NAME"]: f["attributes"] for f in EsriClient(transport).query_all(url, geometry=False)}
    added, changed, kept = rows["新しい港"], rows["東京港（改）"], rows["横須賀港"]
    assert added["CREATED_USER"] == added["UPDATED_USER"] == "qgis-user" and added["CREATED_DATE"] > 1.7e12
    assert changed["UPDATED_USER"] == "qgis-user" and changed["CREATED_USER"] is None
    assert kept["UPDATED_USER"] is None


def test_imaging_plan_from_the_mock_satellites(plugin):
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY

    p, _, _ = plugin
    layer = QgsVectorLayer("Point?crs=EPSG:4326&field=name:string", "地点", "memory")
    f = QgsFeature(layer.fields())
    f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(139.75, 35.3)))
    f.setAttributes(["横須賀"])
    layer.dataProvider().addFeatures([f])
    QgsProject.instance().addMapLayer(layer)
    dock = p.api.imaging_plan
    dock.show()
    assert wait_for(lambda: dock.loading_task is None)
    assert "モック衛星: 4 機" in dock.status.text() and "撮像モード" in dock.status.text(), dock.status.text()
    dock.run()
    assert wait_for(lambda: dock.plan_task is None and dock.loading_task is None, 30000), dock.status.text()
    names = {dock.plan["sats"][op.satellite].name for op in dock.shown}
    # How many passes there are depends on the day (the orbits are real): at least one of two satellites.
    assert len(dock.shown) >= 2 and len(names) >= 2, names


def test_the_analysis_page_reads_through_mikage(plugin, monkeypatch):
    """「統合データ分析（ブラウザ）」: the page, the settings file and a read of its layers through MIKAGE's own client (off QGIS's threads)."""
    import json
    import urllib.error
    import urllib.request

    from qgis.PyQt.QtGui import QDesktopServices

    p, _, base = plugin
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    p.open_analysis_web()
    url = opened[0]
    assert url == f"http://127.0.0.1:{p.analysis_web.server.port}/"
    from_page = {"Sec-Fetch-Site": "same-origin"}

    def page_settings():
        return json.loads(urllib.request.urlopen(urllib.request.Request(url + "mikage/config", headers=from_page), timeout=10).read())

    assert b'name="mikage-analysis-version"' in urllib.request.urlopen(url, timeout=10).read()
    settings_value = page_settings()
    assert settings_value["name"] == "config.mock.jsonc" and settings_value["problem"] == ""
    # The person's 時刻の表示, asked each time the page opens (2026-12-15).
    assert settings_value["timeZone"] == "jst"
    from mikage.core import time_display

    time_display.choose("utc")
    assert page_settings()["timeZone"] == "utc"
    time_display.choose("jst")
    store = settings_value["config"]["observationStores"][0]
    layer = (store["url"] if isinstance(store, dict) else store).split("?")[0].rstrip("/")
    assert layer.startswith(base)

    def post(target, params):
        body = json.dumps({"url": target, "params": params}).encode()
        request = urllib.request.Request(url + "mikage/esri", data=body, headers={"Content-Type": "application/json", **from_page})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    # The page's requests come in threads of the server's while QGIS's own loop keeps turning.
    answers = {}
    threading.Thread(target=lambda: answers.update(count=post(layer + "/query", {"where": "1=1", "returnCountOnly": "true"}),
                                                   info=post(layer, {}),
                                                   edit=post(layer + "/applyEdits", {"adds": "[]"})), daemon=True).start()
    assert wait_for(lambda: len(answers) == 3, 30000), answers
    assert answers["count"][0] == 200 and answers["count"][1]["count"] > 0, answers["count"]
    assert answers["info"][1]["fields"]
    assert answers["edit"][0] == 403
    # Opened again: the same server.
    p.open_analysis_web()
    assert opened[1] == url


def test_the_server_starts_with_the_settings_and_dashboards_are_saved_by_mikage(plugin, monkeypatch):
    """The server starts with the settings file (on analysisPort, else a free port), so the page's address and a dashboard's
    shared link open without MIKAGE's menu; the page's saves are written by MIKAGE (off QGIS's main thread)."""
    import http.client
    import json

    from mikage.qgis_io import analysis_web

    p, _, base = plugin
    assert p.analysis_web is None or p.analysis_web.server is None
    monkeypatch.setattr(analysis_web, "AUTOSTART", True)
    p.context.configChanged.emit()
    server = p.analysis_web.server
    assert server is not None and p.context.config.dashboards.url.startswith(base)
    answers = {}

    def ask(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=30)
        h = {"Host": f"127.0.0.1:{server.port}", "Sec-Fetch-Site": "same-origin", **(headers or {})}
        if body is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
        r = c.getresponse()
        out = r.status, r.getheader("Location"), r.read()
        c.close()
        return out

    layout = {"format": "mikage-dashboard", "version": 1, "panels": []}

    def work():
        saved = ask("POST", "/mikage/dashboards/save", {"title": "観測の様子", "layout": layout})
        answers["saved"] = json.loads(saved[2])
        answers["list"] = json.loads(ask("GET", "/mikage/dashboards/list")[2])
        answers["link"] = ask("GET", f"/dashboard/{answers['saved']['item']['id']}")

    threading.Thread(target=work, daemon=True).start()
    assert wait_for(lambda: len(answers) == 3, 30000), answers
    item = answers["saved"]["item"]
    assert item["id"].startswith("DB-") and item["revision"] == 1 and item["mine"]
    assert [x["title"] for x in answers["list"]["items"]] == ["観測の様子"]
    assert answers["link"][0] == 302 and answers["link"][1] == f"{server.url}#dashboard/{item['id']}"
    # Opening the page uses the same server.
    from qgis.PyQt.QtGui import QDesktopServices

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    p.open_analysis_web()
    assert opened == [server.url]
    # 「MIKAGE の地図で見る」 (第 3 弾): the page is told QGIS's map takes shapes; a panel's shapes become layers of 「受け取った図形」.
    from qgis.core import QgsProject

    from mikage.ui.dashboard_map import SENDER
    from mikage.qgis_io.link_shapes_io import SENDER_PROPERTY

    assert json.loads(ask("GET", "/mikage/config")[2])["qgisMap"] is True
    shown = {}
    threading.Thread(target=lambda: shown.update(answer=ask("POST", "/mikage/dashboards/show",
                                                            {"title": "観測記録の場所", "shapes": ["POINT (139.7 35.6)", "POINT (139.8 35.7)"]})),
                     daemon=True).start()
    assert wait_for(lambda: "answer" in shown, 30000)
    assert shown["answer"][0] == 200 and json.loads(shown["answer"][2])["shown"] == 2
    layers = [layer for layer in QgsProject.instance().mapLayers().values() if layer.customProperty(SENDER_PROPERTY) == SENDER]
    assert [(layer.name(), layer.featureCount()) for layer in layers] == [("観測記録の場所", 2)]
