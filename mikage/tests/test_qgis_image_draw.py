"""
回した地図をなめらかに・ピラミッドのない大きな画像を粗い絵から (qgis_io/image_draw.py, image_layer.py; tsudo 2026-12-22,
案 B・C): the images opened from the catalog drawn by MIKAGE's own layer — in parts the very pixels QGIS shows, shown as they
come, stopped at once; on a turned map nearer the true picture than QGIS's; QGIS's own drawing where MIKAGE's is no better;
nothing kept open once the image is closed.
"""
import gc
import math
import os
import sys
import time

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsMapRendererCustomPainterJob, QgsMapRendererParallelJob, QgsMapSettings,
    QgsPalettedRasterRenderer, QgsProject, QgsRasterBlockFeedback, QgsRasterLayer, QgsRectangle,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage, QPainter  # noqa: E402

from mikage.qgis_io import enhance_renderer as er  # noqa: E402
from mikage.qgis_io import fast_draw, image_draw, smooth_read, warp_draw  # noqa: E402
from mikage.qgis_io.image_layer import ImageLayer  # noqa: E402

SIDE = 1600
LEFT, TOP = 380000.0, 3950000.0


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(image_draw, "SMOOTH_TURN", True)
    monkeypatch.setattr(image_draw, "PARTS_FIRST", True)
    monkeypatch.setattr(image_draw.math_, "PART_PIXELS", 1 << 17)  # (parts of these small images)
    monkeypatch.setattr(image_draw.math_, "FAR_PART_PIXELS", 1 << 17)
    monkeypatch.setattr(image_draw, "MUCH", 0.2)
    monkeypatch.setattr(image_draw.strips, "AT_ONCE", 1000)
    smooth_read.set_personal(True)
    fast_draw.set_on(True)
    monkeypatch.setattr(fast_draw, "_told", set())
    yield
    QgsProject.instance().clear()
    warp_draw.forget()


@pytest.fixture
def went_well():
    """Nothing went wrong and was drawn another way."""
    yield
    assert not fast_draw._told


def truth(x, y):
    """The scene at places of the image (its pixels): fine slanting stripes on a slow swell, as roofs and roads are."""
    return 1800 + 900 * np.sin(x / 90.0) * np.cos(y / 70.0) + 900 * np.sin((x * 0.8 + y * 0.6) * 2 * math.pi / 7.0)


def picture(path, tiled=False, bands=3, levels=(), side=SIDE, data=None):
    options = ["TILED=YES", "BLOCKXSIZE=256", "BLOCKYSIZE=256"] if tiled else ["BLOCKYSIZE=1"]
    ds = gdal.GetDriverByName("GTiff").Create(str(path), side, side, bands, gdal.GDT_UInt16, options)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((LEFT, 1, 0, TOP, 0, -1))
    y, x = np.mgrid[0:side, 0:side] + 0.5
    values = (truth(x, y) if data is None else data).astype(np.uint16)
    for b in range(bands):
        ds.GetRasterBand(b + 1).WriteArray(values if b == 0 else np.roll(values, 3 * b, axis=1) if data is None else values)
    if levels:
        ds.BuildOverviews("AVERAGE", list(levels))
    ds = None
    return str(path)


def layer_of(path) -> ImageLayer:
    layer = ImageLayer(path, "image", "gdal")
    assert layer.isValid()
    renderer = layer.renderer()
    for name in ("redContrastEnhancement", "greenContrastEnhancement", "blueContrastEnhancement", "contrastEnhancement"):
        ce = getattr(renderer, name, lambda: None)()
        if ce is not None:
            ce.setMinimumValue(0)
            ce.setMaximumValue(3600)
    fast_draw.place(layer)
    return layer


def settings(layer, width=700, height=500, step=2.0, rotation=0.0, crs=None, centre=(SIDE / 2, SIDE / 2), partial=True) -> QgsMapSettings:
    out = QgsMapSettings()
    out.setLayers([layer])
    out.setOutputSize(QSize(width, height))
    out.setBackgroundColor(QColor(255, 0, 255))
    x, y = LEFT + centre[0], TOP - centre[1]
    box = QgsRectangle(x - width * step / 2, y - height * step / 2, x + width * step / 2, y + height * step / 2)
    if crs:
        other = QgsCoordinateReferenceSystem(crs)
        box = QgsCoordinateTransform(layer.crs(), other, QgsProject.instance()).transformBoundingBox(box)
        out.setDestinationCrs(other)
    else:
        out.setDestinationCrs(layer.crs())
    out.setExtent(box)
    out.setRotation(rotation)
    out.setFlag(Qgis.MapSettingsFlag.RenderPartialOutput, partial)
    out.setFlag(Qgis.MapSettingsFlag.UseAdvancedEffects, True)
    return out


def pixels(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    return np.frombuffer(bits, dtype=np.uint8).reshape(image.height(), image.width(), 4)[..., :3].astype(int)


def draw(made: QgsMapSettings) -> np.ndarray:
    job = QgsMapRendererParallelJob(made)
    job.start()
    job.waitForFinished()
    assert not job.errors()
    return pixels(job.renderedImage())


def by_qgis(monkeypatch, made) -> np.ndarray:
    with monkeypatch.context() as m:
        m.setattr(image_draw, "SMOOTH_TURN", False)
        m.setattr(image_draw, "PARTS_FIRST", False)
        return draw(made)


@pytest.fixture
def drawn(monkeypatch):
    """What each drawing of MIKAGE's did: its plan, and the pictures it put on the map before the end."""
    seen = []
    put = image_draw.ImageDrawing._put
    init = image_draw.ImageDrawing.__init__

    def made(self, *args):
        init(self, *args)
        self.shown_before = []
        seen.append((self.what, self.shown_before))

    def shown(self, painter, image, part=None, over=False):
        if over:
            self.shown_before.append((part, painter is not None))
        put(self, painter, image, part, over)

    monkeypatch.setattr(image_draw.ImageDrawing, "__init__", made)
    monkeypatch.setattr(image_draw.ImageDrawing, "_put", shown)
    return seen


# ---- 案 C: a large image without a pyramid --------------------------------------------------------------------------

@pytest.mark.parametrize("tiled", [False, True])
@pytest.mark.parametrize("far", [False, True])
@pytest.mark.parametrize("step, centre", [(2.0, (800, 800)), (4.0, (300, 1300)), (1.0, (800, 800))])
def test_in_parts_the_pixels_are_those_qgis_shows(tmp_path, monkeypatch, drawn, went_well, tiled, far, step, centre):
    monkeypatch.setattr(image_draw, "_far", lambda layer: far)
    layer = layer_of(picture(tmp_path / "a.tif", tiled))
    made = settings(layer, step=step, centre=centre)
    ours = draw(made)
    (what, shown), = drawn
    assert len(what.parts) > 3 and what.shown and what.readers > 1
    assert bool(what.coarse) == (far and not tiled)
    if what.coarse:
        assert shown[0] == (None, True)  # (the coarse picture first)
    assert np.array_equal(ours, by_qgis(monkeypatch, made))
    assert np.array_equal(draw(made), ours)  # (again, from what each open file has in memory)


@pytest.mark.parametrize("tiled", [False, True])
@pytest.mark.parametrize("step, centre", [(2.3, (300, 1300)), (1.7, (200, 300)), (3.1, (800, 800))])
def test_between_whole_steps_each_part_lies_where_it_should(tmp_path, monkeypatch, drawn, went_well, tiled, step, centre):
    """GDAL rounds the image pixel under each map pixel for each picture asked of it: parts are no farther off than QGIS's one."""
    rows, columns = np.mgrid[0:SIDE, 0:SIDE]
    path = picture(tmp_path / "a.tif", tiled, data=columns % 200)
    ds = gdal.Open(path, gdal.GA_Update)
    ds.GetRasterBand(2).WriteArray((rows % 200).astype(np.uint16))
    ds = None
    layer = layer_of(path)
    for name in ("redContrastEnhancement", "greenContrastEnhancement", "blueContrastEnhancement"):
        getattr(layer.renderer(), name)().setMaximumValue(255)  # (the colour: the image's column, row)
    made = settings(layer, step=step, centre=centre)
    corner = made.mapToPixel().toMapCoordinatesF(0, 0)
    down, across = np.mgrid[0:500, 0:700] + 0.5
    true = {2: corner.x() - LEFT + across * step, 1: TOP - corner.y() + down * step}
    inside = np.all([(at > 4) & (at < SIDE - 4) for at in true.values()], axis=0)

    def off(got) -> int:
        return max(int(np.abs((got[..., band] - np.floor(at) + 100) % 200 - 100)[inside].max()) for band, at in true.items())

    ours, theirs = off(draw(made)), off(by_qgis(monkeypatch, made))
    assert len(drawn[0][0].parts) > 3
    assert ours <= 2 and ours <= max(theirs, 2), (ours, theirs)


def test_seen_before_it_is_all_read(tmp_path, monkeypatch):
    """The coarse picture and the parts read are on the map while the rest is being read."""
    import threading

    monkeypatch.setattr(image_draw, "_far", lambda layer: True)
    monkeypatch.setattr(image_draw, "SHOW", 0.02)
    layer = layer_of(picture(tmp_path / "a.tif"))
    made = settings(layer, 700, 700, step=2.0)
    whole = by_qgis(monkeypatch, made)
    go, chain_image, count = threading.Event(), image_draw.Chain.image, []

    def slow(self, name, provider, extent, width, height, feedback):
        count.append(width)
        if width == 700 and count.count(700) > 4:
            go.wait(20)  # (the first four parts, then nothing until told)
        return chain_image(self, name, provider, extent, width, height, feedback)

    monkeypatch.setattr(image_draw.Chain, "image", slow)
    job = QgsMapRendererParallelJob(made)
    job.start()
    seen = None
    for _ in range(400):
        APP.processEvents()
        threading.Event().wait(0.02)
        seen = pixels(job.renderedImage())
        exact = float((seen == whole).all(axis=2).mean())
        if exact > 0.2:
            break
    try:
        assert job.isActive() and 0.2 < exact < 0.9
        assert not (seen == (255, 0, 255)).all(axis=2).any()  # (nowhere empty)
        assert np.abs(seen - whole).mean() < 60
    finally:
        go.set()
        job.waitForFinished()
    assert np.array_equal(pixels(job.renderedImage()), whole)


def test_called_off_it_ends_at_once_and_draws_again(tmp_path, monkeypatch, went_well):
    monkeypatch.setattr(image_draw, "_far", lambda layer: True)
    layer = layer_of(picture(tmp_path / "a.tif"))
    made = settings(layer, step=2.0)
    chain_image = image_draw.Chain.image
    slow = [True]

    def reading(self, *args):
        if slow[0]:
            time.sleep(0.4)
        return chain_image(self, *args)

    monkeypatch.setattr(image_draw.Chain, "image", reading)
    job = QgsMapRendererParallelJob(made)
    job.start()
    time.sleep(0.1)
    began = time.perf_counter()
    job.cancel()
    assert time.perf_counter() - began < 0.35  # (not after the parts being read)
    slow[0] = False
    assert np.array_equal(draw(made), by_qgis(monkeypatch, made))


def test_as_mikage_stops_the_parts_being_read_are_waited_for(tmp_path, monkeypatch, went_well):
    """QGIS closing takes GDAL down next: a part still read in a thread then crashed it at the very end (2026-12-22)."""
    monkeypatch.setattr(image_draw, "_far", lambda layer: True)
    layer = layer_of(picture(tmp_path / "a.tif"))
    chain_image = image_draw.Chain.image
    ended = []

    def reading(self, *args):
        time.sleep(0.3)
        out = chain_image(self, *args)
        ended.append(out)
        return out

    monkeypatch.setattr(image_draw.Chain, "image", reading)
    job = QgsMapRendererParallelJob(settings(layer, step=2.0))
    job.start()
    time.sleep(0.1)
    job.cancel()
    going = len(image_draw._reading)
    assert going and not ended
    image_draw.stop()
    assert len(ended) == going and not image_draw._reading and image_draw._executor is None
    assert not layer._files.names() and not layer._files.free()
    draw(settings(layer, step=2.0))  # (used again, it reads again)
    assert len(ended) > going


def test_called_off_no_more_bands_are_read(tmp_path, monkeypatch, went_well):
    """A band of a large image takes a while: the drawing called off as the first is read leaves the others."""
    layer = layer_of(picture(tmp_path / "a.tif"))
    feedback, bands, read = QgsRasterBlockFeedback(), [], fast_draw.read

    def once(provider, band, *args):
        bands.append(band)
        feedback.cancel()
        return read(provider, band, *args)

    monkeypatch.setattr(fast_draw, "read", once)
    renderer = layer.renderer()
    block = renderer.block(1, layer.extent(), 100, 100, feedback)
    assert bands == [1] and block.isEmpty()


def test_a_part_that_cannot_be_read_is_told_and_the_image_drawn_at_once(tmp_path, monkeypatch):
    layer = layer_of(picture(tmp_path / "a.tif"))
    made = settings(layer, step=2.0)
    expected = by_qgis(monkeypatch, made)
    monkeypatch.setattr(image_draw.ImageDrawing, "_parts", lambda self: 1 / 0)
    assert np.array_equal(draw(made), expected)
    assert any("一度に描画" in str(told) for told in fast_draw._told)


def test_in_another_crs_and_with_no_data(tmp_path, monkeypatch, drawn, went_well):
    data = np.full((SIDE, SIDE), 1000)
    data[300:900, 200:700] = 0
    path = picture(tmp_path / "a.tif", data=data)
    ds = gdal.Open(path, gdal.GA_Update)
    for b in range(3):
        ds.GetRasterBand(b + 1).SetNoDataValue(0)
    ds = None
    layer = layer_of(path)
    made = settings(layer, step=3.0, crs="EPSG:3857")
    ours, theirs = draw(made), by_qgis(monkeypatch, made)
    assert len(drawn[0][0].parts) > 3
    # (QGIS places the pixels of a map in another CRS by a grid laid over each picture it is asked for: the edges may
    # lie a pixel apart.)
    assert (ours != theirs).any(axis=2).mean() < 0.005


def test_images_with_a_pyramid_and_small_ones_are_left_to_qgis(tmp_path, monkeypatch, drawn):
    monkeypatch.setattr(image_draw, "MUCH", 6.0)
    monkeypatch.setattr(image_draw.strips, "AT_ONCE", 8_000_000)
    layer = layer_of(picture(tmp_path / "a.tif", True, levels=(2, 4, 8)))
    draw(settings(layer, step=2.0))
    small = layer_of(picture(tmp_path / "b.tif", side=300))
    draw(settings(small, step=1.0, centre=(150, 150)))
    assert drawn == []


def test_off_in_the_settings_everything_is_qgis(tmp_path, monkeypatch, drawn):
    layer = layer_of(picture(tmp_path / "a.tif"))
    image_draw.set_on(False, False)
    draw(settings(layer, step=2.0))
    draw(settings(layer, step=1.0, rotation=30))
    assert drawn == []
    assert image_draw.set_on(True, False) and not image_draw.set_on(True, False)
    draw(settings(layer, step=2.0))
    assert drawn == []
    smooth_read.set_personal(False)  # (「縮小・拡大・回転した画像をなめらかに描画」 off)
    draw(settings(layer, step=1.0, rotation=30))
    assert drawn == []


# ---- 案 B: a turned map -----------------------------------------------------------------------------------------

def true_picture(made: QgsMapSettings) -> np.ndarray:
    """The scene as a perfect camera sees it on the map: each map pixel the mean of 8 × 8 places in it (gray, the first band)."""
    to = made.mapToPixel()
    n, w, h = 8, made.outputSize().width(), made.outputSize().height()
    o = to.toMapCoordinatesF(0, 0)
    a, b = to.toMapCoordinatesF(1, 0), to.toMapCoordinatesF(0, 1)
    ys, xs = np.mgrid[0:h * n, 0:w * n]
    px, py = (xs + 0.5) / n, (ys + 0.5) / n
    x = o.x() + px * (a.x() - o.x()) + py * (b.x() - o.x()) - LEFT
    y = TOP - (o.y() + px * (a.y() - o.y()) + py * (b.y() - o.y()))
    return truth(x, y).reshape(h, n, w, n).mean(axis=(1, 3)) * 255 / 3600


def nearness(got: np.ndarray, made: QgsMapSettings) -> float:
    """dB (PSNR) of the red the map shows against the true picture."""
    return 10 * math.log10(255 ** 2 / np.mean((got[..., 2] - true_picture(made)) ** 2))


@pytest.mark.parametrize("step, levels, better", [(1.0, (), 6), (1.0, (2, 4), 6), (1.5, (2, 4), 4), (0.5, (), 2)])
@pytest.mark.parametrize("rotation", [30.0, 211.0])
def test_a_turned_map_is_nearer_the_true_picture(tmp_path, monkeypatch, drawn, went_well, step, levels, better, rotation):
    monkeypatch.setattr(smooth_read, "ON", True)
    layer = layer_of(picture(tmp_path / "a.tif", True, levels=levels))
    made = settings(layer, 300, 240, step=step, rotation=rotation)
    ours, theirs = nearness(draw(made), made), nearness(by_qgis(monkeypatch, made), made)
    assert drawn and drawn[0][0].smooth
    assert ours > theirs + better, f"{theirs:.1f} → {ours:.1f} dB"


def test_a_turned_map_lies_where_qgis_draws_it(tmp_path, monkeypatch, drawn):
    """The image's corner and a mark in it on the same map pixels, in its own CRS and in another."""
    data = np.full((SIDE, SIDE), 600)
    data[780:820, 780:820] = 3400
    layer = layer_of(picture(tmp_path / "a.tif", data=data))
    for crs in (None, "EPSG:3857"):
        for step, centre in ((1.0, (800, 800)), (4.0, (400, 400))):
            made = settings(layer, 400, 300, step=step, rotation=33, crs=crs, centre=centre, partial=False)
            ours, theirs = draw(made)[..., 1], by_qgis(monkeypatch, made)[..., 1]
            for low, high in ((-1, 20), (150, 256)):  # (the background, magenta: no green; the mark)
                a, b = (ours > low) & (ours < high), (theirs > low) & (theirs < high)
                if b.sum() > 50:
                    (ay, ax), (by, bx) = np.argwhere(a).mean(axis=0), np.argwhere(b).mean(axis=0)
                    assert abs(ay - by) < 0.6 and abs(ax - bx) < 0.6, (crs, step, low)
                    assert abs(int(a.sum()) - int(b.sum())) < 0.03 * b.sum() + 60
    assert all(what.smooth for what, _shown in drawn)


def test_values_that_are_not_to_be_mixed_are_turned_as_before(tmp_path, drawn):
    data = np.random.default_rng(1).integers(1, 4, (SIDE, SIDE))
    layer = ImageLayer(picture(tmp_path / "a.tif", True, bands=1, levels=(2, 4), data=data), "classes", "gdal")
    colours = [QColor(255, 0, 0), QColor(0, 255, 0), QColor(0, 0, 255)]
    layer.setRenderer(QgsPalettedRasterRenderer(layer.dataProvider(), 1, [
        QgsPalettedRasterRenderer.Class(v, c) for v, c in zip((1, 2, 3), colours)]))
    got = draw(settings(layer, 300, 240, step=1.0, rotation=30))
    assert {tuple(int(v) for v in c) for c in np.unique(got.reshape(-1, 3), axis=0)} <= {(0, 0, 255), (0, 255, 0), (255, 0, 0)}
    assert not any(what.smooth for what, _shown in drawn)


def test_the_enhanced_image_is_turned_smoothly_too(tmp_path, monkeypatch, drawn, went_well):
    layer = layer_of(picture(tmp_path / "a.tif", True, levels=(2, 4)))
    er.apply(layer, er.default_settings(layer))
    made = settings(layer, 300, 240, step=1.0, rotation=30)
    ours, theirs = draw(made), by_qgis(monkeypatch, made)
    assert drawn[0][0].smooth

    def jagged(a):
        return np.abs(np.diff(a[..., 1], axis=1)).mean()

    assert jagged(ours) < jagged(theirs)


def test_a_layout_and_a_painter_get_the_turned_picture_whole(tmp_path, went_well, drawn):
    layer = layer_of(picture(tmp_path / "a.tif", True))
    made = settings(layer, 300, 240, step=1.0, rotation=30, partial=False)
    image = QImage(300, 240, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(255, 0, 255))
    painter = QPainter(image)
    job = QgsMapRendererCustomPainterJob(made, painter)
    job.renderSynchronously()
    painter.end()
    assert drawn[0][0].smooth and not drawn[0][0].shown
    assert np.abs(pixels(image) - draw(made)).max() <= 1


# ---- what it holds ----------------------------------------------------------------------------------------------

def open_files(path) -> int:
    folder = "/proc/self/fd"
    count = 0
    for fd in os.listdir(folder):
        try:
            count += os.path.samefile(os.path.join(folder, fd), path)
        except OSError:
            pass
    return count


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
@pytest.mark.parametrize("how", ["parts", "turned", "other crs"])
def test_the_file_is_closed_with_the_image(tmp_path, monkeypatch, how):
    """On Windows a file open cannot be replaced nor deleted: closed when the image is, or read from another file."""
    monkeypatch.setattr(smooth_read, "ON", True)
    monkeypatch.setattr(warp_draw, "ON", True)
    keeper, warper = smooth_read.SmoothRead(), warp_draw.WarpDraw()
    keeper.start()
    warper.refresh()
    try:
        path, other = picture(tmp_path / "a.tif"), picture(tmp_path / "b.tif")
        layer = layer_of(path)
        QgsProject.instance().addMapLayer(layer)
        made = settings(layer, step=2.0, rotation=30 if how == "turned" else 0, crs="EPSG:3857" if how == "other crs" else None)
        draw(made)
        assert open_files(path) >= 2
        layer.setDataSource(other, "image", "gdal")
        fast_draw.place(layer)
        APP.processEvents()
        assert open_files(path) == 0
        draw(made)
        assert open_files(other) >= 2
        made.setLayers([])
        QgsProject.instance().removeMapLayer(layer.id())
        del layer
        APP.processEvents()
        assert open_files(other) == 0
    finally:
        warper.stop()
        keeper.stop()


def test_the_drawings_go_when_they_are_done(tmp_path):
    layer = layer_of(picture(tmp_path / "a.tif"))
    for _ in range(3):
        draw(settings(layer, step=2.0))
        draw(settings(layer, step=1.0, rotation=20))
    APP.processEvents()
    gc.collect()
    assert not [o for o in gc.get_objects() if isinstance(o, (image_draw.ImageDrawing, image_draw.Chain))]


def test_many_drawn_at_once(tmp_path, monkeypatch, went_well):
    """Several maps of the same images at once (map views, 周囲の先描き), some called off: no error, the last ones right."""
    layers = [layer_of(picture(tmp_path / f"{i}.tif", tiled=bool(i % 2))) for i in range(3)]
    for n in range(12):
        jobs = []
        for i, layer in enumerate(layers):
            for turned in (0, 25):
                job = QgsMapRendererParallelJob(settings(layer, 500, 400, step=2.0 + n * 0.1, rotation=turned))
                job.start()
                jobs.append(job)
        for i, job in enumerate(jobs):
            if (n + i) % 3 == 0:
                job.cancel()
            else:
                job.waitForFinished()
    for layer in layers:
        made = settings(layer, step=2.0)
        assert np.array_equal(draw(made), by_qgis(monkeypatch, made))


def test_the_layer_is_saved_as_qgis_own(tmp_path):
    """A project with it opens anywhere: QGIS's raster layer."""
    layer = layer_of(picture(tmp_path / "a.tif", side=200))
    QgsProject.instance().addMapLayer(layer)
    assert QgsProject.instance().write(str(tmp_path / "p.qgs"))
    QgsProject.instance().clear()
    assert QgsProject.instance().read(str(tmp_path / "p.qgs"))
    again, = QgsProject.instance().mapLayers().values()
    assert type(again) is QgsRasterLayer and again.isValid()
