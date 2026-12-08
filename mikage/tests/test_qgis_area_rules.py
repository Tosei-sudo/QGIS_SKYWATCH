"""
観測記録の属性ルールを動かし直す in the 「共有」 tab (tsudo 2026-12-08, 「MIKAGE が動かす」): a save that moves an
area's shape (or its 有効・用途, or a new area), a 取り込み and its undo, a 一括編集 and its undo update the records
around the areas as they are, so that the server's rules run; many records are asked first; the chosen areas'
records by hand (その他 ▸ 観測記録の属性ルールを動かす…); nothing without `rerunRulesOnAreaChange`.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core import area_rules  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_notice_feed import config_of, plugin, write_config  # noqa: E402,F401
from mikage.tests.test_qgis_org_areas import CATEGORIES, PLACES, box, org, panel_of  # noqa: E402,F401
from mikage.ui import org_areas_panel  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402

OBS = "https://example.com/arcgis/rest/services/Observations/FeatureServer/0"
OBS_FIELDS = {"OBS_ID": "esriFieldTypeString", "KIND": "esriFieldTypeString", "DELETED_AT": "esriFieldTypeDate",
              "NAMED_AREA_OBJECTID": "esriFieldTypeInteger", "UPDATED_DATE": "esriFieldTypeDate", "UPDATED_USER": "esriFieldTypeString"}


def with_records(org, tmp_path, rerun=True):
    """The records' layer: 中 inside 横須賀港 (139.65–139.70 / 35.55–35.60), 南 just south of it, 外 far away."""
    p, iface, places, categories, fake = org
    obs = fake.add_layer(OBS, FakeLayer(dict(OBS_FIELDS)))
    obs.add({"OBS_ID": "中", "KIND": "船舶", "NAMED_AREA_OBJECTID": 2}, {"x": 139.67, "y": 35.57})
    obs.add({"OBS_ID": "南", "KIND": "船舶", "NAMED_AREA_OBJECTID": 1}, {"x": 139.67, "y": 35.52})
    obs.add({"OBS_ID": "外", "KIND": "船舶"}, {"x": 135.0, "y": 34.0})
    config = config_of(tmp_path)
    config["namedAreas"] = {"url": PLACES, "categories": CATEGORIES, "label": "組織の関心"}
    config["observationStores"] = [{"label": "記録", "url": OBS, **({"rerunRulesOnAreaChange": True} if rerun else {})}]
    write_config(tmp_path, config)
    p.api.reload_config()
    assert p.api.problems == [], p.api.problems
    return obs


def touched(fake):
    """The records sent to the records' layer (their attributes), in order."""
    return [u["attributes"] for url, form in fake.asked if url == OBS + "/applyEdits" for u in json.loads(form.get("updates") or "[]")]


def names(obs, sent):
    by_oid = {r["attributes"]["OBJECTID"]: r["attributes"]["OBS_ID"] for r in obs.rows}
    return sorted(by_oid[a["OBJECTID"]] for a in sent)


def test_a_moved_shape_runs_the_rules_of_the_records_around_it(org, tmp_path):
    p, iface, places, _c, fake = org
    obs = with_records(org, tmp_path)
    dock, panel = panel_of(p)
    panel.choose("NA-000101")
    assert wait_for(lambda: panel.shape.text() == "頂点 4")
    fake.asked.clear()
    # 形を描き直す: moved south (35.50–35.56): 南 comes in, 中 stays; both are updated as they are.
    panel.redraw_button.setChecked(True)
    panel._drawn([[139.65, 35.50], [139.70, 35.50], [139.70, 35.56], [139.65, 35.56]])
    panel.save()
    assert wait_for(lambda: "観測記録 2 件の属性ルールを動かした" in panel.status.text()), panel.status.text()
    sent = touched(fake)
    assert names(obs, sent) == ["中", "南"]
    # The object id and the record's own id only: no tracking fields, no shape.
    assert all(sorted(a) == ["OBJECTID", "OBS_ID"] for a in sent)
    assert "「横須賀港」を保存" in panel.status.text()
    # A save of a name alone runs nothing.
    fake.asked.clear()
    panel.name.setText("横須賀")
    panel._form_edited()
    panel.save()
    assert wait_for(lambda: not panel._saving and "「横須賀」を保存" in panel.status.text())
    assert wait_for(lambda: not panel._rules_running)
    assert touched(fake) == [] and "属性ルール" not in panel.status.text()
    # Stopped (有効 off): its records again.
    panel.active.setChecked(False)
    panel._form_edited()
    panel.save()
    assert wait_for(lambda: "観測記録 2 件の属性ルールを動かした" in panel.status.text()), panel.status.text()
    assert names(obs, touched(fake)) == ["中", "南"]


def test_without_the_setting_nothing_is_sent_and_there_is_no_button(org, tmp_path):
    p, iface, places, _c, fake = org
    with_records(org, tmp_path, rerun=False)
    dock, panel = panel_of(p)
    assert not wanted(panel.buttons["rules"])
    panel.choose("NA-000101")
    fake.asked.clear()
    panel.redraw_button.setChecked(True)
    panel._drawn([[139.65, 35.50], [139.70, 35.50], [139.70, 35.56], [139.65, 35.56]])
    panel.save()
    assert wait_for(lambda: not panel._saving and "「横須賀港」を保存" in panel.status.text())
    assert touched(fake) == [] and not panel._rules_running


def test_by_hand_for_the_chosen_areas_after_asking(org, tmp_path, monkeypatch):
    p, iface, places, _c, fake = org
    obs = with_records(org, tmp_path)
    dock, panel = panel_of(p)
    assert wanted(panel.buttons["rules"])
    # Changed in ArcGIS Pro: 南 is in 横須賀港 now; the shape now is read.
    places.rows[1]["geometry"] = box(139.65, 35.50, 139.70, 35.60)
    panel.book.load()
    assert wait_for(lambda: panel.book.list is not None and not panel.book.loading)
    panel.choose("NA-000101")
    asked = []
    monkeypatch.setattr(org_areas_panel, "ask_no", lambda _p, _t, text, yes="": asked.append(text) or False)
    fake.asked.clear()
    assert panel.rerun_rules_chosen()
    assert wait_for(lambda: "動かしていない" in panel.status.text()), panel.status.text()
    assert "観測記録 2 件" in asked[0] and touched(fake) == []
    monkeypatch.setattr(org_areas_panel, "ask_no", lambda _p, _t, text, yes="": True)
    assert panel.rerun_rules_chosen()
    assert wait_for(lambda: "観測記録 2 件の属性ルールを動かした" in panel.status.text()), panel.status.text()
    assert names(obs, touched(fake)) == ["中", "南"] and panel.status.text().startswith("「横須賀港」")


def test_many_records_are_asked_first(org, tmp_path, monkeypatch):
    p, iface, places, _c, fake = org
    obs = with_records(org, tmp_path)
    monkeypatch.setattr(area_rules, "ASK_OVER", 1)
    dock, panel = panel_of(p)
    panel.choose("NA-000101")
    asked = []
    monkeypatch.setattr(org_areas_panel, "ask_no", lambda _p, _t, text, yes="": asked.append(text) or False)
    fake.asked.clear()
    panel.redraw_button.setChecked(True)
    panel._drawn([[139.65, 35.50], [139.70, 35.50], [139.70, 35.56], [139.65, 35.56]])
    panel.save()
    assert wait_for(lambda: "観測記録 2 件の属性ルールは動かしていない" in panel.status.text()), panel.status.text()
    assert "時間がかかる" in asked[0] and touched(fake) == []
    assert len(obs.rows) == 3


def test_a_bulk_edit_of_use_and_its_undo(org, tmp_path):
    p, iface, places, _c, fake = org
    obs = with_records(org, tmp_path)
    from mikage.core.area_bulk import BulkChange

    dock, panel = panel_of(p)
    targets = [a for a in panel.book.areas if a.name in ("横須賀港", "長浦")]
    fake.asked.clear()
    assert panel.bulk_edit(BulkChange(values={"use": "関心地域"}), targets, ask=False)
    assert wait_for(lambda: "観測記録 1 件の属性ルールを動かした" in panel.status.text()), panel.status.text()
    assert names(obs, touched(fake)) == ["中"] and panel.status.text().startswith("1 件を一括編集")
    fake.asked.clear()
    assert panel.bulk_undo()
    assert wait_for(lambda: "観測記録 1 件の属性ルールを動かした" in panel.status.text() and "元に戻した" in panel.status.text())
    assert names(obs, touched(fake)) == ["中"]


def test_an_import_and_its_undo(org, tmp_path):
    from mikage.core.area_import import ImportResult
    from mikage.core.area_rules import AreaChange

    p, iface, places, _c, fake = org
    obs = with_records(org, tmp_path)
    dock, panel = panel_of(p)
    yoko = panel.book.find_id("NA-000101")
    # 横須賀港 imported moved north (35.58–35.65): 中 was in it before and stays; 南 is in neither.
    result = ImportResult(updated=[yoko], changes=[AreaChange("横須賀港", yoko.oid, box(139.65, 35.58, 139.70, 35.65)["rings"],
                                                              box(139.65, 35.55, 139.70, 35.60)["rings"])])
    fake.asked.clear()
    panel.imported(result)
    assert wait_for(lambda: "観測記録 1 件の属性ルールを動かした" in panel.status.text()), panel.status.text()
    assert names(obs, touched(fake)) == ["中"] and panel.status.text().startswith("取り込み: 更新 1 件")
    fake.asked.clear()
    panel.import_undone(result)
    assert wait_for(lambda: "観測記録 1 件の属性ルールを動かした" in panel.status.text() and "取り消した" in panel.status.text())
    assert names(obs, touched(fake)) == ["中"]
