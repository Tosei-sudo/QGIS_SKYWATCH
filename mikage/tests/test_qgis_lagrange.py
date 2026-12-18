"""
拡大時の補間（qgis_io/lagrange.py）in QGIS: when it interpolates (zoomed in THRESHOLD, a pixel grid), the image's own
pixels read on its grid so nothing moves (a lone pixel stays where nearest draws it, wherever the map is; QGIS's own
zoomed-in resampling moved it), parts meet, zoomed out and about 1:1 the pixels are nearest's, the renderers each layer
gets (速い描画 and 拡大時の補間 together or alone), 画像補正, and the choice in 「地図の描画速度」.
"""
import os

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsCubicRasterResampler, QgsMapRendererParallelJob, QgsMapSettings, QgsMultiBandColorRenderer, QgsPalettedRasterRenderer,
    QgsProject, QgsRasterLayer, QgsRectangle, QgsSettings, QgsSingleBandGrayRenderer,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage  # noqa: E402

from mikage.features.rendering import Rendering  # noqa: E402
from mikage.qgis_io import enhance_renderer, fast_draw, lagrange  # noqa: E402
from mikage.qgis_io.fast_draw import FastGray, FastMultiBand, ZoomGray, ZoomMultiBand  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface  # noqa: E402

gdal.UseExceptions()
#: The default as shipped (conftest makes every test's 最近傍).
SHIPPED = lagrange.DEFAULT


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(lagrange, "DEFAULT", SHIPPED)
    lagrange.forget()
    for key in (lagrange.KEY, fast_draw.KEY):
        QgsSettings().remove("mikage/" + key)
    yield
    QgsProject.instance().clear()
    for key in (lagrange.KEY, fast_draw.KEY):
        QgsSettings().remove("mikage/" + key)
    lagrange.forget()


def tif(path, values, gdal_type=gdal.GDT_Byte, origin=(0, 100), pixel=1.0, no_data=None):
    """A GeoTIFF of `values` (bands × rows × columns) in UTM 54N, top-left at `origin`."""
    values = np.asarray(values)
    if values.ndim == 2:
        values = values[None]
    ds = gdal.GetDriverByName("GTiff").Create(str(path), values.shape[2], values.shape[1], values.shape[0], gdal_type)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((origin[0], pixel, 0, origin[1], 0, -pixel))
    for i, band in enumerate(values):
        ds.GetRasterBand(i + 1).WriteArray(band)
        if no_data is not None:
            ds.GetRasterBand(i + 1).SetNoDataValue(no_data)
    ds = None
    layer = QgsRasterLayer(str(path), os.path.basename(str(path)))
    assert layer.isValid()
    return layer


def dot_image(path):
    """100 × 100 black, one white pixel (50, 50) whose centre is at (50.5, 49.5); gray from 0 to 255."""
    a = np.zeros((100, 100), np.uint8)
    a[50, 50] = 255
    layer = tif(path, a)
    ce = layer.renderer().contrastEnhancement()
    ce.setMinimumValue(0)
    ce.setMaximumValue(255)
    return layer


def draw(layer, extent, size=(200, 200)):
    s = QgsMapSettings()
    s.setLayers([layer])
    s.setDestinationCrs(layer.crs())
    s.setOutputSize(QSize(*size))
    s.setExtent(extent)
    s.setBackgroundColor(QColor(0, 0, 0, 0))
    job = QgsMapRendererParallelJob(s)
    job.start()
    job.waitForFinished()
    img = job.renderedImage().convertToFormat(QImage.Format.Format_ARGB32)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    return np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 4].reshape(
        img.height(), img.width(), 4).copy()


def dot_offset(layer, dx, dy, zoom=10):
    """Where the white pixel is drawn (its weighted centre) less where it is, in map pixels, the map 200 × 200 at ×zoom."""
    cx, cy = 50.5 + dx, 49.5 + dy
    half = 100 / zoom
    g = draw(layer, QgsRectangle(cx - half, cy - half, cx + half, cy + half))[:, :, 1].astype(float)
    g[g < 30] = 0
    ys, xs = np.mgrid[0:200, 0:200]
    x, y = (g * xs).sum() / g.sum(), (g * ys).sum() / g.sum()
    return x - ((50.5 - (cx - half)) * zoom - 0.5), y - (((cy + half) - 49.5) * zoom - 0.5)


def pixels(renderer, extent, w, h):
    """The renderer's block as H × W uint32 (the block held while its bytes are read: data() is a view of it)."""
    block = renderer.block(1, extent, w, h)
    return np.frombuffer(bytes(block.data()), np.uint32).reshape(h, w)


OFFSETS = [(0, 0), (0.13, 0.07), (0.27, 0.41), (0.41, 0.55), (0.55, 0.13), (0.77, 0.86)]


@pytest.mark.parametrize("chosen", [lagrange.LAGRANGE4, lagrange.LAGRANGE6])
def test_a_lone_pixel_stays_where_it_is_wherever_the_map_is(tmp_path, chosen):
    layer = dot_image(tmp_path / "dot.tif")
    lagrange.set_method(chosen)
    fast_draw.set_on(False)  # (拡大時の補間 alone: QGIS colours)
    assert fast_draw.place(layer) and type(layer.renderer()) is ZoomGray
    for dx, dy in OFFSETS:
        ox, oy = dot_offset(layer, dx, dy)
        assert abs(ox) <= 0.6 and abs(oy) <= 0.6, (dx, dy, ox, oy)  # (within the map's own pixel; ×10)
    # It is interpolated: a soft spot, not a 10 × 10 block.
    g = draw(layer, QgsRectangle(40.5, 39.5, 60.5, 59.5))[:, :, 1]
    assert len(np.unique(g[g > 0])) > 10
    # (QGIS's own zoomed-in resampling, its resample filter's cubic: up to half an image pixel off, 5 map pixels.)
    lagrange.set_method(lagrange.NEAREST)
    fast_draw.place(layer)
    layer.resampleFilter().setZoomedInResampler(QgsCubicRasterResampler())
    assert max(abs(dot_offset(layer, dx, dy)[0]) for dx, dy in OFFSETS) > 3


def test_zoomed_out_and_about_one_to_one_it_is_nearest(tmp_path):
    rng = np.random.default_rng(1)
    layer = tif(tmp_path / "rgb.tif", rng.integers(0, 256, (3, 120, 160)))
    expected = {}
    lagrange.set_threshold(4)  # (rasterSpeed.zoomInFrom; 1.5 by default)
    zooms = [0.5, 1.0, 1.3, 2.0, 3.0, 4 * 0.99]
    for z in zooms:
        half = 50 / z
        expected[z] = draw(layer, QgsRectangle(80.3 - half, 40.2 - half, 80.3 + half, 40.2 + half), (100, 100))
    lagrange.set_method(lagrange.LAGRANGE4)
    fast_draw.set_on(False)  # (拡大時の補間 alone: QGIS colours)
    fast_draw.place(layer)
    assert type(layer.renderer()) is ZoomMultiBand
    for z in zooms:
        half = 50 / z
        assert np.array_equal(draw(layer, QgsRectangle(80.3 - half, 40.2 - half, 80.3 + half, 40.2 + half), (100, 100)),
                              expected[z]), z
    half = 50 / lagrange.THRESHOLD  # (from it on)
    zoomed = draw(layer, QgsRectangle(80.3 - half, 40.2 - half, 80.3 + half, 40.2 + half), (100, 100))
    lagrange.set_method(lagrange.NEAREST)
    assert not np.array_equal(zoomed, draw(layer, QgsRectangle(80.3 - half, 40.2 - half, 80.3 + half, 40.2 + half), (100, 100)))


def test_parts_meet_and_the_edges_of_the_image_stay_sharp(tmp_path):
    rng = np.random.default_rng(2)
    layer = tif(tmp_path / "rgb.tif", rng.integers(0, 256, (3, 40, 50)), origin=(1000, 2000), pixel=2.0)
    lagrange.set_method(lagrange.LAGRANGE6)
    fast_draw.place(layer)
    r = layer.renderer()
    # A map over the image's corner at ×5: (the image is 1000…1100 × 1920…2000, pixels of 2 m).
    whole = QgsRectangle(1080.3, 1985.1, 1120.3, 2015.1)
    w, h = 100, 75
    full = pixels(r, whole, w, h)
    dx, dy = whole.width() / w, whole.height() / h
    left = QgsRectangle(whole.xMinimum(), whole.yMinimum(), whole.xMinimum() + 37 * dx, whole.yMaximum())
    right = QgsRectangle(whole.xMinimum() + 37 * dx, whole.yMinimum(), whole.xMaximum(), whole.yMaximum())
    parts = np.hstack([pixels(r, left, 37, h), pixels(r, right, w - 37, h)])
    # (The same sums in another order: a colour may differ by 1.)
    assert np.abs(parts.view(np.uint8).astype(int) - full.view(np.uint8).astype(int)).max() <= 1
    # Off the image (east of x 1100, north of y 2000): transparent, up to the image's edge exactly.
    xs = whole.xMinimum() + (np.arange(w) + 0.5) * dx
    ys = whole.yMaximum() - (np.arange(h) + 0.5) * dy
    on = (ys[:, None] < 2000) & (xs[None, :] < 1100)
    assert ((full >> 24)[~on] == 0).all() and ((full >> 24)[on] == 255).all()


def test_the_renderers_each_layer_gets(tmp_path):
    project = QgsProject.instance()
    rng = np.random.default_rng(3)
    rgb = tif(tmp_path / "rgb.tif", rng.integers(0, 256, (3, 30, 30)))
    floats = tif(tmp_path / "float.tif", rng.random((30, 30)).astype(np.float32), gdal.GDT_Float32)
    classes = tif(tmp_path / "classes.tif", rng.integers(0, 3, (30, 30)))
    classes.setRenderer(QgsPalettedRasterRenderer(classes.dataProvider(), 1, [
        QgsPalettedRasterRenderer.Class(v, QColor(c)) for v, c in ((0, "red"), (1, "green"), (2, "blue"))]))
    assert type(floats.renderer()) is QgsSingleBandGrayRenderer
    project.addMapLayers([rgb, floats, classes])
    controller = fast_draw.FastDraw()
    # Nothing chosen: 拡大時の補間 is Lagrange 4 点 and 速い描画 on (the defaults): MIKAGE colours the 8-bit image,
    # the floats stay QGIS's colours.
    assert lagrange.method() == SHIPPED == lagrange.LAGRANGE4 and fast_draw.on()
    assert controller.refresh() == 1 and controller.running
    assert type(rgb.renderer()) is FastMultiBand and type(floats.renderer()) is ZoomGray
    assert type(classes.renderer()) is QgsPalettedRasterRenderer  # classes are never mixed
    # 速い描画 off: 拡大時の補間 alone, QGIS colours.
    fast_draw.set_on(False)
    assert controller.refresh() == 0 and controller.running
    assert type(rgb.renderer()) is ZoomMultiBand and type(floats.renderer()) is ZoomGray
    fast_draw.set_on(True)
    assert controller.refresh() == 1
    # 最近傍 with 速い描画: the floats get QGIS's own renderer back.
    lagrange.set_method(lagrange.NEAREST)
    controller.refresh()
    assert type(rgb.renderer()) is FastMultiBand and type(floats.renderer()) is QgsSingleBandGrayRenderer
    # Both off: QGIS's own everywhere, nothing watched.
    fast_draw.set_on(False)
    assert controller.refresh() == 0 and not controller.running
    assert type(rgb.renderer()) is QgsMultiBandColorRenderer
    # Saved as QGIS's own renderers (with Lagrange on): a project opens without the plugin.
    lagrange.set_method(lagrange.LAGRANGE6)
    controller.refresh()
    path = str(tmp_path / "p.qgs")
    assert project.write(path)
    text = open(path, encoding="utf-8").read()
    assert 'type="multibandcolor"' in text and 'type="singlebandgray"' in text
    project.clear()
    assert project.read(path)
    assert type(project.mapLayersByName("rgb.tif")[0].renderer()) is ZoomMultiBand
    controller.stop()
    assert type(project.mapLayersByName("rgb.tif")[0].renderer()) is QgsMultiBandColorRenderer


def test_image_correction_is_interpolated_unless_it_shows_classes(tmp_path):
    layer = dot_image(tmp_path / "dot.tif")
    enhance_renderer.apply(layer, enhance_renderer.EnhanceSettings(bands=(1,)))
    area = QgsRectangle(40.5, 39.5, 60.5, 59.5)
    lagrange.set_method(lagrange.NEAREST)
    nearest = draw(layer, area)
    lagrange.set_method(lagrange.LAGRANGE4)
    assert layer.renderer().zoom(area, 200, 200) is not None
    smooth = draw(layer, area)
    assert not np.array_equal(smooth, nearest)
    for dx, dy in OFFSETS[:3]:
        ox, oy = dot_offset(layer, dx, dy)
        assert abs(ox) <= 0.6 and abs(oy) <= 0.6
    classes = enhance_renderer.EnhanceSettings(bands=(1,), color={"scale": "turbo", "classes": {
        "kind": "ranges", "classes": [{"value": 0, "color": [0, 0, 255]}, {"value": 100, "color": [255, 255, 0]}]}})
    enhance_renderer.apply(layer, classes)
    assert layer.renderer().zoom(area, 200, 200) is None


def test_when_it_interpolates(tmp_path):
    layer = tif(tmp_path / "g.tif", np.zeros((10, 20), np.uint8), origin=(500, 300), pixel=3.0)
    p = layer.dataProvider()
    lagrange.set_method(lagrange.LAGRANGE4)
    assert lagrange.zoomed(p, QgsRectangle(500, 270, 560, 300), 20, 10) is None  # 1:1
    assert lagrange.THRESHOLD == 1.5
    assert lagrange.zoomed(p, QgsRectangle(500, 270, 560, 300), 29, 15) is None  # ×1.45: under THRESHOLD
    assert lagrange.zoomed(p, QgsRectangle(500, 270, 560, 300), 30, 15) is not None  # ×1.5
    lagrange.set_threshold(4)  # (rasterSpeed.zoomInFrom)
    assert lagrange.zoomed(p, QgsRectangle(500, 270, 560, 300), 60, 30) is None  # ×3
    assert lagrange.zoomed(p, QgsRectangle(500, 270, 560, 300), 80, 40) is not None  # ×4
    assert "（4 倍から）" in lagrange.shown()
    z = lagrange.zoomed(p, QgsRectangle(510.4, 280.1, 530.4, 290.1), 40, 20)  # ×6
    assert z is not None
    # The image's own pixels: a window on its grid, the 4 点 around each map pixel (and no more than the image).
    assert z.extent.xMinimum() == 500 + 3 * z.x.first and z.extent.yMaximum() == 300 - 3 * z.y.first
    assert (z.width, z.height) == (z.x.count, z.y.count) and z.extent.width() == 3 * z.width
    assert z.x.first == 2 and z.x.last == 11  # (centres from 3.05 to 9.55)
    assert lagrange.zoomed(p, QgsRectangle(900, 280, 920, 290), 40, 20) is None  # off the image
    assert lagrange.zoomed(p, QgsRectangle(510.4, 280.1, 530.4, 290.1), 40, 20, lagrange.NEAREST) is None
    assert lagrange.zoomed(None, QgsRectangle(510.4, 280.1, 530.4, 290.1), 40, 20) is None


def test_the_choice_in_the_dialog_stays_in_the_profile(tmp_path):
    project = QgsProject.instance()
    layer = tif(tmp_path / "rgb.tif", np.random.default_rng(4).integers(0, 256, (3, 30, 40)))
    project.addMapLayer(layer)
    iface = FakeIface()
    fast_draw.set_on(False)  # (拡大時の補間 alone: QGIS colours)
    plugin = small_plugin(iface, Rendering)
    plugin.initGui()
    assert type(layer.renderer()) is ZoomMultiBand  # Lagrange 4 点 unless the person chose otherwise
    dialog = plugin.open_raster_speed()
    assert dialog.zoom.currentData() == lagrange.LAGRANGE4
    assert "最近傍（画素のまま）" in dialog.set_zoom(lagrange.NEAREST)
    assert lagrange.method() == lagrange.NEAREST and type(layer.renderer()) is QgsMultiBandColorRenderer
    from mikage.qgis_io import raster_speed

    assert "拡大時の補間 最近傍" in raster_speed.summary()
    assert "Lagrange 6 点" in dialog.set_zoom(lagrange.LAGRANGE6)
    assert type(layer.renderer()) is ZoomMultiBand
    plugin.unload()
    assert type(layer.renderer()) is QgsMultiBandColorRenderer  # unloaded: QGIS's own again
    # Kept for the next start.
    lagrange.forget()
    plugin = small_plugin(iface, Rendering)
    plugin.initGui()
    assert lagrange.method() == lagrange.LAGRANGE6 and type(layer.renderer()) is ZoomMultiBand
    assert plugin.open_raster_speed().zoom.currentData() == lagrange.LAGRANGE6
    plugin.unload()
