"""「イベント」 in QGIS: events listed, items added from the catalog / records / requests docks, opened, shown, exported."""
import json
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRectangle, QgsSettings  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QMenu  # noqa: E402

from mikage.core.esri import EsriClient, EsriError, UnreachableError  # noqa: E402
from mikage.core.events import CLOSED, TYPES, LinkItem, new_event  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.features.events import Events  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402

IMAGES = "https://example.com/arcgis/rest/services/Images/FeatureServer/0"
EVENTS = "https://example.com/arcgis/rest/services/Events/FeatureServer/0"
LINKS = "https://example.com/arcgis/rest/services/Events/FeatureServer/1"
S, T = "esriFieldTypeString", "esriFieldTypeDate"
DAY = 86400000


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    config = {
        "imageCatalogs": [{"label": "衛星画像", "url": IMAGES, "fields": {"id": "IMG_ID", "acquired": "ACQ", "sensor": "SENSOR", "source": "PATH"}}],
        "events": {"layer": EVENTS, "links": LINKS},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    fake = FakeEsri()
    images = fake.add_layer(IMAGES, FakeLayer({"IMG_ID": S, "ACQ": T, "SENSOR": S, "PATH": S}, "esriGeometryPolygon"))
    now = time.time() * 1000
    for i, x in enumerate((140.0, 140.2)):
        images.add({"IMG_ID": f"IMG{i}", "ACQ": now - (i + 1) * DAY, "SENSOR": "WV03", "PATH": None},
                   {"rings": [[[x, 37.0], [x, 37.1], [x + 0.1, 37.1], [x + 0.1, 37.0], [x, 37.0]]]})
    events = fake.add_layer(EVENTS, FakeLayer({"EVENT_ID": S, "EVENT_NAME": S, "EVENT_KIND": S, "STATUS": S, "START_AT": T, "END_AT": T,
                                               "NOTE": S}, "esriGeometryPolygon"))
    links = fake.add_layer(LINKS, FakeLayer({"EVENT_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "ITEM_LABEL": S, "ITEM_TIME": T, "SOURCE": S,
                                             "NOTE": S, "CREATED_USER": S, "CREATED_DATE": T}, ""))

    iface = FakeIface()
    p = small_plugin(iface, Events, Images, Observations)
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    yield p, iface, events, links, tmp_path
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def idle(dock):
    return wait_for(lambda: dock.task is None and not dock._tasks)


def saved(dock, event):
    dock.save(event)
    assert wait_for(lambda: any(e.id == event.id for e in dock.events or []) and dock.task is None)


def test_events_and_their_items_from_the_other_docks(plugin, monkeypatch):
    p, iface, events, links, tmp_path = plugin
    monkeypatch.setenv("USERNAME", "田中")
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    ring = [[139.9, 36.9], [139.9, 37.2], [140.4, 37.2], [140.4, 36.9], [139.9, 36.9]]
    quake = new_event("〇〇沖地震", kind="地震", start=int(time.time() * 1000) - 5 * DAY, note="沿岸部を優先", rings=[ring])
    saved(dock, quake)
    saved(dock, new_event("豪雨 & 高潮", kind="風水害"))
    # The one saved last is chosen.
    assert dock.table.rowCount() == 2 and dock.chosen().name == "豪雨 & 高潮"
    dock.choose(quake.id)
    assert events.rows[0]["geometry"]["rings"] == [ring]

    # 画像カタログ: 「イベントに追加」 lists the open events, the one chosen in 「イベント」 first.
    catalog = p.api.image_catalog
    catalog.show()
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("none"))
    # Every day (the dock starts with 昨日〜今日; IMG1 is of the day before yesterday).
    catalog.acquired_from.clear()
    catalog.acquired_to.clear()
    catalog.search()
    assert wait_for(lambda: catalog.model.rowCount() == 2)
    assert catalog.image_actions["event"].isVisible()
    catalog.table.selectAll()
    menu = catalog.add_to_event()
    assert isinstance(menu, QMenu)
    texts = [a.text() for a in menu.actions()]
    # (A menu takes one & for the letter to press, and leaves it out.)
    assert texts[:2] == ["〇〇沖地震（選択中）", "豪雨 && 高潮"] and texts[-1] == "新規…"
    menu.actions()[0].trigger()
    menu.close()
    assert wait_for(lambda: len(links.rows) == 2 and dock.task is None)
    assert {r["attributes"]["ITEM_ID"] for r in links.rows} == {"IMG0", "IMG1"} and links.rows[0]["attributes"]["SOURCE"] == IMAGES
    # The same images again: nothing more.
    dock.link_items([quake.id], catalog.event_items())
    assert wait_for(lambda: "2 件は追加済み" in dock.status.text())
    assert len(links.rows) == 2

    # 観測記録: the chosen records.
    from qgis.core import QgsRasterLayer

    layer = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
    QgsProject.instance().addMapLayers([layer])
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    obs = p.api.observation_dock
    obs.show()
    book = obs.book
    offer(book, "船舶 > 貨物船")
    a = book.add(140.05, 37.05, object="船A", kind="船舶 > 貨物船", activity="停泊")
    book.add(140.25, 37.05, object="船B", kind="船舶", activity="航行")
    items = obs.event_items([a])
    assert items[0].type == "observation" and items[0].label.startswith("船A / 貨物船 / 停泊") and items[0].source == "local"
    dock.link_items([quake.id], items)
    assert wait_for(lambda: len(links.rows) == 3 and dock.task is None)
    # 撮像依頼 (no ledger here): its items, as given.
    dock.link_items([quake.id], [LinkItem("request", "REQ1", "沿岸 臨時", None, "https://req")])
    assert wait_for(lambda: len(links.rows) == 4 and dock.task is None)
    assert [dock.table.item(0, j).text() for j in (5, 6, 7)] == ["2", "1", "1"]
    assert dock.tabs.tabText(0) == "画像（2）" and dock.item_tables["observation"].item(0, 0).text().startswith("船A")
    assert dock.item_tables["observation"].item(0, 3).text() == "田中"

    # 開く: a record opens in 観測記録.
    dock.tabs.setCurrentIndex(1)
    dock.item_tables["observation"].selectRow(0)
    opened = []
    monkeypatch.setattr(type(obs), "open_record", lambda self, o: opened.append(o.id))
    dock.open_items("observation")
    assert opened == [a.id]

    # 地図に表示: the area, the footprints, the record.
    dock.show_on_map()
    group = "イベント: 〇〇沖地震"
    assert wait_for(lambda: QgsProject.instance().layerTreeRoot().findGroup(group) is not None)
    names = sorted(l.name() for l in QgsProject.instance().mapLayers().values() if l.name() != "d1")
    assert names == ["画像の範囲", "範囲", "観測記録"]
    footprints = next(l for l in QgsProject.instance().mapLayers().values() if l.name() == "画像の範囲")
    assert footprints.featureCount() == 2
    # Again: the group is replaced, not doubled.
    dock.show_on_map()
    assert wait_for(lambda: idle(dock))
    assert len(QgsProject.instance().mapLayers()) == 4

    # カタログで表示.
    catalog.show_records(catalog._shown_catalog, [])
    dock.show_in_catalog()
    assert wait_for(lambda: catalog.model.rowCount() == 2)
    assert "〇〇沖地震" in catalog.status.text()

    # 画像を検索: over the event's area and period.
    dock.search_images()
    assert catalog.area_box.currentData() == "drawn" and catalog.drawn[0][0] == list(ring[0][:2])
    assert catalog.acquired_from.text() and not catalog.acquired_to.text()
    assert wait_for(lambda: catalog.search_button.isEnabled())

    # Export, summary.
    out = dock.export(str(tmp_path / "quake.csv"))
    text = open(out, encoding="utf-8-sig").read()
    assert text.splitlines()[0].startswith("イベント,種別") and len(text.splitlines()) == 5
    assert dock.copy_summary() == QApplication.clipboard().text() and "画像 2 件　観測記録 1 件　撮像依頼 1 件" in dock.copy_summary()

    # A note on items, then taking one out.
    dock.tabs.setCurrentIndex(0)
    dock.item_tables["image"].selectRow(0)
    dock.edit_item_note("被害なし")
    assert wait_for(lambda: dock.links_of(dock.chosen(), "image")[0].note == "被害なし")
    dock.item_tables["image"].selectRow(0)
    dock.unlink(confirm=False)
    assert wait_for(lambda: len(links.rows) == 3 and dock.task is None)

    # Closing: out of the menus and of the 対応中 list; 再開 brings it back.
    dock.choose(quake.id)
    dock.toggle_status()
    assert wait_for(lambda: dock.task is None and any(e.id == quake.id and e.status == CLOSED for e in dock.events or []))
    assert dock.status_filter.currentData() == "" and dock.buttons["close"].text() == "再開"
    catalog.table.selectAll()
    menu = catalog.add_to_event()
    assert [a.text() for a in menu.actions()][0] == "豪雨 && 高潮"
    menu.close()
    dock.status_filter.setCurrentIndex(dock.status_filter.findData("対応中"))
    assert [e.name for e in dock.shown] == ["豪雨 & 高潮"]

    # Deleting takes its links too.
    dock.status_filter.setCurrentIndex(dock.status_filter.findData(""))
    dock.choose(quake.id)
    dock.delete(confirm=False)
    assert wait_for(lambda: dock.task is None and dock.events is not None and len(dock.events) == 1)
    assert links.rows == []


def test_items_chosen_in_the_other_docks_are_added_from_here(plugin):
    """The event's items had no button to add one: only the other docks' 「イベントに追加」 (ありえない操作の検証 2026-12-28)."""
    p, iface, events, links, tmp_path = plugin
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    button = dock.buttons["ref_link"]
    dock.tabs.setCurrentIndex(0)
    assert button.isVisibleTo(dock) and button.text() == "紐付け…" and not button.isEnabled()
    quake = new_event("〇〇沖地震")
    saved(dock, quake)
    assert wait_for(lambda: button.isEnabled())
    catalog = p.api.image_catalog
    catalog.show()
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("none"))
    catalog.acquired_from.clear()
    catalog.acquired_to.clear()
    catalog.search()
    assert wait_for(lambda: catalog.model.rowCount() == 2)
    # Nothing chosen: said how; then the images chosen.
    button.click()
    assert [(a.text(), a.isEnabled()) for a in dock._menu.actions()] == [
        ("画像カタログで選択した画像なし（画像カタログの一覧で選択）", False), ("観測記録の画像なし（「観測記録」で画像を選択）", False)]
    dock._menu.close()
    catalog.table.selectAll()
    button.click()
    assert dock._menu.actions()[0].text() == "画像カタログで選択した画像（2 件）"
    dock._menu.actions()[0].trigger()
    dock._menu.close()
    assert wait_for(lambda: len(links.rows) == 2 and dock.task is None and dock.item_tables["image"].rowCount() == 2)
    assert dock.chosen().id == quake.id
    # Each tab has its own: a record, a request.
    dock.tabs.setCurrentIndex(TYPES.index("observation"))
    assert [c.what for c in dock.link_choices("observation")] == ["観測記録で選択した記録"]
    assert button.isEnabled() and "観測記録" in button.toolTip()
    # An event 終了 takes none (as 「イベントに追加」 of the other docks): the button says so.
    dock.toggle_status()
    assert wait_for(lambda: dock.chosen() is not None and dock.chosen().status == CLOSED and dock.task is None and not dock._tasks)
    assert not button.isEnabled() and "再開" in button.toolTip()


def test_a_new_event_before_anything_is_on_the_map_has_no_area(plugin):
    """QGIS just started, no layer: the view of the map was 1.8e308 wide, shown and saved so (ありえない操作の検証 2026-12-28)."""
    p, iface, events, links, tmp_path = plugin
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    assert iface.canvas.extent().isNull()
    form = dock.create()
    assert form.rings is None and form.area_text.text() == "なし" and not form.problem.text()
    form.use_extent()
    assert form.rings is None and form.problem.text() == "地図に表示中のものなし（画像かレイヤーを開くと指定可能）"
    iface.canvas.setExtent(QgsRectangle(139.0, 35.0, 140.0, 36.0))
    form.use_extent()
    assert len(form.rings) == 1 and form.area_text.text().startswith("あり") and not form.problem.text()


def test_the_empty_list_says_why(plugin, monkeypatch):
    """In the list itself (tsudo 2026-12-28, 一覧の中に理由を出す): not read, none, and none of the state chosen."""
    p, _iface, _events, _links, _tmp = plugin
    dock = p.api.events
    import mikage.ui.events_dock as module

    def out_of_reach(*_a, **_k):
        raise UnreachableError(code="E107")

    real = module.load_events
    monkeypatch.setattr(module, "load_events", out_of_reach)
    dock.show()
    if dock.task is None:
        dock.reload()
    assert dock.empty.shown_text() == "イベントを取得中…"
    assert wait_for(lambda: dock.task is None)
    assert dock.empty.shown_text() == "イベントの取得に失敗: オフライン中で控えなし［E107］（接続の回復後に「最新を取得」）"
    monkeypatch.setattr(module, "load_events", real)
    dock.reload()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    assert dock.empty.shown_text() == "イベントの登録なし（「新規…」で作成）"
    saved(dock, new_event("地震"))
    assert dock.empty.shown_text() == ""
    dock.status_filter.setCurrentIndex(1)
    dock.search.setText("水害")
    assert dock.empty.shown_text() == "該当するイベントなし（全 1 件）。絞り込み中: 状態「終了」・「水害」"


def test_without_settings_the_dock_says_so(tmp_path):
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_config_source("")

    iface = FakeIface()
    p = small_plugin(iface, Events, Images, Observations)
    p.initGui()
    try:
        dock = p.api.events
        dock.show()
        assert "events" in dock.note.text() and not dock.buttons["new"].isEnabled()
        assert dock.empty.shown_text() == "イベントは使用不可（管理者に連絡）"
        assert not p.api.image_catalog.image_actions["event"].isVisible()
    finally:
        p.unload()


def test_a_failed_save_keeps_the_form_and_a_reload_asked_meanwhile_is_not_lost(plugin, monkeypatch):
    p, iface, events, links, tmp_path = plugin
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    import mikage.ui.events_dock as module

    def broken(*_a, **_k):
        raise EsriError("ネットワーク")

    real = module.save_event
    monkeypatch.setattr(module, "save_event", broken)
    from qgis.PyQt import sip

    form = dock.create()
    form.name.setText("地震")
    form.has_start.setChecked(False)
    form._accept()
    # Closed at once (a slow server, tsudo 2026-11-28); not saved, it opens again as it was typed.
    assert sip.isdeleted(form) or not form.isVisible()
    assert wait_for(lambda: dock.form is not form and "保存に失敗" in dock.form.problem.text())
    form = dock.form
    assert form.isVisible() and form.name.text() == "地震" and form.values()["start"] is None
    assert form.windowTitle() == "新しいイベント" and dock.events == [] and not dock.sending
    monkeypatch.setattr(module, "save_event", real)
    form._accept()

    assert wait_for(lambda: (sip.isdeleted(form) or not form.isVisible()) and dock.events and dock.events[0].name == "地震")
    assert dock.events[0].start is None
    # An add from another dock while a reload runs: the list is read again after it.
    events.add({"EVENT_ID": "x", "EVENT_NAME": "外で作成", "STATUS": "対応中"})
    dock.reload()
    dock.reload()
    assert wait_for(lambda: dock.task is None and any(e.name == "外で作成" for e in dock.events or []))


def test_images_outside_the_catalog_go_into_events(plugin, monkeypatch):
    """An image opened by hand (by its path) and one listed without its file (「⚑」 of 観測記録), opened and shown from the event."""
    from qgis.core import QgsRasterLayer

    from mikage.core.events import LISTED

    p, iface, events, links, tmp_path = plugin
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    quake = new_event("〇〇沖地震")
    saved(dock, quake)
    path = geotiff(tmp_path / "hand.tif", "2026-10-01T01:00:00Z")
    layer = QgsRasterLayer(path, "hand")
    QgsProject.instance().addMapLayers([layer])
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    obs = p.api.observation_dock
    obs.show()
    obs.render()
    assert obs.image_event_button.isVisible()  # in 「画像 ▾」
    [item] = obs.image_event_items()
    assert (item.type, item.item_id, item.source) == ("image", "hand.tif", path) and item.time is not None
    menu = obs.add_image_to_event()
    assert isinstance(menu, QMenu)
    menu.actions()[0].trigger()
    menu.close()
    assert wait_for(lambda: len(links.rows) == 1 and dock.task is None)
    # Listed without its file: its source says so.
    obs.book.list_image("EXT-001", "外部 1", None, [140.0, 37.0, 140.1, 37.1])
    [listed] = obs.image_event_items()
    assert (listed.item_id, listed.label, listed.source) == ("EXT-001", "外部 1", LISTED)
    dock.link_items([quake.id], [listed])
    assert wait_for(lambda: len(links.rows) == 2 and dock.task is None)
    assert {r["attributes"]["SOURCE"] for r in links.rows} == {path, LISTED}

    # 地図に表示: both footprints, without asking a catalog (none says it misses them).
    dock.choose(quake.id)
    dock.show_on_map()
    assert wait_for(lambda: QgsProject.instance().layerTreeRoot().findGroup("イベント: 〇〇沖地震") is not None)
    footprints = next(l for l in QgsProject.instance().mapLayers().values() if l.name() == "画像の範囲")
    assert sorted(f["image_id"] for f in footprints.getFeatures()) == ["EXT-001", "hand.tif"]
    assert "カタログに見つからない" not in dock.status.text()

    # 開く: the image file opens again once its layer is gone; the listed one says where to choose it.
    QgsProject.instance().removeMapLayer(layer.id())
    warnings = []
    monkeypatch.setattr(iface.messageBar(), "pushWarning", lambda title, text, *a: warnings.append(text), raising=False)
    dock.open_items("image", dock.links_of(dock.chosen(), "image"))
    opened = [l for l in QgsProject.instance().mapLayers().values() if isinstance(l, QgsRasterLayer)]
    assert [l.name() for l in opened] == ["hand.tif"] and iface.activeLayer() is opened[0]
    assert any("ファイルなしの画像" in w for w in warnings)
    # Opened again: the open layer is shown, not a second one.
    dock.open_items("image", [x for x in dock.links_of(dock.chosen(), "image") if x.source == path])
    assert len([l for l in QgsProject.instance().mapLayers().values() if isinstance(l, QgsRasterLayer)]) == 1
    dock.show_in_catalog()
    assert "カタログの画像なし" in dock.status.text()


def test_an_event_saved_is_listed_at_once_and_the_list_is_not_read_again(plugin, monkeypatch):
    """A slow server (tsudo 2026-11-28): 「保存」 closes the form now; listed as 送信中 until saved; only it is put in the list."""
    import threading

    import mikage.ui.events_dock as module
    from qgis.PyQt import sip

    p, iface, events, links, tmp_path = plugin
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    hold, reads = threading.Event(), []
    real_save, real_load = module.save_event, module.load_events
    monkeypatch.setattr(module, "save_event", lambda *a, **k: hold.wait(10) and real_save(*a, **k))
    monkeypatch.setattr(module, "load_events", lambda *a, **k: reads.append(1) or real_load(*a, **k))
    form = dock.create()
    form.name.setText("地震")
    form._accept()
    assert sip.isdeleted(form) or not form.isVisible()
    [e] = dock.events
    assert set(dock.sending) == {e.id} and dock.table.item(0, 0).text() == "地震（送信中）"
    assert dock.chosen() is e and not dock.buttons["edit"].isEnabled()
    hold.set()
    assert wait_for(lambda: not dock.sending and events.rows)
    assert dock.table.item(0, 0).text() == "地震" and dock.events[0].oid is not None and dock.buttons["edit"].isEnabled()
    assert reads == []


def test_the_form_saves_only_what_was_changed_in_it(plugin, monkeypatch):
    """Someone else wrote a note while the form was open: it stays, even when the first try to save failed."""
    import mikage.ui.events_dock as module

    p, iface, events, links, tmp_path = plugin
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    saved(dock, new_event("地震", start=1_700_000_123_456))
    dock.choose(dock.events[0].id)
    form = dock.edit()
    form.name.setText("〇〇沖地震")
    events.rows[0]["attributes"].update(NOTE="津波注意報", START_AT=1_700_000_500_000)
    real = module.save_event
    monkeypatch.setattr(module, "save_event", lambda *a, **k: (_ for _ in ()).throw(EsriError("届かない")))
    form._accept()
    assert wait_for(lambda: dock.form is not form)
    assert dock.form.problem.text() == "保存に失敗: 届かない" and dock.form.name.text() == "〇〇沖地震"
    monkeypatch.setattr(module, "save_event", real)
    dock.form._accept()
    assert wait_for(lambda: events.rows[0]["attributes"]["EVENT_NAME"] == "〇〇沖地震" and not dock.sending)
    assert events.rows[0]["attributes"]["NOTE"] == "津波注意報" and events.rows[0]["attributes"]["START_AT"] == 1_700_000_500_000


def test_images_of_the_catalog_that_cannot_be_opened_say_why(plugin):
    """
    「開く」 on catalog images whose place is not known: once read, the dock says why none opened, not 「画像の取得中…」
    left as it was (sequence audit 2026-12-16).
    """
    p, iface, events, links, tmp_path = plugin
    dock = p.api.events
    dock.show()
    assert wait_for(lambda: dock.events == [] and dock.task is None)
    quake = new_event("〇〇沖地震", kind="地震", start=int(time.time() * 1000) - 5 * DAY)
    saved(dock, quake)
    catalog = p.api.image_catalog
    catalog.show()
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("none"))
    catalog.acquired_from.clear()
    catalog.acquired_to.clear()
    catalog.search()
    assert wait_for(lambda: catalog.model.rowCount() == 2)
    catalog.table.selectAll()
    menu = catalog.add_to_event()
    menu.actions()[0].trigger()
    menu.close()
    assert wait_for(lambda: len(links.rows) == 2 and dock.task is None)
    dock.choose(quake.id)
    dock.open_items("image", dock.links_of(dock.chosen(), "image"))
    assert wait_for(lambda: dock.task is None and "取得中" not in dock.status.text(), 8000), dock.status.text()
    assert dock.status.text().startswith("画像は表示不可: IMG") and "E501" in dock.status.text()
