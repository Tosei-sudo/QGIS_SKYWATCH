"""
建物台帳 段階 2 (つながり, tsudo 2026-11-29 「全部」): the 「建物」 dock's chosen
building put in an event (TBL_EVENT_LINK `building`, opened from イベント's tab
「建物」), its reference infos (TBL_REFERENCE_LINK `building`) listed under it,
a request over its outline (「この建物で依頼…」) and the image catalog
searched over it (「この建物の画像」).
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle, QgsSettings  # noqa: E402

from mikage.core import buildings as bl  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.request.store import DEFAULT_HISTORY_FIELDS, DEFAULT_REQUEST_FIELDS  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.events import Events  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.requests import Requests  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import _types, add_building_layers, buildings_config  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402

AREAS = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/3"
CATEGORIES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/5"
EVENTS = "https://example.com/arcgis/rest/services/Events/FeatureServer/0"
EVENT_LINKS = "https://example.com/arcgis/rest/services/Events/FeatureServer/1"
INFOS = "https://example.com/arcgis/rest/services/Events/FeatureServer/2"
INFO_LINKS = "https://example.com/arcgis/rest/services/Events/FeatureServer/3"
LEDGER = "https://example.com/arcgis/rest/services/Req/FeatureServer/0"
HISTORY = "https://example.com/arcgis/rest/services/Req/FeatureServer/1"
S, T = "esriFieldTypeString", "esriFieldTypeDate"


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setenv("USERNAME", "田中")
    fake = FakeEsri()
    add_building_layers(fake)
    fake.add_layer(AREAS, FakeLayer({"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger", "AREA_USE": S},
                                    "esriGeometryPolygon"))
    cats = fake.add_layer(CATEGORIES, FakeLayer(_types(sample.AREA_CATEGORY_FIELDS), "esriGeometryNone"))
    for i, n, ne, parent, order, color in sample.AREA_CATEGORIES:
        cats.add({"CATEGORY_ID": i, "CATEGORY_NAME": n, "CATEGORY_NAME_EN": ne, "PARENT_ID": parent or None, "SORT_ORDER": order,
                  "COLOR": color, "ACTIVE": 1})
    events = fake.add_layer(EVENTS, FakeLayer({"EVENT_ID": S, "EVENT_NAME": S, "EVENT_KIND": S, "STATUS": S, "START_AT": T, "END_AT": T,
                                               "NOTE": S}, "esriGeometryPolygon"))
    events.add({"EVENT_ID": "EV-1", "EVENT_NAME": "台風 12 号", "STATUS": "対応中"}, None)
    fake.add_layer(EVENT_LINKS, FakeLayer({"EVENT_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "ITEM_LABEL": S, "ITEM_TIME": T, "SOURCE": S,
                                           "NOTE": S, "CREATED_USER": S, "CREATED_DATE": T}, ""))
    infos = fake.add_layer(INFOS, FakeLayer({"INFO_ID": S, "TITLE": S, "INFO_TIME": T, "SOURCE": S, "RELIABILITY": S, "CREATED_USER": S,
                                             "CREATED_DATE": T}, "esriGeometryPoint"))
    infos.add({"INFO_ID": "REF-1", "TITLE": "倉庫の建て替えの発表", "INFO_TIME": 1_764_000_000_000, "SOURCE": "〇〇新聞"},
              {"x": sample._sight_at(0, 0)[0], "y": sample._sight_at(0, 0)[1]})
    info_links = fake.add_layer(INFO_LINKS, FakeLayer({"INFO_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "LABEL": S, "CREATED_USER": S,
                                                       "CREATED_DATE": T}, ""))
    info_links.add({"INFO_ID": "REF-1", "ITEM_TYPE": "building", "ITEM_ID": "BLD-0001", "LABEL": "倉庫（サンプル）"}, None)
    types = {n: S for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: "esriFieldTypeDate" for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST", "OFF_NADIR_MIN", "OFF_NADIR_MAX", "INCIDENCE_MIN",
                                                     "INCIDENCE_MAX", "RESOLUTION_MAX", "CLOUD_NO_GO")})
    types[DEFAULT_REQUEST_FIELDS["areaFollow"]] = "esriFieldTypeSmallInteger"
    fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    htypes = {n: S for n in DEFAULT_HISTORY_FIELDS.values()}
    htypes.update(RUN_DATE="esriFieldTypeDate", TARGET_DATE="esriFieldTypeDate", PLANNED_AT="esriFieldTypeDate")
    fake.add_layer(HISTORY, FakeLayer(htypes, "esriGeometryNone"))
    config = {"cloudForecast": False, "namedAreas": {"url": AREAS, "categories": CATEGORIES}, **buildings_config(),
              "events": {"layer": EVENTS, "links": EVENT_LINKS}, "referenceInfo": {"layer": INFOS, "links": INFO_LINKS},
              "requestStores": [{"label": "撮像依頼", "url": LEDGER, "history": HISTORY}]}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Images, Events, Requests, Buildings)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    canvas = iface.canvas
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    w, s = sample._sight_at(-150, -150)
    e, n = sample._sight_at(150, 150)
    canvas.setExtent(QgsRectangle(w, s, e, n))
    yield p, fake, iface
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def idle(dock, ms=15000):
    assert wait_for(lambda: dock.read_task is None and not dock._tasks and not dock._move_timer.isActive(), ms), dock.status.text()


def warehouse(p):
    dock = p.docks["SatObsBuildings"]
    dock.show()
    idle(dock)
    dock.choose("BLD-0001")
    idle(dock)
    return dock


def test_a_building_in_an_event_and_opened_from_it(plugin):
    p, fake, iface = plugin
    dock = warehouse(p)
    for key in ("event", "reference", "references", "request", "images"):
        assert wanted(dock.buttons[key]), key  # in 「その他 ▾」 (ui/more_menu.py)
    events = p.docks["SatObsEvents"]
    events.reload()
    assert wait_for(lambda: events.events is not None and events.task is None)
    menu = dock.offer_event()
    assert menu is not None and menu.actions()[0].text().startswith("台風 12 号")
    menu.actions()[0].trigger()
    links = fake.layers[EVENT_LINKS].rows
    assert wait_for(lambda: len(links) == 1)
    a = links[0]["attributes"]
    assert (a["EVENT_ID"], a["ITEM_TYPE"], a["ITEM_ID"], a["ITEM_LABEL"], a["SOURCE"]) == (
        "EV-1", "building", "BLD-0001", "倉庫（サンプル）", buildings_config()["buildings"]["url"])
    # The building's events under it (read again after it was added).
    assert wait_for(lambda: "イベント: 台風 12 号" in dock.detail.text(), 10000), dock.detail.text()
    # イベント's tab 「建物」: opened in the 「建物」 dock.
    assert wait_for(lambda: events.task is None)
    events.reload()
    assert wait_for(lambda: events.task is None and bool(events.links))
    events.choose("EV-1")
    assert events.table.horizontalHeaderItem(events.table.columnCount() - 1).text() == "建物"
    assert events.tabs.tabText(3) == "建物（1）"
    dock.choose("BLD-0003")
    events.tabs.setCurrentIndex(3)
    events.item_tables["building"].selectRow(0)
    events.open_items("building")
    assert dock.chosen().id == "BLD-0001"


def test_the_chosen_building_linked_from_the_event_and_from_the_info(plugin):
    """「紐付け…」 of イベント's tab and of a 参考情報's form take the building chosen in 「建物」, whose detail follows."""
    p, fake, iface = plugin
    dock = warehouse(p)
    events = p.docks["SatObsEvents"]
    events.show()
    events.reload()
    assert wait_for(lambda: events.events is not None and events.task is None)
    events.choose("EV-1")
    events.tabs.setCurrentIndex(3)
    events.buttons["ref_link"].click()
    [line] = events._menu.actions()
    assert line.text() == "建物で選択した建物: 倉庫（サンプル）"
    line.trigger()
    events._menu.close()
    assert wait_for(lambda: events.item_tables["building"].rowCount() == 1 and events.task is None)
    assert wait_for(lambda: "イベント: 台風 12 号" in dock.detail.text(), 10000), dock.detail.text()
    # An info of the list linked to it: under the building at once.
    dock.choose("BLD-0003")
    idle(dock)
    references = p.docks["SatObsReferences"]
    references.show()
    references.period.setCurrentIndex(references.period.findData(None))
    assert wait_for(lambda: bool(references.infos) and references.task is None)
    references.choose("REF-1")
    form = references.edit()
    references._link_menu = None
    form.link_button.click()
    assert wait_for(lambda: references._link_menu is not None)
    line = references._link_menu.actions()[-1]
    assert line.text().startswith("建物で選択した建物: ")
    line.trigger()
    references._link_menu.close()
    assert wait_for(lambda: any(form.links.item(i).text().startswith("建物: ") for i in range(form.links.count())))
    assert wait_for(lambda: "参考情報: 1 件" in dock.detail.text(), 10000), dock.detail.text()
    form.reject()


def test_its_reference_infos_a_request_over_it_and_its_images(plugin):
    p, fake, iface = plugin
    dock = warehouse(p)
    assert wait_for(lambda: "参考情報: 1 件（倉庫の建て替えの発表）" in dock.detail.text(), 10000), dock.detail.text()
    assert dock.buttons["references"].isEnabled()
    dock.show_references()
    references = p.docks["SatObsReferences"]
    assert wait_for(lambda: references.focus is not None and [x.id for x in references.focus[1]] == ["REF-1"], 10000), references.status.text()
    assert references.focus[0] == "建物「倉庫（サンプル）」の参考情報"
    # 「この建物で依頼…」: the outline as the request's area.
    form = dock.request_here()
    assert form is not None
    r = form.request
    assert r.name == "倉庫（サンプル）" and r.shape_kind == "範囲" and "建物 BLD-0001" in r.note
    assert r.rings and bl.same_outline(r.rings, dock.chosen().rings)
    form.close()
    # 「この建物の画像」: the catalog searched over the outline.
    dock.search_images()
    catalog = p.docks["SatObsImageCatalog"]
    assert catalog.area_box.currentData() == "drawn" and bl.same_outline(catalog.drawn, dock.chosen().rings)
    # Without the role to make requests: no button.
    dock.set_allows(lambda feature: feature != "requests.edit")
    dock.roles_changed()
    assert not wanted(dock.buttons["request"])
