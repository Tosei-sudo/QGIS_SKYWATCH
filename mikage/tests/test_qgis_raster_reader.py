"""
画像の画素を読むためのプロバイダー (qgis_io/raster_reader.py, 2026-12-16): a provider of a layer's own for
reading its pixels in a task. A provider clone of QGIS 3.34, once it had read, kept the file and its .ovr open after
the image was closed, until QGIS closed (Windows: the copy could not be deleted, the pyramid not replaced).
"""
import ast
import os

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer, QgsRasterRange, QgsRectangle  # noqa: E402

from mikage.qgis_io.raster_reader import reader  # noqa: E402
from mikage.tests import windows_files  # noqa: E402

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WHOLE = QgsRectangle(139.6, 35.66, 139.64, 35.7)


def tif(path, size=400):
    ds = gdal.GetDriverByName("GTiff").Create(str(path), size, size, 1, gdal.GDT_Byte)
    ds.SetGeoTransform([139.6, 0.0001, 0, 35.7, 0, -0.0001])
    a = (np.arange(size * size).reshape(size, size) % 200 + 1).astype(np.uint8)
    a[:, :10] = 0
    ds.GetRasterBand(1).WriteArray(a)
    ds = None
    ds = gdal.Open(str(path))
    ds.BuildOverviews("NEAREST", [2, 4, 8])
    ds = None
    return str(path)


@pytest.fixture
def project():
    p = QgsProject.instance()
    p.removeAllMapLayers()
    yield p
    p.removeAllMapLayers()


def open_under(folder) -> list:
    folder = os.path.realpath(str(folder))
    files, _ = windows_files.open_now()
    return sorted(os.path.basename(f) for f in files if f.startswith(folder + os.sep))


def test_what_was_read_is_let_go_of_with_the_image(project, tmp_path):
    layer = QgsRasterLayer(tif(tmp_path / "a.tif"), "a")
    project.addMapLayer(layer)
    mine = reader(layer)
    mine.block(1, WHOLE, 5, 5)  # from the pyramid
    mine.block(1, WHOLE, 400, 400)
    assert "a.tif" in open_under(tmp_path)
    del mine
    project.removeMapLayer(layer.id())
    assert open_under(tmp_path) == []


def test_it_reads_what_the_layer_shows(project, tmp_path):
    layer = QgsRasterLayer(tif(tmp_path / "b.tif"), "b")
    project.addMapLayer(layer)
    # 「追加のノーデータ値」 set in the layer's properties: the reader takes it too.
    layer.dataProvider().setUserNoDataValue(1, [QgsRasterRange(1, 1)])
    mine = reader(layer)
    a = layer.dataProvider().block(1, WHOLE, 40, 40)
    b = mine.block(1, WHOLE, 40, 40)
    assert [[(a.isNoData(r, c), a.value(r, c)) for c in range(40)] for r in range(40)] == \
        [[(b.isNoData(r, c), b.value(r, c)) for c in range(40)] for r in range(40)]
    assert any(b.isNoData(r, c) for r in range(40) for c in range(40))
    assert mine.userNoDataValues(1)[0].min() == 1


def test_the_plugin_reads_no_layer_by_a_provider_clone():
    """Every reader of a layer's pixels outside its renderer goes through raster_reader.reader."""
    found = []
    for folder, dirs, files in os.walk(PLUGIN):
        dirs[:] = [d for d in dirs if d not in ("tests", "ext", "__pycache__")]
        for name in files:
            if not name.endswith(".py") or name == "raster_reader.py":
                continue
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "clone"
                        and isinstance(node.func.value, ast.Call) and isinstance(node.func.value.func, ast.Attribute)
                        and node.func.value.func.attr == "dataProvider"):
                    found.append(f"{os.path.relpath(path, PLUGIN)}:{node.lineno}")
    assert found == []
