"""
画像カタログのスクリプト用 API (`plugin.api.catalog`, tsudo 2026-12-11): searching with the conditions as arguments
(every page, waited for on the main thread, or `then`), images by their ids, their files found without a window,
what GDAL reads of a file's head, and raster layers not added to the map that Processing takes as the catalog's images.
"""
import json
import threading
import time
from datetime import date, timedelta

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import (  # noqa: E402
    QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsProcessingContext,
    QgsProcessingFeedback, QgsProject, QgsRectangle, QgsVectorLayer,
)

from mikage.core.catalog.search import record_of  # noqa: E402
from mikage.core.image_joins import ImageJoin  # noqa: E402
from mikage.qgis_io import catalog_io  # noqa: E402
from mikage.qgis_io.catalog_io import IMAGE_FILE  # noqa: E402
from mikage.qgis_io.catalog_script import CatalogFile, CatalogImage, CatalogScriptError, Found  # noqa: E402
from mikage.qgis_io.image_joins_io import LocalJoins, keeper_of  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID, SCENE_ID  # noqa: E402
from mikage.qgis_io.pixel_place import layer_file  # noqa: E402
from mikage.qgis_io.prefs import images as image_prefs  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import DAY, IMAGES, plugin, ring  # noqa: E402,F401 (the fixture)
from mikage.tests.test_qgis_catalog_cross import three_catalogs  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")


def ids(records) -> list[str]:
    return [r.id for r in records]


def with_config(tmp_path, p, **catalog):
    """The fixture's catalog with more of its settings (`maxResults`…)."""
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["imageCatalogs"][0].update(catalog)
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    p.context.reload()
    assert p.api.problems == [], p.api.problems


def test_a_search_takes_its_conditions_as_arguments_and_reads_every_page(plugin, tmp_path, monkeypatch):
    p, iface, folder, fake, layer = plugin
    layer.ordered = True
    # One image an answer (maxResults 1): every page read all the same, newest first.
    with_config(tmp_path, p, maxResults=1)
    api = p.api.catalog
    assert [c.label for c in api.catalogs()] == ["衛星画像"]
    found = api.search()
    assert isinstance(found, Found) and ids(found) == ["A", "C", "B"] and found.notes == []
    assert all(r.catalog is p.api.config.image_catalogs[0] for r in found)
    # The dock's list is not touched (the screen as it was).
    assert p.api.image_catalog.records == []
    assert ids(api.search(limit=2)) == ["A", "C"]
    assert ids(api.search(sensor="S1")) == ["A", "B"]
    assert ids(api.search(sensor=["S2", "S1"])) == ["A", "C", "B"]
    assert ids(api.search(max_angle=11)) == ["A"]
    today = date.today()
    assert ids(api.search(acquired_from=(today - timedelta(days=16)).isoformat(), acquired_to=(today - timedelta(days=9)).isoformat())) == ["A", "C"]
    assert ids(api.search(acquired_from=f"{(today - timedelta(days=16)).isoformat()} 00:00")) == ["A", "C"]
    assert ids(api.search(where="OFF_NADIR > 11")) == ["C", "B"]
    # Over an area: [west, south, east, north], WKT, a geometry in another CRS, a ring, a layer (its selection).
    box = [139.77, 35.51, 139.79, 35.52]
    assert ids(api.search(area=box)) == ["A", "B"]
    assert ids(api.search(area="POLYGON((139.71 35.61, 139.72 35.61, 139.72 35.62, 139.71 35.61))")) == ["A", "C", "B"]
    mercator = QgsCoordinateReferenceSystem("EPSG:3857")
    shape = QgsGeometry.fromRect(QgsRectangle(*box))
    shape.transform(QgsCoordinateTransform(WGS84, mercator, QgsProject.instance()))
    assert ids(api.search(area=shape, crs=mercator)) == ["A", "B"]
    assert ids(api.search(area=[[139.61, 35.51], [139.62, 35.51], [139.62, 35.52]])) == ["A"]
    areas = QgsVectorLayer("Polygon?crs=EPSG:4326", "範囲", "memory")
    from qgis.core import QgsFeature

    for wkt in ("POLYGON((139.61 35.51, 139.62 35.51, 139.62 35.52, 139.61 35.51))",
                "POLYGON((139.71 35.61, 139.72 35.61, 139.72 35.62, 139.71 35.61))"):
        f = QgsFeature()
        f.setGeometry(QgsGeometry.fromWkt(wkt))
        areas.dataProvider().addFeature(f)
    assert ids(api.search(area=areas)) == ["A", "C", "B"]
    areas.selectByIds([1])
    assert ids(api.search(area=areas, selected_only=True)) == ["A"]
    areas.removeSelection()
    with pytest.raises(ValueError, match="選択した地物なし"):
        api.search(area=areas, selected_only=True)
    # Wrong names and values: said at once, nothing asked.
    asked = len(fake.asked)
    with pytest.raises(TypeError, match="sensors"):
        api.search(sensors="S1")
    with pytest.raises(ValueError, match="acquired_from"):
        api.search(acquired_from="11/1")
    with pytest.raises(ValueError, match="「光学」がない"):
        api.search(catalog="光学")
    assert len(fake.asked) == asked
    # The server failing: the reason, as the screens say it.
    from mikage.core.esri import EsriError

    monkeypatch.setattr(fake, "found", lambda *a: (_ for _ in ()).throw(EsriError("boom")))
    with pytest.raises(CatalogScriptError, match="画像カタログの検索に失敗"):
        api.search(sensor="S1")


def test_then_gives_the_task_at_once_and_off_the_main_thread_it_runs_there(plugin, monkeypatch):
    p, iface, folder, fake, layer = plugin
    api = p.api.catalog
    got = []
    task = api.search(sensor="S1", then=got.append)
    assert task is not None and got == []
    assert wait_for(lambda: got)
    assert sorted(ids(got[0])) == ["A", "B"]
    # A catalog by its URL; a failure to `failed`, with its reason.
    failures = []
    from mikage.core.esri import EsriError

    with monkeypatch.context() as m:
        m.setattr(fake, "found", lambda *a: (_ for _ in ()).throw(EsriError("boom")))
        api.search(catalog=IMAGES, then=got.append, failed=failures.append)
        assert wait_for(lambda: failures)
    assert len(got) == 1 and "E104" in failures[0]
    # In a thread of the script's own (as in a Processing algorithm): run there, no task.
    out = {}
    worker = threading.Thread(target=lambda: out.update(found=api.records_by_ids(["C", "Z", "A"])))
    worker.start()
    worker.join(30)
    assert ids(out["found"]) == ["C", "A"] and out["found"].missing == ["Z"]


def test_every_catalog_at_once_puts_a_groups_versions_together(plugin, tmp_path):
    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake)
    api = p.api.catalog
    found = api.search()
    # 画像あり's A and 台帳's a one image (its file's version), レーダー's A another; newest first.
    assert [(r.id, r.catalog.label) for r in found] == [
        ("R1", "レーダー"), ("A", "レーダー"), ("E", "台帳"), ("A", "画像あり"), ("C", "画像あり"), ("B", "画像あり")]
    assert [v.catalog.label for v in found[3].other_versions] == ["台帳"]
    # A condition a catalog cannot apply: that one left out and named.
    found = api.search(sensor="S1")
    assert ids(found) == ["A", "B"] and found.notes == ["台帳: センサーの属性がないため対象外", "レーダー: センサーの属性がないため対象外"]
    # A group by its name, a catalog by its label or URL; one that cannot apply a condition: refused.
    assert [(r.id, r.catalog.label) for r in api.search(catalog="衛星画像", max_angle=10.5)] == [("E", "台帳"), ("A", "画像あり")]
    assert ids(api.search(catalog="レーダー")) == ["R1", "A"]
    with pytest.raises(CatalogScriptError, match="センサーの属性がない"):
        api.search(catalog="レーダー", sensor="S1")
    # By id: the version with files first, then the others.
    found = api.records_by_ids(["E", "A", "R1", "Q"])
    assert [(r.id, r.catalog.label) for r in found] == [("E", "台帳"), ("A", "画像あり"), ("R1", "レーダー")] and found.missing == ["Q"]
    assert [r.catalog.label for r in api.records_by_ids("A", catalog="レーダー")] == ["レーダー"]


def test_images_find_their_files_without_a_window_and_layers_are_not_added_to_the_map(plugin, tmp_path, monkeypatch):
    p, iface, folder, fake, _ = plugin
    api = p.api.catalog
    monkeypatch.setattr(catalog_io, "scan_folder", lambda *a, **k: pytest.fail("a window"))
    records = {r.id: r for r in api.search()}
    # No folder chosen on this PC for \\nas\images: said, no window; an image without its place, or at a URL.
    a, b, c = api.images([records["A"], records["B"], records["C"]])
    assert (a.image_id, a.files, a.ok) == ("A", [], False) and "フォルダが未選択" in a.problem
    assert b.ok and b.files == [CatalogFile("https://x.example/b.tif", "b.tif", True, "", records["B"])]
    assert "場所が分からない" in c.problem
    # Chosen once (as the dock's 「開く」 asks it): found.
    image_prefs.set_path_folder("\\\\nas\\images", str(folder))
    [a] = api.images(records["A"])
    assert a.ok and [(f.path, f.file, f.is_url) for f in a.files] == [(str(folder / "2026" / "A.TIF"), "A.TIF", False)]
    # What GDAL reads of its head: no pixels, nothing on the map.
    [info] = api.raster_info(a)
    assert (info.image_id, info.file, info.width, info.height, info.bands, info.data_type) == ("A", "A.TIF", 20, 20, 1, "Byte")
    assert (info.crs_authid, info.placed_by, info.gcps, info.rpc, info.problem) == ("EPSG:4326", "geotransform", 0, False, "")
    assert info.bbox == pytest.approx((139.6, 35.5, 139.8, 35.7))
    assert info.footprint[0] == pytest.approx([139.6, 35.7]) and info.footprint[2] == pytest.approx([139.8, 35.5])
    assert info.resolution_m == pytest.approx(1000, rel=0.15)
    assert api.raster_info(str(tmp_path / "none.tif"))[0].problem.startswith("開けない")
    # Its layer: marked as the catalog marks it, not in the project, not in 「最近開いた画像」.
    [layer] = api.layers(a)
    assert layer.isValid() and layer.name() == "A" and layer.customProperty(IMAGE_ID) == "A"
    assert layer_file(layer) == a.files[0].file
    assert QgsProject.instance().mapLayer(layer.id()) is None
    assert "A" not in [e.image_id for e in catalog_io.opened_images().items()]
    assert api.layers(c) == []
    # A record whose path is a folder: its images by its sensor's patterns (all of them), IMAGE_FILE below it.
    scene = folder / "2026" / "Scene_D"
    for rel in ("PAN/b_P.TIF", "PAN/a_P.tif", "MS/a_M.tif"):
        (scene / rel).parent.mkdir(parents=True, exist_ok=True)
        geotiff(scene / rel)
    catalog = p.api.config.image_catalogs[0]
    d = record_of({"attributes": {"IMG_ID": "D", "SENSOR": "S1", "PATH": "\\\\nas\\images\\2026\\scene_d"}}, catalog.fields)
    [image] = api.images([d])
    assert [f.file for f in image.files] == ["PAN/a_P.tif", "PAN/b_P.TIF"]
    layers = api.layers([image])
    assert [(l.name(), l.customProperty(IMAGE_ID), l.customProperty(IMAGE_FILE)) for l in layers] == [
        ("PAN/a_P.tif", "D", "PAN/a_P.tif"), ("PAN/b_P.TIF", "D", "PAN/b_P.TIF")]
    assert [i.file for i in api.raster_info(image)] == ["PAN/a_P.tif", "PAN/b_P.TIF"]


def test_a_joined_images_scenes_are_one_image(plugin, tmp_path):
    p, iface, folder, fake, layer = plugin
    api = p.api.catalog
    image_prefs.set_path_folder("\\\\nas\\images", str(folder))
    now = time.time() * 1000
    for n, x in ((1, 139.6), (2, 139.7)):
        layer.add({"IMG_ID": f"T-{n}", "ACQ": now - 5 * DAY + n * 10_000, "SENSOR": "S1", "OFF_NADIR": 10, "AZ": 100,
                   "PATH": f"\\\\nas\\images\\2026\\t{n}.tif"}, ring(x, 35.5, x + 0.1, 35.7))
        geotiff(folder / "2026" / f"T{n}.TIF")
    keeper = keeper_of(p.context)
    keeper.local = LocalJoins(str(tmp_path / "image_joins.json"))
    keeper.local.save(ImageJoin("T-1", ("T-1", "T-2")))
    # One scene asked: the joined image, its other scene read from the catalog.
    [image] = api.images(api.records_by_ids(["T-2"]))
    assert isinstance(image, CatalogImage) and image.joined and image.image_id == "T-1"
    assert [(f.file, f.scene) for f in image.files] == [("T-1/T1.TIF", "T-1"), ("T-2/T2.TIF", "T-2")]
    layers = api.layers(image)
    assert [(l.customProperty(IMAGE_ID), l.customProperty(SCENE_ID), l.customProperty(IMAGE_FILE)) for l in layers] == [
        ("T-1", "T-1", "T-1/T1.TIF"), ("T-1", "T-2", "T-2/T2.TIF")]
    assert [layer_file(l) for l in layers] == [f.file for f in image.files]


def test_the_pixel_box_tool_takes_the_layers_made_for_a_script(plugin, tmp_path):
    """観測記録をピクセル座標で書き出す: the layers (not on the map) are the catalog's image, its records found by its id."""
    from mikage.processing_provider import train_algorithm
    from mikage.tests.test_qgis_pixel_boxes import Book, record

    p, iface, folder, fake, _ = plugin
    api = p.api.catalog
    image_prefs.set_path_folder("\\\\nas\\images", str(folder))
    [image] = api.images(api.records_by_ids(["A"]))
    layers = api.layers(image)
    # (The plugin's Processing provider, registered as it starts.)
    try:
        train_algorithm.set_book(lambda: Book([record(1, "A", 139.65, 35.65, length=40.0, heading=90.0, width=10.0)]))
        algorithm = QgsApplication.processingRegistry().algorithmById("mikage:records_to_pixel_boxes").create()
        context = QgsProcessingContext()
        context.setProject(QgsProject.instance())
        results, ok = algorithm.run({"IMAGES": layers, "OUTPUT": str(tmp_path / "boxes.geojson")}, context, QgsProcessingFeedback())
        assert ok
        data = json.loads((tmp_path / "boxes.geojson").read_text(encoding="utf-8"))
    finally:
        train_algorithm.set_book(lambda: None)
    assert [i["image_id"] for i in data["mikage"]["images"]] == ["A"]
    [feature] = data["features"]
    assert (feature["properties"]["image_id"], feature["properties"]["image_file"]) == ("A", "A.TIF")
    assert (feature["properties"]["cx"], feature["properties"]["cy"]) == pytest.approx((5, 5), abs=0.01)
    assert QgsProject.instance().mapLayer(layers[0].id()) is None
