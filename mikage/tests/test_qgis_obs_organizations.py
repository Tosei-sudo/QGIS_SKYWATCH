"""
組織台帳 with the records (tsudo, 2026-11-30: 「個体には紐付けて、モノも紐付け
られて」「例外だけ記録に付けられる」): a known individual's 「組織」 in
「分類体系の編集」 (its 所属 text kept read only, and turned into links with
「所属の文字から紐付け…」), a thing's in 「このモノの詳細」, and a record's in
its form: its own link, else its thing's, else its individual's, at the image's
time; and 「組織」's dock opening an individual, a thing and a record.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsSettings  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.obs.taxonomy import find  # noqa: E402
from mikage.core.organizations import MEMBER, OBSERVATION, THING  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.features.organizations import Organizations  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import _types  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

ORGS = "https://example.com/arcgis/rest/services/Organizations/FeatureServer/0"
LINKS = "https://example.com/arcgis/rest/services/Organizations/FeatureServer/1"
SHIPS = [{"name": "船舶", "levels": ["大分類", "種別", "級"], "nameLabel": "艦名", "children": [
    {"name": "支援船", "children": [
        {"name": "〇〇級", "members": [{"name": "△△", "specs": {"番号": "101", "所属": "第1支援群"}}, "□□"]},
    ]},
]}]
CLASS = ["船舶", "支援船", "〇〇級"]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    settings._set("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    monkeypatch.setenv("USERNAME", "田中")
    fake = FakeEsri()
    orgs = fake.add_layer(ORGS, FakeLayer(_types(sample.ORG_FIELDS), ""))
    for i, n, ne, k, a, parent, kind, c, o, note in sample.ORGANIZATIONS:
        orgs.add({"ORG_ID": i, "ORG_NAME": n, "ORG_NAME_EN": ne, "NAME_KANA": k, "NAME_ALIAS": a or None, "PARENT_ID": parent or None,
                  "ORG_KIND": kind, "COUNTRY_CODE": c, "ACTIVE": 1, "SORT_ORDER": o})
    fake.add_layer(LINKS, FakeLayer(_types(sample.ORG_LINK_FIELDS), ""))
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"cloudForecast": False, "organizations": {"url": ORGS, "links": LINKS}}, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Observations, Organizations)
    p.initGui()
    layer = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
    assert layer.isValid()
    QgsProject.instance().addMapLayers([layer])
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    iface.canvas.setExtent(layer.extent())
    dock = p.api.observation_dock
    dock.show()
    assert dock.book.set_taxonomy(SHIPS)
    ledger = p.org_ledger
    ledger.load()
    assert wait_for(lambda: ledger.book is not None and not ledger.loading), ledger.failure
    yield p, fake, dock
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def links(fake):
    return [r["attributes"] for r in fake.layers[LINKS].rows]


def member_id(dock, name):
    return find(dock.book.taxonomy(), CLASS).member(name).id


def test_an_individuals_affiliation_text_becomes_a_link(plugin):
    p, fake, dock = plugin
    editor = p.docks["SatObsTaxonomy"]
    dock.edit_taxonomy(CLASS, "△△")
    assert editor.member == "△△" and editor.member_org.isVisibleTo(editor.member_form)
    # 所属 written as text stays, read only; 「組織」 says none yet.
    box = editor._member_spec_inputs["所属"]
    assert box.text() == "第1支援群" and box.isReadOnly()
    assert editor.member_org.text.text() == "なし"
    # □□ has no 所属: no box for it (the organisation is 「組織」).
    dock.edit_taxonomy(CLASS, "□□")
    assert "所属" not in editor._member_spec_inputs
    dialog = editor.link_affiliations()
    assert [(m.text, m.found.id, [label for _k, label in m.members]) for m in dialog.lines] == [("第1支援群", "ORG-SAMPLE02", ["△△（〇〇級）"])]
    button = dialog.table.cellWidget(0, 2)
    assert button.text() == "第1支援群（サンプル海軍）" and dialog.table.columnWidth(2) >= button.sizeHint().width()  # not cut
    dialog.save()
    assert wait_for(lambda: len(links(fake)) == 1)
    a = links(fake)[0]
    kaga = member_id(dock, "△△")
    assert kaga and (a["ORG_ID"], a["ITEM_TYPE"], a["ITEM_ID"], a["ITEM_LABEL"], a["LINK_KIND"], a["SOURCE"]) == (
        "ORG-SAMPLE02", MEMBER, kaga, "△△（〇〇級）", "所属", "所属の文字から")
    # The text is kept; the form shows the link; done again, nothing is left to link.
    assert find(dock.book.taxonomy(), CLASS).member("△△").specs["所属"] == "第1支援群"
    dock.edit_taxonomy(CLASS, "△△")
    assert wait_for(lambda: editor.member_org.list.count() == 1)
    assert editor.member_org.list.item(0).text() == "第1支援群（サンプル海軍）・所属"
    assert editor.link_affiliations().lines == []
    # 「組織」's dock opens the individual in the editor.
    dock.edit_taxonomy(CLASS, "□□")
    assert dock.open_member(kaga) and editor.member == "△△"


def test_a_record_takes_its_things_or_individuals_organisation_unless_it_has_its_own(plugin):
    p, fake, dock = plugin
    ledger = p.org_ledger
    # △△ is of the 1st group (linked in 「分類体系の編集」).
    editor = p.docks["SatObsTaxonomy"]
    dock.edit_taxonomy(CLASS, "△△")
    editor.member_org.add(ledger.book.find("ORG-SAMPLE02"))._save()
    assert wait_for(lambda: len(links(fake)) == 1)
    # A record of △△: its form says the individual's.
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("△△")
    dock._object_typed()
    field = dock.record_org
    assert field.isVisibleTo(dock.form) and field.text.text() == "個体「△△」から: 第1支援群（サンプル海軍）・所属"
    assert not field.add_button.isEnabled()  # a new record: its own link once saved
    dock.submit()
    [record] = dock.book.living()
    dock.open_record(record)
    assert field.item_type == OBSERVATION and field.item_id == record.id and field.add_button.isEnabled()
    # The thing linked (所属不明 then known): its own before its individual's.
    dock.choose(record.object_id)
    dock.flow_more.set_open(True)
    dock._render_rekind()
    thing = dock.flow_org
    assert thing.isVisibleTo(dock.flow_more) and thing.text.text() == "個体「△△」から: 第1支援群（サンプル海軍）・所属"
    thing.add(ledger.book.find("ORG-SAMPLE03"))._save()
    assert wait_for(lambda: len(links(fake)) == 2 and links(fake)[-1]["ITEM_TYPE"] == THING)
    assert wait_for(lambda: thing.list.count() == 1 and thing.text.text() == "")
    dock.open_record(record)
    assert field.text.text() == "モノから: 第2支援群（サンプル海軍）・所属"
    # The record's own (an exception): it alone.
    field.add(ledger.book.find("ORG-SAMPLE04"))._save()
    assert wait_for(lambda: len(links(fake)) == 3 and links(fake)[-1]["ITEM_TYPE"] == OBSERVATION)
    assert wait_for(lambda: field.list.count() == 1 and field.list.item(0).text() == "サンプル造船・所属" and field.text.text() == "")
    # 「組織」's dock opens the thing and the record.
    dock.choose(None)
    dock.open_thing(record.object_id)
    assert dock.chosen == record.object_id
    dock.close_form()
    dock.open_record_id(record.id)
    assert wait_for(lambda: dock.form.isVisible() and dock.pending is not None and dock.pending[2] is not None
                    and dock.pending[2].id == record.id)
