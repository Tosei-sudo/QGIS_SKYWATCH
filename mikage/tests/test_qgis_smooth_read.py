"""
縮小・拡大した画像をなめらかに描く (qgis_io/smooth_read.py, `rasterSpeed.smooth`; tsudo 2026-12-22, 案 A): at 等倍 and at a
pyramid level's own scale the very pixels QGIS shows, between them each map pixel made of every image pixel it covers,
where it lies; no data, transparent pixels and NaN never mixed in and hidden as before; 画像補正, floating-point images and
images in another CRS too; what may not be mixed as before; the files opened let go of in time.
"""
import os

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsContrastEnhancement, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsMapRendererParallelJob,
    QgsMapSettings, QgsMultiBandColorRenderer, QgsPointXY, QgsProject, QgsRasterBlockFeedback, QgsRasterDataProvider, QgsRasterLayer, QgsRasterRange,
    QgsRectangle, QgsSingleBandGrayRenderer,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402

from mikage.core.enhance import Pipeline  # noqa: E402
from mikage.qgis_io import enhance_renderer as er  # noqa: E402
from mikage.qgis_io import fast_draw, lagrange, smooth_read, warp_draw  # noqa: E402

W, H = 400, 300
CE = QgsContrastEnhancement.ContrastEnhancementAlgorithm
TYPES = {"uint8": gdal.GDT_Byte, "uint16": gdal.GDT_UInt16, "int16": gdal.GDT_Int16, "float32": gdal.GDT_Float32}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(smooth_read, "ON", True)  # (conftest turns it off in every other test)
    smooth_read.set_personal(True)
    fast_draw.set_on(True)
    monkeypatch.setattr(fast_draw, "_told", set())
    yield
    assert not fast_draw._told  # (nothing went wrong and was drawn as before)
    QgsProject.instance().clear()
    warp_draw.forget()


def noise(bands=3, dtype="uint16", top=4000):
    values = np.random.default_rng(1).integers(0, 255 if dtype == "uint8" else top, (bands, H, W))
    return values.astype(dtype)


def image(path, values, levels=(2, 4), no_data=None, alpha=False, epsg=32654) -> str:
    """`values` (bands, rows, columns) in UTM 54N, a pixel a metre; the last band the alpha band with `alpha`."""
    values = np.asarray(values)
    count, h, w = values.shape
    ds = gdal.GetDriverByName("GTiff").Create(str(path), w, h, count, TYPES[values.dtype.name],
                                              ["TILED=YES", "BLOCKXSIZE=64", "BLOCKYSIZE=64"] + (["ALPHA=YES"] if alpha else []))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((380000, 1, 0, 3950000, 0, -1))
    for b in range(count):
        band = ds.GetRasterBand(b + 1)
        if no_data is not None:
            band.SetNoDataValue(no_data)
        band.WriteArray(values[b])
    if levels:
        ds.BuildOverviews("AVERAGE", list(levels))
    ds = None
    return str(path)


def stretch(provider, band, low, high, how=CE.StretchToMinimumMaximum):
    ce = QgsContrastEnhancement(provider.dataType(band))
    ce.setMinimumValue(low)
    ce.setMaximumValue(high)
    ce.setContrastEnhancementAlgorithm(how)
    return ce


def layer_of(path, low=0, high=4000, alpha=0, add=False) -> QgsRasterLayer:
    """Drawn by QGIS's gray or colour renderer, MIKAGE's in its place."""
    layer = QgsRasterLayer(str(path), "image")
    assert layer.isValid()
    p = layer.dataProvider()
    if p.bandCount() >= 3:
        r = QgsMultiBandColorRenderer(p, 1, 2, 3)
        r.setRedContrastEnhancement(stretch(p, 1, low, high))
        r.setGreenContrastEnhancement(stretch(p, 2, low, high))
        r.setBlueContrastEnhancement(stretch(p, 3, low, high))
    else:
        r = QgsSingleBandGrayRenderer(p, 1)
        r.setContrastEnhancement(stretch(p, 1, low, high))
    if alpha:
        r.setAlphaBand(alpha)
    layer.setRenderer(r)
    if add:
        QgsProject.instance().addMapLayer(layer)
    assert fast_draw.place(layer) and layer.renderer().COLOURS
    return layer


def at(left, top, d, width, height, dy=None) -> QgsRectangle:
    """The map from the image's pixel (left, top) on, a map pixel `d` of the image's."""
    x, y = 380000 + left, 3950000 - top
    return QgsRectangle(x, y - height * (dy or d), x + width * d, y)


def argb(renderer, extent, width, height, feedback=None) -> np.ndarray:
    """What the renderer gives (0xAARRGGBB), as QGIS premultiplies it."""
    block = renderer.block(0, extent, width, height, feedback)
    assert block is not None and block.width() == width and block.height() == height
    return np.frombuffer(bytes(block.data()), dtype=np.uint32).reshape(height, width)


def qgis_argb(layer, extent, width, height) -> np.ndarray:
    """The same by QGIS's own renderer (for what MIKAGE colours too: its own pixels are QGIS's)."""
    renderer = layer.renderer()
    base = QgsMultiBandColorRenderer if isinstance(renderer, QgsMultiBandColorRenderer) else QgsSingleBandGrayRenderer
    block = base.block(renderer, 0, extent, width, height, None)
    return np.frombuffer(bytes(block.data()), dtype=np.uint32).reshape(height, width)


def gray(pixels) -> np.ndarray:
    return (pixels & 0xFF).astype(int)


def shown(pixels) -> np.ndarray:
    return pixels >> 24 > 0


# ---- as they are ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("dtype", ["uint8", "uint16", "int16", "float32"])
@pytest.mark.parametrize("d", [1, 2, 4])
def test_at_a_level_own_scale_the_pixels_are_the_ones_qgis_shows(tmp_path, dtype, d):
    values = noise(3, dtype)
    values[:, 40:60, 80:140] = 7  # (no data, in one corner of it in one band only)
    values[1:, 40:44, 80:90] = 90
    layer = layer_of(image(tmp_path / "a.tif", values, no_data=7), 100, 200 if dtype == "uint8" else 3500)
    file = gdal.Open(layer.source())
    level = file.GetRasterBand(1) if d == 1 else file.GetRasterBand(1).GetOverview(d // 2 - 1)
    pixels = level.ReadAsArray()
    # In the middle, and over every edge of the image.
    for left, top, w, h in ((30, 20, 60, 50), (-20, -10, 130, 90), (-3, 0, W // d + 9, H // d + 9), (30.3, 20.4, 60, 50)):
        extent = at(left * d, top * d, d, w, h)
        made = smooth_read.read(layer.dataProvider(), [1, 2, 3], extent, w, h)
        assert made is not None and made.bands[1].dtype == dtype
        assert d == 1 or made.hidden is None or left < 0 or dtype == "float32" or made.hidden.sum() < w * h / 2
        x, y = max(0, -int(left)), max(0, -int(top))
        across, down = min(w, W // d - int(left)) - x, min(h, H // d - int(top)) - y
        there = pixels[int(top) + y:int(top) + y + down, int(left) + x:int(left) + x + across]
        assert np.array_equal(made.bands[1][y:y + down, x:x + across], there)
        # (Off the levels' grid QGIS's provider chooses some a pixel aside.)
        if d == 1 or left == int(left):
            assert np.array_equal(argb(layer.renderer(), extent, w, h), qgis_argb(layer, extent, w, h))


@pytest.mark.parametrize("how", [CE.StretchToMinimumMaximum, CE.StretchAndClipToMinimumMaximum])
@pytest.mark.parametrize("white_to_black", [False, True])
def test_a_floating_point_image_is_coloured_as_qgis_does(tmp_path, how, white_to_black):
    """(SAR in dB: its table of every value there is none, MIKAGE draws it only so.)"""
    values = np.random.default_rng(2).normal(-12, 6, (1, H, W)).astype(np.float32)
    values[0, 50:70, 50:90] = np.nan
    values[0, 100:120, 50:90] = -9999
    layer = layer_of(image(tmp_path / "db.tif", values, no_data=-9999))
    r = layer.renderer()
    r.setContrastEnhancement(stretch(layer.dataProvider(), 1, -25.5, 3.25, how))
    if white_to_black:
        r.setGradient(QgsSingleBandGrayRenderer.Gradient.WhiteToBlack)
    r.setOpacity(0.7)
    extent = at(20.4, 30.2, 1, 200, 150)
    assert np.array_equal(argb(r, extent, 200, 150), qgis_argb(layer, extent, 200, 150))
    # Turned off by the person: QGIS's renderer draws it again.
    smooth_read.set_personal(False)
    assert not fast_draw.place(layer) or not layer.renderer().COLOURS
    smooth_read.set_personal(True)
    assert fast_draw.place(layer) and layer.renderer().COLOURS


# ---- made of all they cover --------------------------------------------------------------------------------------

def test_zoomed_out_every_pixel_counts(tmp_path):
    """Lines a pixel wide (every other one bright): one image pixel each gives lines and gaps, all of them a gray."""
    lines = np.zeros((1, H, W), dtype=np.uint16)
    lines[0, :, ::2] = 2000
    layer = layer_of(image(tmp_path / "lines.tif", lines, levels=()), 0, 2550)
    extent = at(20, 20, 2.6, 100, 80)
    assert set(np.unique(gray(qgis_argb(layer, extent, 100, 80)))) == {0, 200}
    ours = gray(argb(layer.renderer(), extent, 100, 80))
    assert ours.min() > 75 and ours.max() < 125
    smooth_read.set_personal(False)
    assert set(np.unique(gray(argb(layer.renderer(), extent, 100, 80)))) == {0, 200}


@pytest.mark.parametrize("dtype", ["uint16", "float32"])
@pytest.mark.parametrize("d, dy", [(1.3, None), (2.7, None), (0.8, None), (1.45, 1.6)])
@pytest.mark.parametrize("left, top", [(35.4, 21.7), (-30.3, -20.9), (201.2, 150.6)])
def test_nothing_is_moved(tmp_path, monkeypatch, dtype, d, dy, left, top):
    """An even slope: each map pixel has the image's value at its centre (at the edges, the pixel's under it)."""
    monkeypatch.setattr(lagrange, "_method", lagrange.LAGRANGE4)
    y, x = np.mgrid[0:H, 0:W]
    values = (10 * x + 20 * y).astype(dtype)[None]
    layer = layer_of(image(tmp_path / "slope.tif", values, levels=()))
    w, h = 150, 110
    made = smooth_read.read(layer.dataProvider(), [1], at(left, top, d, w, h, dy), w, h)
    cx, cy = left + (np.arange(w) + 0.5) * d, top + (np.arange(h) + 0.5) * (dy or d)
    on = ((cy >= 0) & (cy < H))[:, None] & ((cx >= 0) & (cx < W))[None]
    assert np.array_equal(on, np.ones((h, w), bool) if made.hidden is None else ~made.hidden)
    wrong = np.abs(made.bands[1] - (10 * (cx - 0.5)[None] + 20 * (cy - 0.5)[:, None]))
    inner = ((cy > 3 * (dy or d)) & (cy < H - 3 * (dy or d)))[:, None] & ((cx > 3 * d) & (cx < W - 3 * d))[None]
    assert wrong[on & inner].max() <= 1.6  # (a sixth of the slope from a pixel to the next)
    assert wrong[on].max() <= 16  # (at the edges: half a pixel each way)


def test_no_data_transparent_pixels_and_nan_are_never_mixed_in(tmp_path):
    base = np.full((1, H, W), 1000, dtype=np.uint16)
    holes = np.random.default_rng(3).random((H, W)) < 0.1
    holes[100:180, 100:200] = True
    # The band's no-data value.
    values = base.copy()
    values[0][holes] = 65535
    layers = [layer_of(image(tmp_path / "nodata.tif", values, levels=(), no_data=65535), 0, 2550)]
    # A transparent pixel has any value.
    values = np.concatenate([base] * 3 + [np.where(holes, 0, 65535)[None].astype(np.uint16)])
    values[:3, holes] = 60000
    layers.append(layer_of(image(tmp_path / "alpha.tif", values, levels=(), alpha=True), 0, 2550, alpha=4))
    # Not a number.
    values = base.astype(np.float32)
    values[0][holes] = np.nan
    layers.append(layer_of(image(tmp_path / "nan.tif", values, levels=()), 0, 2550))
    for layer in layers:
        for d in (1.5, 2.5):
            ours = argb(layer.renderer(), at(3.2, 6.1, d, 100, 90), 100, 90)
            # Hidden: the map pixels whose centre is on one.
            rows, columns = np.floor(6.1 + (np.arange(90) + 0.5) * d), np.floor(3.2 + (np.arange(100) + 0.5) * d)
            assert np.array_equal(shown(ours), ~holes[rows.astype(int)][:, columns.astype(int)])
            assert set(np.unique(gray(ours)[shown(ours)])) == {100}


def test_a_drawing_in_parts_has_no_seams(tmp_path):
    """(QGIS asks for a map wider than 2000 pixels in pieces, strips.py in strips.)"""
    smooth = np.cumsum(np.random.default_rng(4).integers(-9, 10, (1, H, W)), axis=2) + 1000
    layer = layer_of(image(tmp_path / "a.tif", smooth.astype(np.uint16)), 0, 2550)
    for d in (1, 1.37, 2, 2.9):
        w, h = 120, 96
        whole = argb(layer.renderer(), at(11.3, 7.9, d, w, h), w, h)
        for x0, x1, y0, y1 in ((0, 70, 0, h), (70, w, 0, h), (0, w, 0, 33), (0, w, 33, h)):
            part = argb(layer.renderer(), at(11.3 + x0 * d, 7.9 + y0 * d, d, x1 - x0, y1 - y0), x1 - x0, y1 - y0)
            assert np.abs(gray(part) - gray(whole[y0:y1, x0:x1])).max() <= 1


def test_the_whole_image_and_its_threads_parts(tmp_path, monkeypatch):
    """Sizes and scales at which a thread's part starts and ends half a pixel over."""
    monkeypatch.setattr(smooth_read.math, "cuts", lambda rows, columns, parts: [0, rows // 2, rows])
    monkeypatch.setattr(lagrange, "_method", lagrange.LAGRANGE4)
    layer = layer_of(image(tmp_path / "a.tif", np.full((1, H, W), 1000, dtype=np.uint16), levels=()))
    for h in range(90, 300, 7):
        made = smooth_read.read(layer.dataProvider(), [1], layer.extent(), 200, h)
        assert made is not None and made.hidden is None and (made.bands[1] == 1000).all()
    # Zoomed in, a map one pixel high or wide.
    for w, h in ((1, 90), (90, 1), (1, 1)):
        made = smooth_read.read(layer.dataProvider(), [1], at(20, 30, 0.4, w, h), w, h)
        assert made is not None and (made.bands[1] == 1000).all()


def test_the_whole_map_is_asked_for_its_level(tmp_path, monkeypatch):
    """A part of a large drawing is read from the level the whole would be: no change of sharpness at a seam."""
    layer = layer_of(image(tmp_path / "a.tif", noise()), add=True)
    asked = []
    level = smooth_read.math.level
    monkeypatch.setattr(smooth_read.math, "level", lambda f, d, pixels, at: asked.append(pixels) or level(f, d, pixels, at))
    s = QgsMapSettings()
    s.setLayers([layer])
    s.setDestinationCrs(layer.crs())
    s.setOutputSize(QSize(2400, 300))
    s.setExtent(at(0, 0, 1.5, 2400, 300))
    job = QgsMapRendererParallelJob(s)
    job.start()
    job.waitForFinished()
    assert asked and all(p >= 0.99 * 2400 * 300 for p in asked)


def test_a_drawing_called_off_ends_empty(tmp_path):
    layer = layer_of(image(tmp_path / "a.tif", noise()))
    feedback = QgsRasterBlockFeedback()
    feedback.cancel()
    made = smooth_read.read(layer.dataProvider(), [1, 2, 3], at(0, 0, 1.5, 50, 40), 50, 40, feedback)
    assert made is not None and made.bands[2].shape == (40, 50) and not made.bands[2].any()
    argb(layer.renderer(), at(0, 0, 1.5, 50, 40), 50, 40, feedback)


# ---- as before --------------------------------------------------------------------------------------------------

def test_what_may_not_be_mixed_is_read_as_before(tmp_path, monkeypatch):
    path = image(tmp_path / "a.tif", noise())
    layer = layer_of(path)
    p = layer.dataProvider()
    zoomed_out, zoomed_in = at(5, 5, 1.5, 50, 40), at(5, 5, 0.8, 50, 40)
    assert smooth_read.read(p, [1], zoomed_out, 50, 40) is not None
    # Zoomed in, 最近傍 chosen for 拡大時の補間 (as in every test): the pixels' squares.
    assert lagrange.method() == lagrange.NEAREST and smooth_read.read(p, [1], zoomed_in, 50, 40) is None
    monkeypatch.setattr(lagrange, "_method", lagrange.LAGRANGE4)
    assert smooth_read.read(p, [1], zoomed_in, 50, 40) is not None
    # Off the image, and an empty one.
    assert smooth_read.read(p, [1], at(5000, 5, 1.5, 50, 40), 50, 40) is None
    assert smooth_read.read(p, [1], QgsRectangle(), 50, 40) is None
    # A resampling of the person's own.
    p.enableProviderResampling(True)
    p.setZoomedOutResamplingMethod(QgsRasterDataProvider.ResamplingMethod.Bilinear)
    assert smooth_read.read(p, [1], zoomed_out, 50, 40) is None
    p.setZoomedOutResamplingMethod(QgsRasterDataProvider.ResamplingMethod.Nearest)
    # Ranges of no data of the person's.
    p.setUserNoDataValue(1, [QgsRasterRange(5, 9)])
    assert smooth_read.read(p, [1], zoomed_out, 50, 40) is None
    assert np.array_equal(argb(layer.renderer(), zoomed_out, 50, 40), qgis_argb(layer, zoomed_out, 50, 40))
    # A scaled band (QGIS shows other values than the file's), 32 bits.
    ds = gdal.Open(path, gdal.GA_Update)
    ds.GetRasterBand(1).SetScale(0.1)
    ds = None
    scaled = QgsRasterLayer(path, "scaled")
    assert smooth_read.read(scaled.dataProvider(), [1], zoomed_out, 50, 40) is None
    assert smooth_read.read(scaled.dataProvider(), [2], zoomed_out, 50, 40) is not None
    # Zoomed far out without a pyramid.
    bare = layer_of(image(tmp_path / "bare.tif", noise(), levels=()))
    assert smooth_read.read(bare.dataProvider(), [1], at(0, 0, 3, 50, 40), 50, 40) is not None
    assert smooth_read.read(bare.dataProvider(), [1], at(0, 0, 4, 50, 40), 50, 40) is None


def test_an_image_qgis_warps_by_itself_is_read_as_before(tmp_path):
    """(Ground control points: QGIS shows its own warp of the file, not the file's pixels.)"""
    path = image(tmp_path / "gcp.tif", noise(1), levels=())
    ds = gdal.Open(path, gdal.GA_Update)
    ds.SetGeoTransform((0, 1, 0, 0, 0, 1))
    corners = [gdal.GCP(380000 + x, 3950000 - y + x / 5, 0, x, y) for x in (0, W) for y in (0, H)]
    ds.SetGCPs(corners, ds.GetProjection())
    ds = None
    layer = QgsRasterLayer(path, "gcp")
    p = layer.dataProvider()
    assert p.isValid() and smooth_read.read(p, [1], p.extent(), 80, 60) is None


def test_the_qgis_colours_stay_qgis_own(tmp_path):
    """速い描画 turned off: QGIS colours, from the pixels it reads."""
    layer = layer_of(image(tmp_path / "a.tif", noise()))
    fast_draw.set_on(False)
    fast_draw.place(layer)
    extent = at(5, 5, 1.5, 50, 40)
    assert np.array_equal(argb(layer.renderer(), extent, 50, 40), qgis_argb(layer, extent, 50, 40))


# ---- 画像補正 ------------------------------------------------------------------------------------------------------

def test_image_correction_is_made_of_all_the_pixels_too(tmp_path):
    checks = ((np.indices((H, W)).sum(axis=0) % 2) * 200).astype(np.uint8)[None]
    checks[0, 100:140, 100:160] = 255  # (no data below)
    layer = QgsRasterLayer(image(tmp_path / "checks.tif", checks, levels=()), "checks")
    er.apply(layer, er.EnhanceSettings(bands=(1,), no_data=(255,)))
    extent = at(20.5, 10.5, 2.5, 90, 80)
    ours = argb(layer.renderer(), extent, 90, 80)
    smooth_read.set_personal(False)
    before = argb(layer.renderer(), extent, 90, 80)
    smooth_read.set_personal(True)
    assert np.array_equal(shown(ours), shown(before)) and 0 < (~shown(ours)).sum() < 1000
    dark, bright = np.unique(gray(before)[shown(before)])
    assert dark < gray(ours)[shown(ours)].min() and gray(ours)[shown(ours)].max() < bright
    # 等倍: the same pixels as before. A sharpen (its neighbours are read around the map): where it was.
    for correction in (Pipeline(), Pipeline().add("sharpen", {"amount": 1.5, "radius": 1.2})):
        er.apply(layer, er.EnhanceSettings(bands=(1,), pipeline=correction.to_json(), no_data=(255,)))
        same = argb(layer.renderer(), at(20.2, 10.2, 1, 90, 80), 90, 80)
        smooth_read.set_personal(False)
        assert np.array_equal(same, argb(layer.renderer(), at(20.2, 10.2, 1, 90, 80), 90, 80))
        smooth_read.set_personal(True)
    assert layer.renderer().smooth(extent, 90, 80) is not None
    layer.renderer().settings = er.EnhanceSettings(bands=(1,), color={"scale": "turbo", "classes": {
        "kind": "exact", "classes": [{"value": 200, "color": "#ff0000", "label": "a"}]}})
    assert layer.renderer().smooth(extent, 90, 80) is None  # (colours of classes are not mixed)


# ---- in another CRS ---------------------------------------------------------------------------------------------

def drawn(layer, crs="EPSG:3857", width=150, height=120) -> tuple:
    """(the pixels of a map of the whole image in another CRS, how many image pixels each one's centre is on the image)."""
    other, project = QgsCoordinateReferenceSystem(crs), QgsProject.instance()
    box = QgsCoordinateTransform(layer.crs(), other, project).transformBoundingBox(layer.extent())
    box.scale(1.1)
    renderer = layer.renderer().clone()
    renderer.setInput(layer.dataProvider())
    projector = layer.pipe().projector().clone()
    projector.setInput(renderer)
    projector.setCrs(layer.crs(), other, project.transformContext())
    block = projector.block(1, box, width, height, None)
    pixels = np.frombuffer(bytes(block.data()), dtype=np.uint32).reshape(height, width)
    back, whole = QgsCoordinateTransform(other, layer.crs(), project), layer.extent()
    on = np.empty((height, width))
    for row in range(height):
        for column in range(width):
            p = back.transform(QgsPointXY(box.xMinimum() + (column + 0.5) * box.width() / width,
                                          box.yMaximum() - (row + 0.5) * box.height() / height))
            on[row, column] = min(p.x() - whole.xMinimum(), whole.xMaximum() - p.x(), p.y() - whole.yMinimum(),
                                  whole.yMaximum() - p.y())
    return pixels, on


def test_an_image_in_another_crs_is_made_of_all_its_pixels(tmp_path, monkeypatch):
    monkeypatch.setattr(warp_draw, "ON", True)
    checks = np.repeat(((np.indices((H, W)).sum(axis=0) % 2) * 200 + 20).astype(np.uint8)[None], 3, axis=0)
    layer = layer_of(image(tmp_path / "checks.tif", checks, levels=()), 0, 255, add=True)
    assert warp_draw.install(layer)
    ours, on = drawn(layer)
    assert [k[3] for k in warp_draw._warps] == [warp_draw.HOW]
    warp_draw.forget()
    smooth_read.set_personal(False)
    before, _on = drawn(layer)
    assert [k[3] for k in warp_draw._warps] == ["near"]
    # The image's outline (to its pixel), no black of the turned image's corners mixed in; grays instead of the
    # pixels' two.
    assert shown(ours)[on > 1].all() and not shown(ours)[on < -1].any() and shown(ours).sum() > 8000
    assert set(np.unique(gray(before)[shown(before)])) == {20, 220}
    inside = gray(ours)[on > 4]
    assert gray(ours)[shown(ours)].min() >= 20
    assert np.percentile(inside, 2) > 70 and np.percentile(inside, 98) < 170
    # Let go of while it is drawn (the layer reads another file now): the drawing ends from what QGIS holds open.
    path = next(iter(warp_draw._warps.values())).path
    reader = QgsRasterLayer(path, "held")
    warp_draw.forget()
    assert smooth_read.read(reader.dataProvider(), [1], reader.extent(), 90, 70) is None and not fast_draw._told
    # What must not be mixed: nearest.
    smooth_read.set_personal(True)
    warp_draw.forget()
    layer.dataProvider().setUserNoDataValue(1, [QgsRasterRange(1, 2)])
    drawn(layer)
    assert [k[3] for k in warp_draw._warps] == ["near"]


# ---- the files opened --------------------------------------------------------------------------------------------

def held(path) -> int:
    """How many datasets of the file are kept for the drawings to come."""
    return sum(len(free) for (file, _options), free in smooth_read._free.items() if file == os.path.abspath(path))


def test_the_files_are_let_go_of_in_time(tmp_path):
    project = QgsProject.instance()
    keeper = smooth_read.SmoothRead()
    keeper.start()
    first, second = image(tmp_path / "a.tif", noise(), levels=()), image(tmp_path / "b.tif", noise())
    layer = layer_of(first, add=True)
    twin = layer_of(first, add=True)
    read = lambda of: smooth_read.read(of.dataProvider(), [1], at(5, 5, 1.5, 50, 40), 50, 40)  # noqa: E731
    assert read(layer) is not None and read(layer) is not None and held(first) == 1  # (one, used again)
    # Unused for a while.
    assert smooth_read.trim() == 0 and smooth_read.trim(0) == 1 and held(first) == 0
    # A layer goes: kept while another reads the file.
    read(layer)
    project.removeMapLayer(twin.id())
    assert held(first) == 1
    # The layer reads another file (a copy on this PC, a COG): the old one's closed.
    layer.setDataSource(second, "image", "gdal", QgsRasterDataProvider.ProviderOptions())
    assert held(first) == 0
    read(layer)
    assert held(second) == 1
    # Its pyramid is about to be replaced (overview_repair), or was: read again.
    keeper.let_go([layer.id(), "gone"])
    assert held(second) == 0
    read(layer)
    layer.dataProvider().reloadData()
    assert held(second) == 0
    # Let go of while a drawing uses it: closed once it is done.
    key = smooth_read.key_of(layer.dataProvider())
    taken = smooth_read._take(key)
    smooth_read.forget(second)
    smooth_read._give(taken)
    assert held(second) == 0
    read(layer)
    project.removeMapLayer(layer.id())
    assert held(second) == 0
    keeper.stop()
    keeper.deleteLater()


def test_a_pyramid_made_later_is_used(tmp_path):
    keeper = smooth_read.SmoothRead()
    keeper.start()
    path = image(tmp_path / "a.tif", noise(), levels=())
    layer = layer_of(path, add=True)
    far = at(0, 0, 4, 90, 70)
    assert smooth_read.read(layer.dataProvider(), [1], far, 90, 70) is None
    ds = gdal.Open(path)
    ds.BuildOverviews("AVERAGE", [2, 4])
    ds = None
    layer.dataProvider().reloadData()
    made = smooth_read.read(layer.dataProvider(), [1], far, 90, 70)
    ds = gdal.Open(path)
    assert made is not None and np.array_equal(made.bands[1], ds.GetRasterBand(1).GetOverview(1).ReadAsArray()[:70, :90])
    keeper.stop()
    keeper.deleteLater()
