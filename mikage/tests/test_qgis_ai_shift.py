"""
AI results follow the image's 位置ずらし (tsudo 2026-12-02: 「AI結果、外部AI
結果を、画像の位置ずらしに追随させるべきではないかな」): another system's
results drawn and recorded where the moved image shows the thing (their pixel
the file's), a detection layer moved with its image (in editing too, rolled
back or saved; in another CRS too), its model-made features still the
model's, sent to a database where the file shows them, and put back with the
image; a layer of before taken as lying on its image.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsSettings,
)

from mikage.core.ai.transfer import DetectionOutput, Target, TargetField  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.ai import Ai  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import ai_shift_io, ai_transfer_io, qsettings, settings, shift_io  # noqa: E402
from mikage.qgis_io.ai_results_io import RESULTS_OF  # noqa: E402
from mikage.qgis_io.catalog_io import CATALOG_URL  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_detection_results import detection_layer, ship_box  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

POLYGONS = "https://example.com/arcgis/rest/services/AI/FeatureServer/0"
CATALOG = "https://example.com/arcgis/rest/services/Catalog/FeatureServer/0"
WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
MERCATOR = QgsCoordinateReferenceSystem("EPSG:3857")
#: The image's move (degrees: its CRS is WGS 84), about 90 m east and 55 m south.
DX, DY = 0.001, -0.0005


def box(lon, lat, dx, dy):
    """An Esri polygon of a box (clockwise)."""
    return {"rings": [[[lon, lat], [lon, lat + dy], [lon + dx, lat + dy], [lon + dx, lat], [lon, lat]]], "spatialReference": {"wkid": 4326}}


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    config = {"aiResultSources": [{"label": "船舶検出", "url": POLYGONS,
                                   "fields": {"imageId": "IMAGE_ID", "class": "CLS", "score": "SCORE", "id": "DET_ID"}, "kinds": {"ship": "船舶"}}],
              "aiModels": [{"label": "港湾モデル", "url": "./harbour.onnx", "kinds": {"boat": "船舶"}}]}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    fake = FakeEsri()
    polygons = fake.add_layer(POLYGONS, FakeLayer({"IMAGE_ID": "esriFieldTypeString", "CLS": "esriFieldTypeString", "SCORE": "esriFieldTypeDouble",
                                                   "DET_ID": "esriFieldTypeString"}, "esriGeometryPolygon"))
    polygons.add({"IMAGE_ID": "IMG1", "CLS": "ship", "SCORE": 0.9, "DET_ID": "d-1"}, box(139.70, 35.60, 0.0011, 0.00018))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Ai, Observations)
    p.initGui()
    assert p.api.problems == [], p.api.problems
    p.api.observation_dock.show()
    p.api.ai_results.order.setCurrentIndex(1)
    yield p, iface, tmp_path
    p.unload()
    iface.setActiveLayer(None)
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def open_image(tmp_path, name: str, catalog: bool = False) -> QgsRasterLayer:
    layer = QgsRasterLayer(geotiff(tmp_path / f"{name}.tif", "2026-10-01T01:00:00Z"), name)
    assert layer.isValid()
    if catalog:
        layer.setCustomProperty(IMAGE_ID, name)
        layer.setCustomProperty(CATALOG_URL, CATALOG)
    QgsProject.instance().addMapLayer(layer)
    return layer


def corner(layer, fid=None):
    """The lower-left corner of a feature (the first) in WGS 84."""
    f = next(layer.getFeatures()) if fid is None else layer.getFeature(fid)
    g = QgsGeometry(f.geometry())
    if layer.crs() != WGS84:
        g.transform(QgsCoordinateTransform(layer.crs(), WGS84, QgsProject.instance()))
    b = g.boundingBox()
    return b.xMinimum(), b.yMinimum()


def near(a, b, tol=1e-7):
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def test_another_systems_results_are_drawn_and_recorded_on_the_moved_image(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    image = open_image(tmp_path, "IMG1", catalog=True)
    iface.setActiveLayer(image)
    assert wait_for(lambda: len(dock.rows) == 1)
    results = lambda: next(x for x in QgsProject.instance().mapLayers().values() if x.customProperty(RESULTS_OF))  # noqa: E731
    assert near(corner(results()), (139.70, 35.60))

    dock.list.topLevelItem(0).setSelected(True)
    shift_io.set_shift(image, DX, DY, folder=str(tmp_path))
    assert wait_for(lambda: near(corner(results()), (139.70 + DX, 35.60 + DY)))
    # Still chosen (in the list and on the map), as the person looks at it.
    assert dock.selected_rows() == [0] and results().selectedFeatureCount() == 1
    # The list's own result too (what is recorded, matched, looked up).
    assert near((dock.rows[0][1].geometry.boundingBox().xMinimum(), dock.rows[0][1].geometry.boundingBox().yMinimum()),
                (139.70 + DX, 35.60 + DY))

    [o] = dock.import_rows([0])
    # Recorded where the moved image shows the ship; its pixel the file's (where the system found it).
    moved = QgsGeometry.fromPolygonXY([[QgsPointXY(x + DX, y + DY) for x, y in box(139.70, 35.60, 0.0011, 0.00018)["rings"][0]]])
    assert moved.contains(QgsGeometry.fromPointXY(QgsPointXY(o.lon, o.lat)))
    assert abs(o.pixel_x - (o.lon - DX - 139.6) / 0.01) < 0.01 and abs(o.pixel_y - (35.7 - (o.lat - DY)) / 0.01) < 0.01

    # Put back: the results with it.
    shift_io.set_shift(image, 0, 0)
    assert wait_for(lambda: near(corner(results()), (139.70, 35.60)))
    assert [dock.list.topLevelItem(0).text(0)] == ["済"]


def test_a_detection_layer_moves_with_its_image_and_back(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    image = open_image(tmp_path, "d1")
    # Made on the image as it lies (in Web Mercator: another CRS than the image's).
    layer = detection_layer("d1.tif", [("boat", 0.9, ship_box(139.70, 35.60)), ("boat", 0.8, ship_box(139.65, 35.62))])
    ai_transfer_io.mark_origin(layer)
    QgsProject.instance().addMapLayer(layer)
    assert wait_for(lambda: len(dock.rows) == 2 and ai_shift_io.entries(layer))
    [entry] = ai_shift_io.entries(layer).values()
    assert (entry["dx"], entry["dy"], entry["image"]) == (0, 0, "d1.tif")

    shift_io.set_shift(image, DX, DY, folder=str(tmp_path))
    assert near(corner(layer, 1), (139.70 + DX, 35.60 + DY)) and near(corner(layer, 2), (139.65 + DX, 35.62 + DY))
    assert not layer.isModified()
    # Still the model's (「AI のまま」, not 「修正」, when sent to a database).
    assert [ai_transfer_io.status(layer, f) for f in layer.getFeatures()] == ["ai", "ai"]
    # The dock's rows read again where they now lie.
    assert wait_for(lambda: near((dock.rows[0][1].geometry.boundingBox().xMinimum(), dock.rows[0][1].geometry.boundingBox().yMinimum()),
                                 (139.70 + DX, 35.60 + DY)))
    # Sent where the file shows them.
    output = DetectionOutput("検出DB", "https://example.com/arcgis/rest/services/D/FeatureServer/0", {"lon": "LON", "lat": "LAT"})
    target = Target("検出", "esriGeometryPolygon", "OBJECTID", True, True,
                    {"lon": TargetField("LON", "esriFieldTypeDouble"), "lat": TargetField("LAT", "esriFieldTypeDouble")})
    plan = ai_transfer_io.plan(layer, layer.getFeatures(), output, target, 0)
    ring = plan.adds[0][2]["rings"][0]
    assert near((min(x for x, _y in ring), min(y for _x, y in ring)), (139.70, 35.60))
    assert abs(plan.adds[0][1]["LON"] - (139.70 + 0.00055)) < 1e-5

    # Moved again: from where it lies; put back: where it was made.
    shift_io.set_shift(image, 2 * DX, 0)
    assert near(corner(layer, 1), (139.70 + 2 * DX, 35.60))
    shift_io.set_shift(image, 0, 0)
    assert near(corner(layer, 1), (139.70, 35.60), 1e-9) and near(corner(layer, 2), (139.65, 35.62), 1e-9)
    assert [ai_transfer_io.status(layer, f) for f in layer.getFeatures()] == ["ai", "ai"]


def test_a_layer_in_editing_moves_in_its_edits_and_a_roll_back_keeps_it_on_the_image(plugin):
    p, iface, tmp_path = plugin
    image = open_image(tmp_path, "d1")
    layer = detection_layer("d1.tif", [("boat", 0.9, ship_box(139.70, 35.60))])
    QgsProject.instance().addMapLayer(layer)
    assert wait_for(lambda: ai_shift_io.entries(layer))
    layer.startEditing()
    shift_io.set_shift(image, DX, DY, folder=str(tmp_path))
    assert layer.isModified() and near(corner(layer, 1), (139.70 + DX, 35.60 + DY))
    # The edits thrown away: the feature where it was saved, moved again to where the image lies.
    layer.rollBack()
    assert wait_for(lambda: near(corner(layer, 1), (139.70 + DX, 35.60 + DY)))
    assert not layer.isEditable()
    # Saved: kept where the image lies; put back with it.
    layer.startEditing()
    shift_io.set_shift(image, 0, 0)
    assert layer.commitChanges()
    assert near(corner(layer, 1), (139.70, 35.60), 1e-9)
    [entry] = ai_shift_io.entries(layer).values()
    assert (entry["dx"], entry["dy"]) == (0, 0)


def test_a_layer_of_before_lies_on_its_image_and_an_image_opened_again_takes_its_results_back(plugin):
    p, iface, tmp_path = plugin
    image = open_image(tmp_path, "d1")
    shift_io.set_shift(image, DX, DY, folder=str(tmp_path))
    # Made on the moved image (or opened from a file): taken as lying on it, not moved.
    layer = detection_layer("d1.tif", [("boat", 0.9, ship_box(139.70 + DX, 35.60 + DY))])
    QgsProject.instance().addMapLayer(layer)
    assert wait_for(lambda: ai_shift_io.entries(layer))
    assert near(corner(layer, 1), (139.70 + DX, 35.60 + DY))
    # Sent where the file shows it.
    assert near(corner_of(ai_shift_io.filed(layer, layer.getFeature(1)), layer), (139.70, 35.60))
    # The image closed and opened again (where its file puts it): the layer kept goes back with it.
    QgsProject.instance().removeMapLayer(image.id())
    again = open_image(tmp_path, "d1")
    assert wait_for(lambda: near(corner(layer, 1), (139.70, 35.60)))
    assert again.isValid()


def corner_of(geometry, layer):
    g = QgsGeometry(geometry)
    g.transform(QgsCoordinateTransform(layer.crs(), WGS84, QgsProject.instance()))
    return g.boundingBox().xMinimum(), g.boundingBox().yMinimum()
