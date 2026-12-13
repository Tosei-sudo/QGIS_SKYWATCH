"""
観測記録の属性ルールを動かし直す (tsudo 2026-12-08, 「MIKAGE が動かす」): after an area's shape, 有効 or 用途
changes (or a new area), the records around it are updated as they are (object id and own id only, no tracking
fields), so that the geodatabase's rules (NAMED_AREA_OBJECTID) run on them again; only stores with
`rerunRulesOnAreaChange`.
"""
import json
from dataclasses import replace

from mikage.core import edit_stamp
from mikage.core.area_bulk import BulkChange, apply_bulk, plan_bulk, undo_lines
from mikage.core.area_import import UPDATE, ImportRequest, SourceRow, apply_import, plan_import
from mikage.core.area_rules import (
    BATCH, AreaChange, RerunResult, bulk_changes, changed, find_all, find_records, rerun, rule_stores,
)
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.named_areas import load_areas, read_shapes
from mikage.core.shapes import in_rings
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_area_import import known_of, ring
from mikage.tests.test_named_areas import AREAS, box, setup

OBS = "https://x/arcgis/rest/services/Observations/FeatureServer/0"
OBS_FIELDS = {"OBS_ID": "esriFieldTypeString", "KIND": "esriFieldTypeString", "DELETED_AT": "esriFieldTypeDate",
              "NAMED_AREA_OBJECTID": "esriFieldTypeInteger", "UPDATED_DATE": "esriFieldTypeDate", "UPDATED_USER": "esriFieldTypeString"}


class RuleEsri(FakeEsri):
    """The fake server with the records' calculation rule (docs/arcgis-setup.md): on every update, the smallest active place holding the point."""

    def __init__(self):
        super().__init__()
        self.updated: list[int] = []

    def _apply(self, layer, form):
        answer = super()._apply(layer, form)
        if self.layers.get(OBS) is layer:
            for r in answer["updateResults"]:
                if r["success"]:
                    self.updated.append(r["objectId"])
                    row = next(x for x in layer.rows if x["attributes"]["OBJECTID"] == r["objectId"])
                    row["attributes"]["NAMED_AREA_OBJECTID"] = self.place_of(row["geometry"])
        return answer

    def place_of(self, point):
        best, smallest = None, None
        for r in self.layers[AREAS].rows:
            a = r["attributes"]
            if a.get("ACTIVE") == 0 or a.get("AREA_USE") == "関心地域":
                continue
            rings = r["geometry"]["rings"]
            if not in_rings(rings, point["x"], point["y"]):
                continue
            xs = [p[0] for p in rings[0]]
            ys = [p[1] for p in rings[0]]
            size = (max(xs) - min(xs)) * (max(ys) - min(ys))
            if smallest is None or size < smallest:
                best, smallest = a["OBJECTID"], size
        return best


def make(**more):
    """The named areas of test_named_areas (東京湾 1 > 横須賀港 2 > 長浦港 3 (関心地域), 旧地名 4) and records in them."""
    client, settings, areas, _categories = setup(**more)
    fake = RuleEsri()
    fake.layers.update(client.transport.layers)
    obs = fake.add_layer(OBS, FakeLayer(dict(OBS_FIELDS)))

    def record(name, x, y, place=None, deleted=None):
        obs.add({"OBS_ID": name, "KIND": "船舶", "NAMED_AREA_OBJECTID": place, "DELETED_AT": deleted}, {"x": x, "y": y})

    record("湾の中", 139.65, 35.5, 1)          # 東京湾 only
    record("横須賀", 139.72, 35.27, 2)         # 横須賀港 (inside 東京湾)
    record("長浦", 139.74, 35.305, 2)          # 長浦港 is 関心地域 only: 横須賀港
    record("消した", 139.71, 35.28, 2, deleted=1_700_000_000_000)
    record("外", 135.0, 34.0, None)
    config, problems = parse_config({"namedAreas": AREAS, "observationStores": [
        {"label": "記録", "url": OBS, "rerunRulesOnAreaChange": True}]})
    assert problems == []
    return fake, EsriClient(fake), settings, areas, obs, config.observation_stores[0]


def by_name(obs):
    return {r["attributes"]["OBS_ID"]: r["attributes"] for r in obs.rows}


def test_the_setting_is_per_store_and_off_at_first():
    c, problems = parse_config({"observationStores": [{"url": OBS}, {"url": OBS, "rerunRulesOnAreaChange": True},
                                                      {"url": OBS.replace("/0", "/7"), "rerunRulesOnAreaChange": True},
                                                      {"url": OBS, "rerunRulesOnAreaChange": "yes"}]})
    assert problems == ["observationStores[3] の rerunRulesOnAreaChange は true か false で指定"]
    assert [s.rerun_rules for s in c.observation_stores] == [False, True, True, False]
    # Each layer once (two stores over one layer: its records once).
    assert [s.url for s in rule_stores(c.observation_stores)] == [OBS, OBS.replace("/0", "/7")]
    assert rule_stores([]) == []


def test_what_counts_as_a_change():
    client, settings, _areas, _c = setup()
    yoko = next(a for a in load_areas(client, settings).areas if a.name == "横須賀港")
    yoko = replace(yoko, rings=box(139.70, 35.26, 139.80, 35.34)["rings"])
    moved = replace(yoko, rings=box(139.70, 35.20, 139.80, 35.34)["rings"])
    # A new area: its shape now.
    assert changed(None, moved, True) == AreaChange("横須賀港", yoko.oid, moved.rings)
    # Its shape: now and before.
    assert changed(yoko, moved, True) == AreaChange("横須賀港", yoko.oid, moved.rings, yoko.rings)
    # 有効 or 用途: its shape as it is (read later when not known).
    assert changed(yoko, replace(yoko, active=False), False) == AreaChange("横須賀港", yoko.oid, yoko.rings)
    assert changed(replace(yoko, rings=None), replace(yoko, rings=None, use="関心地域"), False) == AreaChange("横須賀港", yoko.oid, None)
    # Anything else (a name, a category, a note) leaves the rules as they were.
    assert changed(yoko, replace(yoko, name="横須賀", note="memo", category="AIRPORT"), False) is None
    assert changed(yoko, replace(yoko, oid=None), True) is None
    # Undone (取り込みの取り消し): the shapes the other way round.
    assert AreaChange("a", 1, [1], [2]).undone() == AreaChange("a", 1, [2], [1])
    assert AreaChange("a", 1, [1]).undone() == AreaChange("a", 1, [1])


def test_the_records_inside_before_or_after_and_those_of_the_area_are_found():
    fake, client, settings, areas, obs, store = make()
    # 横須賀港 moved south (35.20–35.27): 長浦 (35.305) is out of it now, but still says 横須賀港.
    change = AreaChange("横須賀港", 2, box(139.70, 35.20, 139.80, 35.27)["rings"], box(139.70, 35.26, 139.80, 35.34)["rings"])
    found = find_records(client, store, [change])
    names = {by_id: n for n, by_id in ((a["OBS_ID"], a["OBJECTID"]) for a in by_name(obs).values())}
    assert sorted(names[o] for o in found.records) == ["横須賀", "長浦"]
    assert found.records[[o for o, n in names.items() if n == "横須賀"][0]] == "横須賀"
    # The new shape alone (the shape before unknown): 長浦 still found by its NAMED_AREA_OBJECTID.
    found = find_records(client, store, [AreaChange("横須賀港", 2, change.rings)])
    assert sorted(names[o] for o in found.records) == ["横須賀", "長浦"]
    # Records marked deleted and those outside are never found.
    found = find_records(client, store, [AreaChange("東京湾", 1, box(139.6, 35.0, 140.1, 35.7)["rings"])])
    assert sorted(names[o] for o in found.records) == ["横須賀", "湾の中", "長浦"]


def test_the_update_sends_the_record_as_it_is_and_the_rule_runs():
    fake, client, settings, areas, obs, store = make()
    # 横須賀港 made smaller (35.26–35.29): 長浦 (35.305) falls to 東京湾.
    areas.rows[1]["geometry"] = box(139.70, 35.26, 139.80, 35.29)
    edit_stamp.set_tracking(edit_stamp.EditTracking(user="someone"))
    try:
        found, result = find_all(client, [store], [AreaChange("横須賀港", 2, None, box(139.70, 35.26, 139.80, 35.34)["rings"])],
                                 lambda oids: read_shapes(client, settings.areas, oids))
        assert result.problems == [] and sum(len(f.records) for f in found) == 2
        fake.asked.clear()
        result = rerun(client, found[0], result=result)
    finally:
        edit_stamp.set_tracking(None)
    assert result.text() == "観測記録 2 件の属性ルールを動かした" and result.found == 2 and result.failed == 0
    sent = [json.loads(form["updates"]) for url, form in fake.asked if url.endswith("/applyEdits")]
    # Only the object id and the record's own id (as it was): no tracking fields (nobody's edit), nothing else.
    assert [sorted(u["attributes"]) for batch in sent for u in batch] == [["OBJECTID", "OBS_ID"]] * 2
    assert all("geometry" not in u for batch in sent for u in batch)
    rows = by_name(obs)
    assert rows["長浦"]["NAMED_AREA_OBJECTID"] == 1 and rows["横須賀"]["NAMED_AREA_OBJECTID"] == 2
    assert "UPDATED_USER" not in rows["長浦"] and "UPDATED_DATE" not in rows["長浦"]
    # The record outside and the deleted one were not touched.
    assert rows["消した"]["NAMED_AREA_OBJECTID"] == 2 and rows["外"]["NAMED_AREA_OBJECTID"] is None


def test_many_records_go_in_batches_and_failures_are_counted():
    fake, client, settings, areas, obs, store = make()
    for i in range(BATCH + 30):
        obs.add({"OBS_ID": f"r{i}", "KIND": "船舶"}, {"x": 139.9, "y": 35.6})
    found = find_records(client, store, [AreaChange("東京湾", 1, box(139.6, 35.0, 140.1, 35.7)["rings"])])
    assert len(found.records) == BATCH + 33
    # Two records gone meanwhile: they fail, the rest go through.
    gone = sorted(found.records)[-2:]
    obs.rows = [r for r in obs.rows if r["attributes"]["OBJECTID"] not in gone]
    fake.asked.clear()
    steps = []
    result = rerun(client, found, progress=lambda done, total: steps.append((done, total)))
    assert [u for u, _f in fake.asked if u.endswith("/applyEdits")] == [OBS + "/applyEdits"] * 2
    assert steps == [(BATCH, BATCH + 33), (BATCH + 33, BATCH + 33)]
    assert result.done == BATCH + 31 and result.failed == 2
    assert result.text() == f"観測記録 {BATCH + 31} 件の属性ルールを動かした。失敗 2 件（見つからない地物）"
    # Cancelled: what is left is not sent.
    result = rerun(client, found, cancelled=lambda: True)
    assert result.cancelled and result.done == 0 and result.text() == "途中で止めた"


def test_nothing_to_do_says_nothing_and_a_store_that_cannot_be_read_is_named():
    fake, client, settings, areas, obs, store = make()
    found, result = find_all(client, [store], [AreaChange("どこか", None, box(120, 20, 120.1, 20.1)["rings"])], lambda _o: {})
    assert sum(len(f.records) for f in found) == 0 and result.text() == ""
    broken = replace(store, url="https://x/arcgis/rest/services/Nope/FeatureServer/0", label="壊れた保存先")
    found, result = find_all(client, [broken], [AreaChange("横須賀港", 2, box(139.7, 35.2, 139.8, 35.3)["rings"])], lambda _o: {})
    assert found == [] and result.text().startswith("壊れた保存先は読み込み不可")
    assert find_all(client, [], [AreaChange("a", 1)], lambda _o: {}) == ([], RerunResult())


def test_import_and_bulk_edit_say_which_areas_changed():
    client, settings, areas, _c = setup()
    rows = [SourceRow(1, {"名前": "横須賀港", "管理番号": "NA-000101"}, ring(139.7, 35.2, 139.9, 35.4)),
            SourceRow(2, {"名前": "猿島"}, ring(139.80, 35.28, 139.82, 35.30))]
    plan = plan_import(rows, ImportRequest(uses={"name": "名前", "id": "管理番号"}, defaults={"use": "両方"}), known_of(client, settings))
    assert [line.action for line in plan.lines][0] == UPDATE
    shape_before = areas.rows[1]["geometry"]["rings"]
    result = apply_import(client, settings, plan.chosen())
    by = {c.name: c for c in result.changes}
    assert by["横須賀港"].rings == ring(139.7, 35.2, 139.9, 35.4) and by["横須賀港"].before == shape_before
    assert by["猿島"].rings == ring(139.80, 35.28, 139.82, 35.30) and by["猿島"].before is None and by["猿島"].oid is not None
    # A 一括編集 of 有効 or 用途 changes the rules' areas; of a メモ, none.
    every = load_areas(client, settings).areas
    chosen = [a for a in every if a.name in ("横須賀港", "長浦港")]
    done = apply_bulk(client, settings, plan_bulk(chosen, BulkChange(values={"active": False}), every))
    assert sorted(c.name for c in bulk_changes(done)) == ["横須賀港", "長浦港"]
    assert sorted(c.name for c in bulk_changes(apply_bulk(client, settings, undo_lines(done), undo=True))) == ["横須賀港", "長浦港"]
    noted = apply_bulk(client, settings, plan_bulk(chosen, BulkChange(note="見直し"), every))
    assert noted.saved and bulk_changes(noted) == []
