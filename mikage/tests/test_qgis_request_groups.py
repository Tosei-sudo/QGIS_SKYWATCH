"""
依頼グループ in QGIS (tsudo, 2026-11-11): the groups table read with the ledger, the filters of the 「撮像依頼」,
「撮像計画ファイル出力」 and 「撮像予定」 docks (自分のグループ by the table's members), the form's group and the bulk edit.
"""
import json
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsPointXY, QgsProject, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.request.bulk import RequestChange  # noqa: E402
from mikage.core.request.groups import MINE, NO_GROUP  # noqa: E402
from mikage.core.request.model import jst_day  # noqa: E402
from mikage.core.request.store import DEFAULT_HISTORY_FIELDS, DEFAULT_REQUEST_FIELDS, HistoryRow, history_attributes  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.prefs import requests as request_prefs  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.features.requests import Requests  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.test_plan import LINE1, LINE2  # noqa: E402

SATS = "https://example.com/arcgis/rest/services/Sats/FeatureServer/0"
LEDGER = "https://example.com/arcgis/rest/services/Req/FeatureServer/0"
HISTORY = "https://example.com/arcgis/rest/services/Req/FeatureServer/1"
GROUPS = "https://example.com/arcgis/rest/services/Req/FeatureServer/2"
TOKYO = [[[139.8, 35.45], [139.9, 35.45], [139.9, 35.55], [139.8, 35.55], [139.8, 35.45]]]

CONFIG = {
    "cloudForecast": False,
    # The user name the plugin goes by (as USERNAME): a member of 第1班.
    "editTracking": {"user": "Tsudo"},
    "satelliteCatalogs": [{"label": "衛星", "url": SATS, "fields": {"name": "NAME", "tle": "TLE", "kind": "KIND", "series": "SERIES"}}],
    "requestStores": [{"label": "撮像依頼", "url": LEDGER, "history": HISTORY, "groups": GROUPS}],
    "requestExports": [{"system": "SYS-A", "label": "A", "kind": "光学", "series": ["OPT"], "format": "csv",
                        "columns": [{"key": "ID", "source": "id"}, {"key": "班", "source": "group"}]}],
}


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsSettings().remove("mikage")
    config = tmp_path / "config.json"
    config.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(config))
    fake = FakeEsri()
    sats = fake.add_layer(SATS, FakeLayer({n: "esriFieldTypeString" for n in ("NAME", "TLE", "KIND", "SERIES")}))
    sats.add({"NAME": "OPT 1", "TLE": f"{LINE1}\n{LINE2}", "KIND": "光学", "SERIES": "OPT"})
    types = {n: "esriFieldTypeString" for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: "esriFieldTypeDate" for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST")})
    ledger = fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    now = time.time() * 1000
    for rid, name, group in (("R-1", "東京湾", "第1班"), ("R-2", "大阪湾", "第2班"), ("R-3", "横浜", None), ("R-4", "呉", "旧体制")):
        ledger.add({"REQ_ID": rid, "REQ_NAME": name, "PRIORITY": 500, "KIND": "光学", "CATEGORY": "臨時", "ACHIEVE": "期間内1回",
                    "STATUS": "有効", "START_AT": now - 86400000, "END_AT": now + 5 * 86400000, "REQUEST_GROUP": group},
                   {"rings": TOKYO, "spatialReference": {"wkid": 4326}})
    htypes = {n: "esriFieldTypeString" for n in DEFAULT_HISTORY_FIELDS.values()}
    htypes.update(RUN_DATE="esriFieldTypeDate", TARGET_DATE="esriFieldTypeDate", PLANNED_AT="esriFieldTypeDate", CLOUD="esriFieldTypeDouble",
                  SCENES="esriFieldTypeInteger", BOOST_DONE="esriFieldTypeInteger")
    history = fake.add_layer(HISTORY, FakeLayer(htypes, "esriGeometryPolygon"))
    groups = fake.add_layer(GROUPS, FakeLayer({"GROUP_NAME": "esriFieldTypeString", "MEMBERS": "esriFieldTypeString",
                                               "SORT_ORDER": "esriFieldTypeInteger", "ACTIVE": "esriFieldTypeSmallInteger",
                                               "NOTE": "esriFieldTypeString"}, "esriGeometryNone"))
    for name, members, order, active in (("第2班", "sato", 2, 1), ("第1班", "tsudo, yamada", 1, 1), ("旧体制", "", 9, 0)):
        groups.add({"GROUP_NAME": name, "MEMBERS": members, "SORT_ORDER": order, "ACTIVE": active, "NOTE": f"{name}の依頼"})

    iface = FakeIface()
    p = small_plugin(iface, Requests)
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    yield p, fake, history
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def names(dock):
    return sorted(r.name for r in dock.shown)


def choices(box):
    """The filter's entries: 「すべてのグループ」 (nothing ticked), then the values to tick."""
    return [(box.all_text, None)] + box.items()


def test_the_requests_dock_filters_and_the_form_chooses_a_group(plugin):
    p, fake, history = plugin
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None), dock.status.text()
    assert dock.groups_read and [g.name for g in dock.groups] == ["第1班", "第2班", "旧体制"]
    box = dock.group_filter
    assert box.isVisibleTo(dock) and box.my == ("第1班",)
    assert choices(box) == [("すべてのチーム", None), ("自分のチーム", MINE), ("第1班", "第1班"), ("第2班", "第2班"),
                            ("旧体制（使用停止）", "旧体制"), ("チームなし", NO_GROUP)]
    assert len(dock.shown) == 4
    heads = [dock.model.horizontalHeaderItem(c).text() for c in range(dock.model.columnCount())]
    assert heads[:3] == ["名前", "地域", "チーム"]
    row = next(i for i, r in enumerate(dock.shown) if r.name == "大阪湾")
    assert dock.model.item(row, 2).text() == "第2班"

    box.choose(MINE)
    assert names(dock) == ["東京湾"] and request_prefs.group_filter("requests") == MINE
    box.choose("第2班")
    assert names(dock) == ["大阪湾"]
    box.choose(NO_GROUP)
    assert names(dock) == ["横浜"]
    box.choose("旧体制")
    assert names(dock) == ["呉"]
    # Kept in the list's 「ビュー」 too.
    assert dock.views.state()["filters"]["group"] == {"checked": ["旧体制"]}
    # Several groups at once (2026-11-16): any of them; kept as a list, also in a view.
    box.choose(["第2班", NO_GROUP])
    assert names(dock) == ["大阪湾", "横浜"] and box.text() == "第2班・チームなし"
    assert json.loads(request_prefs.group_filter("requests")) == ["第2班", NO_GROUP]
    assert dock.views.state()["filters"]["group"] == {"checked": ["第2班", NO_GROUP]}
    box.toggle(MINE)
    assert names(dock) == ["大阪湾", "東京湾", "横浜"] and box.chosen() == [MINE, "第2班", NO_GROUP]
    # A view applied: its ticks; none ticked is all.
    dock.views.apply({"filters": {"group": {"checked": ["第1班"]}, "status": {"checked": []}}})
    assert names(dock) == ["東京湾"]
    dock.views.apply({"filters": {"group": {"checked": []}}})
    assert len(dock.shown) == 4
    # The status filter too: 停止 and 完了 together.
    dock.status_filter.choose(["停止", "完了"])
    assert dock.shown == []
    dock.status_filter.choose(["有効", "停止"])
    assert len(dock.shown) == 4 and json.loads(qsettings.pref("requests/status")) == ["有効", "停止"]
    dock.status_filter.choose([])
    box.choose(None)
    assert len(dock.shown) == 4 and request_prefs.group_filter("requests") == ""
    # The request chosen filtered out: no longer chosen, so 「編集…」「削除」 do not act on it unseen (操作性点検 9, 2026-11-23).
    dock._row(next(i for i, r in enumerate(dock.shown) if r.name == "大阪湾"))
    assert dock.chosen.name == "大阪湾" and dock.edit_button.isEnabled() and dock.delete_button.isEnabled()
    box.choose("第1班")
    assert dock.chosen is None and not dock.edit_button.isEnabled() and not dock.delete_button.isEnabled()
    box.choose(None)
    assert dock.chosen is None and len(dock.shown) == 4
    # Two chosen (Ctrl), one filtered out: the other stays chosen, the one 「編集…」 acts on (操作性点検の再検証, 2026-11-23).
    dock.select([r.id for r in dock.shown if r.name in ("東京湾", "大阪湾")])
    dock._row(next(i for i, r in enumerate(dock.shown) if r.name == "大阪湾"))
    assert sorted(r.name for r in dock.selected()) == ["大阪湾", "東京湾"]
    box.choose("第1班")
    assert [r.name for r in dock.selected()] == ["東京湾"] and dock.chosen.name == "東京湾" and dock.edit_button.isEnabled()
    box.choose(None)
    assert [r.name for r in dock.selected()] == ["東京湾"] and dock.chosen.name == "東京湾"
    dock.table.clearSelection()
    dock.chosen = None

    # A new request starts in the user's own group; only the groups in use are offered.
    dock.edit(new=True)
    form = dock.form
    assert [form.group.itemText(i) for i in range(form.group.count())] == ["（チームなし）", "第1班", "第2班"]
    assert not form.group.isEditable() and form.group_value() == "第1班"
    form.name.setText("千葉港")
    form.group.setCurrentIndex(form.group.findData("第2班"))
    form._point_clicked(QgsPointXY(140.08, 35.58))
    form._save_clicked()
    assert wait_for(lambda: dock.task is None and len(dock.requests) == 5), dock.status.text()
    saved = next(r for r in fake.layers[LEDGER].rows if r["attributes"]["REQ_NAME"] == "千葉港")
    assert saved["attributes"]["REQUEST_GROUP"] == "第2班"
    # The next new one starts in the group last saved.
    dock.edit(new=True)
    assert dock.form.group_value() == "第2班"
    dock.form.close()

    # A request of a group no longer used keeps it in the form.
    dock.chosen = next(r for r in dock.requests if r.name == "呉")
    dock.edit()
    form = dock.form
    assert form.group.currentText() == "旧体制（使用停止か、一覧になし）" and form.group_value() == "旧体制"
    assert form.value().group == "旧体制"
    form.close()

    # Bulk edit: the groups to choose from, 「（グループなし）」 taking requests out of theirs.
    dock.select([r.id for r in dock.requests if r.name in ("横浜", "呉")])
    dialog = dock.bulk_edit()
    assert dialog.inputs["group"].itemText(0) == "（チームなし）"
    dialog.reject()
    chosen = dock.selected()
    assert dock.apply_bulk(chosen, RequestChange(group="第1班"))
    assert wait_for(lambda: dock.task is None and "チーム 第1班" not in dock.status.text() and "件を変更" in dock.status.text()), \
        dock.status.text()
    groups = {r["attributes"]["REQ_NAME"]: r["attributes"].get("REQUEST_GROUP") for r in fake.layers[LEDGER].rows}
    assert groups["横浜"] == groups["呉"] == "第1班"
    box.choose(MINE)
    assert names(dock) == ["呉", "東京湾", "横浜"]


def test_the_day_and_the_schedule_filter_by_group(plugin):
    p, fake, history = plugin
    daily = p.api.plan_files
    daily.show()
    daily.group_filter.choose(MINE)
    assert daily.group_filter.chosen() == [MINE] and request_prefs.group_filter("plan_files") == MINE
    # A choice kept from last time is there when the dock opens, before the groups are read.
    from mikage.ui.request_groups import GroupFilter
    again = GroupFilter("plan_files")
    assert again.chosen() == [MINE] and not again.isHidden() and again.passes("") is False
    again.deleteLater()
    # Several kept (a JSON list), and a single one kept by the plugin before (as it is).
    request_prefs.set_group_filter("plan_files", json.dumps(["第2班", NO_GROUP], ensure_ascii=False))
    again = GroupFilter("plan_files")
    assert again.chosen() == ["第2班", NO_GROUP] and again.passes("") and again.passes(" 第2班") and not again.passes("第1班")
    again.deleteLater()
    request_prefs.set_group_filter("plan_files", MINE)
    daily.run()
    assert wait_for(lambda: daily.plan is not None and daily.task is None), daily.status.text()
    assert len(daily.plan.candidates) == 4
    assert sorted(c.request.name for c in daily.shown) == ["東京湾"]
    col = [daily.model.horizontalHeaderItem(c).text() for c in range(daily.model.columnCount())].index("チーム")
    assert daily.model.item(0, col).text() == "第1班"
    daily.group_filter.choose(None)
    assert len(daily.shown) == 4
    # The group filter only narrows what is shown: writing still goes by system.
    assert daily.target() is None

    # The history keeps the group as written; rows written before groups use the ledger's.
    today = jst_day(time.time() * 1000).isoformat()
    now = time.time() * 1000
    for rid, name, group in (("R-1", "東京湾", "第1班"), ("R-2", "大阪湾", ""), ("R-3", "横浜", "")):
        row = HistoryRow("RUN1", now, today, rid, system="SYS-A", result="採用", name=name, group=group, captured="未判定",
                         adoption="不明", rings=TOKYO)
        history.add({k: v for k, v in history_attributes(row, DEFAULT_HISTORY_FIELDS).items() if v is not None},
                    {"rings": TOKYO, "spatialReference": {"wkid": 4326}})
    schedule = p.api.schedule
    schedule.show()
    # (Shown as a tab beside the plan-file dock: read as a click on its tab would.)
    wait_for(lambda: not schedule.busy)
    schedule.reload(refresh=True)
    assert wait_for(lambda: schedule._loaded and not schedule.busy and len(schedule.rows) == 3), schedule.status.text()
    assert schedule.group_of(next(r for r in schedule.rows if r.name == "大阪湾")) == "第2班"
    schedule.group_filter.choose("第2班")
    assert names(schedule) == ["大阪湾"]
    schedule.group_filter.choose(MINE)
    assert names(schedule) == ["東京湾"]
    schedule.group_filter.choose(NO_GROUP)
    assert names(schedule) == ["横浜"]
    assert "（表示 1 件）" in schedule.status.text()
    schedule.group_filter.choose(["第2班", NO_GROUP])
    assert names(schedule) == ["大阪湾", "横浜"]
    schedule.group_filter.choose(NO_GROUP)
    heads = [schedule.model.horizontalHeaderItem(c).text() for c in range(schedule.model.columnCount())]
    assert heads[:3] == ["状態", "名前", "チーム"]
    layer = schedule.to_layer()
    assert [f["チーム"] for f in layer.getFeatures()] == [""]
    schedule.group_filter.choose("第2班")
    layer = schedule.to_layer()
    assert [f["チーム"] for f in layer.getFeatures()] == ["第2班"]


def test_without_a_table_the_group_is_typed(plugin, tmp_path):
    p, fake, history = plugin
    config = json.loads(json.dumps(CONFIG))
    del config["requestStores"][0]["groups"]
    path = tmp_path / "plain.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    p.context.reload()
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None and dock.requests), dock.status.text()
    # The groups found on the requests are still there to filter by; none is the user's own.
    assert [d for _t, d in choices(dock.group_filter)] == [None, "旧体制", "第1班", "第2班", NO_GROUP]
    dock.edit(new=True)
    form = dock.form
    assert form.group.isEditable() and form.group_value() == ""
    form.group.setEditText(" 臨時班 ")
    assert form.value().group == "臨時班"
    form.close()


def test_a_groups_table_that_cannot_be_read_leaves_the_requests(plugin):
    p, fake, history = plugin
    del fake.layers[GROUPS]
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None and dock.requests), dock.status.text()
    assert len(dock.requests) == 4 and "チームの表の取得に失敗" in dock.status.text()
    assert not dock.groups_read and not dock.known()["groupTable"]
    assert [d for _t, d in choices(dock.group_filter)] == [None, "旧体制", "第1班", "第2班", NO_GROUP]


# --- 「依頼グループ…」 (tsudo, 2026-11-23: groups added and changed from the plugin) -----------------------------

def _names(dialog):
    return [dialog.model.item(r, 0).text() for r in range(dialog.model.rowCount())]


def _pick(dialog, name):
    dialog.table.clearSelection()
    dialog.table.selectRow(_names(dialog).index(name))


def _open_groups(p):
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None), dock.status.text()
    assert dock.groups_button.isVisibleTo(dock)
    dock.groups_button.click()
    dialog = p.request_group_dialog
    assert dialog is not None and dialog.isVisible()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount()), dialog.status.text()
    return dock, dialog


def test_groups_added_renamed_ordered_and_deleted(plugin):
    from mikage.ui.request_group_dialog import COLUMNS

    p, fake, _history = plugin
    dock, dialog = _open_groups(p)
    table = fake.layers[GROUPS]
    assert _names(dialog) == ["第1班", "第2班", "旧体制"]
    assert [dialog.model.item(r, COLUMNS.index("依頼")).text() for r in range(3)] == ["1", "1", "1"]
    assert [dialog.model.item(r, COLUMNS.index("状態")).text() for r in range(3)] == ["使用中", "使用中", "使用停止"]
    assert dialog.model.item(0, 0).font().bold() and not dialog.model.item(1, 0).font().bold()
    assert dialog.status.text() == "チーム 3 件（使用中 2 件）"
    assert all(b.isVisible() for b in (dialog.add_button, dialog.edit_button, dialog.up_button, dialog.down_button, dialog.delete_button))

    # 新規…: the user is a member from the start; saved last in the order, and offered at once by the docks.
    form = dialog.add()
    assert form.members.text() == "Tsudo" and form.active.isChecked()
    form.name.setText("第1班 ")
    form._accept()
    assert form.isVisible() and form.problem.text().startswith("同じ名前のチーム「第1班」がある")
    form.name.setText("第3班")
    form.add_member("sato")
    form.add_member("TSUDO")
    form.note.setText("港湾の臨時")
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 4), dialog.status.text()
    row = table.rows[-1]["attributes"]
    assert (row["GROUP_NAME"], row["MEMBERS"], row["SORT_ORDER"], row["ACTIVE"], row["NOTE"]) == ("第3班", "Tsudo, sato", 10, 1, "港湾の臨時")
    assert dialog.status.text().startswith("「第3班」を作成。チーム 4 件")
    assert "第3班" in [k for _t, k in dock.group_filter.items()] and dock.group_filter.my == ("第1班", "第3班")
    dock.edit(new=True)
    assert dock.form.group.findData("第3班") >= 0
    dock.form.close()

    # 編集… with a new name: the ledger's request of it put in the new name too (got again by the dock).
    _pick(dialog, "第1班")
    form = dialog.edit()
    form.name.setText("第一班")
    assert form.renamed.isVisibleTo(form) and "依頼 1 件のチーム名も「第一班」に変更" in form.renamed.text()
    form._accept()
    assert wait_for(lambda: dialog.task is None and "第一班" in _names(dialog)), dialog.status.text()
    assert dialog.status.text().startswith("「第1班」を「第一班」に変更・依頼 1 件に新しい名前を反映")
    ledger = {r["attributes"]["REQ_NAME"]: r["attributes"].get("REQUEST_GROUP") for r in fake.layers[LEDGER].rows}
    assert ledger["東京湾"] == "第一班" and ledger["大阪湾"] == "第2班"
    assert wait_for(lambda: dock.task is None and any(r.group == "第一班" for r in dock.requests)), dock.status.text()
    assert "第1班" not in [k for _t, k in dock.group_filter.items()]

    # 上へ: the order numbered again; the same group still chosen.
    _pick(dialog, "第3班")
    assert dialog.up_button.isEnabled() and not dialog.down_button.isEnabled()
    dialog.move_group(-1)
    assert wait_for(lambda: dialog.task is None and _names(dialog) == ["第一班", "第2班", "第3班", "旧体制"]), dialog.status.text()
    orders = {r["attributes"]["GROUP_NAME"]: r["attributes"]["SORT_ORDER"] for r in table.rows}
    assert orders == {"第一班": 1, "第2班": 2, "第3班": 3, "旧体制": 4}
    assert [g.name for g in dialog.selected()] == ["第3班"]
    assert [k for _t, k in dock.group_filter.items()][1:5] == ["第一班", "第2班", "第3班", "旧体制"]

    # 使用停止 in the form: no longer offered for new requests.
    _pick(dialog, "第2班")
    form = dialog.edit()
    form.active.setChecked(False)
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.status.text().startswith("「第2班」を更新")), dialog.status.text()
    assert next(r for r in table.rows if r["attributes"]["GROUP_NAME"] == "第2班")["attributes"]["ACTIVE"] == 0
    dock.edit(new=True)
    assert dock.form.group.findData("第2班") < 0
    dock.form.close()

    # 削除…: not a group with requests; one without is.
    _pick(dialog, "旧体制")
    dialog.delete(ask=False)
    assert "依頼があるチームは削除不可: 旧体制（1 件）" in dialog.status.text() and len(table.rows) == 4
    _pick(dialog, "第3班")
    dialog.delete(ask=False)
    assert wait_for(lambda: dialog.task is None and "第3班" not in _names(dialog)), dialog.status.text()
    assert dialog.status.text().startswith("1 件を削除") and len(table.rows) == 3
    assert "第3班" not in [k for _t, k in dock.group_filter.items()]
    dialog.close()


def test_two_people_in_the_team_dialog_and_a_refusal(plugin):
    """A person added by someone else while the form is open stays; a save refused brings the form back (2026-12-28)."""
    p, fake, _history = plugin
    _dock, dialog = _open_groups(p)
    row = fake.layers[GROUPS].rows[0]["attributes"]
    _pick(dialog, "第1班")
    form = dialog.edit()
    row["MEMBERS"] = f"{row['MEMBERS']}, mori"
    form.add_member("sato")
    fake.fail_next = {"error": {"code": 500, "message": "止まっている"}}
    form._accept()
    assert wait_for(lambda: dialog.task is None and form.isVisible()), dialog.status.text()
    assert form.problem.text().startswith("保存に失敗") and "sato" in form.members.text()
    form._accept()
    assert wait_for(lambda: dialog.task is None and "sato" in row["MEMBERS"]), dialog.status.text()
    assert "mori" in row["MEMBERS"]


def test_others_only_look_and_a_map_service_is_not_written(plugin, tmp_path):
    from mikage.ui.request_group_dialog import RequestGroupDialog

    p, fake, _history = plugin
    dock = p.api.requests
    viewer = RequestGroupDialog(p.context, lambda: dock.store, allows=lambda feature: feature != "request_groups.edit")
    viewer.show()
    viewer.run()
    assert wait_for(lambda: viewer.task is None and viewer.model.rowCount() == 3), viewer.status.text()
    buttons = (viewer.add_button, viewer.edit_button, viewer.up_button, viewer.down_button, viewer.delete_button)
    assert not any(b.isVisible() for b in buttons) and viewer.reload_button.isVisible()
    viewer.table.selectRow(0)
    assert viewer.add() is None and viewer.edit() is None
    viewer.close()
    # The table given as a map service's: listed, not written.
    url = GROUPS.replace("FeatureServer", "MapServer")
    fake.add_layer(url, fake.layers[GROUPS])
    config = json.loads(json.dumps(CONFIG))
    config["requestStores"][0]["groups"] = url
    path = tmp_path / "map.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    p.context.reload()
    listing = RequestGroupDialog(p.context, lambda: dock.store)
    listing.show()
    listing.run()
    assert wait_for(lambda: listing.task is None and listing.model.rowCount() == 3), listing.status.text()
    assert "マップサービスなので変更不可" in listing.status.text() and not listing.add_button.isVisible()
    listing.close()


def test_without_a_groups_table_the_menu_says_so(plugin, tmp_path):
    p, fake, _history = plugin
    config = json.loads(json.dumps(CONFIG))
    del config["requestStores"][0]["groups"]
    path = tmp_path / "plain.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    p.context.reload()
    pushed = []
    p.iface.messageBar().pushInfo = lambda title, text: pushed.append(text)
    next(a for a in p.actions if a.objectName() == "SatObsRequestGroups").trigger()
    assert p.request_group_dialog is None and pushed == ["チームの表が未設定（管理者に連絡: requestStores[].groups）［E703］"]
    assert not p.api.requests.groups_button.isVisibleTo(p.api.requests)


def test_groups_under_others_and_linked_to_a_portal_group(plugin, monkeypatch):
    """2026-12-05 (撮像依頼の承認制): 親グループ and ポータルのグループ in 「依頼グループ…」, the tree in the list and the filter."""
    from mikage.core import portal_groups
    from mikage.tests.test_request_group_tree import PORTAL, Portal
    from mikage.ui.request_group_dialog import COLUMNS

    p, fake, _history = plugin
    table = fake.layers[GROUPS]
    table.types.update(PARENT_GROUP="esriFieldTypeString", PORTAL_GROUP="esriFieldTypeString")
    portal = Portal()

    def send(url, form):
        return portal(url, form) if "/sharing/rest/" in url else fake(url, form)

    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(send))
    monkeypatch.setattr(portal_groups, "portal_of", lambda url: PORTAL if url else None)
    portal_groups.forget()
    try:
        dock, dialog = _open_groups(p)
        assert dialog.portal == PORTAL and len(dialog.portal_choices) == 152  # the organization's and one's own

        # 第1課 under 第1班, its people those of the portal group 「第1課」 (the user is one).
        form = dialog.add()
        assert form.portal_group.isVisibleTo(form) and form.portal_group.itemData(0) == ""
        form.name.setText("第1課")
        form.parent_group.setCurrentIndex(form.parent_group.findData("第1班"))
        form.portal_group.setCurrentIndex(form.portal_group.findData("g-kacho"))
        assert not form.members_holder.isEnabled()
        assert wait_for(lambda: "2 人: tsudo@CORP（" in form.portal_members.text() or "2 人" in form.portal_members.text()), \
            form.portal_members.text()
        assert form.portal_members.text().startswith("メンバーはポータルのグループ「第1課（自分も入っている）」の人")
        form._accept()
        assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 4), dialog.status.text()
        row = table.rows[-1]["attributes"]
        assert (row["GROUP_NAME"], row["PARENT_GROUP"], row["PORTAL_GROUP"]) == ("第1課", "第1班", "g-kacho")
        assert _names(dialog) == ["第1班", "　第1課", "第2班", "旧体制"]
        at = _names(dialog).index("　第1課")
        assert dialog.model.item(at, COLUMNS.index("メンバー")).text() == "ポータル: 第1課"
        assert dialog.model.item(at, 0).font().bold()
        # The docks: indented under 第1班; 第1班 chosen shows 第1課's requests too.
        assert ("　第1課", "第1課") in [(t, k) for t, k in dock.group_filter.items()]
        assert dock.group_filter.my == ("第1班", "第1課")
        dock.group_filter.choose(["第1班"])
        assert dock.group_filter.passes("第1課") and not dock.group_filter.passes("第2班")
        assert dock.group_filter.text() == "第1班"
        dock.group_filter.choose(None)

        # 上へ・下へ among the groups beside it: 第1課 alone under 第1班 cannot move; 第2班 goes up past 第1班 and its 第1課.
        _pick(dialog, "　第1課")
        assert not dialog.up_button.isEnabled() and not dialog.down_button.isEnabled()
        _pick(dialog, "第2班")
        dialog.move_group(-1)
        assert wait_for(lambda: dialog.task is None and _names(dialog) == ["第2班", "第1班", "　第1課", "旧体制"]), dialog.status.text()

        # A group with groups under it is not deleted; its parent cannot be one of those under it.
        _pick(dialog, "第1班")
        dialog.delete(ask=False)
        assert "配下のチームがあるチームは削除不可: 第1班（配下: 第1課）" in dialog.status.text()
        form = dialog.edit()
        assert form.parent_group.findData("第1課") < 0 and form.parent_group.findData("第2班") >= 0

        # Renamed: the name carried to 第1課's parent.
        form.name.setText("第一班")
        form._accept()
        assert wait_for(lambda: dialog.task is None and "第一班" in _names(dialog)), dialog.status.text()
        assert "配下のチーム 1 件" in dialog.status.text() and "に新しい名前を反映" in dialog.status.text()
        assert next(r for r in table.rows if r["attributes"]["GROUP_NAME"] == "第1課")["attributes"]["PARENT_GROUP"] == "第一班"
        dialog.close()
    finally:
        portal_groups.forget()


def test_a_team_double_checks_its_records_when_set_by_the_planner(plugin):
    """2026-12-07 (二重確認はチームごとのオプトイン): the 「二重確認」 column and the form's checkbox, set only by 撮像計画の担当."""
    from mikage.ui.request_group_dialog import COLUMNS, RequestGroupDialog

    p, fake, _history = plugin
    table = fake.layers[GROUPS]
    at = COLUMNS.index("二重確認")

    # Without the table's DOUBLE_CHECK: everyone is reviewed as before; the form has no checkbox.
    dock, dialog = _open_groups(p)
    assert not dialog.has_double_check
    assert [dialog.model.item(r, at).text() for r in range(3)] == ["（全員）"] * 3
    _pick(dialog, "第1班")
    form = dialog.edit()
    assert not form.double_check.isVisibleTo(form)
    form.close()
    dialog.close()

    table.types.update(PARENT_GROUP="esriFieldTypeString", DOUBLE_CHECK="esriFieldTypeSmallInteger")
    for row in table.rows:
        row["attributes"]["DOUBLE_CHECK"] = 1 if row["attributes"]["GROUP_NAME"] == "第1班" else 0
    dialog.run()
    assert wait_for(lambda: dialog.task is None and dialog.has_double_check), dialog.status.text()
    assert [dialog.model.item(r, at).text() for r in range(3)] == ["する", "", ""]

    # A team under 第1班: the form says the team above double-checks; the list 「（上: 第1班）」.
    form = dialog.add()
    assert form.double_check.isVisibleTo(form) and form.double_check.isEnabled() and not form.double_check.isChecked()
    form.name.setText("第1課")
    form.parent_group.setCurrentIndex(form.parent_group.findData("第1班"))
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 4), dialog.status.text()
    assert table.rows[-1]["attributes"]["DOUBLE_CHECK"] == 0
    assert dialog.model.item(_names(dialog).index("　第1課"), at).text() == "（上: 第1班）"
    _pick(dialog, "　第1課")
    form = dialog.edit()
    assert form.double_check_note.isVisibleTo(form) and "上のチーム「第1班」がオン" in form.double_check_note.text()
    form.close()

    # 第2班 turned on.
    _pick(dialog, "第2班")
    form = dialog.edit()
    form.double_check.setChecked(True)
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.status.text().startswith("「第2班」を更新")), dialog.status.text()
    assert next(r for r in table.rows if r["attributes"]["GROUP_NAME"] == "第2班")["attributes"]["DOUBLE_CHECK"] == 1
    assert dialog.model.item(_names(dialog).index("第2班"), at).text() == "する"
    dialog.close()

    # 依頼する人 edit teams but not their double check (shown, not changed).
    other = RequestGroupDialog(p.context, lambda: dock.store, allows=lambda feature: feature != "request_groups.double_check")
    other.show()
    other.run()
    assert wait_for(lambda: other.task is None and other.model.rowCount() == 4), other.status.text()
    _pick(other, "第2班")
    form = other.edit()
    assert form.double_check.isVisibleTo(form) and not form.double_check.isEnabled() and form.double_check.isChecked()
    assert form.double_check.toolTip() == "二重確認は撮像計画の担当が設定する"
    form.note.setText("夜勤あり")
    form._accept()
    assert wait_for(lambda: other.task is None and other.status.text().startswith("「第2班」を更新")), other.status.text()
    saved = next(r for r in table.rows if r["attributes"]["GROUP_NAME"] == "第2班")["attributes"]
    assert (saved["NOTE"], saved["DOUBLE_CHECK"]) == ("夜勤あり", 1)
    other.close()


def test_the_planner_picks_a_teams_join_rules(plugin):
    """2026-12-09 (結合ルール): the 「結合ルール」 column and the form's list of the rules (TBL_IMAGE_JOIN_RULE), set only by 撮像計画の担当."""
    import dataclasses

    from mikage.core.config import parse_config
    from mikage.ui.request_group_dialog import COLUMNS, RequestGroupDialog

    p, fake, _history = plugin
    table = fake.layers[GROUPS]
    at = COLUMNS.index("結合ルール")
    rules_url = "https://example.com/arcgis/rest/services/Req/FeatureServer/55"
    rules = fake.add_layer(rules_url, FakeLayer({"RULE_NAME": "esriFieldTypeString", "SAME_KEYS": "esriFieldTypeString",
                                                 "SORT_ORDER": "esriFieldTypeInteger"}, ""))
    for n, (name, same) in enumerate((("ALOS ストリップ", "sensor, id:20"), ("フレーム", "sensor, PASS")), start=1):
        rules.add({"RULE_NAME": name, "SAME_KEYS": same, "SORT_ORDER": n})
    p.context.config = dataclasses.replace(p.context.config, image_join_rules=parse_config({"imageJoinRules": rules_url})[0].image_join_rules)

    # Without the table's JOIN_RULES: no column text, no list in the form.
    dock, dialog = _open_groups(p)
    assert not dialog.has_join_rules and dialog.rule_names == ["ALOS ストリップ", "フレーム"]
    assert [dialog.model.item(r, at).text() for r in range(3)] == ["", "", ""]
    _pick(dialog, "第1班")
    form = dialog.edit()
    assert not form.join_rules.isVisibleTo(form)
    form.close()

    table.types.update(PARENT_GROUP="esriFieldTypeString", JOIN_RULES="esriFieldTypeString")
    for row in table.rows:
        row["attributes"]["JOIN_RULES"] = "フレーム, 消えたルール" if row["attributes"]["GROUP_NAME"] == "第1班" else None
    dialog.run()
    assert wait_for(lambda: dialog.task is None and dialog.has_join_rules), dialog.status.text()
    assert [dialog.model.item(r, at).text() for r in range(3)] == ["フレーム、消えたルール", "", ""]

    # The form: the rules ticked as the team has them, one no longer in the table marked; saved as ticked.
    _pick(dialog, "第1班")
    form = dialog.edit()
    items = [form.join_rules.item(i) for i in range(form.join_rules.count())]
    assert [(i.text(), i.checkState() == Qt.CheckState.Checked) for i in items] == [
        ("ALOS ストリップ", False), ("フレーム", True), ("消えたルール（ルールの表になし）", True)]
    items[0].setCheckState(Qt.CheckState.Checked)
    items[2].setCheckState(Qt.CheckState.Unchecked)
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.status.text().startswith("「第1班」を更新")), dialog.status.text()
    saved = next(r for r in table.rows if r["attributes"]["GROUP_NAME"] == "第1班")["attributes"]
    assert saved["JOIN_RULES"] == "ALOS ストリップ, フレーム"

    # A team under it: the rules of the team above said in the form, 「（上: 第1班）」 in the list.
    form = dialog.add()
    form.name.setText("第1課")
    form.parent_group.setCurrentIndex(form.parent_group.findData("第1班"))
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 4), dialog.status.text()
    assert dialog.model.item(_names(dialog).index("　第1課"), at).text() == "（上: 第1班）"
    _pick(dialog, "　第1課")
    form = dialog.edit()
    assert form.join_rules_note.isVisibleTo(form) and "上のチームのルールも使う: ALOS ストリップ、フレーム" in form.join_rules_note.text()
    form.close()
    dialog.close()

    # Others see them, not change them.
    other = RequestGroupDialog(p.context, lambda: dock.store, allows=lambda feature: feature != "request_groups.join_rules")
    other.show()
    other.run()
    assert wait_for(lambda: other.task is None and other.model.rowCount() == 4), other.status.text()
    _pick(other, "第1班")
    form = other.edit()
    assert form.join_rules.isVisibleTo(form) and not form.join_rules.isEnabled()
    assert form.join_rules.toolTip() == "チームの結合ルールは撮像計画の担当が設定する"
    form.note.setText("夜勤あり")
    form._accept()
    assert wait_for(lambda: other.task is None and other.status.text().startswith("「第1班」を更新")), other.status.text()
    saved = next(r for r in table.rows if r["attributes"]["GROUP_NAME"] == "第1班")["attributes"]
    assert (saved["NOTE"], saved["JOIN_RULES"]) == ("夜勤あり", "ALOS ストリップ, フレーム")
    other.close()


def test_a_renamed_team_is_renamed_where_a_dashboard_is_shared_with_it(plugin):
    """2026-12-23 (ダッシュボードのチームでの共有): the name in TBL_DASHBOARD's SHARED_WITH too; the team is renamed even when that fails."""
    from mikage.core.dashboards import DEFAULT_DASHBOARD_FIELDS
    from mikage.core.sources import EsriSource

    p, fake, _history = plugin
    url = "https://example.com/arcgis/rest/services/Dash/FeatureServer/0"
    dashboards = fake.add_layer(url, FakeLayer({n: "esriFieldTypeString" for n in DEFAULT_DASHBOARD_FIELDS.values()}, "esriGeometryNull"))
    dashboards.add({"DASHBOARD_ID": "DB-1", "SHARED_WITH": '[{"team":"第2班","role":"edit"},{"user":"sato","role":"view"}]'})
    p.context.config.dashboards = EsriSource(url, dict(DEFAULT_DASHBOARD_FIELDS))
    _dock, dialog = _open_groups(p)

    def rename(old, new):
        _pick(dialog, old)
        form = dialog.edit()
        form.name.setText(new)
        form._accept()
        assert wait_for(lambda: dialog.task is None and new in _names(dialog)), dialog.status.text()

    rename("第2班", "第二班")
    assert "ダッシュボード 1 件の共有の相手も変更" in dialog.status.text()
    assert json.loads(dashboards.rows[0]["attributes"]["SHARED_WITH"]) == [{"team": "第二班", "role": "edit"}, {"user": "sato", "role": "view"}]
    del fake.layers[url]
    rename("第二班", "第2班")
    assert "ダッシュボードの共有の相手は変更できず" in dialog.status.text()
    dialog.close()
