"""
The AI results of an image (ui/ai_results_feed.py, shown by 観測記録: test_qgis_obs_ai.py): an image opened from the
catalog brings its results from two stand-in Esri layers (polygons and points), listed and drawn; the lowest score
hides the weak ones; the list and the map choose together; the chosen ones and then the rest are recorded as
observations once, a polygon at its point inside with its long side; another image replaces the layers.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsSettings, QgsWkbTypes  # noqa: E402

from mikage.core.ai.review import ACCEPTED, REJECTED_STATE  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.obs.ai_origin import AiOrigin  # noqa: E402
from mikage.core.obs.flows import living  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.ai_results_io import RESULTS_OF  # noqa: E402
from mikage.qgis_io.catalog_io import CATALOG_URL  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for, with_layer_panel  # noqa: E402
from mikage.features.ai import Ai  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

POLYGONS = "https://example.com/arcgis/rest/services/AI/FeatureServer/0"
POINTS = "https://example.com/arcgis/rest/services/AI/FeatureServer/1"
CATALOG = "https://example.com/arcgis/rest/services/Catalog/FeatureServer/0"


def box(lon, lat, dx, dy):
    """An Esri polygon of a box (clockwise)."""
    return {"rings": [[[lon, lat], [lon, lat + dy], [lon + dx, lat + dy], [lon + dx, lat], [lon, lat]]], "spatialReference": {"wkid": 4326}}


@pytest.fixture
def plugin(tmp_path, monkeypatch, request):
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    # More of the settings file (indirect parameters): "top" its keys, "ships" the first source's.
    more = getattr(request, "param", {})
    more, panel = ({}, True) if more == "panel" else (more, False)
    config = {"aiResultSources": [
        {"label": "船舶検出", "url": POLYGONS, "fields": {"imageId": "IMAGE_ID", "class": "CLS", "score": "SCORE", "id": "DET_ID"},
         "kinds": {"ship": "船舶"}, "activity": "停泊", "confidence": "推定", **more.get("ships", {})},
        {"label": "車両点", "url": POINTS, "fields": {"imageId": "IMG", "class": "CLS", "name": "NAME"}},
    ], **more.get("top", {})}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    fake = FakeEsri()
    polygons = fake.add_layer(POLYGONS, FakeLayer({"IMAGE_ID": "esriFieldTypeString", "CLS": "esriFieldTypeString", "SCORE": "esriFieldTypeDouble",
                                                   "DET_ID": "esriFieldTypeString", "MODEL": "esriFieldTypeString", "JOB_ID": "esriFieldTypeString"},
                                                 "esriGeometryPolygon"))
    # A ship about 100 m by 20 m off Tokyo Bay's shore, a weak one, and one in another image.
    polygons.add({"IMAGE_ID": "IMG1", "CLS": "ship", "SCORE": 0.9, "DET_ID": "d-1", "MODEL": "m", "JOB_ID": "j1"}, box(139.70, 35.60, 0.0011, 0.00018))
    polygons.add({"IMAGE_ID": "IMG1", "CLS": "ship", "SCORE": 0.2, "DET_ID": "d-2", "MODEL": "m", "JOB_ID": "j1"}, box(139.65, 35.62, 0.0003, 0.0003))
    polygons.add({"IMAGE_ID": "IMG2", "CLS": "ship", "SCORE": 0.8, "DET_ID": "d-3"}, box(139.66, 35.61, 0.0005, 0.0002))
    # The ship of IMG1 again, about 10 m east.
    polygons.add({"IMAGE_ID": "IMG2", "CLS": "ship", "SCORE": 0.9, "DET_ID": "d-4"}, box(139.7001, 35.60, 0.0011, 0.00018))
    # An image opened by hand: its results under its file name.
    polygons.add({"IMAGE_ID": "hand.tif", "CLS": "ship", "SCORE": 0.7, "DET_ID": "d-5"}, box(139.68, 35.60, 0.0011, 0.00018))
    points = fake.add_layer(POINTS, FakeLayer({"IMG": "esriFieldTypeString", "CLS": "esriFieldTypeString", "NAME": "esriFieldTypeString"}))
    points.add({"IMG": "IMG1", "CLS": "car", "NAME": "トラックA"}, {"x": 139.72, "y": 35.65})
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))

    iface = FakeIface()
    if panel:
        with_layer_panel(iface)
    p = small_plugin(iface, Ai, Observations)
    p.initGui()
    assert p.api.problems == [], p.api.problems
    obs = p.api.observation_dock
    obs.show()
    yield p, iface, tmp_path
    p.unload()
    iface.setActiveLayer(None)
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def open_catalog_image(tmp_path, image_id: str) -> QgsRasterLayer:
    """An image as the catalog opens it (its id and catalog on the layer)."""
    layer = QgsRasterLayer(geotiff(tmp_path / f"{image_id}.tif", "2026-10-01T01:00:00Z"), image_id)
    assert layer.isValid()
    layer.setCustomProperty(IMAGE_ID, image_id)
    layer.setCustomProperty(CATALOG_URL, CATALOG)
    QgsProject.instance().addMapLayer(layer)
    return layer


def recorded(dock) -> list[bool]:
    """Whether each result listed is recorded already."""
    return [dock.state(i) == ACCEPTED for i in range(len(dock.rows))]


def result_layers():
    return sorted((layer for layer in QgsProject.instance().mapLayers().values() if layer.customProperty(RESULTS_OF)), key=lambda x: x.name())


def test_results_of_the_image_are_shown_and_recorded_once(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    image = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(image)
    assert wait_for(lambda: len(dock.rows) == 3)
    assert dock.image_id == "IMG1"
    assert [(s.label, r.cls, r.key) for s, r in dock.rows] == [("船舶検出", "ship", "d-1"), ("船舶検出", "ship", "d-2"), ("車両点", "car", "1")]
    layers = result_layers()
    assert [(layer.name(), layer.geometryType(), layer.featureCount()) for layer in layers] == [
        ("外部 AI 結果 船舶検出（IMG1）", QgsWkbTypes.GeometryType.PolygonGeometry, 2),
        ("外部 AI 結果 車両点（IMG1）", QgsWkbTypes.GeometryType.PointGeometry, 1),
    ]

    dock.set_least(0.5)
    assert [r.key for _s, r in dock.rows] == ["d-1", "1"]
    assert result_layers()[0].featureCount() == 1
    # The list chooses on the map, the map in the list.
    dock.choose([0])
    polygons, points = result_layers()
    assert polygons.selectedFeatureCount() == 1 and points.selectedFeatureCount() == 0
    points.selectByIds([f.id() for f in points.getFeatures()])
    assert dock.selected_rows() == [0, 1]
    points.removeSelection()
    assert dock.selected_rows() == [0]

    book = p.api.observation_dock.book
    saved = dock.import_rows(dock.selected_rows())
    assert len(saved) == 1
    o = saved[0]
    assert (o.image_id, o.kind, o.activity, o.confidence, o.object_name) == ("IMG1", "船舶", "停泊", "推定", "船舶")
    # Where it came from in its own columns, the note left empty for the person (2026-11-27).
    assert o.note == "" and o.ai == AiOrigin("外部AI", "船舶検出", "d-1", 0.9)
    # The observations' list says so in 出どころ (all of it when pointed at), the form in a line of its own.
    obs = p.api.observation_dock
    obs.render()
    [row] = [r for r, key in enumerate(obs._row_keys) if key == f"o:{o.id}"]
    assert obs.table.horizontalHeaderItem(1).text() == "出どころ" and obs.table.item(row, 1).text() == "外部AI 0.90"
    assert obs.table.item(row, 1).toolTip() == "外部AI（確信度 0.90・船舶検出 #d-1）"
    obs.open_form(o.lon, o.lat, editing=o)
    assert obs.origin_text.isVisibleTo(obs.detail_page) and obs.origin_text.text() == "外部AI（確信度 0.90・船舶検出 #d-1）"
    obs.close_form()
    obs.open_form(139.75, 35.65)
    assert not obs.origin_text.isVisibleTo(obs.form)
    obs.close_form()
    # The point inside the polygon, its long side (about 100 m) as the length.
    assert QgsGeometry.fromPolygonXY([[QgsPointXY(*xy) for xy in box(139.70, 35.60, 0.0011, 0.00018)["rings"][0]]]).contains(
        QgsGeometry.fromPointXY(QgsPointXY(o.lon, o.lat)))
    assert 95 < o.length < 105
    assert recorded(dock) == [True, False]
    assert [f["imported"] for f in result_layers()[0].getFeatures()] == [1]

    # The rest: only the point, of a class name the classification does not have. Which class it is is asked
    # (分類の必須化, 2026-12-24); none chosen, it is left out.
    asked = []
    dock.ask_classes = lambda _parent, names, taxa: asked.append(names)
    assert dock.kind_text(1) == "car（分類体系になし）"
    assert dock.import_rows(list(range(len(dock.rows)))) == [] and asked == [[("car", 1)]]
    assert dock.status == "取り込みなし: 分類が未選択（1 件）"
    dock.ask_classes = lambda _parent, _names, taxa: {"car": "車両"} if "車両" in [t.path[0] for t in taxa] else None
    saved = dock.import_rows(list(range(len(dock.rows))))
    assert [(o.object_name, o.kind, o.lon, o.lat) for o in saved] == [("トラックA", "車両", 139.72, 35.65)]
    assert dock.kind_text(1) == "車両"
    assert dock.import_rows(list(range(len(dock.rows)))) == []
    assert dock.status == "取り込む結果なし（取り込み済み・誤検出・位置なしのいずれか）"
    assert len(living(book.records)) == 2

    # Shown again later (read from the cache), the recorded ones stay marked.
    dock.set_least(0)
    assert recorded(dock) == [True, False, True]

    # Another image: its results replace the layers.
    other = open_catalog_image(tmp_path, "IMG2")
    assert wait_for(lambda: dock.image_id == "IMG2" and [r.key for _s, r in dock.rows] == ["d-3", "d-4"])
    assert [layer.name() for layer in result_layers()] == ["外部 AI 結果 船舶検出（IMG2）"]
    # Back to the first: from the cache (a moment later), without asking again.
    iface.setActiveLayer(image)
    assert dock.image_id == "IMG1" and dock.image_id in dock.cache
    assert wait_for(lambda: len(dock.rows) == 3)
    assert other.isValid()


def test_an_image_not_from_the_catalog_reads_by_its_file_name_and_importing_needs_the_image(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    obs = p.api.observation_dock
    obs.hide()
    plain = QgsRasterLayer(geotiff(tmp_path / "plain.tif", "2026-10-01T01:00:00Z"), "plain")
    QgsProject.instance().addMapLayer(plain)
    iface.setActiveLayer(plain)
    # Asked by its file name: nothing there, and 観測記録 stays hidden.
    assert wait_for(lambda: dock.image_id == "plain.tif" and "plain.tif" in dock.cache)
    assert dock.rows == [] and obs.isHidden()
    # One with results: 観測記録 comes with them, and they are recorded on the image (its id, the file name, as the observation book's).
    hand = QgsRasterLayer(geotiff(tmp_path / "hand.tif", "2026-10-01T01:00:00Z"), "hand")
    QgsProject.instance().addMapLayer(hand)
    assert wait_for(lambda: len(dock.rows) == 1)
    assert not obs.isHidden() and dock.rows[0][1].key == "d-5"
    iface.setActiveLayer(hand)
    made = dock.import_rows([0])
    assert [o.image_id for o in made] == ["hand.tif"]
    # A web basemap is no image to ask of.
    from mikage.ui.ai_results_feed import source_image_id

    web = QgsRasterLayer("type=xyz&url=https://tile.openstreetmap.org/{z}/{x}/{y}.png", "osm", "wms")
    assert source_image_id(web) is None
    # Results of an image that is not open cannot be recorded.
    dock.load("IMG2")
    assert wait_for(lambda: len(dock.rows) == 2)
    assert dock.import_rows([0]) == []
    assert dock.status == "画像 IMG2 は観測記録の画像一覧になし（先に画像を開く）"


def test_the_results_go_just_above_their_image_in_its_group(plugin):
    """
    tsudo 2026-11-26: 「前の画像を閉じる」 takes the group of a record's files
    out once it is empty; the results drawn in it were left there, and the
    group with them. They go just above their image, in its group, and not in
    the group of the image chosen before.
    """
    from qgis.PyQt.QtWidgets import QApplication

    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    # The results of IMG2 read once (shown again from the cache, at once, as the next image is added).
    dock.load("IMG2")
    assert wait_for(lambda: "IMG2" in dock.cache)
    # A record of several files: in its group, below another file (apart: not brought up over it as it is chosen).
    group = root.addGroup("IMG1")
    other = QgsRasterLayer(geotiff(tmp_path / "other.tif", "2026-10-01T01:00:00Z", west=141.0), "other")
    project.addMapLayer(other, False)
    group.addLayer(other)
    first = QgsRasterLayer(geotiff(tmp_path / "IMG1.tif", "2026-10-01T01:00:00Z"), "IMG1")
    first.setCustomProperty(IMAGE_ID, "IMG1")
    first.setCustomProperty(CATALOG_URL, CATALOG)
    project.addMapLayer(first, False)
    group.addLayer(first)
    iface.setActiveLayer(first)
    assert wait_for(lambda: dock.image_id == "IMG1" and len(result_layers()) == 2)
    assert [n.name() for n in group.children()] == ["other", "外部 AI 結果 船舶検出（IMG1）", "外部 AI 結果 車両点（IMG1）", "IMG1"]
    # The next image, added as the catalog adds one (in the layer tree just after the project): its results above it, at the top.
    second = QgsRasterLayer(geotiff(tmp_path / "IMG2.tif", "2026-10-01T01:00:00Z"), "IMG2")
    second.setCustomProperty(IMAGE_ID, "IMG2")
    second.setCustomProperty(CATALOG_URL, CATALOG)
    project.addMapLayer(second, False)
    root.insertLayer(0, second)
    QApplication.processEvents()
    assert dock.image_id == "IMG2"
    assert [n.name() for n in group.children()] == ["other", "IMG1"]
    assert [n.name() for n in root.children()][:2] == ["外部 AI 結果 船舶検出（IMG2）", "IMG2"]


@pytest.mark.parametrize("plugin", ["panel"], indirect=True)
def test_a_result_layer_chosen_and_removed_is_removed_once(plugin):
    """
    2026-12-28 (ありえない操作の検証): the results layer of an image chosen in the layer panel, then removed: QGIS hands
    the choice to the layer above it, another image's, in the middle of the removal. That image's results, read before,
    were drawn at once there, which took the same layer out a second time: QGIS stopped. Opening an image read before
    did the same.
    """
    from qgis.PyQt.QtWidgets import QApplication

    p, iface, tmp_path = plugin
    feed = p.api.ai_results
    project, root = QgsProject.instance(), QgsProject.instance().layerTreeRoot()
    p.api.observation_dock.hide()  # (The dock brings the image chosen up over the others.)
    second = open_catalog_image(tmp_path, "IMG2")
    iface.setActiveLayer(second)
    assert wait_for(lambda: "IMG2" in feed.cache and len(result_layers()) == 1)
    first = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(first)
    assert wait_for(lambda: "IMG1" in feed.cache and len(result_layers()) == 2)
    # IMG2 dragged to the top of the panel, over the results of IMG1.
    node = root.findLayer(second.id())
    root.insertChildNode(0, node.clone())
    root.removeChildNode(node)
    assert [n.name() for n in root.findLayers()] == ["IMG2", "外部 AI 結果 船舶検出（IMG1）", "外部 AI 結果 車両点（IMG1）", "IMG1"]
    #: Each layer said to go, as QGIS says it; a second time while it goes is what stopped QGIS.
    going = []
    project.layersWillBeRemoved.connect(going.extend)

    # The layer of the results drawn again (下限 changed) while chosen: the image shown stays the one shown.
    iface.setActiveLayer(result_layers()[0])
    feed.set_least(0.5)
    QApplication.processEvents()
    assert feed.image_id == "IMG1" and iface.activeLayer() is first and len(result_layers()) == 2

    # Removed by hand while chosen: the choice goes to the image above, and its results are shown.
    iface.setActiveLayer(result_layers()[0])
    project.removeMapLayer(result_layers()[0].id())
    assert wait_for(lambda: feed.image_id == "IMG2" and [x.name() for x in result_layers()] == ["外部 AI 結果 船舶検出（IMG2）"])

    # An image read before opened while the results layer of the one shown is chosen.
    project.removeMapLayer(first.id())
    iface.setActiveLayer(result_layers()[0])
    again = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(again)
    assert wait_for(lambda: feed.image_id == "IMG1" and len(result_layers()) == 2)
    assert len(going) == len(set(going))

    # The image and its results copied together (「レイヤを複製」): the image's copy added takes no results out while
    # QGIS still has those to copy.
    drawn = [x.id() for x in result_layers()]
    copy = again.clone()
    project.addMapLayer(copy)
    assert [x.id() for x in result_layers()] == drawn
    assert wait_for(lambda: len(result_layers()) == 2 and not {x.id() for x in result_layers()} & set(drawn))
    project.layersWillBeRemoved.disconnect(going.extend)


def test_closing_the_image_takes_its_result_layers_with_it(plugin):
    """
    tsudo 2026-11-27 「外部AIの結果ドック、画像をアンロードしたらそこから
    読み込んだやつも消してほしい」: an image taken out of the project by hand
    (削除 in the layer list) takes the result layers the dock drew for it, as
    「前の画像を閉じる」 does: not while another file of the image stays open,
    nor a layer with edits not saved; the plugin's own detection stays. The
    list is emptied; opening the image again shows them again (from the cache).
    """
    from qgis.PyQt.QtWidgets import QApplication

    from mikage.tests.test_qgis_close_previous import detection

    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    project = QgsProject.instance()
    # A record of two files, and the plugin's own detection of the image.
    first = open_catalog_image(tmp_path, "IMG1")
    second = QgsRasterLayer(geotiff(tmp_path / "IMG1-2.tif", "2026-10-01T01:00:00Z", west=139.8), "IMG1-2")
    second.setCustomProperty(IMAGE_ID, "IMG1")
    second.setCustomProperty(CATALOG_URL, CATALOG)
    project.addMapLayer(second)
    own = project.addMapLayer(detection("物体検出（船舶）", "IMG1"))
    iface.setActiveLayer(first)
    assert wait_for(lambda: dock.image_id == "IMG1" and len(result_layers()) == 2 and len(dock.rows) == 4)

    # One file closed: the other still shows the image.
    project.removeMapLayer(second.id())
    QApplication.processEvents()
    assert len(result_layers()) == 2 and dock.image_id == "IMG1" and len(dock.rows) == 4
    # The last one: its results go (a moment later), the detection stays, nothing listed.
    project.removeMapLayer(first.id())
    assert dock.image_id is None and dock.rows == []
    # The layer QGIS chooses next as the image goes, the detection of it, does not show the image again.
    iface.setActiveLayer(own)
    assert wait_for(lambda: result_layers() == [])
    QApplication.processEvents()
    assert result_layers() == [] and dock.image_id is None
    assert project.mapLayer(own.id()) is own
    assert dock.status == "画像 IMG1 を閉じたため、その結果の表示を終了"

    # Opened again: shown again, from the cache.
    again = open_catalog_image(tmp_path, "IMG1")
    assert wait_for(lambda: dock.image_id == "IMG1" and len(result_layers()) == 2)
    # A results layer being edited, changes not saved: kept.
    edited = result_layers()[0]
    assert edited.startEditing()
    edited.changeAttributeValue(next(edited.getFeatures()).id(), edited.fields().indexOf("class"), "boat")
    assert edited.isModified()
    project.removeMapLayer(again.id())
    assert wait_for(lambda: len(result_layers()) == 1)
    assert result_layers() == [edited]
    edited.rollBack()


def test_a_result_near_a_thing_of_the_image_before_is_recorded_as_it(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    book = p.api.observation_dock.book
    first = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(first)
    assert wait_for(lambda: len(dock.rows) == 3)
    [ship] = dock.import_rows([0])
    second = open_catalog_image(tmp_path, "IMG2")
    iface.setActiveLayer(second)
    assert wait_for(lambda: dock.image_id == "IMG2" and len(dock.rows) == 2)
    # d-4 is the ship of IMG1 (sure); d-3 is far from it.
    assert list(dock.continued) == [1] and dock.continued[1].tier == "auto"
    assert dock.chosen_carry(1).object_id == ship.object_id and dock.chosen_carry(0) is None
    assert "継続 1 件" in dock.status
    saved = dock.import_rows([0, 1])
    assert [(o.object_id == ship.object_id, o.object_name) for o in saved] == [(False, "船舶"), (True, "船舶")]
    assert (saved[1].ai.result_id, saved[1].ai.continuation, saved[1].note) == ("d-4", "自動継続", "")
    assert dock.status == "2 件を観測記録に取り込み（継続 1 件）"
    assert [o.image_id for o in living(book.records) if o.object_id == ship.object_id] == ["IMG1", "IMG2"]


def test_the_thing_to_continue_can_be_chosen_or_left_new(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    first = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(first)
    assert wait_for(lambda: len(dock.rows) == 3)
    [ship] = dock.import_rows([0])
    second = open_catalog_image(tmp_path, "IMG2")
    iface.setActiveLayer(second)
    assert wait_for(lambda: dock.image_id == "IMG2" and len(dock.rows) == 2)
    # Left new, chosen by hand.
    dock.pick(dock.rows[1][1].tag, "")
    [o] = dock.import_rows([1])
    assert o.object_name == "船舶" and o.object_id != ship.object_id and o.ai.continuation == ""


INSIDE_AI = {"rules": [{"label": "AIの範囲の中", "recordInAi": True, "kind": "related"}], "candidateRadius": 0}


@pytest.mark.parametrize("plugin", [{"top": {"aiContinuation": INSIDE_AI}}, {"top": {"aiContinuation": False}, "ships": {"continuation": INSIDE_AI}}],
                         indirect=True, ids=["aiContinuation", "the source's own"])
def test_a_rule_of_the_settings_file_decides_what_continues(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    first = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(first)
    assert wait_for(lambda: len(dock.rows) == 3)
    [ship] = dock.import_rows([0])
    second = open_catalog_image(tmp_path, "IMG2")
    iface.setActiveLayer(second)
    assert wait_for(lambda: dock.image_id == "IMG2" and len(dock.rows) == 2)
    # The ship of IMG1 is inside d-4's polygon: the rule holds (and nothing is offered beyond it: d-3 is far).
    assert list(dock.continued) == [1] and dock.continued[1].tier == "auto"
    assert dock.continued[1].options[0].rule.label == "AIの範囲の中"
    obs = p.api.observation_dock
    assert wait_for(lambda: f"c:{ship.object_id}" in obs._row_keys and not obs._ai_timer.isActive())
    assert "継続の判定のルール「AIの範囲の中」に該当\n" in obs.table.item(obs._row_keys.index(f"c:{ship.object_id}"), 1).toolTip()
    saved = dock.import_rows([1])
    assert saved[0].object_id == ship.object_id and saved[0].ai.continuation == "自動継続:AIの範囲の中"


@pytest.mark.parametrize("plugin", [{"ships": {"fields": {"imageId": "IMAGE_ID", "class": "CLS", "score": "SCORE", "id": "DET_ID", "model": "MODEL",
                                                          "jobId": "JOB_ID"}}}], indirect=True)
def test_a_model_run_again_takes_the_place_of_its_run_before(plugin):
    """`fields.jobId`: the results of the latest run alone, a place judged wrong in the run before wrong still."""
    p, iface, tmp_path = plugin
    dock, fake = p.api.ai_results, p.context.esri().transport
    image = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(image)
    assert wait_for(lambda: len(dock.rows) == 3)
    assert len(dock.import_rows([0])) == 1 and len(dock.reject_rows([1])) == 1
    for lon, lat, size, det in ((139.70001, 35.60, 0.0011, "r-1"), (139.65001, 35.62, 0.0003, "r-2"), (139.66, 35.61, 0.0003, "r-3")):
        fake.layers[POLYGONS].add({"IMAGE_ID": "IMG1", "CLS": "ship", "SCORE": 0.6, "DET_ID": det, "MODEL": "m", "JOB_ID": "j2"}, box(lon, lat, size, 0.0002))
    dock.load("IMG1", again=True)
    assert wait_for(lambda: [r.key for _s, r in dock.rows] == ["r-1", "r-2", "r-3", "1"])
    # The record made from the run before's is the first's too, the one judged wrong is wrong, the rest is to be looked at.
    assert list(dock.recorded) == [0] and dock.state(1) == REJECTED_STATE and not recorded(dock)[2] and dock.state(2) not in (ACCEPTED, REJECTED_STATE)
    # The judgement taken back: to be looked at again.
    book = p.api.observation_dock.book
    (wrong,) = [a for a in book.areas if a.deleted_at is None]
    book.remove_areas([wrong])
    dock.show_results()
    assert dock.state(1) not in (ACCEPTED, REJECTED_STATE)


@pytest.mark.parametrize("plugin", [{"top": {"aiContinuation": False}}], indirect=True)
def test_matching_can_be_turned_off(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    first = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(first)
    assert wait_for(lambda: len(dock.rows) == 3)
    dock.import_rows([0])
    second = open_catalog_image(tmp_path, "IMG2")
    iface.setActiveLayer(second)
    assert wait_for(lambda: dock.image_id == "IMG2" and len(dock.rows) == 2)
    assert dock.continued == {} and dock.chosen_carry(1) is None


def held_read(monkeypatch, image_id: str):
    """
    As qgis_io/network.py on a slow server: the first request for the results of `image_id` waits until its task is
    cancelled, then stops (the reads after it are answered). Its events: `held` once it waits, `gone` once it stopped.
    """
    import threading

    from mikage.qgis_io.tasks import Cancelled, current_feedback

    real = EsriClient.__init__
    held, gone = threading.Event(), threading.Event()

    def slow(self, transport, *args, **kwargs):
        def asked(url, form):
            if image_id in form.get("where", "") and not held.is_set():
                held.set()
                feedback = current_feedback()
                while feedback is not None and not feedback.isCanceled():
                    threading.Event().wait(0.01)
                gone.set()
                raise Cancelled()
            return transport(url, form)

        real(self, asked, *args, **kwargs)

    monkeypatch.setattr(EsriClient, "__init__", slow)
    return held, gone


def test_an_image_whose_read_was_cancelled_by_the_next_one_is_read_again_when_chosen_again(plugin, monkeypatch):
    """
    One image chosen, then another before its results came: the first read is cancelled (the network stops it). It was
    caught per source and kept as the first image's results, 「想定外のエラー［E901］」 with nothing listed, shown when it
    was chosen again (until 最新を取得).
    """
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    held, gone = held_read(monkeypatch, "IMG1")
    # Opened from the catalog: its results read (waiting on the server).
    one = open_catalog_image(tmp_path, "IMG1")
    assert wait_for(held.is_set) and dock.image_id == "IMG1" and dock._task is not None
    # Another opened meanwhile: its results, the first read stopped.
    open_catalog_image(tmp_path, "IMG2")
    assert wait_for(lambda: gone.is_set() and dock._task is None and dock.image_id == "IMG2" and len(dock.rows) == 2), dock.status
    iface.setActiveLayer(one)
    assert wait_for(lambda: dock.image_id == "IMG1" and len(dock.rows) == 3), dock.status
    assert "E901" not in dock.status


def test_the_read_of_an_image_left_for_one_read_before_stops(plugin, monkeypatch):
    """
    An image whose results were read, then another (its read waiting on the server), then the first chosen again: it
    is shown as read, and the read of the image left stops (as when one not read yet is chosen). It went on, the dock's
    read (shown in QGIS's status bar) all the while, its results kept for an image not shown.
    """
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    held, gone = held_read(monkeypatch, "IMG2")
    one = open_catalog_image(tmp_path, "IMG1")
    assert wait_for(lambda: dock._task is None and len(dock.rows) == 3), dock.status
    open_catalog_image(tmp_path, "IMG2")
    assert wait_for(held.is_set) and dock.image_id == "IMG2" and dock._task is not None
    iface.setActiveLayer(one)
    assert dock.image_id == "IMG1" and len(dock.rows) == 3
    assert wait_for(gone.is_set) and dock._task is None
    assert wait_for(lambda: dock.image_id == "IMG1" and len(dock.rows) == 3 and "IMG2" not in dock.cache)
    assert "失敗" not in dock.status
