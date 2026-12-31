"""
結合画像 in QGIS (tsudo 2026-12-09: 分割されたシーンをがっちゃんこ): scenes joined from the catalog's list open as one
image (one group, one image of 観測記録), the list marks them, any scene opens the whole, 「結合を解除」 takes it apart;
kept in the shared table (read in tasks) or on this PC.
"""
import dataclasses
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject  # noqa: E402
from qgis.PyQt.QtWidgets import QMessageBox  # noqa: E402

from mikage.core.config import parse_config  # noqa: E402
from mikage.core.image_joins import ImageJoin  # noqa: E402
from mikage.qgis_io import image_joins_io  # noqa: E402
from mikage.qgis_io.catalog_io import IMAGE_FILE  # noqa: E402
from mikage.qgis_io.image_joins_io import LocalJoins, keeper_of  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID, SCENE_ID, open_images  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import DAY, plugin, ring, searched  # noqa: E402,F401
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

JOINS = "https://example.com/arcgis/rest/services/Work/FeatureServer/3"
S = "esriFieldTypeString"


def scenes(layer, folder, start_ms: float):
    """Three scenes of one take (10 s apart, side by side) and their files."""
    for n, x in ((1, 139.6), (2, 139.7), (3, 139.8)):
        layer.add({"IMG_ID": f"T-{n}", "ACQ": int(start_ms) + n * 10_000, "SENSOR": "S1", "OFF_NADIR": 10, "AZ": 100,
                   "PATH": f"\\\\nas\\images\\2026\\t{n}.tif"}, ring(x, 35.5, x + 0.1, 35.7))
        geotiff(folder / "2026" / f"T{n}.TIF")


def shared(dock, fake):
    """The joined images kept in a (fake) Esri table."""
    table = fake.add_layer(JOINS, FakeLayer({"JOIN_ID": S, "IMAGE_ID": S, "SORT_ORDER": "esriFieldTypeInteger"}, ""))
    source = parse_config({"imageJoins": JOINS})[0].image_joins
    dock.context.config = dataclasses.replace(dock.context.config, image_joins=source)
    return table


def test_scenes_joined_from_the_list_open_as_one_image(plugin, monkeypatch, tmp_path):
    p, iface, folder, fake, layer = plugin
    dock = p.api.image_catalog
    keeper = keeper_of(dock.context)
    keeper.local = LocalJoins(str(tmp_path / "image_joins.json"))
    table = shared(dock, fake)
    scenes(layer, folder, time.time() * 1000 - 5 * DAY)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    searched(dock)
    assert wait_for(lambda: keeper.fresh(["T-1", "T-2", "T-3"]))
    rows = {r.id: r for r in dock.records}
    # One scene chosen: the rest of its take found in the list, shown in the window (asked here: all ticked).
    asked = []
    monkeypatch.setattr("mikage.ui.catalog_parts.joining.ask_join",
                        lambda records, joined, where, files, parent: asked.append(([r.id for r in records], where, files)) or records)
    dock.choose([rows["T-2"]])
    dock.join_chosen()
    assert asked == [(["T-1", "T-2", "T-3"], "Esri の表（共有）", True)]
    assert wait_for(lambda: len(table.rows) == 3)
    assert [(r["attributes"]["JOIN_ID"], r["attributes"]["IMAGE_ID"]) for r in table.rows] == [("T-1", "T-1"), ("T-1", "T-2"), ("T-1", "T-3")]
    # Opened at once: every scene's file in one group named as the first, one image in 観測記録.
    project = QgsProject.instance()
    assert wait_for(lambda: project.layerTreeRoot().findGroup("T-1") is not None)
    layers = sorted((l for l in project.mapLayers().values() if l.customProperty(SCENE_ID)), key=lambda l: l.customProperty(SCENE_ID))
    assert [(l.name(), l.customProperty(IMAGE_ID), l.customProperty(SCENE_ID), l.customProperty(IMAGE_FILE)) for l in layers] == [
        ("T-1", "T-1", "T-1", "T-1/T1.TIF"), ("T-2", "T-1", "T-2", "T-2/T2.TIF"), ("T-3", "T-1", "T-3", "T-3/T3.TIF")]
    [image] = [i for i in open_images() if i.id == "T-1"]
    assert image.scenes == ("T-1", "T-2", "T-3") and len(image.layer_ids) == 3
    # The list marks the scenes (the whole joined image in the tip).
    id_column = next(i for i, c in enumerate(dock.model.columns) if c.key == "id")
    row = dock.records.index(rows["T-3"])
    assert dock.model.data(dock.model.index(row, id_column)) == "T-3（結合 3/3）"
    # Any scene opens the joined image (open already: chosen, not added again).
    assert {l.id() for l in dock.open_records([rows["T-3"]])} == {l.id() for l in layers}
    assert len([l for l in project.mapLayers().values() if l.customProperty(SCENE_ID)]) == 3
    # Closed, then a scene opened from elsewhere (by its id): the joined image again, its other scenes read from the catalog.
    project.removeAllMapLayers()
    dock._scene_records().clear()
    dock.open_from_catalogs("T-2")
    assert wait_for(lambda: len([l for l in project.mapLayers().values() if l.customProperty(IMAGE_ID) == "T-1"]) == 3)
    # 「結合を解除」 (asked first): the rows gone, the scenes their own images again.
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    dock.choose([rows["T-1"]])
    dock.unjoin_chosen()
    assert wait_for(lambda: table.rows == [] and keeper.of("T-2") is None)
    assert dock.model.data(dock.model.index(row, id_column)) == "T-3"
    project.removeAllMapLayers()
    [alone] = dock.open_records([rows["T-3"]])
    assert alone.customProperty(IMAGE_ID) == "T-3" and not alone.customProperty(SCENE_ID)


def test_what_cannot_be_joined_is_said_and_a_failed_read_opens_nothing(plugin, monkeypatch, tmp_path):
    p, iface, folder, fake, layer = plugin
    dock = p.api.image_catalog
    keeper = keeper_of(dock.context)
    keeper.local = LocalJoins(str(tmp_path / "image_joins.json"))
    scenes(layer, folder, time.time() * 1000 - 5 * DAY)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    searched(dock)
    rows = {r.id: r for r in dock.records}
    # Kept on this PC (no imageJoins): at once.
    keeper.local.save(ImageJoin("T-1", ("T-1", "T-2")))
    keeper.lookup(["T-1", "T-2", "T-3"])
    # Alone in the list (another sensor, far): said, no window.
    monkeypatch.setattr("mikage.ui.catalog_parts.joining.ask_join", lambda *a: pytest.fail("asked"))
    dock.choose([rows["C"]])
    dock.join_chosen()
    assert "つながるシーンが一覧になし" in dock.status.text()
    dock.choose([rows["T-2"]])
    dock.join_chosen()
    assert "T-2 は結合画像 T-1（2 シーン）に結合済み" in dock.status.text()
    # The shared table unreadable: nothing opens (a scene alone would put its records apart).
    fake.add_layer(JOINS, FakeLayer({"IMAGE_ID": S}, ""))
    dock.context.config = dataclasses.replace(dock.context.config, image_joins=parse_config({"imageJoins": JOINS})[0].image_joins)
    keeper._asked.clear()
    assert dock.open_records([rows["T-3"]]) == []
    assert wait_for(lambda: "結合画像の表を読み込めないため、画像を開かずに中止" in dock.status.text())
    assert not [l for l in QgsProject.instance().mapLayers().values() if l.customProperty(IMAGE_ID) in ("T-1", "T-3")]


def test_this_pcs_joined_images_are_kept_in_a_file(tmp_path):
    from mikage.core.esri import EsriError

    local = LocalJoins(str(tmp_path / "joins.json"))
    assert local.load(["A"]) == []
    local.save(ImageJoin("A", ("A", "B")))
    with pytest.raises(EsriError) as caught:
        local.save(ImageJoin("B", ("B", "C")))
    assert caught.value.code == "E301"
    assert local.load(["B"]) == [ImageJoin("A", ("A", "B"))]
    assert local.delete("A") == 1 and local.load(["A"]) == []
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert LocalJoins(str(tmp_path / "bad.json")).load(["A"]) == []
    assert image_joins_io.REREAD_SECONDS == 300


def test_the_window_lists_the_scenes_in_order_and_waits_until_they_can_be_joined():
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtWidgets import QDialogButtonBox

    from mikage.core.catalog.api import CatalogRecord
    from mikage.ui.image_join_dialog import ImageJoinDialog

    def scene(image_id, seconds, sensor="S1"):
        return CatalogRecord({}, None, image_id, 1_765_000_000_000 + seconds * 1000, None, None, sensor, None, None, None)

    taken = ImageJoin("X-1", ("X-1", "T-9"))
    dialog = ImageJoinDialog([scene("T-3", 75), scene("T-1", 0), scene("T-2", 10)], lambda i: taken if taken.has(i) else None, "この PC")
    ok = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert dialog.windowTitle() == "結合して開く" and ok.text() == "結合して開く" and ok.isEnabled()
    cells = [[dialog.table.item(r, c).text() for c in range(4)] for r in range(3)]
    assert [c[0] for c in cells] == ["T-1（先頭・結合画像の ID）", "T-2", "T-3"]
    assert [c[3] for c in cells] == ["", "10 秒", "1 分 05 秒"]
    assert dialog.lead.text() == "3 シーンを結合画像 T-1 にする"
    # The first left out: the next is the first.
    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert [r.id for r in dialog.chosen()] == ["T-2", "T-3"] and dialog.table.item(1, 0).text() == "T-2（先頭・結合画像の ID）"
    # One left: cannot be joined, said, the button waits.
    dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not ok.isEnabled() and "2 件以上" in dialog.problems.text() and dialog.lead.text() == "結合不可"
    other = ImageJoinDialog([scene("T-1", 0), scene("T-9", 5)], lambda i: taken if taken.has(i) else None, "この PC", files=False)
    assert other.windowTitle() == "結合して記録" and "T-9 はすでに結合画像 X-1" in other.problems.text()
    assert not other.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()


def test_the_records_the_scenes_had_move_onto_the_joined_image_when_asked(plugin, monkeypatch, tmp_path):
    from mikage.core.obs.api import RecordQuery
    from mikage.core.obs.model import Observation

    p, iface, folder, fake, layer = plugin
    dock = p.api.image_catalog
    keeper = keeper_of(dock.context)
    keeper.local = LocalJoins(str(tmp_path / "image_joins.json"))
    start = int(time.time() * 1000 - 5 * DAY)
    scenes(layer, folder, start)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    searched(dock)
    rows = {r.id: r for r in dock.records}
    book = dock.observations().book
    assert book is not None
    # A record made on the second scene opened alone, before the scenes were joined.
    t2 = int(rows["T-2"].acquired)
    book.store.save([Observation(id="r-2", image_id="T-2", image_name="T-2", image_time=t2, object_id="O-1", object_name="船A",
                                 kind="船舶", activity="", present=True, note="", lon=139.75, lat=35.6, created_at=1, updated_at=1,
                                 confidence="確定", recorded_by="sato", image_file="T2.TIF")])
    monkeypatch.setattr("mikage.ui.catalog_parts.joining.ask_join", lambda records, *a: records)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda _p, title, text, *a: asked.append(text) or QMessageBox.StandardButton.Yes))
    dock.choose([rows["T-1"], rows["T-2"]])
    dock.join_chosen()
    # (A group T-1 may be there from an earlier test: the move itself is waited for.)
    assert wait_for(lambda: [o.image_id for o in book.store.find(RecordQuery(ids=("r-2",)))] == ["T-1"])
    assert wait_for(lambda: QgsProject.instance().layerTreeRoot().findGroup("T-1") is not None)
    assert len(asked) == 1 and "観測記録 1 件・不可範囲 0 件" in asked[0]
    [moved] = book.store.find(RecordQuery(ids=("r-2",)))
    assert (moved.image_id, moved.image_name, moved.image_file, moved.recorded_by) == ("T-1", "T-1", "T-2/T2.TIF", "sato")
    assert moved.image_time == int(rows["T-1"].acquired)
