"""
縮小時のピラミッド (qgis_io/coarser_level.py, `rasterSpeed.coarserLevel`): zoomed out between two pyramid levels,
MIKAGE's renderers (速い描画's, the ones QGIS colours for, 画像補正's) colour the coarser level and enlarge it; 等倍,
near a level, the setting at 1, a sharpen and a resampling of the person's own as before.

The image is a checkerboard of 1-pixel squares 0 and 200 with averaged overviews: its own pixels are 0 or 200, every
pyramid level 100, so a map shows which one was read.
"""
import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    Qgis, QgsContrastEnhancement, QgsMapRendererParallelJob, QgsMapSettings, QgsProject, QgsRasterDataProvider,
    QgsRasterLayer, QgsRectangle, QgsSettings, QgsSingleBandGrayRenderer,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402
from qgis.PyQt.QtGui import QColor, QImage  # noqa: E402

from mikage.core.enhance import Pipeline  # noqa: E402
from mikage.qgis_io import coarser_level, enhance_renderer, fast_draw, lagrange  # noqa: E402
from mikage.qgis_io.fast_draw import FastGray, ZoomGray  # noqa: E402

SIZE = 240


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(coarser_level, "LIMIT", 2.0)  # (conftest makes every other test's GDAL's choice)
    QgsSettings().remove("mikage/" + fast_draw.KEY)
    yield
    QgsProject.instance().clear()
    QgsSettings().remove("mikage/" + fast_draw.KEY)


def checker(path, levels=(2, 4, 8)) -> QgsRasterLayer:
    a = ((np.indices((SIZE, SIZE)).sum(axis=0) % 2) * 200).astype(np.uint8)
    ds = gdal.GetDriverByName("GTiff").Create(str(path), SIZE, SIZE, 1, gdal.GDT_Byte)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((1000, 1, 0, 2000, 0, -1))
    ds.GetRasterBand(1).WriteArray(a)
    if levels:
        ds.BuildOverviews("AVERAGE", list(levels))
    ds = None
    layer = QgsRasterLayer(str(path), "checker")
    assert layer.isValid()
    r = QgsSingleBandGrayRenderer(layer.dataProvider(), 1)
    ce = QgsContrastEnhancement(Qgis.DataType.Byte)
    ce.setContrastEnhancementAlgorithm(QgsContrastEnhancement.ContrastEnhancementAlgorithm.NoEnhancement)
    r.setContrastEnhancement(ce)
    layer.setRenderer(r)
    return layer


def grays(layer, d: float, size: int = 96) -> set:
    """The gray values a map `size` pixels square shows at 1/`d` (in the middle of the image)."""
    s = QgsMapSettings()
    s.setLayers([layer])
    s.setDestinationCrs(layer.crs())
    s.setOutputSize(QSize(size, size))
    half = size * d / 2
    s.setExtent(QgsRectangle(1120 - half, 1880 - half, 1120 + half, 1880 + half))
    s.setBackgroundColor(QColor(0, 0, 0, 0))
    job = QgsMapRendererParallelJob(s)
    job.start()
    job.waitForFinished()
    img = job.renderedImage().convertToFormat(QImage.Format.Format_ARGB32)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    a = np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 4]
    return set(np.unique(a[:, 2::4]).tolist())  # (red, of BGRA)


def placed(layer, fast: bool):
    fast_draw.set_on(fast)
    assert fast_draw.place(layer)
    assert type(layer.renderer()) is (FastGray if fast else ZoomGray)
    return layer


@pytest.mark.parametrize("fast", [True, False], ids=["速い描画", "QGIS の色付け"])
def test_between_two_levels_the_coarser_one_is_read(tmp_path, fast):
    layer = placed(checker(tmp_path / "c.tif"), fast)
    # 1/1.5 and 1/1.1: level 2 (at most twice as coarse as a map pixel) instead of the image's own pixels.
    assert grays(layer, 1.5) == {100}
    assert grays(layer, 1.1) == {100}
    # 等倍 and zoomed in: the image's own pixels.
    assert grays(layer, 1.0) == {0, 200}
    assert grays(layer, 0.5) == {0, 200}
    # The setting at 1: GDAL's choice, the image's own pixels between 1 and 1.2 times as coarse as a level.
    coarser_level.set_limit(1)
    assert grays(layer, 1.5) == {0, 200}
    coarser_level.set_limit(2)
    assert grays(layer, 1.5) == {100}


def test_without_pyramids_or_near_a_level_as_before(tmp_path):
    bare = placed(checker(tmp_path / "bare.tif", levels=()), True)
    assert grays(bare, 1.5) == {0, 200}
    project_layer = placed(checker(tmp_path / "c.tif"), True)
    # Near level 2 GDAL reads it by itself; nothing is enlarged.
    assert grays(project_layer, 1.8) == {100}
    renderer = project_layer.renderer().clone()
    assert getattr(renderer, coarser_level.ATTRIBUTE)[:2] == (2.0, 4.0)
    w, h = 96, 96
    assert coarser_level.shrunk(renderer, QgsRectangle(1000, 1800, 1000 + 1.8 * w, 1800 + 1.8 * h), w, h) is None
    shrink = coarser_level.shrunk(renderer, QgsRectangle(1000, 1800, 1000 + 1.5 * w, 1800 + 1.5 * h), w, h)
    assert (shrink.width, shrink.height) == (72, 72)
    # The layer's own renderer (not copied for a drawing) knows no levels: drawn as before.
    assert coarser_level.shrunk(project_layer.renderer(), QgsRectangle(1000, 1800, 1144, 1944), w, h) is None


def test_a_resampling_of_the_person_own_is_kept(tmp_path):
    layer = placed(checker(tmp_path / "c.tif"), True)
    provider = layer.dataProvider()
    provider.enableProviderResampling(True)
    provider.setZoomedOutResamplingMethod(QgsRasterDataProvider.ResamplingMethod.Bilinear)
    assert coarser_level.levels_of(provider) == ()
    provider.setZoomedOutResamplingMethod(QgsRasterDataProvider.ResamplingMethod.Nearest)
    assert coarser_level.levels_of(provider)[:2] == (2.0, 4.0)


def test_image_correction_reads_the_coarser_level_unless_it_sharpens(tmp_path):
    layer = checker(tmp_path / "c.tif")
    enhance_renderer.apply(layer, enhance_renderer.EnhanceSettings(bands=(1,)))
    assert isinstance(layer.renderer(), enhance_renderer.EnhanceRenderer)
    assert len(grays(layer, 1.0)) > 1
    assert len(grays(layer, 1.5)) == 1  # (one gray, whatever the correction makes of 100)
    coarser_level.set_limit(1)
    assert len(grays(layer, 1.5)) > 1
    # A sharpen (its strength is in the pixels it is drawn at): as before.
    coarser_level.set_limit(2)
    sharpen = Pipeline().add("sharpen", {"amount": 1.5, "radius": 1.2})
    enhance_renderer.apply(layer, enhance_renderer.EnhanceSettings(bands=(1,), pipeline=sharpen.to_json()))
    assert layer.renderer().shrink(QgsRectangle(1000, 1800, 1144, 1944), 96, 96) is None
    assert len(grays(layer, 1.5)) > 1


def test_the_controller_puts_mikage_renderers_on_for_it_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(lagrange, "_method", lagrange.NEAREST)
    layer = checker(tmp_path / "c.tif")
    QgsProject.instance().addMapLayer(layer)
    fast_draw.set_on(False)
    controller = fast_draw.FastDraw()
    assert controller.refresh() == 0 and controller.running
    assert type(layer.renderer()) is ZoomGray
    coarser_level.set_limit(1)
    controller.refresh()
    assert not controller.running and type(layer.renderer()) is QgsSingleBandGrayRenderer
