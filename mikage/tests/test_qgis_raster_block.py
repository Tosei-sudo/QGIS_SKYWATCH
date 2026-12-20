"""
The blocks of pixels MIKAGE's raster pieces give QGIS are made by C++ (qgis_io/raster_block.py). A block made in
Python came back to Python through QGIS's filters under warp_draw's projector (Python too), and sip let its wrapper go
twice: errors in the drawing threads ("invalid result from FastMultiBand.block(), wrapped C/C++ object of type
QgsRasterBlock has been deleted", a QgsRectangle deleted…) and QGIS crashing (2026-12-21, 「応答なしになってそのまま落ちる」).
"""
import os
import sys
import threading

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsMapRendererParallelJob, QgsMapSettings, QgsProject,
    QgsRasterLayer,
)
from qgis.PyQt import sip  # noqa: E402
from qgis.PyQt.QtCore import QSize  # noqa: E402

from mikage.qgis_io import enhance_renderer as er  # noqa: E402
from mikage.qgis_io import fast_draw, raster_block, warp_draw  # noqa: E402

UTM = QgsCoordinateReferenceSystem("EPSG:32654")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(warp_draw, "ON", True)
    fast_draw.set_on(True)
    yield
    QgsProject.instance().clear()
    warp_draw.forget()


def image(path, bands=3, size=(160, 120)) -> str:
    """A 16-bit image in WGS 84 (drawn in its own CRS, and in UTM by warp_draw)."""
    w, h = size
    ds = gdal.GetDriverByName("GTiff").Create(str(path), w, h, bands, gdal.GDT_UInt16)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((139.70, 1e-4, 0, 35.70, 0, -1e-4))
    rng = np.random.default_rng(len(str(path)))
    for b in range(1, bands + 1):
        ds.GetRasterBand(b).WriteArray(rng.integers(100, 4000, (h, w), dtype=np.uint16))
    ds = None
    return str(path)


def drawn_layer(path) -> QgsRasterLayer:
    """The image's layer as MIKAGE draws it: 速い描画 (a Python renderer) under warp_draw's projector (Python)."""
    layer = QgsRasterLayer(path, os.path.basename(path))
    assert layer.isValid()
    QgsProject.instance().addMapLayer(layer)
    fast_draw.place(layer)
    assert isinstance(layer.renderer(), fast_draw.FastMultiBand)
    assert warp_draw.install(layer)
    return layer


def test_a_new_block_is_made_by_cpp():
    block = raster_block.new_block(30, 20)
    assert not sip.ispycreated(block)
    assert block.dataType() == Qgis.DataType.ARGB32_Premultiplied and (block.width(), block.height()) == (30, 20)
    block.setData(np.arange(600, dtype=np.uint32).tobytes())
    assert np.frombuffer(bytes(block.data()), np.uint32)[599] == 599
    values = raster_block.new_block(4, 3, Qgis.DataType.UInt16)
    assert values.dataType() == Qgis.DataType.UInt16 and (values.width(), values.height()) == (4, 3)
    assert raster_block.new_block(0, 0).isEmpty()


def test_the_renderers_give_blocks_made_by_cpp(tmp_path):
    layer = drawn_layer(image(tmp_path / "a.tif"))
    fast = layer.renderer().block(1, layer.extent(), 80, 60)
    assert not sip.ispycreated(fast) and fast.width() == 80 and not fast.isEmpty()
    other = QgsRasterLayer(layer.source(), "b")
    block = er.apply(other, er.EnhanceSettings(bands=(1, 2, 3))).block(1, layer.extent(), 80, 60)
    assert not sip.ispycreated(block) and block.height() == 60 and not block.isEmpty()


def test_many_drawings_at_once_have_no_errors(tmp_path):
    # As a person opens and moves images: several layers drawn at once by QGIS's drawing threads, in the images' own
    # CRS (the projector passes the blocks on) and in UTM (warped by GDAL), again and again.
    layers = [drawn_layer(image(tmp_path / f"{i}.tif")) for i in range(4)]
    errors = []
    hook = sys.excepthook
    sys.excepthook = lambda kind, value, tb: errors.append(f"{threading.current_thread().name}: {value}")
    try:
        for n in range(60):
            crs = layers[0].crs() if n % 2 else UTM
            s = QgsMapSettings()
            s.setLayers(layers)
            s.setDestinationCrs(crs)
            s.setOutputSize(QSize(400, 300))
            extent = QgsCoordinateTransform(layers[0].crs(), crs, QgsProject.instance()).transformBoundingBox(layers[0].extent())
            extent.grow(extent.width() * (0.1 + 0.3 * (n % 3)))
            s.setExtent(extent)
            job = QgsMapRendererParallelJob(s)
            job.start()
            job.waitForFinished()
            assert not job.renderedImage().isNull()
    finally:
        sys.excepthook = hook
    assert errors == []
