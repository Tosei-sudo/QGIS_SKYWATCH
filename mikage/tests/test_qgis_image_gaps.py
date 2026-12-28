"""
画像の欠け in QGIS (qgis_io/image_gaps.py, tsudo 2026-12-05 「出さない」): where an image is drawn transparent
(the file's no-data value, its alpha band or mask, a no-data value added in the layer's properties; not
black edges with no no-data value, tsudo 「しない」) its things of the images before are not carried into it.
"""
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsCoordinateTransform, QgsProject, QgsRasterLayer, QgsRasterRange, QgsSettings  # noqa: E402

from mikage.core.local_copy import LocalCopyOptions  # noqa: E402
from mikage.core.obs.book import ObservedImage  # noqa: E402
from mikage.core.obs.gaps import GapsUnread  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import cog_io, local_copy_io, overviews_io, qsettings, settings  # noqa: E402
from mikage.qgis_io.image_gaps import WGS84, ImageGaps  # noqa: E402
from mikage.qgis_io.obs_images import image_layer, observed_image  # noqa: E402
from mikage.tests import windows_files  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402

gdal.UseExceptions()
#: The images' west edge and pixel (degrees, about 10 m): 400 pixels, the west half the gap.
WEST, NORTH, PIXEL, SIZE = 139.6, 35.7, 0.0001, 400
EDGE = WEST + PIXEL * SIZE / 2
EAST = WEST + PIXEL * SIZE


def _srs(epsg: int = 4326) -> str:
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    return srs.ExportToWkt()


def tif(path, nodata=None, alpha=False, mask=False, gcps=False, bands=1, west=WEST, when=""):
    """A GeoTIFF whose west half is 0 (with `nodata` 0 declared, or masked by an alpha band or a mask)."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), SIZE, SIZE, bands + (1 if alpha else 0), gdal.GDT_Byte)
    if gcps:
        corners = [(0, 0), (SIZE, 0), (0, SIZE), (SIZE, SIZE)]
        ds.SetGCPs([gdal.GCP(west + px * PIXEL, NORTH - py * PIXEL, 0, px, py) for px, py in corners], _srs())
    else:
        ds.SetGeoTransform([west, PIXEL, 0, NORTH, 0, -PIXEL])
        ds.SetProjection(_srs())
    if when:
        ds.SetMetadataItem("ACQUISITION_START_TIME", when)
    a = np.full((SIZE, SIZE), 100, np.uint8)
    a[:, : SIZE // 2] = 0
    for b in range(1, bands + 1):
        ds.GetRasterBand(b).WriteArray(a)
        if nodata is not None:
            ds.GetRasterBand(b).SetNoDataValue(nodata)
    shown = np.full((SIZE, SIZE), 255, np.uint8)
    shown[:, : SIZE // 2] = 0
    if alpha:
        ds.GetRasterBand(bands + 1).WriteArray(shown)
        ds.GetRasterBand(bands + 1).SetColorInterpretation(gdal.GCI_AlphaBand)
    if mask:
        ds.CreateMaskBand(gdal.GMF_PER_DATASET)
        ds.GetRasterBand(1).GetMaskBand().WriteArray(shown)
    ds = None
    return str(path)


def utm_tif(path, epsg=32654):
    """The same in UTM (54N; 10 m pixels), its west half no-data."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), SIZE, SIZE, 1, gdal.GDT_Byte)
    ds.SetGeoTransform([380000, 10, 0, 3950000, 0, -10])
    ds.SetProjection(_srs(epsg))
    a = np.full((SIZE, SIZE), 100, np.uint8)
    a[:, : SIZE // 2] = 0
    ds.GetRasterBand(1).WriteArray(a)
    ds.GetRasterBand(1).SetNoDataValue(0)
    ds = None
    return str(path)


@pytest.fixture
def project():
    p = QgsProject.instance()
    p.removeAllMapLayers()
    yield p
    p.removeAllMapLayers()


def _read(project, *layers, places):
    project.addMapLayers(list(layers))
    images = [observed_image(layer) for layer in layers]
    image = images[0] if len(layers) == 1 else ObservedImage("X", "x", None, None, layers[0].id(), layers=tuple(x.id() for x in layers))
    gaps = ImageGaps()
    gaps.prepare([image], project)
    return gaps(image.id, places), gaps, image


LAT = 35.68
#: Another row of the images, about 1 km south.
LOWER = 35.67
#: Deep in the gap, deep in the image, just in the gap (5 m from the edge: its surroundings reach the image), off the file.
PLACES = [(WEST + 0.005, LAT, 10.0), (EAST - 0.005, LAT, 10.0), (EDGE - 0.00005, LAT, 10.0), (EAST + 0.01, LAT, 10.0)]


@pytest.mark.parametrize("kind", ["nodata", "alpha", "mask", "gcps"])
def test_where_the_image_is_transparent_is_its_gap(project, tmp_path, kind):
    path = tif(tmp_path / f"{kind}.tif", nodata=0 if kind in ("nodata", "gcps") else None, alpha=kind == "alpha",
               mask=kind == "mask", gcps=kind == "gcps", bands=1 if kind in ("nodata", "gcps") else 3)
    found, _, _ = _read(project, QgsRasterLayer(path, kind), places=PLACES)
    assert found == [True, False, False, True]


def test_black_edges_without_a_no_data_value_are_not_until_one_is_added(project, tmp_path):
    layer = QgsRasterLayer(tif(tmp_path / "black.tif"), "black")
    found, gaps, image = _read(project, layer, places=PLACES)
    assert found == [False, False, False, True]
    # 「追加のノーデータ値」 0 in the layer's properties: read anew (its look changed).
    layer.dataProvider().setUserNoDataValue(1, [QgsRasterRange(0, 0)])
    looks = gaps.prepare([image], project)
    assert looks and gaps(image.id, PLACES) == [True, False, False, True]


def test_a_long_thing_reaching_out_of_the_gap_is_shown(project, tmp_path):
    layer = QgsRasterLayer(tif(tmp_path / "nd.tif", nodata=0), "nd")
    at = EDGE - 0.001  # about 90 m into the gap
    found, _, _ = _read(project, layer, places=[(at, LAT, 10.0), (at, LAT, 150.0)])
    assert found == [True, False]


def test_projected_images_reach_in_metres(project, tmp_path):
    layer = QgsRasterLayer(utm_tif(tmp_path / "utm.tif"), "utm")
    project.addMapLayer(layer)
    extent = layer.extent()
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY
    to_wgs = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), project)
    mid_y = (extent.yMinimum() + extent.yMaximum()) / 2
    edge = extent.xMinimum() + 2000

    def place(x, reach=10.0):
        p = to_wgs.transform(QgsPointXY(x, mid_y))
        return (p.x(), p.y(), reach)

    found, _, _ = _read(project, layer, places=[place(extent.xMinimum() + 500), place(extent.xMaximum() - 500), place(edge - 5),
                                               place(edge - 300), place(edge - 300, reach=400.0)])
    assert found == [True, False, False, True, False]


def test_an_image_of_several_files_is_a_gap_only_where_none_shows_it(project, tmp_path):
    # Two files side by side with a strip between them: the strip is the image's gap, as each file's west half is.
    a = image_layer(tif(tmp_path / "a.tif", nodata=0), "a", image_id="X")
    b = image_layer(tif(tmp_path / "b.tif", nodata=0, west=EAST + 0.01), "b", image_id="X")
    b_edge = EAST + 0.01 + PIXEL * SIZE / 2
    found, _, _ = _read(project, a, b, places=[(EAST - 0.005, LAT, 10.0), (EAST + 0.005, LAT, 10.0), (b_edge + 0.005, LAT, 10.0),
                                               (b_edge - 0.005, LAT, 10.0)])
    assert found == [False, True, False, True]


def test_an_image_not_prepared_cannot_say(project, tmp_path):
    gaps = ImageGaps()
    assert gaps("nothing", PLACES) is None
    layer = QgsRasterLayer(tif(tmp_path / "nd.tif", nodata=0), "nd")
    _found, gaps, image = _read(project, layer, places=PLACES)
    # A layer about to be removed: its file let go of.
    gaps.let_go([layer.id()])
    assert gaps(image.id, PLACES) is None


def test_an_image_whose_file_went_away_cannot_be_read_until_it_is_back(project, tmp_path):
    """Its file is opened when its gap is first read, away from the main thread (2026-12-22): gone by then, its things are shown."""
    path = tif(tmp_path / "a.tif", nodata=0)
    layer = QgsRasterLayer(path, "a")
    project.addMapLayer(layer)
    gaps, image = ImageGaps(), observed_image(layer)
    gaps.prepare([image], project)
    os.rename(path, path + ".away")
    with pytest.raises(GapsUnread):
        gaps(image.id, PLACES[:1])
    os.rename(path + ".away", path)
    assert gaps(image.id, PLACES) == [True, False, False, True]


@pytest.mark.parametrize("kind", ["nodata", "alpha", "plain"])
def test_a_read_that_fails_is_not_the_gap(project, tmp_path, kind):
    """
    QGIS gives a read that failed as a block of no data: every record of the image was taken for one in its gap (tsudo
    2026-12-24, while its COG was made). Read again once the file can be.
    """
    path = tif(tmp_path / f"{kind}.tif", nodata=0 if kind == "nodata" else None, alpha=kind == "alpha")
    layer = QgsRasterLayer(path, kind)
    found, gaps, image = _read(project, layer, places=PLACES[1:2])
    assert found == [False]
    whole = Path(path).read_bytes()
    os.truncate(path, 1024)  # (open, its pixels no longer there: as a share that stops answering)
    lower = [(lon, LOWER, reach) for lon, _lat, reach in PLACES]  # (rows not read yet: GDAL keeps the others)
    with pytest.raises(GapsUnread):
        gaps(image.id, lower)
    with open(path, "r+b") as f:
        f.write(whole)
    assert gaps(image.id, lower) == [kind != "plain", False, False, True]


def test_an_image_in_an_unknown_crs_cannot_be_read(project, tmp_path):
    """Its CRS is lost for a moment as its layer is pointed at its COG: every place was then taken for one outside it."""
    from qgis.core import QgsCoordinateReferenceSystem

    layer = QgsRasterLayer(utm_tif(tmp_path / "utm.tif"), "utm")
    layer.setCrs(QgsCoordinateReferenceSystem())
    with pytest.raises(GapsUnread):
        _read(project, layer, places=PLACES)


def test_an_image_whose_crs_has_gone_cannot_be_read(project, tmp_path):
    """
    An image opened in a thread that has ended: QGIS transforms nothing with its CRS any more, and says nothing. Every
    place was taken for one outside the image, and nothing could be carried over (tsudo 2026-12-28).
    """
    made = []
    # (A zone no other test has used: QGIS keeps the transformations it has made.)
    path = utm_tif(tmp_path / "utm.tif", 32707)
    thread = threading.Thread(target=lambda: made.append(QgsRasterLayer(path, "utm")))
    thread.start()
    thread.join()
    if made[0].crs().isValid() and QgsCoordinateTransform(WGS84, made[0].crs(), project).isValid():
        pytest.skip("この QGIS では座標参照系が残る")
    with pytest.raises(GapsUnread):
        _read(project, made[0], places=PLACES)


def test_a_place_on_the_very_edge_is_read(project, tmp_path):
    """A block with no pixel's middle on the image says it failed too: such a place is outside, not one that cannot be read."""
    path = tif(tmp_path / "edge.tif", nodata=0)
    layer = QgsRasterLayer(path, "edge")
    metre = 1 / 111_320 / np.cos(np.radians(LAT))
    places = [(EAST + metres * metre, LAT, 10.0) for metres in (0, 5, 9.9, 9.999999, 10, 10.000001, 10.1, 11, 12, 12.4, 12.6, 20)]
    found, _, _ = _read(project, layer, places=places)
    assert found[0] is False and found[-1] is True
    assert found == sorted(found)


def test_an_image_read_and_closed_leaves_no_file_open(project, tmp_path):
    """
    Its gap read, then the image closed: neither its file nor its pyramid is open any more (a provider clone kept
    both open until QGIS closed: on Windows the local copy could not be deleted nor the broken pyramid replaced).
    """
    path = tif(tmp_path / "ovr.tif", nodata=0)
    ds = gdal.Open(path)  # read-only: the pyramid in ovr.tif.ovr
    ds.BuildOverviews("NEAREST", [2, 4, 8])
    ds = None
    layer = QgsRasterLayer(path, "ovr")
    # A small thing and a large one (its surroundings read from the pyramid).
    found, gaps, image = _read(project, layer, places=PLACES + [(WEST + 0.02, LAT, 1500.0)])
    assert found[:4] == [True, False, False, True]
    gaps.let_go([layer.id()])
    project.removeMapLayer(layer.id())
    folder = os.path.realpath(str(tmp_path))
    files, _ = windows_files.open_now()
    assert sorted(f for f in files if f.startswith(folder + os.sep)) == []


# ---- the dock ------------------------------------------------------------------------------------------------


def ms(day: int) -> int:
    return int(datetime(2026, 10, day, 1, tzinfo=timezone.utc).timestamp() * 1000)


@pytest.fixture
def plugin(tmp_path, request):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    iface = FakeIface()
    p = small_plugin(iface, Observations, request=request)
    p.initGui()
    project = QgsProject.instance()
    # d1 whole (no no-data), d2 with its west half no-data.
    whole = QgsRasterLayer(tif(tmp_path / "d1.tif", when="2026-10-01T01:00:00Z"), "d1")
    whole.dataProvider().setUserNoDataValue(1, [])
    halved = QgsRasterLayer(tif(tmp_path / "d2.tif", nodata=0, when="2026-10-02T01:00:00Z"), "d2")
    layers = [whole, halved]
    project.addMapLayers(layers)
    iface.canvas.setDestinationCrs(layers[0].crs())
    iface.canvas.setLayers(layers)
    iface.canvas.setExtent(layers[0].extent())
    dock = p.api.observation_dock
    dock.show()
    yield p, iface, dock, layers
    p.unload()
    project.removeAllMapLayers()
    QgsSettings().remove("mikage")


def test_the_dock_leaves_out_the_things_in_the_gap(plugin):
    p, iface, dock, layers = plugin
    book = dock.book
    assert [i.name for i in book.images] == ["d1.tif", "d2.tif"]
    # Recorded on d1 (black there is the picture: no no-data value): both halves.
    book.add(WEST + 0.005, LAT, object="西の対象物", kind="船舶", activity="停泊")
    book.add(EAST - 0.005, LAT, object="東の対象物", kind="船舶", activity="停泊")
    dock.step(1)
    assert book.current.name == "d2.tif"
    assert wait_for(lambda: "画像の欠けの 1 件を除く" in dock.carry_label.text())
    assert dock.carry_label.text() == "前後の画像の対象物 1 件（画像の欠けの 1 件を除く）"
    assert [c.source.object_name for c in book.carried()] == ["東の対象物"]
    # 白抜きの印: only the one carried.
    assert [m.label for m in dock.scene().marks if m.role == "ghost"] == ["船舶(東の対象物)"]
    dock.carry_all()
    assert wait_for(lambda: any(o.image_id == book.current.id for o in book.living()))
    assert sorted(o.object_name for o in book.living() if o.image_id == book.current.id) == ["東の対象物"]
    # Nothing left to record here; the gap's thing is still only counted.
    assert wait_for(lambda: dock.carry_label.text() == "前後の画像の対象物 0 件（画像の欠けの 1 件を除く）")
    assert not dock.carry_all_button.isVisible()


def test_the_images_are_let_go_of_when_the_plugin_stops(plugin, monkeypatch):
    """
    Stopped (updated, reloaded) with the gaps read: no image file stays open. The dock can outlive the unload (held by
    objects of the plugin left under QGIS's map and window, as its map tool); its readers of the images are let go of
    in close_down (sequence audit 2026-12-16).
    """
    import gc

    from qgis.PyQt.QtCore import QCoreApplication, QEvent

    p, iface, dock, layers = plugin
    book = dock.book
    book.add(WEST + 0.005, LAT, object="西の対象物", kind="船舶", activity="停泊")
    book.add(EAST - 0.005, LAT, object="東の対象物", kind="船舶", activity="停泊")
    dock.step(1)
    assert wait_for(lambda: "画像の欠けの 1 件を除く" in dock.carry_label.text())  # noqa: F821 (deleted further down)
    dock.set_active(True)
    folder = os.path.realpath(os.path.dirname(layers[0].source()))
    del dock, book
    p.unload()
    monkeypatch.setattr(p, "unload", lambda: None)
    QgsProject.instance().removeAllMapLayers()
    for _ in range(3):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        wait_for(lambda: False, 20)
    gc.collect()
    files, _ = windows_files.open_now()
    assert sorted(os.path.basename(f) for f in files if f.startswith(folder + os.sep)) == []


def _two_things(dock):
    """One thing in d2's gap and one out of it, recorded on d1; d2 chosen, its gap read."""
    book = dock.book
    book.add(WEST + 0.005, LAT, object="西の対象物", kind="船舶", activity="停泊")
    book.add(EAST - 0.005, LAT, object="東の対象物", kind="船舶", activity="停泊")
    dock.step(1)
    assert wait_for(lambda: "画像の欠けの 1 件を除く" in dock.carry_label.text())
    return book


def test_an_image_that_cannot_be_read_shows_every_thing_and_is_read_again_later(plugin, monkeypatch):
    """tsudo 2026-12-24: every record was left out as in the gap while the COG was made. 「失敗時はすべて出す」."""
    from mikage.ui.obs_dock import view

    monkeypatch.setattr(view, "GAPS_AGAIN_MS", (400, 400))
    p, iface, dock, layers = plugin
    book = _two_things(dock)
    path = layers[1].source()
    whole = Path(path).read_bytes()
    dock.step(-1)
    book.add(EAST - 0.004, LOWER, object="東の二つ目", kind="船舶", activity="停泊")
    os.truncate(path, 1024)
    dock.step(1)
    # (The one just added is read, and cannot be: all three shown, also the one known to be in the gap.)
    assert wait_for(lambda: dock.carry_label.text() == "前後の画像の対象物 3 件")
    assert book.gaps.failed(book.current.id)
    with open(path, "r+b") as f:
        f.write(whole)
    # Read again by itself.
    assert wait_for(lambda: dock.carry_label.text() == "前後の画像の対象物 2 件（画像の欠けの 1 件を除く）")
    assert book.gaps.failed(book.current.id) == "" and not dock._gaps_timer.isActive()


def test_an_image_never_read_is_asked_a_few_times_only(plugin, monkeypatch):
    from mikage.ui.obs_dock import view

    monkeypatch.setattr(view, "GAPS_AGAIN_MS", (30, 30))
    p, iface, dock, layers = plugin
    book = _two_things(dock)
    asked = []

    def broken(image_id, places):
        asked.append(len(places))
        raise GapsUnread("読み込み不可")

    monkeypatch.setattr(dock, "_prepare_gaps", lambda b: setattr(b, "read_gaps", broken) or False)
    dock.step(-1)
    book.add(EAST - 0.004, LOWER, object="東の二つ目", kind="船舶", activity="停泊")
    dock.step(1)
    assert wait_for(lambda: dock.carry_label.text() == "前後の画像の対象物 3 件")
    wait_for(lambda: False, 600)
    # The new one, then all of them as nothing is known any more, and twice later... then no more.
    n = len(asked)
    assert asked[0] == 1 and set(asked[1:]) == {3} and n <= 4
    wait_for(lambda: False, 300)
    dock.render()
    wait_for(lambda: False, 200)
    assert len(asked) == n


@pytest.mark.skipif(overviews_io.gdal_program("gdal_translate") is None or not windows_files.available(), reason="gdal_translate・/proc なし")
def test_an_image_read_from_its_cog_is_read_again_and_its_copy_let_go_of(plugin, tmp_path, monkeypatch):
    """
    The copy on this PC its COG takes the place of is deleted (Windows refused: the dock still read its gap there), and
    the gap read on the COG without anything pressed.
    """
    p, iface, dock, layers = plugin
    layer = layers[1]
    path = layer.source()
    monkeypatch.setattr(local_copy_io, "current", LocalCopyOptions(min_mb=0, folder=str(tmp_path / "copies"), cog_min_mb=0))
    copy = local_copy_io.make_copy(path, local_copy_io.current).copy
    assert local_copy_io.switch_layers(path, copy) == [layer]
    book = _two_things(dock)
    cog = cog_io.make_cog(path, copy, local_copy_io.current).cog
    iface.canvas.waitWhileRendering()  # (a map being drawn reads the copy too)
    held = windows_files.Held().install(monkeypatch)
    assert cog_io.switch_layers(path, cog) == [layer]
    assert held.refused == [], held.report()
    assert not os.path.exists(os.path.dirname(copy))
    assert wait_for(lambda: book.gaps.look_of(book.current.id) and cog in book.gaps.look_of(book.current.id)[0][1]
                    and "画像の欠けの 1 件を除く" in dock.carry_label.text())
    assert [c.source.object_name for c in book.carried()] == ["東の対象物"]
