"""The settings file's `layers` (the viewer's config.ts layerOf) and what each is in QGIS."""
import os

from mikage.core.config import parse_config, read_config_file
from mikage.core.startup_layers import (
    StartupLayer, esri_layer_id, esri_layer_problem, esri_lookup, esri_names, esri_parts, layer_source, resolve_url,
    startup_layers_of,
)

HERE = os.path.dirname(__file__)


def test_the_viewers_example_reads_without_problems():
    config, problems = read_config_file(os.path.join(HERE, "data", "viewer-config.jsonc"))
    assert problems == []
    assert [l.type for l in config.startup_layers] == [
        "cog", "file", "wms", "wmts", "wfs", "esri", "esri", "esri", "ogc-features", "ogc-tiles", "wcs", "ogc-coverage", "xyz"]
    image = config.startup_layers[7]
    assert image.layer == "image" and image.settings == {"where": "CloudCover <= 0.2", "sortField": "AcquisitionDate"}
    assert config.startup_layers[8].bbox == [139.6, 35.6, 139.9, 35.8] and config.startup_layers[8].filter == "width > 5"


def test_wrong_entries_say_why_as_the_viewer_does():
    problems = []
    layers = startup_layers_of([
        "x", {"type": "cog"}, {"type": "wms", "url": "https://x/wms"}, {"type": "kml", "url": "./a.kml"},
        {"type": "ogc-features", "url": "https://x/api", "layer": "r", "bbox": [1, 2, 0, 3]}, {"type": "cog", "url": "C:\\a.tif"},
    ], problems)
    assert problems == [
        "layers[0] はオブジェクトで指定",
        "layers[1] に url（http(s) か相対パス）なし",
        "layers[2] に layer（レイヤー名）なし",
        "layers[3] の type「kml」は cog・file・wms・wmts・wfs・esri・ogc-features・ogc-tiles・wcs・ogc-coverage・xyz のいずれかで指定",
        "layers[4].bbox は [西, 南, 東, 北]（度）の 4 つの数で指定",
        "layers[5] に url（http(s) か相対パス）なし",
    ]
    assert [(l.type, l.bbox) for l in layers] == [("ogc-features", None)]
    assert parse_config({"layers": {}})[1] == ["layers は配列で指定"]


def test_visible_false_adds_the_layer_hidden():
    problems = []
    layers = startup_layers_of([
        {"type": "cog", "url": "./a.tif", "visible": False},
        {"type": "xyz", "url": "https://t/{z}/{x}/{y}.png", "visible": False},
        {"type": "wms", "url": "https://x/wms", "layer": "roads", "visible": False},
        {"type": "file", "url": "./b.geojson"},
        {"type": "file", "url": "./c.geojson", "visible": True},
        {"type": "file", "url": "./d.geojson", "visible": "no"},
    ], problems)
    # Not written (or written wrong): shown, as before.
    assert [l.visible for l in layers] == [False, False, False, True, True, True]
    assert problems == ["layers[5].visible は true か false で指定"]


def test_pinned_true_adds_the_layer_pinned_on_top():
    problems = []
    layers = startup_layers_of([
        {"type": "cog", "url": "./a.tif", "pinned": True},
        {"type": "xyz", "url": "https://t/{z}/{x}/{y}.png", "pinned": True},
        {"type": "wms", "url": "https://x/wms", "layer": "roads", "pinned": True, "visible": False},
        {"type": "file", "url": "./b.geojson"},
        {"type": "file", "url": "./c.geojson", "pinned": "yes"},
    ], problems)
    # Not written (or written wrong): not pinned, as before.
    assert [l.pinned for l in layers] == [True, True, True, False, False]
    assert [l.visible for l in layers] == [True, True, False, True, True]
    assert problems == ["layers[4].pinned は true か false で指定"]


def test_relative_urls_follow_the_settings_file():
    assert resolve_url("./data/a.geojson", "https://web/viewer/config.json") == "https://web/viewer/data/a.geojson"
    assert resolve_url("../a.tif", "/srv/viewer/conf/config.json") == "/srv/viewer/a.tif"
    assert resolve_url("//cdn/x.tif", "") == "https://cdn/x.tif"
    assert resolve_url("https://x/a.tif", "/srv/config.json") == "https://x/a.tif"


def test_each_type_becomes_a_qgis_layer():
    def src(**kw):
        return layer_source(StartupLayer(**kw), "/srv/viewer/config.json", kw.pop("authcfg", None))

    assert (s := src(type="cog", url="https://x/o.tif")).provider == "gdal" and s.source == "/vsicurl/https://x/o.tif" and s.name == "o.tif"
    assert src(type="file", url="./data/st.geojson").source == "/srv/viewer/data/st.geojson"
    assert src(type="file", url="https://x/shp.zip").source == "/vsizip//vsicurl/https://x/shp.zip"
    assert src(type="file", url="https://x/a.TIF").kind == "raster"
    wms = src(type="wms", url="https://x/wms", layer="roads")
    assert wms.provider == "wms" and "layers=roads" in wms.source and wms.source.endswith("url=https://x/wms")
    wmts = src(type="wmts", url="https://x/wmts", layer="photo", matrix_set="GoogleMapsCompatible", format="image/jpeg")
    assert "tileMatrixSet=GoogleMapsCompatible" in wmts.source and "format=image/jpeg" in wmts.source and "REQUEST=GetCapabilities" in wmts.source
    assert src(type="wmts", url="https://x/wmts", layer="photo").notes == ["matrixSet なし（GoogleMapsCompatible を使用）"]
    assert src(type="wfs", url="https://x/wfs", layer="test:st").source == "url='https://x/wfs' typename='test:st' version='auto'"
    feature = layer_source(StartupLayer("esri", "https://x/arcgis/rest/services/X/FeatureServer", "0"), "", "abc1234")
    assert feature.provider == "arcgisfeatureserver" and "url='https://x/arcgis/rest/services/X/FeatureServer/0'" in feature.source
    assert "authcfg='abc1234'" in feature.source and feature.name == "X 0"
    image = src(type="esri", url="https://x/arcgis/rest/services/Scenes/ImageServer", layer="image", settings={"where": "a"})
    assert image.provider == "arcgismapserver" and "url='https://x/arcgis/rest/services/Scenes/ImageServer'" in image.source
    assert image.name == "Scenes" and image.notes == ["表示ルール（settings）は QGIS の ArcGIS プロバイダーで未対応"]
    oapif = src(type="ogc-features", url="https://x/api", layer="roads", filter="width > 5")
    assert oapif.provider == "OAPIF" and oapif.subset == "width > 5"
    tiles = src(type="ogc-tiles", url="https://x/api", layer="*", format="image/png")
    assert tiles.kind == "raster" and "type=xyz" in tiles.source and "tiles/WebMercatorQuad/{z}/{y}/{x}?f=png" in tiles.source
    assert src(type="ogc-tiles", url="https://x/api", layer="b").kind == "vectortile"
    assert src(type="wcs", url="https://x/ows", layer="dem").source == "identifier=dem&url=https://x/ows"
    assert src(type="ogc-coverage", url="https://x/api", layer="dem").source == "OGCAPI:https://x/api/collections/dem"
    xyz = src(type="xyz", url="https://x/t/{z}/{x}/{y}.png#name=%E8%88%AA%E7%A9%BA%E5%86%99%E7%9C%9F&zmax=18", layer="tiles")
    assert xyz.name == "航空写真" and "zmax=18" in xyz.source and "url=https://x/t/{z}/{x}/{y}.png" in xyz.source


def test_an_esri_layer_by_its_number_its_name_or_the_url_alone():
    # (2026-12-05 tsudo: an Esri feature service in `layers` gave an error in QGIS.)
    rest = "https://gis.example/server/rest/services"
    problems = []
    layers = startup_layers_of([
        {"type": "esri", "url": f"{rest}/Ports/FeatureServer", "layer": 0},
        {"type": "esri", "url": f"{rest}/Ports/FeatureServer/2"},
        {"type": "esri", "url": f"{rest}/Ports/FeatureServer", "layer": " 港湾 "},
        {"type": "esri", "url": f"{rest}/Base/MapServer"},
        {"type": "esri", "url": f"{rest}/Scenes/ImageServer"},
        {"type": "esri", "url": f"{rest}/Ports/FeatureServer"},
        {"type": "esri", "url": f"{rest}/Ports/FeatureServer", "layer": True},
    ], problems)
    assert [l.layer for l in layers] == ["0", "2", "港湾", "map", "image"]
    assert problems == [f"layers[{i}] に layer（esri はレイヤー番号か名前。URL を …/FeatureServer/0 にしても可）なし" for i in (5, 6)]

    assert esri_parts(f"{rest}/Ports/FeatureServer/3/?f=json") == (f"{rest}/Ports/FeatureServer", "featureserver", "3")
    assert esri_parts(f"{rest}/Base/MapServer") == (f"{rest}/Base/MapServer", "mapserver", "")
    assert esri_parts("https://x/wms") is None
    # Only a name on a service without a number is looked up in the service's list.
    lookup = [esri_lookup(l, "") for l in layers]
    assert lookup == [None, None, f"{rest}/Ports/FeatureServer", None, None]
    assert esri_lookup(StartupLayer("esri", f"{rest}/Ports/FeatureServer/1", "港湾"), "") is None
    assert esri_lookup(StartupLayer("esri", f"{rest}/Base/MapServer", "道路"), "") == f"{rest}/Base/MapServer"
    assert esri_lookup(StartupLayer("wms", "https://x/wms", "roads"), "") is None

    service = {"layers": [{"id": 0, "name": "港湾"}, {"id": 3, "name": "Berths"}], "tables": [{"id": 5, "name": "TBL_PORT"}]}
    assert [esri_layer_id(service, n) for n in ("港湾", "berths", "tbl_port ", "なし")] == ["0", "3", "5", None]
    assert esri_layer_id({"error": {"code": 400}}, "港湾") is None and esri_layer_id(None, "港湾") is None
    assert esri_names(service) == ["港湾", "Berths", "TBL_PORT"]

    # The service's information where a layer's is wanted says so.
    assert esri_layer_problem({"type": "Feature Layer", "fields": []}) == ""
    assert esri_layer_problem({"type": "Table"}) == ""
    assert esri_layer_problem(service) == "URL がサービス（レイヤー番号か名前を layer に）"
    assert esri_layer_problem([]) == "レイヤーの情報でない応答"


def test_an_esri_feature_layer_in_qgis():
    rest = "https://gis.example/server/rest/services"

    def src(url, layer):
        return layer_source(StartupLayer("esri", url, layer), "", None)

    by_number = src(f"{rest}/Ports/FeatureServer/0", "2")
    assert by_number.url == f"{rest}/Ports/FeatureServer/2" and by_number.name == "Ports 2"
    assert f"url='{rest}/Ports/FeatureServer/2'" in by_number.source
    # Named, with the number in the URL: that layer, under the name written.
    named = src(f"{rest}/Ports/FeatureServer/1/", "港湾")
    assert named.provider == "arcgisfeatureserver" and named.url == f"{rest}/Ports/FeatureServer/1" and named.name == "港湾"
    # A map service's layer by number; its whole map as a picture.
    assert src(f"{rest}/Base/MapServer", "4").url == f"{rest}/Base/MapServer/4"
    whole = src(f"{rest}/Base/MapServer", "map")
    assert whole.provider == "arcgismapserver" and whole.url == "" and f"url='{rest}/Base/MapServer'" in whole.source
