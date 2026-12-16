"""
SAR シミュレーション in QGIS (tsudo 2026-12-07; cards 「この設計で作る」「上限なし
（注意だけ出す）」「PC が読んで送る（今の案）」; water: 「国レイヤーがあるじゃん？
あれ、それ以外を海とするのはどうかな」「あとはデムの値なしだね」): the dock from
the 「建物」 dock's button, the buildings of the ledger and the countries
layer read, the layers added as a group with their colours, the same run on
the server's web tool, and the server choice only with `sarSimService`.
"""
import json

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal  # noqa: E402
from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle, QgsSettings  # noqa: E402

from mikage.core import sar_sim as ss  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.enhance import Enhance  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.plan import Plan  # noqa: E402
from mikage.qgis_io import network, qsettings, settings  # noqa: E402
from mikage.qgis_io import sar_sim_io as io  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import add_building_layers, buildings_config  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_sar_sim_remote import URL, FakeTool  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402

AREAS = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/3"
COUNTRIES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/4"
S = "esriFieldTypeString"


def _config(tmp_path, **more):
    config = {"cloudForecast": False, "namedAreas": {"url": AREAS, "countries": COUNTRIES}, **buildings_config(), **more}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))


def _clear():
    QgsProject.instance().removeAllMapLayers()
    QgsProject.instance().layerTreeRoot().removeAllChildren()


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    _clear()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setattr(io, "result_root", lambda: str(tmp_path / "sarsim"))
    fake = FakeEsri()
    add_building_layers(fake)
    fake.add_layer(AREAS, FakeLayer({"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger"}, "esriGeometryPolygon"))
    countries = fake.add_layer(COUNTRIES, FakeLayer({"COUNTRY_CODE": S, "COUNTRY_NAME": S, "ACTIVE": "esriFieldTypeSmallInteger"},
                                                    "esriGeometryPolygon"))
    # The land: everything west of x = 60 m (the sea east of it).
    countries.add({"COUNTRY_CODE": "JP", "COUNTRY_NAME": "日本", "ACTIVE": 1}, {"rings": [sample._sight_ring(-3000, -3000, 60, 3000)]})
    _config(tmp_path)
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Images, Plan, Buildings, Enhance)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    canvas = iface.canvas
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    w, s = sample._sight_at(-150, -150)
    e, n = sample._sight_at(150, 150)
    canvas.setExtent(QgsRectangle(w, s, e, n))
    yield p, fake, iface, tmp_path
    p.unload()
    _clear()
    QgsSettings().remove("mikage")


def _quick(dock):
    dock.resolution.setValue(4.0)
    dock.bounces.setValue(2)
    dock.quality.setCurrentText("粗い")


def _run(dock):
    dock.run()
    assert dock.task is not None, dock.status.text()
    assert wait_for(lambda: dock.task is None, 120000), dock.status.text()


def _group():
    root = QgsProject.instance().layerTreeRoot()
    groups = [g for g in root.children() if g.name().startswith("SAR シミュレーション")]
    assert len(groups) == 1
    return groups[0]


def test_the_buildings_dock_opens_a_run_around_a_building(plugin):
    from mikage.tests.test_qgis_buildings_dock import open_dock

    p, fake, iface, tmp_path = plugin
    buildings = open_dock(p)
    button = buildings.buttons["sar"]
    assert wanted(button)
    buildings.choose("BLD-0001")
    assert button.isEnabled()
    button.click()
    dock = p.docks["SatObsSarSim"]
    assert dock.isVisible() and dock.in_box.isChecked()
    width, height = dock.size_of(dock.box())
    assert width == pytest.approx(400, rel=0.01) and height == pytest.approx(400, rel=0.01)
    dock.set_look(35.0, 90.0, "テスト")
    _quick(dock)
    assert "区画" in dock.estimate_label.text()
    _run(dock)
    assert "計算した" in dock.status.text()
    text = dock.status.text()
    assert "平らな地面" in text and "建物" in text and "国レイヤーの外を水面" in text, text

    group = _group()
    names = [child.name() for child in group.children()]
    assert names == [ss.LAYOVER, ss.SHADOW, ss.MULTI, ss.DOUBLE, ss.SPECULAR, ss.DIFFUSE, io.COLOUR_CODED, ss.COMPOSITE]
    shown = {child.name() for child in group.children() if child.isVisible()}
    assert shown == {ss.COMPOSITE, ss.DOUBLE, ss.MULTI}
    layers = {child.name(): child.layer() for child in group.children()}
    assert all(layer.isValid() and layer.crs().authid() == "EPSG:4326" for layer in layers.values())
    assert layers[io.COLOUR_CODED].bandCount() == 3
    # Placed where the box is.
    extent = layers[ss.COMPOSITE].extent()
    w, s, e, n = dock.box()
    assert extent.xMinimum() == pytest.approx(w, abs=1e-4) and extent.yMaximum() == pytest.approx(n, abs=1e-4)
    # The sea (east of the land's edge) is darker than the land.
    data = gdal.Open(layers[ss.DIFFUSE].source()).ReadAsArray()
    composite = gdal.Open(layers[ss.COMPOSITE].source()).ReadAsArray()
    assert np.isfinite(composite).all()
    cols = composite.shape[1]
    sea_col = int(cols * (1 - 0.15))   # x ≈ +140 m (box ±200 m about the building)
    assert np.nanmean(data[:, sea_col:]) < np.nanmean(data[:, : cols // 4]) or np.isnan(data[:, sea_col:]).all()
    # The conditions are kept with the layers.
    kept = json.loads((tmp_path / "sarsim").glob("*/条件.json").__next__().read_text(encoding="utf-8"))
    assert kept["入射角"] == 35.0 and kept["区画"] >= 4 and kept["計算"] == "この PC"


def test_the_server_computes_the_tiles(plugin, monkeypatch):
    p, fake, iface, tmp_path = plugin
    dock = p.docks["SatObsSarSim"]
    assert not dock.on_server.isEnabled()
    _config(tmp_path, sarSimService={"url": URL, "jobs": 2})
    p.context.reload()
    assert wait_for(lambda: dock.on_server.isEnabled(), 5000)
    tool = FakeTool()
    monkeypatch.setattr(network, "post_file", lambda url, fields, field, name, data, auth=None: json.dumps(tool.upload(url, name, data)).encode())
    monkeypatch.setattr(network, "get_bytes", lambda url, auth=None: tool.fetch(url))
    esri = PluginContext.esri

    class Client:
        def __init__(self, context):
            self.real = esri(context)

        def ask(self, url, params):
            return tool.ask(url, params) if url.startswith(URL) else self.real.ask(url, params)

        def __getattr__(self, name):
            return getattr(self.real, name)

    monkeypatch.setattr(PluginContext, "esri", lambda self: Client(self))
    monkeypatch.setattr("mikage.core.sar_sim_remote.time.sleep", lambda s: None)
    dock.use_place(*sample._sight_at(0, 0), "庁舎")
    dock.set_look(40.0, 270.0, "テスト")
    _quick(dock)
    dock.on_server.setChecked(True)
    assert "サーバーで長くて約" in dock.estimate_label.text()
    _run(dock)
    assert "サーバーで計算" in dock.status.text(), dock.status.text()
    assert tool.jobs and sorted(tool.deleted) == sorted(tool.uploads)
    assert len(_group().children()) == 8


def test_a_large_area_asks_first(plugin, monkeypatch):
    p, fake, iface, tmp_path = plugin
    dock = p.docks["SatObsSarSim"]
    dock.show()
    asked = []
    monkeypatch.setattr("mikage.ui.sar_sim_dock.ask_no", lambda *a, **k: asked.append(a[2]) or False)
    w, s = sample._sight_at(-800, -800)
    e, n = sample._sight_at(800, 800)
    dock._set_box((w, s, e, n))
    dock.resolution.setValue(1.0)
    dock.run()
    assert dock.task is None and len(asked) == 1
    assert "256 万画素" in asked[0] and "区画" in asked[0]


def test_an_imaging_plan_candidate_gives_its_look(plugin):
    from types import SimpleNamespace

    p, fake, iface, tmp_path = plugin
    plan = p.docks["SatObsImagingPlan"]
    assert wanted(plan.sar_button)
    dock = p.docks["SatObsSarSim"]
    op = SimpleNamespace(incidence=28.5, azimuth=253.0)
    p.ports.sar_sim().from_opportunity(op, "ICEYE-X2 12/09 10:31", tuple(sample._sight_at(0, 0)))
    assert dock.isVisible()
    assert dock.look() == ss.Look(28.5, 253.0)
    assert "撮像計画「ICEYE-X2 12/09 10:31」" in dock.look_label.text() and "西" in dock.look_label.text()
    width, height = dock.size_of(dock.box())
    assert width == pytest.approx(400, rel=0.01)


def test_a_stopped_run_says_so_and_is_no_error(plugin, monkeypatch):
    """
    「中止」 in the middle of the run: said as stopped, not 想定外のエラー［E901］ with a warning and its traceback in the log
    (the simulation's own Cancelled was not the tasks' one; sequence audit 2026-12-16).
    """
    import time

    from qgis.core import QgsApplication

    p, fake, iface, tmp_path = plugin
    dock = p.docks["SatObsSarSim"]
    started = []

    def run(scene, plan, progress, cancelled):
        started.append(True)
        until = time.monotonic() + 20
        while not cancelled() and time.monotonic() < until:
            time.sleep(0.01)
        raise ss.Cancelled()

    monkeypatch.setattr(ss, "run", run)
    logged = []
    QgsApplication.messageLog().messageReceived.connect(lambda message, tag, level: logged.append(message))
    dock.use_place(*sample._sight_at(0, 0), "庁舎")
    dock.set_look(40.0, 270.0, "テスト")
    _quick(dock)
    dock.run()
    assert wait_for(lambda: started, 30000), dock.status.text()
    dock.stop()
    assert wait_for(lambda: dock.task is None, 30000), dock.status.text()
    assert dock.status.text() == "中止した"
    assert not [m for m in logged if "E901" in m or "Traceback" in m]
