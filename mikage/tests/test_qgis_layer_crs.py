"""
裏で開いたレイヤーの座標系 (qgis_io/layer_crs.py; tsudo 2026-12-28: 「Web新着画像から開くと、画像の位置が異なる場所に投影される
ことがある」「EPSG4326 の Web マップレイヤーが出ない」): an image in UTM opened in a thread that ends lies where it is on a map in
any CRS, for the drawing threads too, and so when its file is replaced by another one read in a thread meanwhile.
"""
import os
import threading
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsProject, QgsProviderRegistry, QgsRasterLayer,
)

from mikage.core.catalog import catalog_of  # noqa: E402
from mikage.core.catalog.search import record_of  # noqa: E402
from mikage.features.rendering import Rendering  # noqa: E402
from mikage.qgis_io import catalog_io, open_ahead, shift_io  # noqa: E402
from mikage.qgis_io.layer_crs import main_crs, own_crs  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_feed_web import IMAGES, plugin as feed_plugin, ring, search  # noqa: E402,F401

BAGHDAD = (44.4, 33.3)
#: A projection of nobody's register (no code): a transverse Mercator about 46.2° E.
OWN_TM = "+proj=tmerc +lat_0=0 +lon_0=46.2 +k=1 +x_0=1000 +y_0=0 +datum=WGS84 +units=m +no_defs"


def crs_of(code: str) -> QgsCoordinateReferenceSystem:
    return QgsCoordinateReferenceSystem(code)


def wait_ended(thread) -> None:
    """The thread gone, with what QGIS kept for it: join() returns a little before the system ends it."""
    thread.join()
    end = time.monotonic() + 20
    while os.path.exists(f"/proc/self/task/{thread.native_id}") and time.monotonic() < end:
        time.sleep(0.001)


def in_thread(work):
    """`work()`'s value from a thread that has ended."""
    out = []
    thread = threading.Thread(target=lambda: out.append(work()))
    thread.start()
    wait_ended(thread)
    return out[0]


def utm_image(path, srs: str = "EPSG:32638", place=BAGHDAD) -> str:
    """A 4 km image in a projection, its middle at `place`; written in a thread: GDAL names a CRS its thread wrote in other words."""
    return in_thread(lambda: write_image(path, srs, place))


def write_image(path, srs: str, place) -> str:
    s, wgs = osr.SpatialReference(), osr.SpatialReference()
    s.SetFromUserInput(srs)
    wgs.ImportFromEPSG(4326)
    for each in (s, wgs):
        each.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    x, y, _z = osr.CoordinateTransformation(wgs, s).TransformPoint(*place)
    ds = gdal.GetDriverByName("GTiff").Create(str(path), 40, 40, 1, gdal.GDT_Byte)
    ds.SetGeoTransform([x - 2000, 100, 0, y + 2000, 0, -100])
    ds.SetProjection(s.ExportToWkt())
    ds.GetRasterBand(1).Fill(100)
    ds = None
    return str(path)


def lies(layer, code: str):
    """The middle of a layer on a map in `code`, brought back to degrees; None when QGIS can not take it there."""
    crs = crs_of(code)
    there = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance())
    if not there.isValid():
        return None
    p = QgsCoordinateTransform(crs, crs_of("EPSG:4326"), QgsProject.instance()).transform(there.transform(layer.extent().center()))
    return pytest.approx((p.x(), p.y()), abs=1e-4)


def reaches(layer, code: str):
    """How far (m) a point of a map in `code` comes from the layer's middle, taken to the layer's CRS (a base map on the image's)."""
    middle, crs = layer.extent().center(), crs_of(code)
    lon, lat = BAGHDAD
    there = QgsCoordinateTransform(crs_of("EPSG:4326"), crs, QgsProject.instance()).transform(QgsPointXY(lon, lat))
    p = QgsCoordinateTransform(crs, layer.crs(), QgsProject.instance()).transform(there)
    return pytest.approx((p.x() - middle.x(), p.y() - middle.y()), abs=1)


def assert_lies(layer, place=BAGHDAD):
    """
    The layer where it is on maps in several CRSs, and from them to it, here and in a new thread (a drawing's): the values,
    as a transform of a CRS that went says it is valid and gives the coordinates back as they are.
    """
    for code in ("EPSG:4326", "EPSG:3857", "EPSG:32654"):
        assert lies(layer, code) == place, code
        assert in_thread(lambda c=code: lies(layer, c)) == place, code
        assert reaches(layer, code) == (0, 0), code
        assert in_thread(lambda c=code: reaches(layer, c)) == (0, 0), code


def forget() -> None:
    """QGIS as it starts: no CRS met before but the map's and the base maps', the main thread's."""
    QgsCoordinateTransform.invalidateCache()
    QgsCoordinateReferenceSystem.invalidateCache()
    for code in ("EPSG:4326", "EPSG:3857"):
        crs_of(code)


@pytest.fixture(autouse=True)
def as_started():
    """(Another test of this process may have opened an image in these.)"""
    QgsProject.instance().removeAllMapLayers()
    crs = QgsProject.instance().crs()
    forget()
    yield
    QgsProject.instance().removeAllMapLayers()
    QgsProject.instance().setCrs(crs)


def test_qgis_loses_the_crs_of_a_thread_that_ended(tmp_path):
    """What this is for (when this fails, QGIS no longer does so and layer_crs.py may go)."""
    path = utm_image(tmp_path / "a.tif")
    layer = in_thread(lambda: QgsRasterLayer(path, "a"))
    assert layer.crs().isValid() and layer.crs().authid() == "EPSG:32638"
    assert lies(layer, "EPSG:3857") is None
    own_crs(layer)
    assert layer.crs().authid() == "EPSG:32638"
    assert_lies(layer)


def test_a_transform_kept_from_the_thread_is_not_used(tmp_path, being_read):
    """One made here from the thread's CRS while it lived: later it gave a drawing's thread the metres as they are."""
    path = utm_image(tmp_path / "a.tif")
    end = being_read(path)
    layer = QgsRasterLayer(path, "a")
    assert lies(layer, "EPSG:3857") == BAGHDAD
    own_crs(layer)
    end()
    assert_lies(layer)


@pytest.mark.parametrize("srs", ["EPSG:32638", OWN_TM])
def test_an_image_opened_ahead_keeps_its_place(tmp_path, srs):
    path = utm_image(tmp_path / "a.tif", srs)
    catalog = catalog_of({"label": "衛星画像", "url": IMAGES, "fields": {"id": "IMG_ID", "source": "PATH"}}, [], 0)
    record = record_of({"attributes": {"IMG_ID": "A", "PATH": path}}, catalog)
    ahead = open_ahead.Ahead()
    in_thread(lambda: ahead.read([open_ahead.Ask(catalog, record)], []))
    with ahead.used():
        layer, = catalog_io.open_record(record, catalog, [], lambda _mapping: None)
    assert layer.crs().authid() == ("EPSG:32638" if srs != OWN_TM else "")
    assert_lies(layer)


@pytest.mark.parametrize("start", ["EPSG:4326", "EPSG:3857"])
@pytest.mark.parametrize("match", [False, True])
def test_mikage_opens_the_image_of_a_card_where_it_is(feed_plugin, monkeypatch, start, match):  # noqa: F811
    """「MIKAGE で開く」 of an image on a share: the map goes to its place, in the map's CRS or (投影法を画像に合わせる) the image's."""
    p, iface, fake, tmp_path = feed_plugin
    monkeypatch.setattr(open_ahead, "ON", True)
    monkeypatch.setattr(open_ahead, "far", lambda record, mappings: True)
    path = utm_image(tmp_path / "img" / "U.tif")
    lon, lat = BAGHDAD
    fake.layers[IMAGES].add({"IMG_ID": "U", "ACQ": time.time() * 1000 - 3600000, "SENSOR": "S1", "PATH": path}, ring(lon - .02, lat - .02, lon + .02, lat + .02))
    key = search(p)["U"]["key"]
    project = QgsProject.instance()
    follow = lambda: iface.canvas.setDestinationCrs(project.crs())  # noqa: E731
    project.crsChanged.connect(follow)
    try:
        project.setCrs(crs_of(start))
        p.api.image_catalog.set_map_view("north", match)
        done = []
        thread = threading.Thread(target=lambda: done.append(p.feed_web.feed.command("open", {"key": key, "closePrevious": True})))
        thread.start()
        assert wait_for(lambda: not thread.is_alive(), 20000)
        wait_ended(thread)
        assert done[0]["opened"] == 1
        settings = iface.canvas.mapSettings()
        assert settings.destinationCrs().authid() == ("EPSG:32638" if match else start)
        middle = QgsCoordinateTransform(settings.destinationCrs(), crs_of("EPSG:4326"), project).transform(iface.canvas.extent().center())
        assert (middle.x(), middle.y()) == pytest.approx(BAGHDAD, abs=1e-3)
        layer = next(x for x in project.mapLayers().values() if isinstance(x, QgsRasterLayer))
        assert_lies(layer)
        # The base map in degrees on the map as it is now (its drawing's thread).
        assert in_thread(lambda: QgsCoordinateTransform(crs_of("EPSG:4326"), settings.destinationCrs(), project).isValid())
    finally:
        project.crsChanged.disconnect(follow)
        p.api.image_catalog.set_map_view("north", False)


@pytest.fixture
def being_read():
    """`being_read(path)`: a task reading a file, its thread living until the `end()` returned."""
    gates = []

    def start(path):
        ready, gate = threading.Event(), threading.Event()

        def read():
            QgsProviderRegistry.instance().createProvider("gdal", path).crs()
            ready.set()
            gate.wait(20)

        thread = threading.Thread(target=read)
        thread.start()
        assert ready.wait(20)
        gates.append(gate)

        def end():
            gate.set()
            wait_ended(thread)

        return end

    yield start
    for gate in gates:
        gate.set()


def test_an_image_added_while_a_task_reads_one_like_it_keeps_its_place(tmp_path, being_read, request):
    """Opened in the main thread, or by QGIS itself: its CRS was the task's, named by the same words."""
    a, b = utm_image(tmp_path / "a.tif"), utm_image(tmp_path / "b.tif")
    p = small_plugin(FakeIface(), Rendering, request=request)
    p.initGui()
    try:
        end = being_read(a)
        layer = QgsRasterLayer(b, "b")
        QgsProject.instance().addMapLayer(layer)
        end()
        assert_lies(layer)
    finally:
        QgsProject.instance().removeAllMapLayers()
        p.unload()


def test_an_image_moved_while_a_task_reads_it_keeps_its_place(tmp_path, being_read):
    path = utm_image(tmp_path / "a.tif")
    layer = QgsRasterLayer(path, "a")
    shift_io.set_shift(layer, 50.0, 0.0, str(tmp_path))
    forget()
    end = being_read(layer.source())
    shift_io.set_shift(layer, 100.0, 0.0, str(tmp_path))
    end()
    lon, lat = BAGHDAD
    moved = QgsCoordinateTransform(layer.crs(), crs_of("EPSG:4326"), QgsProject.instance()).transform(layer.extent().center())
    assert moved.x() == pytest.approx(lon + 100 / (111320 * 0.8358), abs=1e-4) and moved.y() == pytest.approx(lat, abs=1e-4)


def test_the_crs_made_again_is_the_same():
    for code in ("EPSG:4326", "EPSG:3857", "EPSG:32638", "EPSG:32719", "EPSG:6677", "EPSG:6668", "ESRI:54030", "OGC:CRS84", "EPSG:10485"):
        crs = crs_of(code)
        made = main_crs(crs)
        assert made is not None and made.authid() == code and made.toWkt() == crs.toWkt(), code
        assert made.hasAxisInverted() == crs.hasAxisInverted() and made.mapUnits() == crs.mapUnits(), code
    moving = crs_of("EPSG:9000")
    moving.setCoordinateEpoch(2026.5)
    assert main_crs(moving).coordinateEpoch() == 2026.5
    own = QgsCoordinateReferenceSystem.fromProj(OWN_TM)
    made = main_crs(own)
    to = [QgsCoordinateTransform(c, crs_of("EPSG:4326"), QgsProject.instance()).transform(QgsPointXY(1000, 3684706)) for c in (own, made)]
    assert made.authid() == "" and to[0].distance(to[1]) < 1e-9


def test_a_layer_without_a_crs_and_another_thread_are_left(tmp_path):
    path = utm_image(tmp_path / "a.tif")
    ds = gdal.Open(path, gdal.GA_Update)
    ds.SetProjection("")
    ds = None
    layer = QgsRasterLayer(path, "a")
    layer.setCrs(QgsCoordinateReferenceSystem())
    own_crs(layer)
    own_crs(None)
    assert not layer.crs().isValid()
    said = []
    b = QgsRasterLayer(utm_image(tmp_path / "b.tif"), "b")
    b.crsChanged.connect(lambda: said.append(1))
    own_crs(b)
    assert said == []
