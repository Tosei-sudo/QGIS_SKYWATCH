"""
Large images without a pyramid drawn in strips (qgis_io/strips.py; 2026-12-22, QGIS standing still as it closed): the
same picture as drawn at once, stopped between two strips once called off, and at once as before where little is read; and
the tasks QGIS stops without asking as it closes.
"""
import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsMapSettings, QgsProject, QgsRasterBlockFeedback, QgsRasterLayer, QgsRectangle, QgsTask,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402

from mikage.core.enhance import Pipeline  # noqa: E402
from mikage.qgis_io import enhance_renderer as er  # noqa: E402
from mikage.qgis_io import fast_draw, strips, tasks, warp_draw  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

W, H = 200, 2000
#: The image's rows of one gray (a map pixel is 20 rows below).
STEP = 8
UTM = QgsCoordinateReferenceSystem("EPSG:32654")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(warp_draw, "ON", True)
    monkeypatch.setattr(strips, "AT_ONCE", 40_000)  # (the image is 400,000 pixels: ten strips)
    fast_draw.set_on(True)
    yield
    QgsProject.instance().clear()
    warp_draw.forget()


def image(path, bands=3, pyramid=False) -> str:
    """Gray from the top to the bottom, in UTM 54N."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), W, H, bands, gdal.GDT_Byte)
    for b in range(1, bands + 1):
        ds.GetRasterBand(b).WriteArray(np.repeat((np.arange(H) // STEP).astype(np.uint8)[:, None], W, axis=1))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((380000, 10, 0, 3950000, 0, -10))
    ds = None
    if pyramid:
        ds = gdal.Open(str(path))
        ds.BuildOverviews("NEAREST", [2, 4, 8, 16])
        ds = None
    return str(path)


def layer_of(path) -> QgsRasterLayer:
    layer = QgsRasterLayer(path, "image")
    assert layer.isValid()
    QgsProject.instance().addMapLayer(layer)
    fast_draw.place(layer)
    assert warp_draw.install(layer)
    return layer


def copy_of(layer):
    """The layer's pipe as QGIS copies it for a drawing: (what keeps it alive, its projector)."""
    provider = layer.dataProvider().clone()
    renderer = layer.renderer().clone()
    renderer.setInput(provider)
    projector = layer.pipe().projector().clone()
    projector.setInput(renderer)
    return (provider, renderer), projector


def gray_of(block, width, height) -> np.ndarray:
    return np.frombuffer(bytes(block.data()), np.uint32).reshape(height, width) & 0xFF


@pytest.fixture
def parts(monkeypatch):
    """The rows of each part the projector drew."""
    rows = []
    real = warp_draw.WarpProjector._block

    def counted(self, band_no, extent, width, height, feedback):
        rows.append(height)
        return real(self, band_no, extent, width, height, feedback)

    monkeypatch.setattr(warp_draw.WarpProjector, "_block", counted)
    return rows


def projector_for(layer, crs):
    pipe, projector = copy_of(layer)
    projector.setCrs(layer.crs(), crs, QgsProject.instance().transformContext())
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(crs)
    settings.setOutputSize(QSize(20, 100))
    return pipe, projector, settings.layerExtentToOutputExtent(layer, layer.extent())


@pytest.mark.parametrize("crs", ["EPSG:32654", "EPSG:3857"])
def test_the_strips_make_the_picture_drawn_at_once(tmp_path, parts, crs):
    layer = layer_of(image(tmp_path / "large.tif"))
    pipe, projector, extent = projector_for(layer, QgsCoordinateReferenceSystem(crs))
    whole = gray_of(projector.block(1, extent, 20, 100), 20, 100)  # (without a feedback nobody calls it off: at once)
    assert parts == [100]
    parts.clear()
    cut = gray_of(projector.block(1, extent, 20, 100, QgsRasterBlockFeedback()), 20, 100)
    assert len(parts) > 5 and sum(parts) == 100
    # Each map pixel is an image pixel under it: the row the strip picks is at most one off (one gray is STEP rows).
    assert np.abs(cut.astype(int) - whole.astype(int)).max() <= 1
    assert (np.diff(cut[:, 10].astype(int)) >= 0).all()  # (no strip out of its place)


def test_a_drawing_called_off_stops_after_its_strip(tmp_path, monkeypatch):
    layer = layer_of(image(tmp_path / "large.tif"))
    pipe, projector, extent = projector_for(layer, UTM)
    feedback, drawn = QgsRasterBlockFeedback(), []
    real = warp_draw.WarpProjector._block

    def called_off_in_the_second(self, *args):
        drawn.append(args[3])
        if len(drawn) == 2:
            feedback.cancel()
        return real(self, *args)

    monkeypatch.setattr(warp_draw.WarpProjector, "_block", called_off_in_the_second)
    block = projector.block(1, extent, 20, 100, feedback)
    assert len(drawn) == 2 and (block.width(), block.height()) == (20, 100)


def test_what_reads_little_is_drawn_at_once(tmp_path, parts):
    feedback = QgsRasterBlockFeedback()
    # A pyramid: a coarser level is read.
    pipe, projector, extent = projector_for(layer_of(image(tmp_path / "pyramid.tif", pyramid=True)), UTM)
    assert projector.levels[:2] == (2.0, 4.0)
    projector.block(1, extent, 20, 100, feedback)
    # Zoomed in: a small part of the image.
    pipe2, projector, extent = projector_for(layer_of(image(tmp_path / "large.tif")), UTM)
    near = QgsRectangle(extent.xMinimum(), extent.yMaximum() - 1000, extent.xMinimum() + 1000, extent.yMaximum())
    projector.block(1, near, 100, 100, feedback)
    # Off the image.
    projector.block(1, QgsRectangle(0, 0, 1000, 1000), 100, 100, feedback)
    assert parts == [100, 100, 100]


def test_dra_from_what_is_drawn_is_not_cut(tmp_path, parts):
    layer = layer_of(image(tmp_path / "large.tif"))
    dra = Pipeline().add("autoStretch", {"method": "minMax"})
    er.apply(layer, er.EnhanceSettings(bands=(1, 2, 3), pipeline=dra.to_json()))
    pipe, projector, extent = projector_for(layer, UTM)
    # No view told (a print): the range is that of what is drawn, so all of it at once.
    whole = gray_of(projector.block(1, extent, 20, 100, QgsRasterBlockFeedback()), 20, 100)
    assert parts == [100]
    # On the map the view is told: the strips share its range.
    parts.clear()
    er.set_view(layer, layer.extent())
    cut = gray_of(projector.block(1, extent, 20, 100, QgsRasterBlockFeedback()), 20, 100)
    assert len(parts) > 5 and np.abs(cut.astype(int) - whole.astype(int)).max() <= 2


def test_the_statistics_are_read_in_strips_and_none_kept_when_called_off(tmp_path, monkeypatch):
    layer = layer_of(image(tmp_path / "large.tif"))
    r = er.apply(layer, er.EnhanceSettings(bands=(1, 2, 3), pipeline=Pipeline().add("autoStretch", {"method": "minMax"}).to_json()))
    er.set_view(layer, layer.extent())
    read, real, feedback = [], er.read_bands, QgsRasterBlockFeedback()

    def counted(*args, **more):
        read.append(args[4])
        if len(read) == 2 and stop:
            feedback.cancel()
        return real(*args, **more)

    monkeypatch.setattr(er, "read_bands", counted)
    stop = True
    with pytest.raises(er.CalledOff):
        r._view_stats(layer.extent(), eight=True, feedback=feedback)
    assert len(read) == 2 and not r.state.cache and r.state.kept is None
    # Read again, all of it: the same statistics as read at once (within a gray of each other).
    stop, feedback = False, QgsRasterBlockFeedback()
    in_strips = r._coarse(layer.extent(), feedback=feedback)
    assert len(read) > 7
    at_once = r._coarse(layer.extent())
    assert [a.shape for a in in_strips[0]] == [a.shape for a in at_once[0]] and in_strips[1].all()
    assert all(np.abs(a.astype(int) - b.astype(int)).max() <= 1 for a, b in zip(in_strips[0], at_once[0]))


def test_qgis_closing_asks_about_no_task_whose_work_is_made_again():
    quiet, asked = QgsTask.Flag.CancelWithoutPrompt, []
    for options in ({}, {"hidden": True}, {"made_again": True}):
        task = tasks.run_task("仕事", lambda _task: None, lambda _r: asked.append(1), **options)
        assert bool(task.flags() & quiet) is bool(options.get("made_again")) and task.canCancel()
    assert wait_for(lambda: len(asked) == 3)


def test_pyramids_cogs_and_copies_are_stopped_without_asking():
    # The queues of the long work of each image: with four images QGIS asked four times before it closed.
    import inspect

    from mikage.qgis_io import cog_io, local_copy_io, overview_repair, overviews_io

    for module in (cog_io, local_copy_io, overview_repair, overviews_io):
        calls = inspect.getsource(module).split("run_task(")[1:]
        assert len(calls) == 1 and "made_again=True" in calls[0].split("\n\n")[0], module.__name__
