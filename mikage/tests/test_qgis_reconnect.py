"""
接続の切れた画像を開き直す (qgis_io/reconnect.py) and 画像補正 without a range to take (tsudo, 2026-12-24: 「DRA入れていると、
真っ白になってパン、ズームしても変わらない」「特に継続使用していると起こりやすい」): an image whose open file can no longer be
read, though it opens again, is drawn as before, with DRA and without, in any CRS, alone and in a group; a 16-bit image
is never all white because its range could not be taken, and 範囲を固定 never keeps such a range.
"""
import os
import threading

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402

gdal.UseExceptions()
from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsMapRendererParallelJob, QgsMapSettings, QgsProject, QgsRasterBlockFeedback,
    QgsRasterLayer, QgsRectangle,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage  # noqa: E402

from mikage.core.enhance import Pipeline  # noqa: E402
from mikage.core.obs.api import GapsUnread  # noqa: E402
from mikage.qgis_io import enhance_renderer as er  # noqa: E402
from mikage.qgis_io import fast_draw, image_draw, image_gaps, reconnect, smooth_read, warp_draw  # noqa: E402
from mikage.qgis_io.image_layer import ImageLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

UTM, WEB = "EPSG:32654", "EPSG:3857"
LEFT, TOP, SIDE = 380000.0, 3950000.0, 600
DRA = Pipeline().add("autoStretch", {}).to_json()

pytestmark = pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="the file's handles are cut through /proc")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(reconnect, "REST", 0.0)
    monkeypatch.setattr(fast_draw, "_told", set())
    monkeypatch.setattr(warp_draw, "_anew", {})
    monkeypatch.setattr(smooth_read, "ON", True)
    smooth_read.set_personal(True)
    fast_draw.set_on(True)
    yield
    er.forget(QgsProject.instance().mapLayers())
    QgsProject.instance().clear()
    warp_draw.forget()
    smooth_read.forget()
    reconnect.forget()


@pytest.fixture
def running():
    """MIKAGE's keepers of the images' files, as the plugin has them."""
    keepers = [smooth_read.SmoothRead(), fast_draw.FastDraw(), warp_draw.WarpDraw(), reconnect.Reconnect()]
    for keeper in keepers:
        getattr(keeper, "refresh", keeper.start)()
    yield
    for keeper in reversed(keepers):
        keeper.stop()


def picture(path, bands=3, seed=1, border=0):
    """A 16-bit image (1000–3000, a slanting swell), `border` columns of 0 not declared as no data on its left."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), SIDE, SIDE, bands, gdal.GDT_UInt16)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((LEFT, 10, 0, TOP, 0, -10))
    y, x = np.mgrid[0:SIDE, 0:SIDE]
    for b in range(bands):
        a = (2000 + 900 * np.sin((x + 2 * y) / 60 + b) + np.random.default_rng(seed + b).normal(0, 30, x.shape)).astype(np.uint16)
        a[:, :border] = 0
        ds.GetRasterBand(b + 1).WriteArray(a)
    ds = None
    return str(path)


def shown(path, made=QgsRasterLayer, pipeline=DRA, **settings):
    layer = made(path, os.path.basename(path), "gdal")
    assert layer.isValid()
    QgsProject.instance().addMapLayer(layer)
    if pipeline is not None:
        er.apply(layer, er.EnhanceSettings(bands=(1, 2, 3), pipeline=pipeline, **settings))
    return layer


def box(x0, y0, x1, y1) -> QgsRectangle:
    """An area of the image, in its pixels."""
    return QgsRectangle(LEFT + 10 * x0, TOP - 10 * y1, LEFT + 10 * x1, TOP - 10 * y0)


def draw(layer, view, crs=UTM, told=True) -> np.ndarray:
    """What the map shows of `view` (H × W × 4: R, G, B, A), DRA told of it."""
    if told:
        er.set_view(layer, view)
    ms = QgsMapSettings()
    ms.setLayers([layer])
    ms.setDestinationCrs(QgsCoordinateReferenceSystem(crs))
    ms.setExtent(QgsCoordinateTransform(layer.crs(), ms.destinationCrs(), QgsProject.instance()).transformBoundingBox(view))
    ms.setOutputSize(QSize(300, 300))
    ms.setBackgroundColor(QColor(0, 0, 0, 0))
    job = QgsMapRendererParallelJob(ms)
    job.start()
    job.waitForFinished()
    image = job.renderedImage().convertToFormat(QImage.Format.Format_RGBA8888)
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    return np.frombuffer(bits, dtype=np.uint8).reshape(300, 300, 4).copy()


def white(rgba) -> float:
    """The share of the pixels drawn that are white."""
    seen = rgba[..., 3] == 255
    assert seen.mean() > 0.3
    return float((rgba[seen][:, :3].min(axis=1) >= 250).mean())


def cut(path) -> int:
    """The files open now of the image can no longer be read (as those of a share whose connection was made anew)."""
    n = 0
    for f in os.listdir("/proc/self/fd"):
        try:
            if os.readlink(f"/proc/self/fd/{f}").startswith(path):
                nothing = os.open("/dev/null", os.O_WRONLY)
                os.dup2(nothing, int(f))
                os.close(nothing)
                n += 1
        except OSError:
            pass
    most = gdal.GetCacheMax()
    gdal.SetCacheMax(1)  # (what was read before is not in GDAL's memory)
    gdal.SetCacheMax(most)
    return n


def dead(layer) -> bool:
    provider = layer.dataProvider()
    return reconnect.failed(reconnect.told(provider, provider.block(1, box(5, 5, 90, 90), 50, 50)))


# ---- the connection cut ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("when", ["at work", "after a pause", "not smooth"])
@pytest.mark.parametrize("crs", [UTM, WEB])
@pytest.mark.parametrize("made", [QgsRasterLayer, ImageLayer])
@pytest.mark.parametrize("pipeline", [DRA, Pipeline().to_json(), None], ids=["DRA", "no DRA", "no correction"])
def test_an_image_whose_connection_was_cut_is_drawn_as_before(tmp_path, monkeypatch, running, when, crs, made, pipeline):
    monkeypatch.setattr(smooth_read, "ON", when != "not smooth")
    path = picture(tmp_path / "a.tif")
    layer = shown(path, made, pipeline)
    view = box(100, 100, 400, 400)
    draw(layer, box(0, 0, 600, 600), crs)
    before = draw(layer, view, crs)
    if pipeline == DRA:
        layer.renderer().state.clear()  # (a view not seen yet)
        layer.renderer().state.kept = None
    assert white(before) < 0.2 and not dead(layer)
    assert cut(path)
    if when == "after a pause":  # (what MIKAGE keeps open was closed meanwhile: only QGIS's own is left)
        smooth_read.trim(0)
        warp_draw.trim(0)
    after = draw(layer, view, crs)
    assert np.abs(after.astype(int) - before.astype(int)).max() <= 1
    if pipeline == DRA:
        # DRA read through QGIS's provider: the layer opens its file again by itself.
        assert wait_for(lambda: not dead(layer), 3000)
        assert np.abs(draw(layer, view, crs).astype(int) - before.astype(int)).max() <= 1


def test_the_layers_open_the_file_again_once_and_are_drawn_again(tmp_path, running, monkeypatch):
    path = picture(tmp_path / "a.tif")
    layer, other = shown(path), shown(picture(tmp_path / "b.tif"))
    opened, drawn = [], []
    again = reconnect.open_again
    monkeypatch.setattr(reconnect, "REST", 5.0)
    monkeypatch.setattr(reconnect, "open_again", lambda layer: (opened.append(layer.name()), again(layer)))
    layer.repaintRequested.connect(lambda *_: drawn.append(1))
    draw(layer, box(0, 0, 300, 300))
    cut(path)
    for x in (100, 200, 300):
        assert white(draw(layer, box(x, 0, x + 300, 300))) < 0.2
    assert wait_for(lambda: opened, 3000)
    assert opened == ["a.tif"] and drawn and not dead(layer) and not dead(other)
    assert not reconnect._anew  # (nothing kept open but by the layers)


def test_a_group_s_range_is_read_again_too(tmp_path, running):
    a, b = picture(tmp_path / "a.tif"), picture(tmp_path / "b.tif", seed=9)
    layers = [shown(a, share="k"), shown(b, share="k")]
    view = box(0, 0, 300, 300)
    for layer in layers:
        er.set_view(layer, view)
    before = draw(layers[0], view)
    share = er._shares["k"]
    share.cache.clear()
    share.kept = None
    assert cut(a) and cut(b)
    assert np.abs(draw(layers[0], view).astype(int) - before.astype(int)).max() <= 1
    providers = [p for p, _state in share.members.values()]
    assert wait_for(lambda: all(p not in providers for p, _state in share.members.values()), 3000)
    assert not any(reconnect.failed(p.block(1, view, 50, 50)) for p, _state in share.members.values())


# ---- no range to take -----------------------------------------------------------------------------------------

def away(path) -> None:
    """The image's server is down: neither read nor opened."""
    cut(path)
    os.rename(path, path + ".away")


def test_an_image_that_cannot_be_read_keeps_its_last_range(tmp_path):
    path = picture(tmp_path / "a.tif")
    layer = shown(path)
    r = er.enhance_renderer(layer)
    er.set_view(layer, box(0, 0, 300, 300))
    correction, view = r.settings.correction, box(300, 300, 600, 600)
    last = r.ranges(view, correction)
    away(path)
    er.set_view(layer, view)
    assert r.ranges(view, correction)[:2] == last[:2]
    assert not [k for k in r.state.cache if view.toString(6) in k]  # (not kept: read again by the next drawing)
    # Taken off now, QGIS's own renderer gets that range too, not 0 to 255.
    fallback = r.fallback().redContrastEnhancement()
    assert (fallback.minimumValue(), fallback.maximumValue()) == (last[0][0], last[1][0])
    os.rename(path + ".away", path)
    reconnect.forget()
    now = r.ranges(view, correction)
    assert now[:2] != last[:2] and [k for k in r.state.cache if view.toString(6) in k]


def test_without_any_range_the_pixels_drawn_give_one(tmp_path):
    path = picture(tmp_path / "a.tif")
    layer = shown(path)
    r = er.enhance_renderer(layer)
    view = box(0, 0, 300, 300)
    drawn = er.read_bands(layer.dataProvider(), (1, 2, 3), view, 200, 200)
    away(path)
    black, white_, _ops = r.ranges(view, r.settings.correction, None, drawn)
    assert all(900 < b < 1500 and 2500 < w < 3200 for b, w in zip(black, white_))
    assert not r.state.cache and r.state.kept is None


@pytest.mark.parametrize("locked", [False, True])
def test_a_view_off_the_image_does_not_make_it_white(tmp_path, locked):
    """Another map view, a print: the map is elsewhere, and has been since the image was opened."""
    layer = shown(picture(tmp_path / "a.tif"), locked=locked)
    er.set_view(layer, QgsRectangle(500000, 3800000, 501000, 3801000))
    assert white(draw(layer, box(0, 0, 600, 600), told=False)) < 0.1


@pytest.mark.parametrize("share", ["", "k"])
def test_a_range_is_not_kept_from_a_border(tmp_path, share):
    """A border of 0 the file does not declare: with hardly anything else in view the range was 0 to 0, and fixed so."""
    layer = shown(picture(tmp_path / "a.tif", border=300), locked=True, share=share)
    # The border alone: no range of its own, the whole image's for now.
    assert not draw(layer, box(0, 0, 290, 290))[..., :3].any()
    holder = er._shares["k"] if share else er.enhance_renderer(layer).state
    assert holder.kept is None
    assert white(draw(layer, box(300, 0, 600, 300))) < 0.1


def test_the_image_beside_a_border_is_not_white(tmp_path):
    layer = shown(picture(tmp_path / "a.tif", border=300), locked=True)
    # A column of the image is in view (0.3 %, less than DRA leaves out as too bright): it alone gives the range…
    edge = draw(layer, box(1, 0, 301, 300))[:, 299, :3]
    assert (edge.min(axis=1) >= 250).mean() < 0.2 and edge.max() > 200
    # …which, fixed, suits the rest of it.
    assert white(draw(layer, box(300, 0, 600, 300))) < 0.2


def sar_db(path, fill=-9999.0, declared=False):
    """A SAR image in dB turned in its north-up box, `fill` around it, with an averaged pyramid (as MIKAGE makes one)."""
    side = 2400
    y, x = np.mgrid[0:side, 0:side] - side / 2
    inside = (abs(x * 0.98 + y * 0.199) < 950) & (abs(y * 0.98 - x * 0.199) < 950)
    power = np.random.default_rng(3).exponential(np.where(x < 0, 0.004, 0.08))
    ds = gdal.GetDriverByName("GTiff").Create(str(path), side, side, 1, gdal.GDT_Float32, ["TILED=YES"])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((LEFT, 10, 0, TOP, 0, -10))
    if declared:
        ds.GetRasterBand(1).SetNoDataValue(fill)
    ds.GetRasterBand(1).WriteArray(np.where(inside, 10 * np.log10(power + 1e-6), fill).astype(np.float32))
    ds = None
    ds = gdal.Open(str(path))
    ds.BuildOverviews("AVERAGE", [2, 4, 8])
    ds = None
    return str(path)


@pytest.mark.parametrize("share", ["", "k"])
@pytest.mark.parametrize("fill", [-9999.0, -999.0])
def test_a_sar_image_in_db_with_a_border_not_declared_is_not_white(tmp_path, fill, share):
    """2026-12-25: white with DRA, seen with 補正 off: the pyramid's pixels at its edge, border and image mixed, gave black."""
    looks = []
    for declared in (True, False):
        layer = QgsRasterLayer(sar_db(tmp_path / f"{declared}.tif", fill, declared), "sar", "gdal")
        QgsProject.instance().addMapLayer(layer)
        er.apply(layer, er.EnhanceSettings(bands=(1,), pipeline=DRA, share=f"{share}{declared}" if share else ""))
        # All of it, its corner (half of it border), and its middle.
        looks.append([draw(layer, view)[..., 0].astype(int)
                      for view in (box(-100, -100, 2500, 2500), box(100, 300, 900, 1100), box(900, 900, 1500, 1500))])
    for told, untold in zip(*looks):
        assert (untold >= 250).mean() < 0.05
        # As with the border declared (the pixels at the edge aside).
        seen = (told > 0) & (untold > 0)
        assert seen.mean() > 0.3 and np.percentile(abs(untold - told)[seen], 90) < 8


def test_a_drawing_called_off_does_not_wait_for_another_s_reading():
    lock, feedback, ended = threading.Lock(), QgsRasterBlockFeedback(), []

    def drawing():
        try:
            with er.held(lock, feedback):
                ended.append("read")
        except er.CalledOff:
            ended.append("called off")

    with lock:
        thread = threading.Thread(target=drawing)
        thread.start()
        feedback.cancel()
        thread.join(2)
        assert ended == ["called off"]
    with er.held(lock, feedback):  # (free: taken, called off or not)
        pass
    assert not lock.locked()


# ---- the readers let go of ------------------------------------------------------------------------------------

@pytest.mark.parametrize("parts", [False, True])
def test_a_drawing_whose_readers_are_let_go_of_ends(tmp_path, monkeypatch, parts):
    """The layer closed as its drawing was about to read: it waited for a reader for ever, and the map with it."""
    monkeypatch.setattr(image_draw, "SMOOTH_TURN", True)
    layer = shown(picture(tmp_path / "a.tif"), ImageLayer, None)
    ms = QgsMapSettings()
    ms.setLayers([layer])
    ms.setDestinationCrs(layer.crs())
    ms.setRotation(30)
    ms.setExtent(box(100, 100, 400, 400))
    ms.setOutputSize(QSize(300, 300))
    begin = image_draw.ImageDrawing.render

    def closed(self):
        self.what.parts = self.what.parts if parts else []
        layer.let_go()
        return begin(self)

    monkeypatch.setattr(image_draw.ImageDrawing, "render", closed)
    job = QgsMapRendererParallelJob(ms)
    job.start()
    ended = wait_for(lambda: not job.isActive(), 4000)
    job.cancel()
    assert ended


def test_the_view_dra_takes_its_range_from_stays_as_the_pyramid_is_switched(tmp_path):
    """Told again only as the map moves: until then the range was that of what is drawn, other than on the map before."""
    from mikage.qgis_io import overview_repair

    layer = shown(picture(tmp_path / "a.tif"))
    view = box(100, 100, 400, 400)
    er.set_view(layer, view)
    assert overview_repair.switch(layer, True)
    assert er.enhance_renderer(layer).state.view == view



@pytest.mark.parametrize("smooth", [True, False], ids=["smooth", "not smooth"])
@pytest.mark.parametrize("crs", [UTM, WEB])
@pytest.mark.parametrize("made", [QgsRasterLayer, ImageLayer])
@pytest.mark.parametrize("pipeline", [DRA, Pipeline().to_json(), None], ids=["DRA", "no DRA", "no correction"])
def test_an_image_read_anew_while_its_server_is_away_is_drawn_once_it_is_back(tmp_path, running, monkeypatch, smooth, crs, made,
                                                                            pipeline):
    """F5 (QgsRasterLayer.reload) then: QGIS's provider has no file from then on and gives what was in memory as read."""
    monkeypatch.setattr(reconnect, "AGAIN", 0.0)
    monkeypatch.setattr(smooth_read, "ON", smooth)
    path = picture(tmp_path / "a.tif")
    layer = shown(path, made, pipeline)
    view, other = box(100, 100, 400, 400), box(200, 200, 500, 500)
    before = [draw(layer, v, crs) for v in (view, other)]
    away(path)
    layer.reload()
    assert not draw(layer, other, crs)[..., 3].any()  # (nothing, not noise)
    os.rename(path + ".away", path)
    for _ in range(2):  # (QGIS gives the first drawing's copy a file: the next one tells)
        draw(layer, view, crs)
        APP.processEvents()
    for v, was in zip((view, other), before):
        now = draw(layer, v, crs)
        assert now[..., 3].any() and np.abs(now.astype(int) - was.astype(int)).max() <= 1


def test_a_reading_without_a_file_says_so(tmp_path):
    path = picture(tmp_path / "a.tif")
    provider = shown(path).dataProvider()
    away(path)
    provider.reloadData()
    view = box(0, 0, 100, 100)
    assert reconnect.failed(reconnect.block(provider, 1, view, 50, 50))
    with pytest.raises(GapsUnread):
        image_gaps._block(provider, 1, view)
    os.rename(path + ".away", path)
    reconnect.forget()
    assert not reconnect.failed(reconnect.block(provider, 1, view, 50, 50))
