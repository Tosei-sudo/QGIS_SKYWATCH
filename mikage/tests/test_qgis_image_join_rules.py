"""
結合ルール in QGIS (tsudo 2026-12-09): the rules the opener's teams pick join the scenes of a take by themselves: the list
marks them, any scene opens the whole take read from the catalog, a join by hand wins, a rule's join is not taken apart;
the administrators' window 「結合ルール…」 (新規・編集・上へ・下へ・削除・試す) and the teams' choice in 「チーム…」.
"""
import dataclasses
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject  # noqa: E402

from mikage.core import config_links, name_links  # noqa: E402
from mikage.core.config import parse_config  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.qgis_io import users_io  # noqa: E402
from mikage.qgis_io.image_joins_io import LocalJoins, keeper_of  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID, SCENE_ID  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import DAY, plugin, searched  # noqa: E402,F401
from mikage.tests.test_qgis_image_joins import scenes  # noqa: E402

RULES = "https://example.com/arcgis/rest/services/Work/FeatureServer/55"
LEDGER = "https://example.com/arcgis/rest/services/Req/FeatureServer/0"
GROUPS = "https://example.com/arcgis/rest/services/Req/FeatureServer/2"
S = "esriFieldTypeString"


def with_rules(dock, fake, monkeypatch, picked=("テイク",)):
    """A rules table with 「テイク」 (the same sensor and 「T-」, 1 minute apart), and the teams: tsudo's 第1班 picks `picked`."""
    rules = fake.add_layer(RULES, FakeLayer({n: S for n in ("RULE_NAME", "CATALOG", "SENSORS", "SAME_KEYS", "CONSECUTIVE", "NOTE")}
                                            | {"STEP": "esriFieldTypeDouble", "WITHIN_MIN": "esriFieldTypeDouble",
                                               "ACTIVE": "esriFieldTypeSmallInteger", "SORT_ORDER": "esriFieldTypeInteger"}, ""))
    rules.add({"RULE_NAME": "テイク", "SAME_KEYS": "sensor, id:2", "WITHIN_MIN": 1, "ACTIVE": 1, "SORT_ORDER": 1})
    rules.add({"RULE_NAME": "使用しない", "SAME_KEYS": "sensor", "WITHIN_MIN": 60, "ACTIVE": 1, "SORT_ORDER": 2})
    teams = fake.add_layer(GROUPS, FakeLayer({"GROUP_NAME": S, "MEMBERS": S, "JOIN_RULES": S}, ""))
    teams.add({"GROUP_NAME": "第1班", "MEMBERS": "tsudo", "JOIN_RULES": ", ".join(picked) or None})
    teams.add({"GROUP_NAME": "第2班", "MEMBERS": "sato", "JOIN_RULES": "使用しない"})
    fake.add_layer(LEDGER, FakeLayer({"REQ_ID": S}, "esriGeometryPolygon"))
    parsed = parse_config({"imageJoinRules": RULES, "requestStores": [{"label": "撮像依頼", "url": LEDGER, "groups": GROUPS}]})[0]
    dock.context.config = dataclasses.replace(dock.context.config, image_join_rules=parsed.image_join_rules,
                                              request_stores=parsed.request_stores)
    monkeypatch.setattr("mikage.core.edit_stamp.user_name", lambda: "tsudo")
    monkeypatch.setattr(users_io, "stored", lambda: "")
    return rules, teams


def layer_url(fake, layer):
    return next(url for url, l in fake.layers.items() if l is layer)


def joined_layers():
    return sorted((l for l in QgsProject.instance().mapLayers().values() if l.customProperty(SCENE_ID)),
                  key=lambda l: l.customProperty(SCENE_ID))


def test_the_rules_of_the_openers_teams_join_a_take_by_themselves(plugin, monkeypatch, tmp_path):
    p, _iface, folder, fake, layer = plugin
    dock = p.api.image_catalog
    keeper = keeper_of(dock.context)
    keeper.local = LocalJoins(str(tmp_path / "image_joins.json"))
    with_rules(dock, fake, monkeypatch)
    scenes(layer, folder, time.time() * 1000 - 5 * DAY)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    searched(dock)
    # The list marks the take by the rule its team picks (not 第2班's 「使わない」, which would join A and B too).
    id_column = next(i for i, c in enumerate(dock.model.columns) if c.key == "id")
    rows = {r.id: r for r in dock.records}

    def mark(image_id):
        return dock.model.data(dock.model.index(dock.records.index(rows[image_id]), id_column))

    assert wait_for(lambda: mark("T-2") == "T-2（結合 2/3）"), mark("T-2")
    assert [r.name for r in keeper.rules] == ["テイク"] and mark("A") == "A" and keeper.of("T-3").rule == "テイク"
    tip = dock.model.data(dock.model.index(dock.records.index(rows["T-2"]), id_column), 3)  # ToolTipRole
    assert "結合ルール「テイク」で結合" in tip

    # A scene opened from elsewhere, nothing of it known: its take read from the catalog and joined.
    keeper.forget_rules()
    dock._scene_records().clear()
    fake.asked.clear()
    dock.open_from_catalogs("T-3")
    assert wait_for(lambda: len(joined_layers()) == 3)
    takes = [f["where"] for url, f in fake.asked if url.startswith(layer_url(fake, layer)) and "LIKE 'T-%'" in f.get("where", "")]
    assert takes and takes[0].startswith("SENSOR = 'S1' AND IMG_ID LIKE 'T-%' ESCAPE '\\' AND ACQ >= TIMESTAMP"), takes
    assert [(l.customProperty(IMAGE_ID), l.customProperty(SCENE_ID)) for l in joined_layers()] == [
        ("T-1", "T-1"), ("T-1", "T-2"), ("T-1", "T-3")]
    assert keeper.fresh(["T-1", "T-2", "T-3"])

    # A rule's join is not taken apart; a join by hand of some of its scenes wins over it.
    dock.choose([rows["T-2"]])
    dock.unjoin_chosen()
    assert "結合ルール「テイク」で結合した画像のため、解除不可" in dock.status.text() and keeper.of("T-2") is not None
    QgsProject.instance().removeAllMapLayers()
    monkeypatch.setattr("mikage.ui.catalog_parts.joining.ask_join", lambda records, joined, where, files, parent: records)
    monkeypatch.setattr(dock, "_move_records", lambda join, scenes, then: then())
    dock.choose([rows["T-2"], rows["T-3"]])
    dock.join_chosen()
    assert wait_for(lambda: keeper.of("T-2") is not None and keeper.of("T-2").manual)
    assert keeper.of("T-2").scenes == ("T-2", "T-3") and keeper.of("T-1") is None
    assert keeper.local.load(["T-2"])[0].scenes == ("T-2", "T-3")
    # Marked again: T-1 alone is no rule's join.
    dock.join_rules_changed()
    assert wait_for(lambda: keeper.rules_known())
    assert mark("T-1") == "T-1" and mark("T-3") == "T-3（結合 2/2）"


def test_a_team_without_rules_joins_by_hand_only_and_an_unreadable_rules_table_opens_nothing(plugin, monkeypatch, tmp_path):
    p, _iface, folder, fake, layer = plugin
    dock = p.api.image_catalog
    keeper = keeper_of(dock.context)
    keeper.local = LocalJoins(str(tmp_path / "image_joins.json"))
    rules, _teams = with_rules(dock, fake, monkeypatch, picked=())
    scenes(layer, folder, time.time() * 1000 - 5 * DAY)
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: str(folder))
    searched(dock)
    assert wait_for(lambda: keeper.rules_known())
    assert keeper.rules == [] and keeper.of("T-1") is None
    [alone] = dock.open_records([r for r in dock.records if r.id == "T-1"])
    assert alone.customProperty(IMAGE_ID) == "T-1" and not alone.customProperty(SCENE_ID)
    # The rules table unreadable: nothing opens (the scene alone would put its records apart).
    QgsProject.instance().removeAllMapLayers()
    del fake.layers[RULES]
    keeper.forget_rules()
    assert dock.open_records([r for r in dock.records if r.id == "T-2"]) == []
    assert wait_for(lambda: "結合画像の表を読み込めないため、画像を開かずに中止" in dock.status.text())
    assert not joined_layers() and not [l for l in QgsProject.instance().mapLayers().values() if l.customProperty(IMAGE_ID) == "T-2"]


def test_the_administrators_window_makes_orders_tries_and_deletes_rules(plugin, monkeypatch, tmp_path):
    from mikage.core.image_join_rules import same_keys_of
    from mikage.ui.image_join_rules_dialog import COLUMNS

    p, iface, folder, fake, layer = plugin
    dock = p.api.image_catalog
    keeper_of(dock.context).local = LocalJoins(str(tmp_path / "image_joins.json"))
    rules, teams = with_rules(dock, fake, monkeypatch, picked=("テイク", "使用しない"))
    scenes(layer, folder, time.time() * 1000 - 5 * DAY)
    searched(dock)
    dialog = p.feature(Images).open_join_rules()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 2), dialog.status.text()
    names = lambda: [dialog.model.item(r, 0).text() for r in range(dialog.model.rowCount())]  # noqa: E731
    assert dialog.status.text().startswith("結合ルール 2 件（使用中 2 件）")
    assert dialog.model.item(0, COLUMNS.index("同じ属性")).text() == "sensor, id:2"
    assert dialog.model.item(0, COLUMNS.index("使用するチーム")).text() == "第1班"
    assert dialog.model.item(1, COLUMNS.index("使用するチーム")).text() == "第1班、第2班"

    # 試す: the chosen rule on the catalog's list as it is.
    dialog.table.selectRow(0)
    text = dialog.try_rules()
    assert f"一覧の {len(dock.records)} 件から 1 組" in text and "・テイク: T-1、T-2、T-3（3 シーン、先頭 T-1）" in text

    # 新規…: what is wrong said in the form; saved last in the order, the rules in use read again.
    form = dialog.add()
    form.name.setText("テイク")
    form.same.setText("id:0")
    form._accept()
    assert form.isVisible() and "「id:0」の文字数は 1 以上" in form.problem.text() and "すでにある" in form.problem.text()
    form.name.setText("フレーム")
    form.same.setText("sensor, PASS")
    form.consecutive.setText("FRAME_NO")
    form.within.setValue(2)
    form.active.setChecked(False)
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.model.rowCount() == 3), dialog.status.text()
    row = rules.rows[-1]["attributes"]
    assert (row["RULE_NAME"], row["SAME_KEYS"], row["CONSECUTIVE"], row["STEP"], row["WITHIN_MIN"], row["ACTIVE"], row["SORT_ORDER"]) == (
        "フレーム", "sensor, PASS", "FRAME_NO", 1.0, 2.0, 0, 3)
    assert dialog.status.text().startswith("「フレーム」を追加。結合ルール 3 件（使用中 2 件）")
    assert dialog.model.item(2, COLUMNS.index("状態")).text() == "使用停止"

    # 編集…: changed on its row.
    dialog.table.clearSelection()
    dialog.table.selectRow(0)
    form = dialog.edit()
    assert form.same.text() == "sensor, id:2" and form.within.value() == 1
    form.note.setPlainText("ALOS のストリップ")
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.status.text().startswith("「テイク」を保存")), dialog.status.text()
    assert rules.rows[0]["attributes"]["NOTE"] == "ALOS のストリップ"
    assert next(r for r in dialog.rules if r.name == "テイク").same == same_keys_of("sensor, id:2")[0]

    # Under a new name: the team that uses it has the new name too.
    config_links.use(dock.context.config)
    dialog.table.clearSelection()
    dialog.table.selectRow(0)
    form = dialog.edit()
    form.name.setText("撮像のテイク")
    form._accept()
    assert wait_for(lambda: dialog.task is None and dialog.status.text().startswith("「撮像のテイク」を保存・1 チームに新しい名前を反映")), dialog.status.text()
    assert teams.rows[0]["attributes"]["JOIN_RULES"] == "撮像のテイク, 使用しない"
    assert name_links.rename(dock.context.esri(), RULES, ("撮像のテイク",), ("テイク",)) == ({"チームの結合ルール": 1}, [])
    rules.rows[0]["attributes"]["RULE_NAME"] = "テイク"
    dialog.run()
    assert wait_for(lambda: dialog.task is None and names()[0] == "テイク"), dialog.status.text()

    # 上へ: numbered again, the same rule chosen.
    dialog.table.clearSelection()
    dialog.table.selectRow(2)
    assert dialog.up_button.isEnabled() and not dialog.down_button.isEnabled()
    dialog.move(-1)
    assert wait_for(lambda: dialog.task is None and names() == ["テイク", "フレーム", "使用しない"]), dialog.status.text()
    assert {r["attributes"]["RULE_NAME"]: r["attributes"]["SORT_ORDER"] for r in rules.rows} == {"テイク": 1, "使用しない": 3, "フレーム": 2}
    assert [r.name for r in dialog.selected()] == ["フレーム"]

    # 削除…: the teams using it are named in the question.
    dialog.table.clearSelection()
    dialog.table.selectRow(2)
    asked = []
    monkeypatch.setattr("mikage.ui.image_join_rules_dialog.ask_no", lambda parent, title, text, yes="": asked.append(text) or True)
    dialog.delete()
    assert "チーム（第1班、第2班）が使用中" in asked[0]
    assert wait_for(lambda: dialog.task is None and names() == ["テイク", "フレーム"]), dialog.status.text()
    dialog.close()

    # Without the table: said in the message bar, no window.
    dock.context.config = dataclasses.replace(dock.context.config, image_join_rules=None)
    assert p.feature(Images).open_join_rules() is None
    assert any("結合ルールの表が未設定（管理者に連絡: imageJoinRules）［E703］" in w.text() for w in iface.bar.items())
