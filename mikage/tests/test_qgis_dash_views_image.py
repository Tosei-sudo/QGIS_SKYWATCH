"""
画像を見る in QGIS (ui/dash_views_web.py): the images open in the project as the part lists them (GDAL
rasters, the layer tree's order, the catalog's id and the layer's 画像補正, not a background map), and
an image of the catalogs found by its id with its files where 画像カタログ's 「開く」 finds them.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

import numpy as np  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer  # noqa: E402

from mikage.core.catalog.api import PathError  # noqa: E402
from mikage.core.catalog.search import CatalogSource  # noqa: E402
from mikage.core.dash_views.common import ViewError  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.qgis_io.catalog_io import RecordImages  # noqa: E402
from mikage.ui import dash_views_web  # noqa: E402
from mikage.ui.dash_inputs_web import DashInputsWeb  # noqa: E402
from mikage.ui.dash_views_web import DashViewsWeb  # noqa: E402


class Ports:
    def observations(self):
        return None


def tif(path):
    rgb = np.zeros((20, 30, 3), dtype=np.uint8)
    sample.write_geotiff(str(path), 30, 20, rgb.tobytes(), 139.6, 35.3, 0.001, 0.001)
    return str(path)


@pytest.fixture
def project():
    p = QgsProject.instance()
    p.clear()
    yield p
    p.clear()


def test_the_images_open_are_listed_top_first_with_their_id_and_correction(project, tmp_path):
    a = QgsRasterLayer(tif(tmp_path / "a.tif"), "画像 A")
    b = QgsRasterLayer(tif(tmp_path / "b.tif"), "画像 B")
    b.setCustomProperty("satobs/imageId", "IMG-B")
    b.setCustomProperty("satobs/enhance", '{"bands": [1]}')
    points = QgsVectorLayer("Point?crs=EPSG:4326", "点", "memory")
    project.addMapLayers([a, b, points])
    # b above a in the layer tree
    root = project.layerTreeRoot()
    node = root.findLayer(b.id())
    root.insertChildNode(0, node.clone())
    root.removeChildNode(node)
    found = dash_views_web.LOOKS["image_layers"](None, {})
    assert [x["name"] for x in found] == ["画像 B", "画像 A"]
    assert found[0]["layer"] == b.id() and found[0]["image"] == "IMG-B" and found[0]["enhance"] == '{"bands": [1]}'
    assert found[1]["image"] == "" and found[1]["path"].endswith("a.tif") and found[1]["enhance"] == ""


class Context:
    loading = False

    def __init__(self, config):
        self.config = config

    def esri(self):
        return "client"

    def names_to_match(self):
        return None


def test_an_image_by_its_id_has_its_files_found_as_the_catalog_opens_them(monkeypatch, tmp_path):
    from mikage.core.config import parse_config

    config, _ = parse_config({"imageCatalogs": [{"label": "カタログ", "url": "https://x/FeatureServer/0", "fields": {"id": "ID", "source": ["PATH"]}}]})
    catalog = config.image_catalogs[0]
    record = type("R", (), {"id": "IMG-1", "acquired": 1734660000000, "source": CatalogSource("path", "/share/IMG-1"), "catalog": catalog, "level": "秘密"})()
    monkeypatch.setattr("mikage.core.dash_views.images.records_by_ids", lambda client, c, ids, token: [record] if ids == ["IMG-1"] else [])
    where = {"value": RecordImages(str(tmp_path), False, ["sub/pan.tif", "ms.tif"])}

    def located(r, c, mappings, names, cancelled=None):
        if isinstance(where["value"], Exception):
            raise where["value"]
        return where["value"]

    monkeypatch.setattr("mikage.qgis_io.catalog_io.record_files", located)
    views = DashViewsWeb(DashInputsWeb(None, Context(config), Ports(), lambda feature: True))
    found = views.image("IMG-1")
    assert found.id == "IMG-1" and found.catalog == "カタログ" and found.acquired == 1734660000000
    assert found.files == [(str(tmp_path / "sub" / "pan.tif"), "sub/pan.tif"), (str(tmp_path / "ms.tif"), "ms.tif")]
    where["value"] = RecordImages("https://x/IMG-1.tif", True)
    assert views.image("IMG-1").files == [("https://x/IMG-1.tif", "IMG-1.tif")]
    where["value"] = PathError("/share の画像のフォルダが未選択。「開く」で選択")
    with pytest.raises(ViewError, match="未選択"):
        views.image("IMG-1")
    with pytest.raises(ViewError, match="画像カタログになし"):
        views.image("IMG-9")
