"""
結合ルール (core/image_join_rules.py, tsudo 2026-12-09 「合成ルールを先に定めて（撮像が同じで前のn文字が一致とか、同じ衛星で
特定の値属性が連続とか）」): the keys, the checks, what the rules join, the catalog's condition for a take, the table, and
which rules a person uses (their 主たるチーム's, else all their teams').
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from mikage.core.catalog.api import CatalogRecord
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.image_join_rules import (
    JoinRule, SameKey, check_rule, delete_rules, load_rules, near, order_changes, rule_joins, rule_where, rules_for, same_keys_of,
    save_rule,
)
from mikage.core.request.api import RequestGroup, join_rules_picked
from mikage.core.request.groups import DEFAULT_GROUP_FIELDS, group_attributes, group_of
from mikage.tests.fake_esri import FakeEsri, FakeLayer

URL = "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/55"
S, D = "esriFieldTypeString", "esriFieldTypeDouble"
T0 = 1_765_000_000_000
MIN = 60_000


def scene(image_id: str, minutes: float = 0, sensor: str = "ALOS-2", catalog: str = "衛星画像", **attributes) -> CatalogRecord:
    return CatalogRecord(dict(attributes), None, image_id, T0 + int(minutes * MIN), None, None, sensor, None, None, None,
                         catalog=SimpleNamespace(label=catalog, group=""))


def rule(name: str = "ストリップ", same: str = "sensor, id:8", **kw) -> JoinRule:
    return JoinRule(name=name, same=same_keys_of(same)[0], **kw)


def test_the_keys_are_roles_or_attributes_whole_or_their_first_characters():
    keys, problems = same_keys_of("Sensor, id:20、PASS_ID\nid")
    assert keys == (SameKey("sensor"), SameKey("id", 20), SameKey("PASS_ID")) and problems == []
    assert rule(same="sensor, id:20").same_text() == "sensor, id:20"
    _keys, problems = same_keys_of("id:0, a:b:c")
    assert problems == ["「id:0」の文字数は 1 以上", "「a:b:c」は「属性名」か「属性名:文字数」で書く"]
    assert rule(consecutive="FRAME_NO", step=1, within_min=2).text() == "sensor, id:8 が同じ・FRAME_NO が 1 ずつ・2 分以内"


def test_a_rule_needs_a_name_of_its_own_keys_and_a_time_within_an_hour():
    assert check_rule(rule()) == []
    assert check_rule(JoinRule(name=" ", same=())) == ["名前を入れる", "同じでなければならない属性（例: sensor, id:20）を 1 つ以上入れる"]
    saved = rule(object_ids=(3,))
    assert check_rule(rule(name="ストリップ "), [saved]) == ["「ストリップ」という名前のルールがすでにある"]
    assert check_rule(rule(object_ids=(3,)), [saved]) == []
    assert check_rule(rule(within_min=61)) == ["隣のシーンとの撮像日時の差は 0 より大きく 60 分以下"]
    assert check_rule(rule(consecutive="FRAME_NO", step=0)) == ["連続とみなす差は 0 より大きい数"]


def test_the_scenes_of_a_take_join_by_their_shared_keys_and_time():
    take = [scene(f"STRIP-01-F{n}", n) for n in (3, 1, 2)]
    other = [scene("STRIP-02-F1", 1), scene("STRIP-02-F2", 2)]
    late = scene("STRIP-01-F9", 30)
    elsewhere = [scene("STRIP-01-X1", 1, sensor="ASNARO-2"), scene("LONE", 1)]
    joins = rule_joins([rule(within_min=10)], [*take, *other, late, *elsewhere])
    assert [(j.id, j.scenes, j.rule) for j in joins] == [
        ("STRIP-01-F1", ("STRIP-01-F1", "STRIP-01-F2", "STRIP-01-F3"), "ストリップ"),
        ("STRIP-02-F1", ("STRIP-02-F1", "STRIP-02-F2"), "ストリップ")]
    assert not joins[0].manual and joins[0].mark("STRIP-01-F2") == "結合 2/3"
    # Joined by hand already: no rule's; a rule stopped or of another catalog or sensor: nothing.
    assert [j.scenes for j in rule_joins([rule()], take, lambda i: i == "STRIP-01-F1")] == [("STRIP-01-F2", "STRIP-01-F3")]
    assert rule_joins([rule(active=False)], take) == []
    assert rule_joins([rule(catalog="ほかのカタログ")], take) == [] and len(rule_joins([rule(catalog="衛星画像")], take)) == 1
    assert rule_joins([rule(sensors=("ASNARO-2",))], take) == []


def test_a_number_that_goes_up_by_its_step_cuts_where_it_skips_and_the_first_rule_wins():
    frames = [scene(f"P{n}", n * 0.1, FRAME=n, PASS="A") for n in (1, 2, 3, 5, 6)]
    by_frame = JoinRule("フレーム", same=same_keys_of("sensor, PASS")[0], consecutive="frame", step=1, within_min=2)
    assert [j.scenes for j in rule_joins([by_frame], frames)] == [("P1", "P2", "P3"), ("P5", "P6")]
    # Without a number the scene is not this rule's; a rule after takes what is left.
    loose = [*frames, scene("P7", 0.7, PASS="A")]
    everything = JoinRule("同じパス", same=same_keys_of("PASS")[0], within_min=5)
    assert [(j.rule, j.scenes) for j in rule_joins([by_frame, everything], loose)] == [
        ("フレーム", ("P1", "P2", "P3")), ("フレーム", ("P5", "P6"))]
    assert [(j.rule, j.scenes) for j in rule_joins([everything, by_frame], loose)] == [
        ("同じパス", ("P1", "P2", "P3", "P5", "P6", "P7"))]


def strip(image_id: str, minutes: float, x: float, width: float = 0.12) -> CatalogRecord:
    """A scene whose footprint is `width` degrees wide from `x` (0.1 apart: neighbours overlap by 0.02)."""
    r = scene(image_id, minutes)
    ring = [[x, 35.0], [x, 35.1], [x + width, 35.1], [x + width, 35.0], [x, 35.0]]
    return CatalogRecord(r.attributes, {"rings": [ring]}, r.id, r.acquired, None, None, r.sensor, None, None, None, catalog=r.catalog)


def test_only_scenes_whose_footprints_overlap_the_one_before_join():
    # F1–F3 overlap one another in turn; F4 is far off (another place, same minutes); F5 only touches F3's edge.
    take = [strip("STRIP-01-F1", 1, 139.0), strip("STRIP-01-F2", 2, 139.1), strip("STRIP-01-F3", 3, 139.2),
            strip("STRIP-01-F4", 4, 141.0), strip("STRIP-01-F5", 5, 139.32)]
    assert [j.scenes for j in rule_joins([rule()], take)] == [tuple(f"STRIP-01-F{n}" for n in range(1, 6))]
    overlapping = rule(overlap=True)
    assert [j.scenes for j in rule_joins([overlapping], take)] == [("STRIP-01-F1", "STRIP-01-F2", "STRIP-01-F3")]
    # Without a footprint: not joined; `overlaps` (the polygons in QGIS: qgis_io/catalog_io.footprints_overlap) decides.
    assert rule_joins([overlapping], [scene("STRIP-01-F1", 1), scene("STRIP-01-F2", 2)]) == []
    assert len(rule_joins([overlapping], take, overlaps=lambda a, b: True)) == 1
    assert overlapping.text() == "sensor, id:8 が同じ・10 分以内・範囲が重なる"
    assert check_rule(overlapping) == []


def test_a_take_is_read_from_the_catalog_by_its_keys_an_hour_either_side():
    fields = {"id": "IMG_ID", "sensor": "SENSOR", "acquired": "ACQ"}
    types = {"IMG_ID": S, "SENSOR": S, "ACQ": "esriFieldTypeDate", "PASS": "esriFieldTypeInteger"}
    r = scene("AB_C%-01", PASS=12)
    where = rule_where(rule(same="sensor, id:5, pass"), r, fields, types)
    assert where == ("SENSOR = 'ALOS-2' AND IMG_ID LIKE 'AB\\_C\\%%' ESCAPE '\\' AND PASS = 12 AND "
                     "ACQ >= TIMESTAMP '2025-12-06 04:46:40' AND ACQ <= TIMESTAMP '2025-12-06 06:46:40'")
    assert rule_where(rule(same="sensor, NO_SUCH"), r, fields, types) is None
    # Sensors listed but not a key: asked too; a time of text: left to `near`.
    assert rule_where(rule(same="id:2", sensors=("ALOS-2", "ALOS-4")), r, fields, {**types, "ACQ": S}) == (
        "IMG_ID LIKE 'AB%' ESCAPE '\\' AND SENSOR IN ('ALOS-2', 'ALOS-4')")
    assert [o.id for o in near(r, [scene("X", 59), scene("Y", -61), scene("Z", 0)])] == ["X", "Z"]


def test_the_rules_are_kept_in_their_table_in_order():
    fake = FakeEsri()
    table = fake.add_layer(URL, FakeLayer({n: S for n in ("RULE_NAME", "CATALOG", "SENSORS", "SAME_KEYS", "CONSECUTIVE", "NOTE")}
                                          | {"STEP": D, "WITHIN_MIN": D, "ACTIVE": "esriFieldTypeSmallInteger",
                                             "SORT_ORDER": "esriFieldTypeInteger"}, ""))
    table.add({"RULE_NAME": "B", "SAME_KEYS": "sensor", "SORT_ORDER": 2, "ACTIVE": 0})
    table.add({"RULE_NAME": "A", "SAME_KEYS": "sensor, id:20", "SENSORS": "ALOS-2、ALOS-4", "SORT_ORDER": 1, "WITHIN_MIN": 5})
    table.add({"RULE_NAME": "a", "SAME_KEYS": "x"})
    table.add({"RULE_NAME": None, "SAME_KEYS": "x"})
    source = parse_config({"imageJoinRules": URL})[0].image_join_rules
    client = EsriClient(fake)
    rules = load_rules(client, source)
    assert [(r.name, r.same_text(), r.sensors, r.within_min, r.active, r.object_ids) for r in rules] == [
        ("A", "sensor, id:20", ("ALOS-2", "ALOS-4"), 5.0, True, (2, 3)), ("B", "sensor", (), 10.0, False, (1,))]
    # Changed on its first row (the other deleted); a new one added; numbered again; deleted.
    a = save_rule(client, source, JoinRule("A", same_keys_of("sensor")[0], consecutive="FRAME", step=2, order=1, object_ids=(2, 3)))
    assert a.object_ids == (2,) and [r["attributes"]["RULE_NAME"] for r in table.rows] == ["B", "A", None]
    row = table.rows[1]["attributes"]
    assert (row["SAME_KEYS"], row["CONSECUTIVE"], row["STEP"], row["SENSORS"]) == ("sensor", "FRAME", 2.0, None)
    c = save_rule(client, source, JoinRule("C", same_keys_of("PASS")[0], order=3))
    assert c.object_ids == (5,) and table.rows[-1]["attributes"]["ACTIVE"] == 1
    rules = load_rules(client, source)
    moved = order_changes([rules[1], rules[0], rules[2]])
    assert [(r.name, r.order) for r in moved] == [("B", 1.0), ("A", 2.0)]
    for r in moved:
        save_rule(client, source, r)
    assert [r.name for r in load_rules(client, source)] == ["B", "A", "C"]
    assert delete_rules(client, source, [c]) == 1 and [r.name for r in load_rules(client, source)] == ["B", "A"]


def test_what_another_person_changed_of_a_rule_since_it_was_read_stays():
    # 2026-12-28: 「上へ」 and an edit wrote the whole rule as this window had read it.
    fake = FakeEsri()
    table = fake.add_layer(URL, FakeLayer({n: S for n in ("RULE_NAME", "SENSORS", "SAME_KEYS", "NOTE")}
                                          | {"ACTIVE": "esriFieldTypeSmallInteger", "SORT_ORDER": "esriFieldTypeInteger"}, ""))
    table.add({"RULE_NAME": "A", "SAME_KEYS": "sensor", "SENSORS": "ALOS-2", "SORT_ORDER": 1})
    source = parse_config({"imageJoinRules": URL})[0].image_join_rules
    client = EsriClient(fake)
    [mine], [theirs] = load_rules(client, source), load_rules(client, source)
    save_rule(client, source, replace(theirs, sensors=("ALOS-4",), active=False), original=theirs)
    save_rule(client, source, replace(mine, order=3, note="ストリップ"), original=mine)
    row = table.rows[0]["attributes"]
    assert (row["SENSORS"], row["ACTIVE"], row["SORT_ORDER"], row["NOTE"]) == ("ALOS-4", 0, 3, "ストリップ")
    # Nothing changed: nothing written.
    fake.asked.clear()
    assert save_rule(client, source, mine, original=mine) == mine and not any("applyEdits" in url for url, _f in fake.asked)


def test_a_text_longer_than_its_column_is_said_not_cut():
    fake = FakeEsri()
    table = fake.add_layer(URL, FakeLayer({n: S for n in ("RULE_NAME", "SENSORS", "SAME_KEYS")}, ""))
    table.lengths = {"SENSORS": 10}
    source = parse_config({"imageJoinRules": URL})[0].image_join_rules
    # (Cut, it was a rule for ALOS-2 and "AL".)
    with pytest.raises(ValueError, match="センサーは 10 文字以内で入力（今は 14 文字）"):
        save_rule(EsriClient(fake), source, JoinRule("A", same_keys_of("sensor")[0], sensors=("ALOS-2", "ALOS-4")))
    assert table.rows == []
    # The form says it before the window closes.
    assert check_rule(JoinRule("A", same_keys_of("sensor")[0], note="あ" * 1001)) == ["メモは 1000 文字以内で入力（今は 1001 文字）"]


def test_the_overlap_switch_is_kept_in_its_column():
    fake = FakeEsri()
    table = fake.add_layer(URL, FakeLayer({"RULE_NAME": S, "SAME_KEYS": S, "OVERLAP_ONLY": "esriFieldTypeSmallInteger"}, ""))
    table.add({"RULE_NAME": "A", "SAME_KEYS": "sensor", "OVERLAP_ONLY": 1})
    table.add({"RULE_NAME": "B", "SAME_KEYS": "sensor"})
    source = parse_config({"imageJoinRules": URL})[0].image_join_rules
    client = EsriClient(fake)
    assert [(r.name, r.overlap) for r in load_rules(client, source)] == [("A", True), ("B", False)]
    save_rule(client, source, JoinRule("B", same_keys_of("sensor")[0], overlap=True, object_ids=(2,)))
    save_rule(client, source, JoinRule("A", same_keys_of("sensor")[0], object_ids=(1,)))
    assert [r["attributes"]["OVERLAP_ONLY"] for r in table.rows] == [0, 1]


def test_a_person_uses_the_rules_of_their_primary_team_else_of_all_their_teams():
    groups = [RequestGroup("本部", join_rules=("広域",)), RequestGroup("第1班", users=("tsudo",), parent="本部", join_rules=("ALOS",)),
              RequestGroup("第2班", users=("tsudo", "sato"), join_rules=("ASNARO", "alos")), RequestGroup("第3班", users=("sato",))]
    rules = [rule("ASNARO"), rule("ALOS"), rule("広域"), rule("止めた", active=False)]
    # (In the teams' order; the rules' own order decides which goes first.)
    assert join_rules_picked(groups, "Tsudo", "") == ["広域", "ALOS", "ASNARO"]
    assert [r.name for r in rules_for(join_rules_picked(groups, "tsudo", ""), rules)] == ["ASNARO", "ALOS", "広域"]
    # The 主たるチーム and those above it only; one that is not theirs counts as none.
    assert join_rules_picked(groups, "tsudo", "第1班") == ["ALOS", "広域"]
    assert join_rules_picked(groups, "tsudo", "第2班") == ["ASNARO", "alos"]
    assert join_rules_picked(groups, "tsudo", "第3班") == ["広域", "ALOS", "ASNARO"]
    assert join_rules_picked(groups, "sato", "第3班") == [] and rules_for(["止めた"], rules) == []


def test_a_team_keeps_its_rules_in_join_rules():
    fields = dict(DEFAULT_GROUP_FIELDS)
    g = group_of({"GROUP_NAME": "第1班", "JOIN_RULES": "ALOS、ASNARO\nALOS"}, fields)
    assert g.join_rules == ("ALOS", "ASNARO")
    types = {"GROUP_NAME": S, "JOIN_RULES": S}
    assert group_attributes(g, fields, types, {})["JOIN_RULES"] == "ALOS, ASNARO"
    assert group_attributes(RequestGroup("x"), fields, types, {})["JOIN_RULES"] is None
