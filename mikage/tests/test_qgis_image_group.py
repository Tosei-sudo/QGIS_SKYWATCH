"""
An image of several files chosen as its group in the layer panel (tsudo 2026-12-08: 「複数の画像を開いたとき、いま
最後に追加されたラスターが選択されているから、これをグループを選択にしてほしい」): opened from the catalog, chosen
again when open already, and gone to by 観測記録 (◀ ▶), so 画像補正 and 位置ずらし take all of its files. An image of
one file is chosen as its layer, as before.
"""
from types import SimpleNamespace

import pytest

pytest.importorskip("qgis.core")

from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsLayerTreeGroup, QgsProject, QgsRasterLayer, QgsVectorLayer  # noqa: E402

from mikage.core.catalog.search import record_of  # noqa: E402
from mikage.qgis_io import image_group  # noqa: E402
from mikage.qgis_io.catalog_io import add_record_layers, choose_open  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for, with_layer_panel  # noqa: E402
from mikage.tests.test_qgis_catalog import plugin, searched  # noqa: E402,F401
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402


def raster(tmp_path, name, image_id=None, west=139.6):
    layer = QgsRasterLayer(geotiff(tmp_path / f"{name}.tif", west=west), name)
    assert layer.isValid()
    if image_id:
        layer.setCustomProperty(IMAGE_ID, image_id)
    return layer


@pytest.fixture
def panel(monkeypatch):
    import qgis.utils

    iface = FakeIface()
    view = with_layer_panel(iface)
    monkeypatch.setattr(qgis.utils, "iface", iface)
    yield iface, view
    QgsProject.instance().removeAllMapLayers()
    QgsProject.instance().layerTreeRoot().removeAllChildren()


def test_a_record_of_several_files_opened_has_its_group_chosen(tmp_path, panel):
    iface, view = panel
    root = QgsProject.instance().layerTreeRoot()
    chosen = []
    iface.currentLayerChanged.connect(chosen.append)
    a, b = raster(tmp_path, "a", "D"), raster(tmp_path, "b", "D")
    add_record_layers([a, b], SimpleNamespace(id="D"))
    group = root.findGroup("D")
    # The group, not one of its files: no layer active (as QGIS with a group chosen). The first was active just
    # before, so what follows the active layer (観測記録, AI 結果) went to the image.
    assert view.currentNode() is group and iface.activeLayer() is None
    assert chosen == [a, None]
    assert image_group.chosen_group(iface) is group and image_group.group_chosen(iface, [a, b])
    assert image_group.chosen_image_layers(iface) == [a, b]
    # An image of one file: its layer, as before.
    e = raster(tmp_path, "e", "E")
    add_record_layers([e], SimpleNamespace(id="E"))
    assert iface.activeLayer() is e and image_group.chosen_group(iface) is None and image_group.chosen_image_layers(iface) == []
    # Open already, opened again: its group again; one of its files opened again alone: that file.
    choose_open([a, b])
    assert view.currentNode() is group and iface.activeLayer() is None
    choose_open([b])
    assert iface.activeLayer() is b


def test_the_group_stands_for_the_image_only_when_it_holds_its_files_and_no_other_image(tmp_path, panel):
    root = QgsProject.instance().layerTreeRoot()
    project = QgsProject.instance()
    a, b, c = raster(tmp_path, "a", "D"), raster(tmp_path, "b", "D"), raster(tmp_path, "c", "F")
    group = root.insertGroup(0, "D")
    for layer in (a, b):
        project.addMapLayer(layer, False)
        group.addLayer(layer)
    assert image_group.group_of([a, b]) is group
    assert image_group.group_of([a]) is None
    # Its AI results beside its files: still the image's group.
    results = QgsVectorLayer("Polygon?crs=EPSG:4326", "AI 結果", "memory")
    project.addMapLayer(results, False)
    group.insertLayer(0, results)
    assert image_group.group_of([a, b]) is group
    # Another image in it (in a group inside too): not the image's.
    inner = group.addGroup("中")
    project.addMapLayer(c, False)
    inner.addLayer(c)
    assert image_group.group_of([a, b]) is None
    inner.removeAllChildren()
    assert image_group.group_of([a, b]) is group
    # Its files in different groups, or at the top level: none.
    other = root.insertGroup(0, "ほか")
    other.addLayer(b)
    group.removeLayer(b)
    assert image_group.group_of([a, b]) is None
    root.insertLayer(0, a)
    group.removeLayer(a)
    root.insertLayer(0, b)
    other.removeLayer(b)
    assert image_group.group_of([a, b]) is None
    # Without the layer panel (the tests' stand-in): its first layer.
    bare = FakeIface()
    group2 = root.insertGroup(0, "D2")
    for layer in (a, b):
        group2.addLayer(layer)
    for layer in (a, b):
        root.removeLayer(layer)
    assert image_group.group_of([a, b]) is group2
    image_group.choose(bare, [a, b])
    assert bare.activeLayer() is a


def test_the_image_of_several_files_opened_and_gone_to_has_its_group_chosen(plugin, monkeypatch):
    import qgis.utils

    p, iface, folder, fake, _ = plugin
    view = with_layer_panel(iface)
    monkeypatch.setattr(qgis.utils, "iface", iface)
    root = QgsProject.instance().layerTreeRoot()
    dock, obs = p.api.image_catalog, p.api.observation_dock
    searched(dock)
    # Both kept open (「前の画像を閉じる」 would close the one before).
    dock.close_previous.setChecked(False)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: files)
    scene = folder / "2026" / "Scene_D"
    for rel in ("PAN/a_P.tif", "PAN/b_P.tif"):
        (scene / rel).parent.mkdir(parents=True, exist_ok=True)
        geotiff(scene / rel)
    (folder / "2026" / "Scene_E" / "PAN").mkdir(parents=True)
    geotiff(folder / "2026" / "Scene_E" / "PAN" / "a_P.tif")
    fields = dock._shown_catalog.fields
    d = record_of({"attributes": {"IMG_ID": "D", "SENSOR": "S1", "PATH": "\\\\nas\\images\\2026\\scene_d"}}, fields)
    e = record_of({"attributes": {"IMG_ID": "E", "SENSOR": "S1", "PATH": "\\\\nas\\images\\2026\\scene_e"}}, fields)
    # A folder's two files: their group chosen, 観測記録 on the image.
    d_layers = dock.open_records([d])
    assert len(d_layers) == 2
    group = root.findGroup("D")
    assert isinstance(group, QgsLayerTreeGroup) and view.currentNode() is group and iface.activeLayer() is None
    assert wait_for(lambda: obs.book is not None and obs.book.current is not None and obs.book.current.id == "D")
    # One file: its layer, as before.
    [e_layer] = dock.open_records([e])
    assert iface.activeLayer() is e_layer
    assert wait_for(lambda: obs.book.current.id == "E")
    # Back to D with ◀: its group again.
    obs.step(-1)
    assert obs.book.current.id == "D"
    assert view.currentNode() is root.findGroup("D") and iface.activeLayer() is None
    # And on to E: its layer.
    obs.step(1)
    assert obs.book.current.id == "E" and iface.activeLayer() is e_layer
    # A file of D chosen by hand: 観測記録 goes to D, and that file stays the one chosen.
    iface.setActiveLayer(d_layers[1])
    assert wait_for(lambda: obs.book.current.id == "D")
    assert iface.activeLayer() is d_layers[1]
    # Shown, gone to D under E: D's group is drawn over E (image_order.bring_up: a copy of the group put there)
    # and stays the one chosen.
    obs.show()
    obs.step(1)
    assert obs.book.current.id == "E" and iface.activeLayer() is e_layer
    obs.step(-1)
    assert wait_for(lambda: root.children().index(root.findGroup("D")) < root.children().index(root.findLayer(e_layer.id())))
    assert view.currentNode() is root.findGroup("D") and iface.activeLayer() is None
    assert obs.book.current.id == "D"
