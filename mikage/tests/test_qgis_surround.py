"""
周囲の先描き (qgis_io/surround.py) on a real map canvas: a drag shows the image outside the area drawn, where it will be
once drawn (north up, turned, in another CRS), with the base map under it; the map itself, its layers' stretch and
QGIS's own previews left as they are.
"""
import gc
import weakref

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsContrastEnhancement, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsGeometry,
    QgsMapRendererSequentialJob, QgsPointXY, QgsProject, QgsRasterLayer, QgsRasterMinMaxOrigin, QgsRectangle, QgsVectorLayer,
    QgsVectorTileLayer,
)
from qgis.gui import QgsMapCanvas, QgsMapToolPan  # noqa: E402
from qgis.PyQt.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage, QMouseEvent  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from mikage.core import surround as math  # noqa: E402
from mikage.qgis_io import basemap_layer, surround  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

BLANK = (255, 0, 255)
SIZE = 2400


def image(path, levels=(2, 4, 8), size=SIZE):
    """An image of 1 m pixels in UTM 54N: smooth waves, never BLANK's colour."""
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    x, y = np.meshgrid(np.arange(size), np.arange(size))
    ds = gdal.GetDriverByName("GTiff").Create(str(path), size, size, 3, gdal.GDT_Byte, ["TILED=YES"])
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((400000, 1, 0, 3900000, 0, -1))
    for band, a in enumerate((np.sin(x / 90.0), np.sin(y / 70.0), np.sin((x + y) / 110.0))):
        ds.GetRasterBand(band + 1).WriteArray((120 + 90 * a).astype(np.uint8))
    ds = None
    if levels:
        ds = gdal.Open(str(path), gdal.GA_ReadOnly)
        ds.BuildOverviews("AVERAGE", list(levels))
        ds = None
    return str(path)


@pytest.fixture(scope="module")
def tif(tmp_path_factory):
    return image(tmp_path_factory.mktemp("surround") / "a.tif")


@pytest.fixture
def maps(monkeypatch):
    """Canvases made as QGIS has its own (previews on), each with 周囲の先描き; closed after the test."""
    monkeypatch.setattr(surround, "ON", True)
    draw = surround.SurroundDraw()
    made = []

    def make(layers, crs=None, rotation=0.0, metres=1.0, watch=True):
        QgsProject.instance().addMapLayers(layers)
        canvas = QgsMapCanvas()
        canvas.setCanvasColor(QColor(*BLANK))
        canvas.resize(420, 300)
        canvas.setPreviewJobsEnabled(True)
        crs = QgsCoordinateReferenceSystem(crs) if crs else QgsCoordinateReferenceSystem("EPSG:32654")
        canvas.setDestinationCrs(crs)
        canvas.setLayers(layers)
        canvas.setRotation(rotation)
        to_map = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:32654"), crs, QgsProject.instance())
        half = QgsRectangle.fromCenterAndSize(QgsRectangle(400000, 3897600, 402400, 3900000).center(), 420 * metres, 300 * metres)
        canvas.setExtent(to_map.transformBoundingBox(half))
        canvas.show()
        canvas.pan = QgsMapToolPan(canvas)
        canvas.setMapTool(canvas.pan)
        made.append(canvas)
        if watch:
            draw.watch([canvas])
        drawn(canvas)
        return canvas, draw.surrounds[-1] if watch else None

    make.draw = draw
    yield make
    draw.stop()
    for canvas in made:
        canvas.stopRendering()
        canvas.close()
        canvas.deleteLater()
    QgsProject.instance().removeAllMapLayers()
    APP.processEvents()


def drawn(canvas):
    done = []
    canvas.mapCanvasRefreshed.connect(lambda: done.append(True))
    canvas.refresh()
    assert wait_for(lambda: bool(done), ms=20000)


def ready(s):
    """The surroundings drawn after the map's last drawing (QGIS may draw the map once more by itself: that ends first)."""
    assert wait_for(lambda: not s.canvas.isDrawing() and not s._timer.isActive() and not s.drawing(), ms=20000)


def send(canvas, kind, x, y, button, buttons):
    at = QPoint(int(x), int(y))
    QApplication.sendEvent(canvas.viewport(), QMouseEvent(
        kind, QPointF(at), QPointF(canvas.viewport().mapToGlobal(at)), button, buttons, Qt.KeyboardModifier.NoModifier))


def press_and_drag(canvas, dx, dy):
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    send(canvas, QEvent.Type.MouseButtonPress, 210, 150, left, left)
    for k in (0.3, 0.7, 1.0):
        send(canvas, QEvent.Type.MouseMove, 210 + dx * k, 150 + dy * k, none, left)


def let_go(canvas, dx, dy):
    send(canvas, QEvent.Type.MouseButtonRelease, 210 + dx, 150 + dy, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)


def pixels(canvas):
    shot = canvas.viewport().grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    a = np.frombuffer(shot.constBits().asstring(shot.sizeInBytes()), np.uint8)
    return a.reshape(shot.height(), shot.bytesPerLine() // 4, 4)[:, :shot.width(), 2::-1].astype(int)


def blank(a):
    return float((np.abs(a - np.array(BLANK)).sum(axis=2) < 12).mean())


@pytest.mark.parametrize("how", [{}, {"rotation": 30.0}, {"crs": "EPSG:3857"}, {"metres": 0.25}])
def test_a_drag_shows_the_image_where_it_will_be_drawn(maps, tif, how):
    canvas, s = maps([QgsRasterLayer(tif, "a")], **how)
    assert blank(pixels(canvas)) == 0
    ready(s)
    press_and_drag(canvas, 150, 90)
    during = pixels(canvas)
    assert blank(during) == 0
    let_go(canvas, 150, 90)
    drawn(canvas)
    after = pixels(canvas)
    new = np.ones(after.shape[:2], bool)
    new[90:, 150:] = False  # (what was in view before)
    assert np.abs(during - after)[new].mean() < 6  # (a shift of a few pixels, or a picture of elsewhere, is far more)
    # Another drag right away, before the next picture: the one there still covers it.
    press_and_drag(canvas, 120, 60)
    assert blank(pixels(canvas)) == 0
    let_go(canvas, 120, 60)


def test_without_it_qgis_leaves_it_blank(maps, tif):
    canvas, _none = maps([QgsRasterLayer(tif, "a")], watch=False)
    wait_for(lambda: False, ms=600)
    press_and_drag(canvas, 150, 90)
    assert blank(pixels(canvas)) > 0.3
    let_go(canvas, 150, 90)


def test_zoomed_out_the_surroundings_show_at_once(maps, tif):
    canvas, s = maps([QgsRasterLayer(tif, "a")])
    ready(s)
    canvas.freeze(True)  # (the map not drawn again yet)
    canvas.zoomByFactor(2.0)
    assert blank(pixels(canvas)) == 0
    canvas.freeze(False)


def test_the_base_map_lies_under_the_images(maps, tif):
    base = QgsRasterLayer(tif, "base")
    base.setCustomProperty(basemap_layer.PROPERTY, "x")
    box = QgsVectorLayer("Polygon?crs=EPSG:32654", "box", "memory")
    f = QgsFeature()
    f.setGeometry(QgsGeometry.fromRect(QgsRectangle(400800, 3898700, 401000, 3898900)))
    box.dataProvider().addFeatures([f])
    box.updateExtents()
    kinds = {base.id(): surround.BASE, box.id(): surround.IMAGE}
    canvas, s = maps([box, base], watch=False)
    original = surround.kind_of
    surround.kind_of = lambda layer: kinds.get(layer.id(), "")  # (a file standing in for a map in tiles)
    try:
        maps.draw.watch([canvas])
        s = maps.draw.surrounds[-1]
        wait_for(lambda: False, ms=surround.STILL_MS + 50)
        ready(s)
    finally:
        surround.kind_of = original
    assert s.images.item.zValue() > s.base.item.zValue() and s.images.item.zValue() < -10
    clear = s.images.item.pixmap().toImage()
    assert clear.pixelColor(1, 1).alpha() == 0  # (over a clear ground)
    assert s.base.item.pixmap().toImage().pixelColor(clear.width() // 2, clear.height() // 2).alpha() == 255


def test_which_layers_are_drawn_in_advance(tif):
    raster = QgsRasterLayer(tif, "a")
    xyz = QgsRasterLayer("type=xyz&url=http://127.0.0.1:9/{z}/{x}/{y}.png&zmax=18&zmin=0", "x", "wms")
    tiles = QgsVectorTileLayer("type=xyz&url=http://127.0.0.1:9/{z}/{x}/{y}.pbf&zmax=14&zmin=0", "v")
    memory = QgsVectorLayer("Point?crs=EPSG:4326", "m", "memory")
    server = QgsVectorLayer("http://127.0.0.1:9/arcgis/rest/services/a/FeatureServer/0", "s", "arcgisfeatureserver")
    assert [surround.kind_of(layer) for layer in (raster, xyz, tiles, memory, server)] == ["image", "base", "base", "image", ""]
    # The maps in tiles below every image are the base; one above an image is drawn with it.
    assert surround.split([memory, server, raster, tiles, xyz]) == ([memory, raster], [tiles, xyz])
    assert surround.split([xyz, raster]) == ([xyz, raster], [])
    assert surround.split([xyz]) == ([], [xyz]) and surround.split([]) == ([], [])


def test_an_image_without_a_pyramid_is_left_out_zoomed_out(maps, tmp_path, tif, monkeypatch):
    monkeypatch.setattr(math, "MOST_READ", 1_000_000)
    bare = QgsRasterLayer(image(tmp_path / "bare.tif", levels=()), "bare")
    canvas, s = maps([bare], metres=4.0)
    assert surround.costly(bare, surround.settings_for(canvas, [bare], 2.0))
    ready(s)
    assert s.images.item.pixmap().isNull()
    canvas.setExtent(QgsRectangle.fromCenterAndSize(canvas.center(), 105, 75))  # zoomed in: little of it
    drawn(canvas)
    ready(s)
    assert not s.images.item.pixmap().isNull()
    pyramid = QgsRasterLayer(tif, "a")
    canvas2, _s = maps([pyramid], metres=4.0)
    assert not surround.costly(pyramid, surround.settings_for(canvas2, [pyramid], 2.0))


def test_an_image_stretched_to_the_area_shown_keeps_its_stretch(maps, tif):
    """「地図キャンバスの範囲」で更新する最小・最大: of the map's area, not of the 3 × 3 screens drawn around it."""
    layer = QgsRasterLayer(tif, "a")
    layer.setContrastEnhancement(QgsContrastEnhancement.StretchToMinimumMaximum, QgsRasterMinMaxOrigin.MinMax)
    origin = layer.renderer().minMaxOrigin()
    origin.setExtent(QgsRasterMinMaxOrigin.UpdatedCanvas)
    layer.renderer().setMinMaxOrigin(origin)
    canvas, s = maps([layer], metres=0.1)

    def stretch():
        e = layer.renderer().redContrastEnhancement()
        return e.minimumValue(), e.maximumValue()

    wait_for(lambda: False, ms=500)  # (QGIS draws the map again by itself once it has stretched the layer to it)
    ready(s)
    renders = []
    canvas.renderStarting.connect(lambda: renders.append(1))
    before = stretch()
    s._timer.start()
    ready(s)
    wait_for(lambda: False, ms=300)
    assert stretch() == before and not s.images.item.pixmap().isNull()
    assert not renders  # (and the map is not drawn again for it)


def test_other_layers_and_the_next_drawing(maps, tif):
    canvas, s = maps([QgsRasterLayer(tif, "a")])
    ready(s)
    assert not s.images.item.pixmap().isNull()
    # The map drawn again: the drawing behind it is called off, the picture there stays.
    s.draw()
    assert s.drawing()
    canvas.refresh()
    assert wait_for(lambda: canvas.isDrawing() or not s.drawing())
    assert not s.images.item.pixmap().isNull()
    ready(s)
    assert wait_for(lambda: not s._ending)
    # Another layer in its place: the old picture goes at once.
    other = QgsVectorLayer("Point?crs=EPSG:4326", "m", "memory")
    QgsProject.instance().addMapLayer(other)
    canvas.setLayers([other])
    assert s.images.item.pixmap().isNull()


def test_a_drawing_done_is_let_go_of(maps, tif):
    """
    Moved on and on, the map holds the pictures shown and no drawing done before (each held its picture of 9 screens: QGIS
    ran out of memory, and drew neither images nor vectors), without Python's garbage collection.
    """
    canvas, s = maps([QgsRasterLayer(tif, "a")])
    ready(s)
    made = []

    class Job(QgsMapRendererSequentialJob):
        def __init__(self, settings):
            super().__init__(settings)
            made.append(weakref.ref(self))

    gc.collect()
    gc.disable()
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(surround, "QgsMapRendererSequentialJob", Job)
            for i in range(6):
                center = canvas.center()
                canvas.setCenter(QgsPointXY(center.x() + 20, center.y()))
                drawn(canvas)
                if i % 2:
                    ready(s)
                else:
                    assert wait_for(lambda: s.drawing() or not s._timer.isActive())  # (the next move calls it off)
            ready(s)
        assert len(made) >= 6
        assert wait_for(lambda: not s._ending)
        assert wait_for(lambda: not [job for job in made if job() is not None])
        assert not s.images.item.pixmap().isNull()
    finally:
        gc.enable()


def test_off_and_the_canvas_closed(maps, tif):
    canvas, s = maps([QgsRasterLayer(tif, "a")])
    assert not canvas.previewJobsEnabled() and len(canvas.scene().items()) >= 2
    before = len(canvas.scene().items())
    surround.set_personal(False)
    try:
        assert maps.draw.refresh() == 0
    finally:
        surround.set_personal(True)
    assert canvas.previewJobsEnabled() and len(canvas.scene().items()) == before - 2
    assert maps.draw.refresh() == 1
    # A map view closed while its surroundings are drawn.
    second = QgsMapCanvas()
    second.setDestinationCrs(canvas.mapSettings().destinationCrs())
    second.setLayers(canvas.layers())
    second.setExtent(canvas.extent())
    second.resize(400, 300)
    second.show()
    maps.draw.watch([canvas, second])
    assert len(maps.draw.surrounds) == 2
    drawn(second)
    maps.draw.surrounds[1].draw()
    second.deleteLater()
    del second
    assert wait_for(lambda: len(maps.draw.surrounds) == 1)
    wait_for(lambda: False, ms=300)
    assert maps.draw.surrounds[0].canvas is canvas
