"""
画像カタログの横断検索 in QGIS (tsudo 2026-12-02): 「すべてのカタログ」 and a `group`'s versions (one with image
files, one without) as one entry, their images put together in one list with the catalog each is from, opened each
as its catalog says; slow and failing catalogs not holding the others up. Every service is a fake.
"""
import json
import threading
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import DAY, IMAGES, plugin, ring  # noqa: E402,F401 (the fixture)

LEDGER = IMAGES.replace("/Images/", "/Ledger/")
RADAR = IMAGES.replace("/Images/", "/Radar/")
LEDGER_TYPES = {"SCENE": "esriFieldTypeString", "ACQ": "esriFieldTypeDate", "ANG": "esriFieldTypeDouble",
                "NOTE": "esriFieldTypeString"}
RADAR_TYPES = {"IMG_ID": "esriFieldTypeString", "ACQ": "esriFieldTypeDate", "PATH": "esriFieldTypeString"}


def three_catalogs(p, tmp_path, fake, radar: bool = True, **files_more):
    """衛星画像 as two versions (画像あり: the fixture's, 台帳: without files) and レーダー alone."""
    path = tmp_path / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    files = config["imageCatalogs"][0]
    files.update({"label": "画像あり", "group": "衛星画像", **files_more})
    config["imageCatalogs"] += [
        {"label": "台帳", "group": "衛星画像", "url": LEDGER, "imageFiles": False,
         "fields": {"id": "SCENE", "acquired": "ACQ", "angle": "ANG"}, "columns": [{"field": "NOTE", "label": "備考"}]},
        {"label": "レーダー", "url": RADAR, "fields": {"id": "IMG_ID", "acquired": "ACQ", "source": "PATH"}},
    ]
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    now = time.time() * 1000
    ledger = fake.add_layer(LEDGER, FakeLayer(LEDGER_TYPES, "esriGeometryPolygon"))
    # A: the same image as 画像あり's A (its id in small letters); E: in the ledger only.
    ledger.add({"SCENE": "a", "ACQ": now - 10 * DAY, "ANG": 11, "NOTE": "雲あり"}, ring(139.6, 35.5, 139.8, 35.7))
    ledger.add({"SCENE": "E", "ACQ": now - 5 * DAY, "ANG": 3, "NOTE": ""}, ring(139.6, 35.5, 139.7, 35.6))
    if radar:
        layer = fake.add_layer(RADAR, FakeLayer(RADAR_TYPES, "esriGeometryPolygon", ordered=True))
        # The same id as 衛星画像's A, of another catalog: not put together.
        layer.add({"IMG_ID": "A", "ACQ": now - 2 * DAY, "PATH": "https://x.example/radar_a.tif"}, ring(139.6, 35.5, 139.7, 35.6))
        layer.add({"IMG_ID": "R1", "ACQ": now - 1 * DAY, "PATH": "https://x.example/r1.tif"}, ring(139.6, 35.5, 139.7, 35.6))
    p.context.reload()
    assert p.api.problems == [], p.api.problems
    # (The entry chosen before kept by its name: the fixture's 衛星画像, now the group's.)
    p.api.image_catalog.catalog_box.setCurrentIndex(0)


def listed(dock) -> list[str]:
    return [dock.catalog_box.itemText(i) for i in range(dock.catalog_box.count())]


def search(dock) -> None:
    dock.show()
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    dock.search()
    assert wait_for(lambda: dock._reads == 0 and dock.search_button.isEnabled())


def headings(dock) -> list[str]:
    return [dock.model.headerData(i, Qt.Orientation.Horizontal) for i in range(dock.model.columnCount())]


def rows(dock) -> list[tuple[str, str]]:
    column = next(i for i, c in enumerate(dock.model.columns) if c.key == "catalog")
    return [(r.id, dock.model.index(n, column).data()) for n, r in enumerate(dock.records)]


def test_every_catalog_searched_as_one_a_groups_versions_put_together(plugin, tmp_path, monkeypatch):
    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake)
    dock, obs = p.api.image_catalog, p.api.observation_dock
    # 「すべてのカタログ」 first; the group as one entry (its versions not listed alone).
    assert listed(dock) == ["すべてのカタログ", "衛星画像", "レーダー"]
    assert not dock.image_actions["watch"].isVisible()
    search(dock)
    # Newest first; A of the two versions once (opened from 画像あり), E of the ledger only, レーダー's A apart.
    assert rows(dock) == [("R1", "レーダー"), ("A", "レーダー"), ("E", "台帳"), ("A", "画像あり"), ("C", "画像あり"), ("B", "画像あり")]
    assert dock.status.text() == "3 カタログ 6 件（同じ画像 1 件を 1 件に）"
    assert headings(dock) == ["画像 ID", "カタログ", "撮像日時", "センサー", "角度", "方位角", "備考", "場所"]
    a = dock.records[3]
    # Its empty roles and columns from the ledger; the versions in the カタログ column's tip.
    assert a.angle == 10 and a.sensor == "S1" and dock.model.index(3, 6).data() == "雲あり"
    assert dock.model.index(3, 1).data(Qt.ItemDataRole.ToolTipRole) == "この画像があるカタログ: 画像あり・台帳"
    assert [dock.model.index(n, 7).data() for n in (2, 3)] == ["なし", "ローカル"]
    # The list sorted by its catalog.
    dock.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
    assert [c for _i, c in rows(dock)] == ["レーダー", "レーダー", "台帳", "画像あり", "画像あり", "画像あり"]
    # 「開く」 (a double click too): each as its catalog says: A's file opened, E recorded without its file.
    assert dock.buttons["open"].isVisibleTo(dock) and not dock.buttons["record"].isVisibleTo(dock)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    e = next(r for r in dock.records if r.id == "E")
    a = next(r for r in dock.records if r.id == "A" and r.catalog.label == "画像あり")
    layers = dock.open_records([a, e])
    assert [layer.name() for layer in layers] == ["A"] and isinstance(layers[0], QgsRasterLayer)
    assert obs.book.current is not None and any(i.id == "E" and not i.file for i in obs.book.images)
    # 「イベント」 and the layer of the list: each image with its own catalog.
    assert {i.source for i in dock.event_items([a, e])} == {IMAGES, LEDGER}
    layer = dock.add_layer()
    names = sorted(x.name() for x in QgsProject.instance().mapLayers().values() if x.name().startswith("画像カタログ "))
    assert layer is not None and names == ["画像カタログ レーダー", "画像カタログ 台帳", "画像カタログ 画像あり"]


def test_a_group_alone_and_a_catalog_alone(plugin, tmp_path):
    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake)
    dock = p.api.image_catalog
    dock.catalog_box.setCurrentIndex(1)
    # A group: watched as its first version.
    assert dock.image_actions["watch"].isVisible() and dock.catalog().label == "画像あり"
    search(dock)
    assert [i for i, _c in rows(dock)] == ["E", "A", "C", "B"]
    assert dock.status.text() == "2 カタログ 4 件（同じ画像 1 件を 1 件に）"
    # A catalog alone: as before (no カタログ column, its own count).
    dock.catalog_box.setCurrentIndex(2)
    search(dock)
    assert [r.id for r in dock.records] == ["R1", "A"] and dock.status.text() == "2 件"
    assert "カタログ" not in headings(dock)
    # 「類似画像の検索」 of an image of 「すべてのカタログ」's list: in its own catalog's entry.
    dock.catalog_box.setCurrentIndex(0)
    search(dock)
    b = next(r for r in dock.records if r.id == "B")
    dock.choose([b])
    dock._similar_of_chosen()
    assert dock.catalog_box.currentText() == "衛星画像" and dock.reference[1].label == "画像あり"
    assert wait_for(lambda: dock._reads == 0 and dock.status.text().startswith("類似画像"))
    dock.normal_search()
    assert wait_for(lambda: dock._reads == 0 and dock.status.text().startswith("2 カタログ"))


def test_a_catalog_without_an_attribute_a_condition_needs_is_left_out(plugin, tmp_path):
    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake)
    dock = p.api.image_catalog
    # The sensors of every catalog that has them (画像あり's only here).
    assert wait_for(lambda: dock.sensor_values() == ["S1", "S2"])
    dock.sensor_box.setEditText("S1")
    search(dock)
    assert [r.id for r in dock.records] == ["A", "B"]
    assert dock.status.text().splitlines() == [
        "1 カタログ 2 件", "台帳: センサーの属性がないため対象外", "レーダー: センサーの属性がないため対象外"]
    # None of them can: an empty list saying why.
    dock.sensor_box.setEditText("")
    dock.registered_from.setText("2026-11-01")
    search(dock)
    assert dock.records == [] and dock.status.text().splitlines() == [
        "検索できるカタログなし", "画像あり: 登録日時の属性がないため対象外", "台帳: 登録日時の属性がないため対象外",
        "レーダー: 登録日時の属性がないため対象外"]


def test_slow_and_failing_catalogs_do_not_hold_up_the_others(plugin, tmp_path):
    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake, radar=False)
    dock = p.api.image_catalog
    gate = threading.Event()
    answer = fake.answer

    def slow(url, form):
        if url.startswith(LEDGER) and url.endswith("/query") and form.get("returnCountOnly") != "true":
            gate.wait(20)
        return answer(url, form)

    fake.answer = slow
    dock.show()
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    try:
        dock.search()
        # 画像あり listed first; the ledger waited for, レーダー (no such service) named.
        assert wait_for(lambda: [r.id for r in dock.records] == ["A", "C", "B"] and "レーダー" in dock.status.text())
        lines = dock.status.text().splitlines()
        assert lines[0] == "2 カタログ 3 件。台帳 を待っています", lines
        assert any(line.startswith("レーダー: 画像カタログの検索に失敗（") for line in lines[1:]), lines
        assert not dock.search_button.isEnabled()
    finally:
        gate.set()
    # The ledger's images come in, A as one with its version.
    assert wait_for(lambda: dock._reads == 0 and [r.id for r in dock.records] == ["E", "A", "C", "B"])
    assert dock.status.text().splitlines()[0] == "2 カタログ 4 件（同じ画像 1 件を 1 件に）"


def test_read_more_reads_on_the_catalogs_that_have_more(plugin, tmp_path):
    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake, maxResults=2)
    dock = p.api.image_catalog
    search(dock)
    # (The fake service gives 画像あり's images in their object id order: A, B, then C.)
    assert [r.id for r in dock.records] == ["R1", "A", "E", "A", "B"]
    assert dock.status.text() == "3 カタログ 7 件中 新しい 5 件（同じ画像 1 件を 1 件に）"
    assert dock.more_button.isVisibleTo(dock) and dock.more_button.text() == "続きを取得（次の 1 件）"
    dock.choose([dock.records[2]])
    dock.read_more()
    assert wait_for(lambda: dock._reads == 0 and len(dock.records) == 6)
    # C in its place by time; the row chosen kept.
    assert [r.id for r in dock.records] == ["R1", "A", "E", "A", "C", "B"] and [r.id for r in dock.chosen()] == ["E"]
    assert dock.status.text() == "3 カタログ 6 件（同じ画像 1 件を 1 件に）" and not dock.more_button.isVisibleTo(dock)


def test_an_image_id_opens_from_the_version_with_its_file(plugin, tmp_path, monkeypatch):
    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake)
    dock = p.api.image_catalog
    # The ledger first in the settings file would have recorded it without its file.
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    dock.catalog_box.setCurrentIndex(1)
    got = []
    dock.open_from_catalogs("A", then=got.append)
    assert wait_for(lambda: got)
    assert [layer.name() for layer in got[0]] == ["A"]


def test_mikage_chat_finds_a_groups_images_once(plugin, tmp_path):
    """ミカゲと話す's 画像検索 (search_every): a group's versions as one part, an image of both once."""
    from mikage.features.chat import named_catalogs

    p, iface, folder, fake, _ = plugin
    three_catalogs(p, tmp_path, fake)
    dock = p.api.image_catalog
    got = []
    iface.canvas.setExtent(iface.canvas.fullExtent())
    dock.search_every("", "", [[139.5, 35.4], [139.9, 35.4], [139.9, 35.8], [139.5, 35.8]], dock.catalogs(),
                      lambda catalog, values: [], got.append)
    assert wait_for(lambda: got)
    [parts] = got
    assert [dock.catalog_label(c) for c, *_ in parts] == ["衛星画像", "レーダー"]
    group, records, total, problem = parts[0]
    assert sorted(r.id for r in records) == ["A", "B", "C", "E"] and total == 4 and problem == ""
    assert {r.id: r.catalog.label for r in records}["A"] == "画像あり"
    # A sentence naming a group names its versions (not a plain name such as 衛星画像).
    from types import SimpleNamespace as N

    versions = [N(label="画像あり", group="光学画像"), N(label="台帳", group="光学画像"), N(label="レーダー", group=None)]
    assert [c.label for c in named_catalogs("光学画像で今週の", versions)] == ["画像あり", "台帳"]
    assert [c.label for c in named_catalogs("衛星画像で", dock.catalogs())] == []
