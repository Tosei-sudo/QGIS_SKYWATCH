"""
座標系の違う画像の置き直し (qgis_io/warp_draw.py, `rasterSpeed.gdalWarp`): an image drawn in a map of another CRS is read
warped by GDAL into the map's CRS — placed where QGIS's projector puts it (GCP, RPC, a geotransform in another
projection, the map turned), transparent off the image, the layer's colours, 画像補正's range — and what it cannot draw is
left to QGIS's projector; the project's layers drawn so (added later, read from another file), their warped images let go
of.
"""
import os

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsContrastEnhancement, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsDataProvider, QgsHillshadeRenderer, QgsMapRendererSequentialJob,
    QgsMapSettings, QgsMultiBandColorRenderer, QgsProject, QgsRasterLayer, QgsRasterProjector, QgsRectangle, QgsSingleBandGrayRenderer,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage  # noqa: E402

from mikage.core.enhance import Pipeline  # noqa: E402
from mikage.qgis_io import enhance_renderer as er  # noqa: E402
from mikage.qgis_io import fast_draw, warp_draw  # noqa: E402

UTM = QgsCoordinateReferenceSystem("EPSG:32654")
WEB = QgsCoordinateReferenceSystem("EPSG:3857")
W, H = 200, 150
BRIGHT = 3000


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(warp_draw, "ON", True)
    fast_draw.set_on(True)
    yield
    QgsProject.instance().clear()
    warp_draw.forget()


def pattern(ds, bands=1):
    """A grid of lines and one bright square (where the image is placed is seen by the square's centre)."""
    a = np.full((H, W), 200, np.uint16)
    a[::10, :] = 1000
    a[:, ::10] = 1000
    a[70:80, 95:105] = BRIGHT
    for b in range(1, bands + 1):
        ds.GetRasterBand(b).WriteArray(a)


def gcp_image(path) -> str:
    """Placed by 25 GCPs in WGS 84 (bent: not a geotransform), as SAR in slant range."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), W, H, 1, gdal.GDT_UInt16)
    pattern(ds)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    gcps = [gdal.GCP(139.70 + i * 1e-4 + j * 3e-5, 35.70 - j * 1e-4 + i * 2e-5 + i * j * 1e-8, 0, i, j)
            for j in range(0, H + 1, 50) for i in range(0, W + 1, 50)]
    ds.SetGCPs(gcps, srs.ExportToWkt())
    ds = None
    return str(path)


def rpc_image(path) -> str:
    """Placed by an RPC model (a plain one: rows south, columns east, turned a little by the height)."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), W, H, 1, gdal.GDT_UInt16)
    pattern(ds)
    zeros = ["0"] * 20

    def coefficients(**at):
        c = list(zeros)
        for i, v in at.items():
            c[int(i[1:])] = str(v)
        return " ".join(c)

    ds.SetMetadata({
        "LINE_OFF": str(H / 2), "SAMP_OFF": str(W / 2), "LAT_OFF": "35.7", "LONG_OFF": "139.7", "HEIGHT_OFF": "50",
        "LINE_SCALE": str(H / 2), "SAMP_SCALE": str(W / 2), "LAT_SCALE": "0.0075", "LONG_SCALE": "0.01",
        "HEIGHT_SCALE": "100",
        "LINE_NUM_COEFF": coefficients(c2=-1, c3=0.05), "LINE_DEN_COEFF": coefficients(c0=1),
        "SAMP_NUM_COEFF": coefficients(c1=1, c2=0.1), "SAMP_DEN_COEFF": coefficients(c0=1),
    }, "RPC")
    ds = None
    return str(path)


def utm_image(path, bands=3) -> str:
    """A geotransform in UTM 54N (drawn in Web Mercator)."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), W, H, bands, gdal.GDT_UInt16)
    pattern(ds, bands)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((380000, 10, 0, 3950000, 0, -10))
    ds = None
    return str(path)


def layer_of(path) -> QgsRasterLayer:
    """The image's layer, its values stretched from 0 to the square's (the square alone white)."""
    layer = QgsRasterLayer(path, os.path.basename(path))
    assert layer.isValid()
    renderer = layer.renderer()
    for band, set_enhancement in (("redBand", "setRedContrastEnhancement"), ("greenBand", "setGreenContrastEnhancement"),
                                  ("blueBand", "setBlueContrastEnhancement"), ("grayBand", "setContrastEnhancement")):
        if hasattr(renderer, set_enhancement):
            ce = QgsContrastEnhancement(layer.dataProvider().dataType(getattr(renderer, band)()))
            ce.setContrastEnhancementAlgorithm(QgsContrastEnhancement.ContrastEnhancementAlgorithm.StretchToMinimumMaximum)
            ce.setMinimumValue(0)
            ce.setMaximumValue(BRIGHT)
            getattr(renderer, set_enhancement)(ce)
    QgsProject.instance().addMapLayer(layer)
    fast_draw.place(layer)
    return layer


def settings(layer, crs, size=(400, 300), rotation=0.0) -> QgsMapSettings:
    """A map around the image (a tenth more each way)."""
    extent = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance()).transformBoundingBox(layer.extent())
    extent.grow(extent.width() * 0.1)
    s = QgsMapSettings()
    s.setLayers([layer])
    s.setOutputSize(QSize(*size))
    s.setDestinationCrs(crs)
    s.setExtent(extent)
    s.setRotation(rotation)
    s.setBackgroundColor(QColor(0, 0, 0, 0))
    return s


def draw(layer, crs, size=(400, 300), rotation=0.0) -> np.ndarray:
    """The map (premultiplied ARGB, H × W uint32) around the image, transparent where nothing is drawn."""
    s = settings(layer, crs, size, rotation)
    job = QgsMapRendererSequentialJob(s)
    job.start()
    job.waitForFinished()
    image = job.renderedImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    return np.frombuffer(bytes(bits), np.uint32).reshape(image.height(), -1)[:, :image.width()].copy()


def square(argb) -> tuple:
    """Where the bright square is drawn (its centre, in map pixels) and how big."""
    ys, xs = np.nonzero((argb & 0xFFFFFF) == 0xFFFFFF)
    assert len(xs) > 0
    return xs.mean(), ys.mean(), len(xs)


@pytest.fixture
def counted(monkeypatch):
    """How many parts of the drawings were read from GDAL's warped image."""
    calls = []
    real = warp_draw.drawn

    def drawn(*args):
        block = real(*args)
        calls.append(block is not None)
        return block

    monkeypatch.setattr(warp_draw, "drawn", drawn)
    return calls


def both(layer, crs, **kwargs):
    """The map drawn by QGIS's projector, then by MIKAGE's."""
    assert not warp_draw.installed(layer)
    qgis = draw(layer, crs, **kwargs)
    assert warp_draw.install(layer) and warp_draw.installed(layer)
    mikage = draw(layer, crs, **kwargs)
    assert warp_draw.uninstall(layer) and not warp_draw.installed(layer)
    return qgis, mikage


def placed_alike(qgis, mikage, image_pixel: float):
    """The square where QGIS puts it (within a fifth of an image pixel), as big; the image's outline alike."""
    (qx, qy, qn), (mx, my, mn) = square(qgis), square(mikage)
    assert abs(qx - mx) < image_pixel / 5 + 0.5 and abs(qy - my) < image_pixel / 5 + 0.5, ((qx, qy), (mx, my))
    assert abs(qn - mn) < 0.15 * qn
    q_on, m_on = (qgis >> 24) > 0, (mikage >> 24) > 0
    assert not m_on.all() and abs(int(q_on.sum()) - int(m_on.sum())) < 0.01 * q_on.sum()
    assert (q_on != m_on).sum() < 0.02 * q_on.sum()  # (only along the outline)


def by_gdal(layer, crs, size):
    """Each map pixel the image's pixel under its centre, by GDAL straight from the file (no rotation): (bright square,
    on the image)."""
    v = settings(layer, crs, size).visibleExtent()
    ds = gdal.Warp("/vsimem/warp-test-truth.tif", layer.source(), format="GTiff", dstSRS=crs.toWkt(), resampleAlg="near",
                   outputBounds=(v.xMinimum(), v.yMinimum(), v.xMaximum(), v.yMaximum()), width=size[0],
                   height=size[1], dstAlpha=True, errorThreshold=0)
    try:
        on = ds.GetRasterBand(ds.RasterCount).ReadAsArray() > 0
        return (ds.GetRasterBand(1).ReadAsArray() == BRIGHT) & on, on
    finally:
        ds = None
        gdal.Unlink("/vsimem/warp-test-truth.tif")


@pytest.mark.parametrize("path, crs", [(gcp_image, UTM), (utm_image, WEB)])
@pytest.mark.parametrize("size", [(400, 300), (1600, 1200)])
def test_each_map_pixel_is_the_image_pixel_under_it(tmp_path, path, crs, size):
    # GDAL's warp straight onto the map's pixels: QGIS's projector (the image's pixels placed in the layer's CRS, then
    # looked up) is as near to it as MIKAGE's (one image pixel looked up for each map pixel), zoomed in too.
    layer = layer_of(path(tmp_path / "image.tif"))
    bright, on = by_gdal(layer, crs, size)
    qgis, mikage = both(layer, crs, size=size)
    edge = outline(on)
    for drawn in (qgis, mikage):
        assert (((drawn >> 24) > 0) != on).sum() <= 1.6 * edge  # (a pixel or so off along the outline)
        assert (((drawn & 0xFFFFFF) == 0xFFFFFF) != bright).sum() <= 0.2 * bright.sum()
    # MIKAGE's outline within half a pixel of it, or as near as QGIS's.
    assert (((mikage >> 24) > 0) != on).sum() <= max(0.6 * edge, 1.1 * (((qgis >> 24) > 0) != on).sum())


def outline(on) -> int:
    """How many pixels of the area are on its outline."""
    inner = on.copy()
    inner[1:, :] &= on[:-1, :]
    inner[:-1, :] &= on[1:, :]
    inner[:, 1:] &= on[:, :-1]
    inner[:, :-1] &= on[:, 1:]
    return int((on & ~inner).sum())


@pytest.mark.parametrize("rotation", [0.0, 30.0])
@pytest.mark.parametrize("size", [(400, 300), (1200, 900)])
def test_a_gcp_image_is_placed_where_qgis_places_it(tmp_path, counted, rotation, size):
    layer = layer_of(gcp_image(tmp_path / "gcp.tif"))
    assert layer.crs().authid() == "EPSG:4326" and layer.renderer().alphaBand() == 2  # (QGIS's own warp's alpha band)
    qgis, mikage = both(layer, UTM, size=size, rotation=rotation)
    assert counted and all(counted)
    placed_alike(qgis, mikage, size[0] / 1.2 / W)
    # The image's colours (QGIS's stretch of the layer): the same values in both.
    assert set(np.unique(mikage[(mikage >> 24) > 0])) <= set(np.unique(qgis[(qgis >> 24) > 0]))


def test_an_rpc_image_is_placed_at_the_model_mean_height(tmp_path, counted):
    layer = layer_of(rpc_image(tmp_path / "rpc.tif"))
    assert layer.crs().authid() == "EPSG:4326"
    qgis, mikage = both(layer, UTM, size=(800, 600))
    assert counted and all(counted)
    placed_alike(qgis, mikage, 800 / 1.2 / W)


def test_an_image_in_another_projection_and_off_it_transparent(tmp_path, counted):
    # No alpha band in the layer's renderer: off the image made transparent by MIKAGE (the warp's alpha band).
    layer = layer_of(utm_image(tmp_path / "utm.tif"))
    assert layer.renderer().alphaBand() <= 0
    qgis, mikage = both(layer, WEB, size=(800, 600), rotation=30.0)
    assert counted and all(counted)
    placed_alike(qgis, mikage, 800 / 1.2 / W)
    assert mikage[0, 0] == 0 and mikage[-1, -1] == 0


def test_the_layer_own_crs_and_what_it_cannot_warp_are_qgis(tmp_path, counted):
    layer = layer_of(utm_image(tmp_path / "utm.tif", bands=1))
    # In the image's own CRS: QGIS's projector does nothing, nor does MIKAGE's.
    qgis, mikage = both(layer, UTM)
    assert counted == [] and np.array_equal(qgis, mikage)
    # A hillshade (made from the cells around, in the image's units): QGIS's projector.
    layer.setRenderer(QgsHillshadeRenderer(layer.dataProvider(), 1, 315, 45))
    qgis, mikage = both(layer, WEB)
    assert counted and not any(counted) and np.array_equal(qgis, mikage)
    # Turned off (the speed settings off, rasterSpeed.gdalWarp false): QGIS's.
    layer.setRenderer(QgsSingleBandGrayRenderer(layer.dataProvider(), 1))
    warp_draw.set_on(False)
    counted.clear()
    qgis, mikage = both(layer, WEB)
    assert counted == [] and np.array_equal(qgis, mikage)


def test_a_failure_draws_it_by_qgis(tmp_path, monkeypatch):
    layer = layer_of(gcp_image(tmp_path / "gcp.tif"))

    def broken(*args):
        raise RuntimeError("broken")

    monkeypatch.setattr(warp_draw, "_make", broken)
    qgis, mikage = both(layer, UTM)
    assert np.array_equal(qgis, mikage)
    # A file GDAL does not warp (said once in the log): QGIS's too.
    monkeypatch.setattr(warp_draw, "_make", lambda *args: None)
    warp_draw.forget()
    qgis, mikage = both(layer, UTM)
    assert np.array_equal(qgis, mikage)


def test_what_is_not_a_file_is_left_alone(tmp_path):
    path = utm_image(tmp_path / "utm.tif", bands=1)
    assert warp_draw.source_of(layer_of(path)) == os.path.abspath(path)
    gdal.Translate("/vsimem/warp-test.tif", path)
    try:
        in_memory = QgsRasterLayer("/vsimem/warp-test.tif", "m")
        assert in_memory.isValid() and warp_draw.source_of(in_memory) == "" and not warp_draw.install(in_memory)
    finally:
        gdal.Unlink("/vsimem/warp-test.tif")
    assert warp_draw.source_of(None) == ""


def test_the_warped_readers_are_kept_and_let_go(tmp_path):
    layer = layer_of(gcp_image(tmp_path / "gcp.tif"))
    warp_draw.install(layer)
    draw(layer, UTM, size=(150, 110))
    draw(layer, UTM, size=(150, 110))
    assert len(warp_draw._warps) == 1  # made once for the file and the map's CRS
    made = next(iter(warp_draw._warps.values()))
    assert gdal.VSIStatL(made.path) is not None and len(warp_draw._free[made.path]) >= 1
    assert warp_draw.trim(IDLE_NOW) >= 1 and warp_draw._free[made.path] == []
    draw(layer, WEB, size=(150, 110))
    assert len(warp_draw._warps) == 2
    # Zoomed in past the warp's pixels: one on the map's for each scale, the last few kept.
    for n in range(warp_draw.FINER_KEPT + 2):
        draw(layer, UTM, size=(400 + 100 * n, 300 + 75 * n))
    finer = [w for k, w in warp_draw._warps.items() if isinstance(k[3], tuple) and k[1] == "EPSG:32654"]
    assert len(finer) == warp_draw.FINER_KEPT and all(w.pixel[0] < made.pixel[0] for w in finer)
    warp_draw.forget(layer.source())
    assert warp_draw._warps == {} and gdal.VSIStatL(made.path) is None and warp_draw._finer == []


IDLE_NOW = 0.0


def test_the_project_layers_are_drawn_so(tmp_path):
    project = QgsProject.instance()
    first = layer_of(gcp_image(tmp_path / "gcp.tif"))
    controller = warp_draw.WarpDraw()
    assert controller.refresh() == 1 and warp_draw.installed(first)
    # A layer added later.
    second = layer_of(utm_image(tmp_path / "utm.tif"))
    assert warp_draw.installed(second) and controller.count() == 2
    draw(first, UTM, size=(150, 110))
    draw(second, WEB, size=(150, 110))
    assert len(warp_draw._warps) == 2
    # Read from another file (a copy, a COG, 位置ずらし's VRT): drawn so again, the old file's warp let go of.
    other = gcp_image(tmp_path / "copy.tif")
    first.setDataSource(other, first.name(), "gdal", QgsDataProvider.ProviderOptions())
    APP.processEvents()
    assert warp_draw.installed(first) and first.pipe().projector().source == os.path.abspath(other)
    assert all(key[0] != os.path.abspath(str(tmp_path / "gcp.tif")) for key in warp_draw._warps)
    # A new style keeps it.
    second.setRenderer(QgsMultiBandColorRenderer(second.dataProvider(), 1, 2, 3))
    APP.processEvents()
    assert warp_draw.installed(second)
    # A pyramid about to be replaced (overview_repair): its file let go of.
    draw(second, WEB)
    controller.let_go([second.id()])
    assert all(key[0] != second.pipe().projector().source for key in warp_draw._warps)
    # A layer removed: its file let go of.
    draw(second, WEB)
    project.removeMapLayer(second.id())
    assert warp_draw._warps == {}
    # Off: QGIS's projectors back.
    warp_draw.set_on(False)
    controller.refresh()
    assert not warp_draw.installed(first) and isinstance(first.pipe().projector(), QgsRasterProjector)
    third = layer_of(utm_image(tmp_path / "utm3.tif"))
    assert not warp_draw.installed(third)
    warp_draw.set_on(True)
    assert controller.refresh() == 2
    # Stopped: nothing of MIKAGE's called by the layers any more.
    going = first.receivers(first.willBeDeleted)
    controller.stop()
    assert controller.count() == 0 and first.receivers(first.willBeDeleted) == going - 1
    controller.deleteLater()


@pytest.mark.parametrize("chosen, how", [("lagrange4", "cubic"), ("lagrange6", "lanczos")])
def test_zoomed_in_the_image_is_interpolated_as_chosen(tmp_path, monkeypatch, chosen, how):
    from mikage.qgis_io import lagrange

    monkeypatch.setattr(lagrange, "_method", chosen)
    layer = layer_of(gcp_image(tmp_path / "gcp.tif"))
    # An image pixel about 6 map pixels (from lagrange.THRESHOLD on): GDAL's interpolation at each map pixel, where
    # the image lies (QGIS's: MIKAGE's Lagrange on the image's grid, then looked up).
    qgis, mikage = both(layer, UTM, size=(1200, 900))
    assert [k[3][2] for k in warp_draw._warps if isinstance(k[3], tuple)] == [how]
    (qx, qy, _), (mx, my, _) = square(qgis), square(mikage)
    assert abs(qx - mx) < 1.5 and abs(qy - my) < 1.5
    grays = lambda argb: set(np.unique(argb[(argb >> 24) == 0xFF] & 0xFF))  # noqa: E731
    assert len(grays(mikage)) > 20 and len(grays(qgis)) > 20  # (smooth: many grays between the lines' and the rest)
    # Less zoomed in than the threshold, or colour classes: nearest.
    warp_draw.forget()
    monkeypatch.setattr(lagrange, "THRESHOLD", 50.0)
    both(layer, UTM, size=(1200, 900))
    assert [k[3][2] for k in warp_draw._warps if isinstance(k[3], tuple)] == ["near"]
    warp_draw.forget()
    monkeypatch.setattr(lagrange, "THRESHOLD", 1.5)
    from qgis.core import QgsPalettedRasterRenderer

    layer.setRenderer(QgsPalettedRasterRenderer(layer.dataProvider(), 1, [
        QgsPalettedRasterRenderer.Class(v, QColor(c), str(v)) for v, c in ((200, "red"), (1000, "blue"), (BRIGHT, "white"))]))
    both(layer, UTM, size=(1200, 900))
    assert [k[3][2] for k in warp_draw._warps if isinstance(k[3], tuple)] == ["near"]


# ---- 画像補正: DRA and the 16-bit stretch (tsudo 2026-12-22: 「DRAが効かなくなる」) ----------------------------------

def ramp(path, kind) -> str:
    """Dark (20–59) to the left, light (100–179) to the right, in UTM 54N; 16-bit ones 20 times that."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), W, H, 3, kind)
    a = np.where(np.arange(W) < W // 2, 20 + np.arange(W) * 40 // W * 2, 20 + np.arange(W) * 160 // W)[None, :].repeat(H, 0)
    for b in (1, 2, 3):
        ds.GetRasterBand(b).WriteArray(a.astype(np.uint8) if kind == gdal.GDT_Byte else (a * 20).astype(np.uint16))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((380000, 10, 0, 3950000, 0, -10))
    ds = None
    return str(path)


def corrected(path, dra=True, locked=False):
    """The image with 画像補正 on (DRA minimum–maximum, or no step)."""
    layer = QgsRasterLayer(path, "ramp")
    QgsProject.instance().addMapLayer(layer)
    steps = Pipeline().add("autoStretch", {"method": "minMax"}) if dra else Pipeline()
    er.apply(layer, er.EnhanceSettings(bands=(1, 2, 3), pipeline=steps.to_json(), locked=locked))
    return layer


def reds(argb) -> np.ndarray:
    """The red of the pixels drawn whole."""
    return ((argb >> 16) & 0xFF)[(argb >> 24) == 255]


@pytest.mark.parametrize("kind", [gdal.GDT_Byte, gdal.GDT_UInt16])
@pytest.mark.parametrize("dra", [True, False])
def test_the_correction_takes_its_range_from_the_image_in_a_map_of_another_crs(tmp_path, counted, kind, dra):
    layer = corrected(ramp(tmp_path / "a.tif", kind), dra)
    for view in (layer.extent(), None):
        er.set_view(layer, view)
        qgis = draw(layer, WEB)
        # (Nothing taken by the drawing before: a view moved to.)
        er.enhance_renderer(layer).state.clear()
        assert warp_draw.install(layer)
        mikage = draw(layer, WEB)
        assert warp_draw.uninstall(layer)
        # (Without DRA an 8-bit image is drawn as it is.)
        low, high = (0, 255) if dra or kind == gdal.GDT_UInt16 else (20, 179)
        for drawn in (qgis, mikage):
            assert reds(drawn).min() <= low + 8 and reds(drawn).max() >= high - 8
        # (The middle of each half.)
        assert np.allclose(np.percentile(reds(qgis), [25, 75]), np.percentile(reds(mikage), [25, 75]), atol=8)
    assert any(counted)


def test_dra_follows_the_view_in_a_map_of_another_crs(tmp_path, counted):
    layer = corrected(ramp(tmp_path / "a.tif", gdal.GDT_Byte))
    assert warp_draw.install(layer)
    left = QgsRectangle(380000, 3948500, 381000, 3950000)
    er.set_view(layer, left)
    dark = draw(layer, WEB)
    # The dark half alone from black to white: the light one is all white.
    assert (reds(dark) == 255).mean() > 0.45
    er.set_view(layer, layer.extent())
    assert (reds(draw(layer, WEB)) == 255).mean() < 0.1
    assert any(counted)


def test_a_kept_range_stays_after_a_view_off_the_image(tmp_path):
    layer = corrected(ramp(tmp_path / "a.tif", gdal.GDT_UInt16))
    renderer = er.enhance_renderer(layer)
    er.set_view(layer, layer.extent())
    before = draw(layer, UTM)
    er.set_view(layer, QgsRectangle(500000, 3800000, 501000, 3801000))
    draw(layer, UTM)
    # 「範囲を固定」 turned on there: the last range there was, not none (all white).
    renderer.settings = er.EnhanceSettings(bands=(1, 2, 3), pipeline=renderer.settings.pipeline, locked=True)
    er.set_view(layer, layer.extent())
    assert np.array_equal(draw(layer, UTM), before)
