"""
空間 ETL の実行部 (core/spatial_etl.py): 組み立ての決まり（問題・順・実行時の値）、ArcPy の代わり
(fake_arcpy_etl) での試し実行・本番どおり（入れ替え・追加・キーで更新、失敗したら元のまま）、
Web ツールのファイルと .sd 作り、MIKAGE が呼ぶコマンド。
"""
import ast
import datetime as dt
import json
import os
import sys

import pytest

from mikage.core import spatial_etl as etl
from mikage.tests.fake_arcpy_etl import FakeArcpy, Geom, field, sample_data

SDE = "C:/gis/owner.sde"
PLACES = {"本番": {"kind": "sde", "path": SDE}}
NOW = dt.datetime(2026, 12, 20, 9, 0)


def _pipeline(**write):
    """観測 → 最近だけ → 重複を除く → 種類の名前を結ぶ → 地域で空間結合 → TBL_OUT に書く."""
    target = {"type": "sde", "connection": "本番", "name": "TBL_OUT"}
    return {
        "format": etl.FORMAT, "version": 1, "name": "最近の観測と地域", "description": "テスト",
        "params": [{"name": "基準日時", "type": "date", "default": ""}, {"name": "日数", "type": "number", "default": 7}],
        "nodes": [
            {"id": "obs", "kind": "read", "source": {"type": "sde", "connection": "本番", "name": "TBL_OBSERVATION"}},
            {"id": "kind", "kind": "read", "source": {"type": "sde", "connection": "本番", "name": "TBL_KIND"}},
            {"id": "area", "kind": "read", "source": {"type": "sde", "connection": "本番", "name": "TBL_AREA"}},
            {"id": "recent", "kind": "filter", "inputs": {"in": "obs"}, "where": "OBSERVED_AT >= {基準日時-日数d}"},
            {"id": "uniq", "kind": "dedupe", "inputs": {"in": "recent"}, "fields": ["OBS_ID"]},
            {"id": "named", "kind": "join", "inputs": {"target": "uniq", "join": "kind"}, "targetKey": "KIND", "joinKey": "KIND",
             "fields": [{"name": "KIND_NAME"}]},
            {"id": "sj", "kind": "spatialjoin", "inputs": {"target": "named", "join": "area"}, "relation": "intersects",
             "fields": [{"name": "AREA_NAME", "stat": "FIRST"}]},
            dict({"id": "out", "kind": "write", "inputs": {"in": "sj"}, "target": target, "mode": "replace"}, **write),
        ]}


def _runner(arcpy, pipeline=None, mode="try", values=None, **kw):
    return etl.Runner(arcpy, pipeline or _pipeline(), values, mode, PLACES, now=NOW, **kw)


# --- the pipeline's shape ----------------------------------------------------------------------------------------------

def test_a_good_pipeline_has_no_problems_and_writes_come_last():
    assert etl.check(_pipeline(), PLACES) == []
    order = etl.order(_pipeline())
    assert order[-1] == "out"
    for later, earlier in (("recent", "obs"), ("uniq", "recent"), ("named", "kind"), ("sj", "area"), ("sj", "named")):
        assert order.index(earlier) < order.index(later)


def _messages(pipeline, places=PLACES):
    return [(p["node"], p["message"], p["level"]) for p in etl.check(pipeline, places)]


def test_check_names_what_to_fix_in_the_persons_words():
    p = _pipeline()
    p["nodes"][3]["where"] = "OBSERVED_AT >= {基準日-7d}"  # 実行時の値にない名前
    p["nodes"][5]["inputs"] = {"target": "uniq"}  # 結合するものがない
    p["nodes"][0]["source"]["connection"] = "検証"  # 設定にない接続
    got = _messages(p)
    assert ("recent", "絞り込み: {基準日-7d} の「基準日」は実行時の値にない", "error") in got
    assert ("named", "属性で結ぶ: 入力（結合するもの）がつながっていない", "error") in got
    assert ("obs", "読む: 設定ファイルに接続「検証」がない（spatialEtl）", "error") in got
    # 設定を見ないとき (Web ツールの中) は接続の名前を問わない
    assert not any(node == "obs" for node, *_ in _messages(p, None))


def test_a_loop_and_a_node_leading_nowhere():
    p = _pipeline()
    p["nodes"][3]["inputs"] = {"in": "uniq"}  # recent ← uniq ← recent
    with pytest.raises(etl.EtlError, match="輪"):
        etl.order(p)
    assert any("輪" in m for _, m, _ in _messages(p))
    p = _pipeline()
    p["nodes"].append({"id": "spare", "kind": "buffer", "inputs": {"in": "obs"}, "distance": 100})
    assert ("spare", "バッファ: 先がどこにもつながっていない（書く部品まで線を引く）", "warn") in _messages(p)
    p["nodes"] = [n for n in p["nodes"] if n["kind"] != "write"]
    assert (None, "書く部品がない", "warn") in _messages(p)


@pytest.mark.parametrize("node, message", [
    ({"kind": "read", "source": {"type": "file", "folder": "共有", "path": "../secret.csv"}}, "フォルダの中から"),
    ({"kind": "read", "source": {"type": "file", "folder": "共有", "path": "a.geojson"}}, "形の種類"),
    ({"kind": "read", "source": {"type": "service", "url": "https://gis.example/arcgis/rest/services/x"}}, "FeatureServer/0"),
    ({"kind": "calc", "inputs": {"in": "obs"}, "field": "1BAD", "type": "TEXT", "expression": "1"}, "計算する列の名前"),
    ({"kind": "buffer", "inputs": {"in": "obs"}, "distance": "遠く"}, "距離を数か"),
    ({"kind": "spatialjoin", "inputs": {"target": "obs", "join": "area"}, "relation": "near"}, "距離内は距離"),
    ({"kind": "merge", "inputs": {"in": ["obs"]}}, "2 つ以上"),
    ({"kind": "write", "inputs": {"in": "obs"}, "target": {"type": "sde", "connection": "本番", "name": "TBL_OUT"},
      "mode": "upsert"}, "キーの列"),
    ({"kind": "write", "inputs": {"in": "obs"}, "target": {"type": "file", "folder": "共有", "format": "csv", "name": "a/b"}},
     "ファイルの名前"),
])
def test_node_settings_are_checked(node, message):
    p = _pipeline()
    p["nodes"].append(dict(node, id="x"))
    places = dict(PLACES, 共有={"kind": "folder", "path": "/data"})
    assert any(n == "x" and message in m for n, m, _ in _messages(p, places)), _messages(p, places)


def test_runtime_values_fill_settings_as_sql_names_and_arcade():
    p = _pipeline()
    p["params"].append({"name": "種類", "type": "choice", "choices": ["SHIP", "CAR"], "default": "SHIP"})
    values = etl.param_values(p, {"日数": "3"}, NOW)
    assert values["基準日時"] == NOW and values["日数"] == 3.0
    assert etl.fill("OBSERVED_AT >= {基準日時-日数d} AND KIND = {種類}", values) == \
        "OBSERVED_AT >= TIMESTAMP '2026-12-17 09:00:00' AND KIND = 'SHIP'"
    assert etl.fill("{基準日時+12h}", values, "plain") == "2026-12-20 21:00:00"
    assert etl.fill("OUT_{基準日時}", values, "name") == "OUT_20261220_0900"
    assert etl.fill("$feature.KIND + {種類} + Text({基準日時-30m})", values, "arcade") == \
        '$feature.KIND + "SHIP" + Text(Date(2026, 11, 20, 8, 30, 0))'
    assert etl.param_values(p, {"基準日時": "2026/12/01 06:30"}, NOW)["基準日時"] == dt.datetime(2026, 12, 1, 6, 30)
    with pytest.raises(etl.EtlError, match="SHIP, CAR のどれか"):
        etl.param_values(p, {"種類": "PLANE"}, NOW)
    with pytest.raises(etl.EtlError, match="日時でない"):
        etl.param_values(p, {"基準日時": "きのう"}, NOW)
    # SQL に入れる文字は ' を重ねる
    assert etl.fill("NAME = {x}", {"x": "O'Neil"}) == "NAME = 'O''Neil'"


# --- running ---------------------------------------------------------------------------------------------------------------

def test_a_try_run_reads_a_few_rows_writes_nothing_and_shows_every_node():
    a = FakeArcpy()
    sample_data(a)
    before = a.rows(os.path.join(SDE, "TBL_OUT"))
    seen = []
    report = _runner(a, limit=5, progress=seen.append).run()
    assert report["ok"], report
    nodes = report["nodes"]
    assert nodes["obs"]["count"] == 5 and nodes["obs"]["limited"] == 5  # 試しは 500 行まで（ここでは 5）
    assert nodes["recent"]["where"] == "OBSERVED_AT >= TIMESTAMP '2026-12-13 09:00:00'"
    assert nodes["recent"]["count"] == 4  # 30 日前の A4 が落ちる
    assert nodes["uniq"]["count"] == 3 and nodes["uniq"]["dropped"] == 1
    assert [r["KIND_NAME"] for r in nodes["named"]["rows"]] == ["船", "車", "船"]
    sj = nodes["sj"]
    assert [(r["OBS_ID"], r["AREA_NAME"], r["Join_Count"]) for r in sj["rows"]] == [("A1", "北", 1), ("A2", "南", 1), ("A3", None, 0)]
    assert {f["name"] for f in sj["fields"]} >= {"OBS_ID", "KIND_NAME", "AREA_NAME", "Join_Count"}
    assert not {"TARGET_FID", "JOIN_FID"} & {f["name"] for f in sj["fields"]}
    assert sj["features"]["features"][0]["geometry"] == {"type": "Point", "coordinates": [5.0, 5.0]}
    assert sj["geometry"] == "Point" and sj["wkid"] == 4326
    out = nodes["out"]
    assert out["written"] is False and out["plan"] == "中身を入れ替える" and out["count"] == 3
    assert out["matched"] == ["OBS_ID", "KIND_NAME", "AREA_NAME"] and "Join_Count" in out["dropped"]
    assert a.rows(os.path.join(SDE, "TBL_OUT")) == before
    assert not [p for p in a.data if p.startswith("memory")]  # 途中のものは消す
    assert ("recent", "running") in [(s["node"], s["state"]) for s in seen]


def test_a_full_run_replaces_the_target_in_one_edit():
    a = FakeArcpy()
    sample_data(a)
    a.versioned.add(os.path.join(SDE, "TBL_OUT"))
    report = _runner(a, mode="full").run()
    assert report["ok"], report
    assert sorted(a.rows(os.path.join(SDE, "TBL_OUT"), "OBS_ID", "KIND_NAME", "AREA_NAME")) == \
        [("A1", "船", "北"), ("A2", "車", "南"), ("A3", "船", None), ("A5", None, "北")]
    assert report["nodes"]["obs"].get("limited") is None
    assert report["nodes"]["out"].items() >= {"written": True, "added": 4, "removed": 2, "updated": 0}.items()
    assert a.edits == [(SDE, True)]  # バージョン対応の表は multiuser_mode
    assert "rows" not in report["nodes"]["sj"]  # 本番どおりでは行を送り返さない


def test_append_and_upsert():
    a = FakeArcpy()
    sample_data(a)
    out = os.path.join(SDE, "TBL_OUT")
    assert _runner(a, _pipeline(mode="append"), mode="full").run()["ok"]
    assert len(a.rows(out)) == 6
    a = FakeArcpy()
    sample_data(a)
    report = _runner(a, _pipeline(mode="upsert", key="OBS_ID"), mode="full").run()
    assert report["ok"], report
    assert sorted(a.rows(out, "OBS_ID", "KIND_NAME")) == [("A1", "船"), ("A2", "車"), ("A3", "船"), ("A5", None), ("OLD1", "古い")]
    assert report["nodes"]["out"]["updated"] == 1 and report["nodes"]["out"]["added"] == 3


def test_a_failed_write_leaves_the_target_as_it_was():
    a = FakeArcpy()
    sample_data(a)
    out = os.path.join(SDE, "TBL_OUT")
    before = a.rows(out)
    a.fail_insert[out] = 2
    report = _runner(a, mode="full").run()
    assert not report["ok"] and report["failed"] == "out"
    assert "insert failed" in report["nodes"]["out"]["error"]
    assert report["messages"] == ["書く で止まった: ERROR 999999: insert failed (test)"]
    assert a.rows(out) == before


def test_a_missing_target_is_made_and_a_file_is_moved_into_place(tmp_path):
    a = FakeArcpy()
    sample_data(a)
    p = _pipeline()
    p["nodes"][-1]["target"]["name"] = "TBL_NEW_{基準日時}"
    p["nodes"].append({"id": "csv", "kind": "write", "inputs": {"in": "named"},
                       "target": {"type": "file", "folder": "共有", "format": "csv", "name": "最近の観測"}})
    places = dict(PLACES, 共有={"kind": "folder", "path": str(tmp_path)})
    tried = etl.Runner(a, p, None, "try", places, now=NOW).run()
    assert tried["nodes"]["out"]["plan"] == "新しく作って入れる"
    assert tried["nodes"]["csv"].items() >= {"plan": "ファイルを作る", "written": False}.items()
    assert not list(tmp_path.iterdir())
    report = etl.Runner(a, p, None, "full", places, now=NOW).run()
    assert report["ok"], report
    assert len(a.rows(os.path.join(SDE, "TBL_NEW_20261220_0900"))) == 4
    assert [x.name for x in tmp_path.iterdir()] == ["最近の観測.csv"]  # 横に書いてから置き換える（途中のファイルが残らない）
    text = (tmp_path / "最近の観測.csv").read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith("OBS_ID,KIND,OBSERVED_AT,COUNT_N,KIND_NAME")


def test_other_nodes():
    a = FakeArcpy()
    sample_data(a)
    a.add("C:/data/points.csv", None, [field("NAME"), field("LON", "Double"), field("LAT", "Double")],
          [{"NAME": "p1", "LON": 5, "LAT": 5}, {"NAME": "p2", "LON": 100, "LAT": 100}])
    places = dict(PLACES, 共有={"kind": "folder", "path": "C:/data"})
    p = {"params": [{"name": "幅", "type": "number", "default": 2}], "nodes": [
        {"id": "pts", "kind": "read", "source": {"type": "file", "folder": "共有", "path": "points.csv"}},
        {"id": "xy", "kind": "xy", "inputs": {"in": "pts"}, "x": "LON", "y": "LAT", "wkid": 6677},
        {"id": "area", "kind": "read", "source": {"type": "sde", "connection": "本番", "name": "TBL_AREA"}},
        {"id": "obs", "kind": "read", "source": {"type": "sde", "connection": "本番", "name": "TBL_OBSERVATION"}},
        {"id": "buf", "kind": "buffer", "inputs": {"in": "xy"}, "distance": "{幅}", "unit": "Meters"},
        {"id": "clip", "kind": "clip", "inputs": {"in": "obs", "clip": "buf"}},
        {"id": "calc", "kind": "calc", "inputs": {"in": "clip"}, "field": "LABEL", "type": "TEXT",
         "expression": "$feature.OBS_ID + '-' + $feature.KIND"},
        {"id": "cols", "kind": "fields", "inputs": {"in": "calc"},
         "fields": [{"name": "label", "as": "NAME"}, {"name": "COUNT_N", "type": "DOUBLE"}]},
        {"id": "cen", "kind": "centroid", "inputs": {"in": "area"}},
        {"id": "both", "kind": "merge", "inputs": {"in": ["xy", "cen"]}},
        {"id": "near", "kind": "spatialjoin", "inputs": {"target": "both", "join": "obs"}, "relation": "closest",
         "distanceField": "DIST_M", "fields": [{"name": "OBS_ID", "as": "NEAR_OBS"}]},
        {"id": "many", "kind": "spatialjoin", "inputs": {"target": "area", "join": "obs"}, "relation": "contains", "mode": "many",
         "fields": [{"name": "OBS_ID"}]},
        {"id": "counted", "kind": "spatialjoin", "inputs": {"target": "area", "join": "obs"}, "relation": "contains",
         "fields": [{"name": "OBS_ID", "as": "IDS", "stat": "JOIN"}, {"name": "COUNT_N", "as": "TOTAL", "stat": "SUM"}]},
        {"id": "sum", "kind": "stats", "inputs": {"in": "obs"}, "groupBy": ["KIND"], "stats": [{"field": "COUNT_N", "stat": "SUM"}]},
        {"id": "dis", "kind": "dissolve", "inputs": {"in": "buf"}, "fields": []},
        {"id": "kinds", "kind": "join", "inputs": {"target": "obs", "join": "sum"}, "targetKey": "KIND", "joinKey": "KIND",
         "mode": "many", "keepAll": False, "fields": [{"name": "SUM_COUNT_N", "as": "KIND_TOTAL"}]},
    ] + [{"id": f"w{k}", "kind": "write", "inputs": {"in": i}, "target": {"type": "result", "format": "csv"}}
         for k, i in enumerate(("cols", "near", "many", "counted", "dis", "kinds"))]}
    report = etl.Runner(a, p, None, "try", places, now=NOW).run()
    assert report["ok"], report
    n = report["nodes"]
    assert n["xy"]["wkid"] == 6677 and n["xy"]["geometry"] == "Point"
    assert ("PairwiseBuffer", a.calls[[c[0] for c in a.calls].index("PairwiseBuffer")][1], ) and \
        [c for c in a.calls if c[0] == "PairwiseBuffer"][0][3:] == ("2 Meters", "NONE")
    assert [r["NAME"] for r in n["cols"]["rows"]] == ["A1-SHIP", "A4-PLANE"]  # 列名を変えた
    assert [f["type"] for f in n["cols"]["fields"]] == ["String", "Double"]
    assert n["cols"]["rows"][0]["COUNT_N"] == 2.0
    assert n["cen"]["geometry"] == "Point" and n["cen"]["features"]["features"][1]["geometry"]["coordinates"] == [15.0, 5.0]
    assert [(r["NEAR_OBS"], r["DIST_M"]) for r in n["near"]["rows"]][:2] == [("A1", 0.0), ("A3", 50 * 2 ** 0.5)]
    assert [(r["OBS_ID"]) for r in n["many"]["rows"]] == ["A1", "A4", "A5", "A2", "A2"]
    assert [(r["IDS"], r["TOTAL"]) for r in n["counted"]["rows"]] == [("A1、A4、A5", 15), ("A2、A2", 6)]
    assert {r["KIND"]: r["SUM_COUNT_N"] for r in n["sum"]["rows"]}["CAR"] == 6
    assert n["dis"]["count"] == 1
    assert sorted(r["KIND_TOTAL"] for r in n["kinds"]["rows"]) == [2 + 1, 2 + 1, 4, 6, 6, 9]
    assert all(e["written"] is False for k, e in n.items() if k.startswith("w"))


def test_merging_points_with_areas_is_refused_with_the_reason():
    a = FakeArcpy()
    sample_data(a)
    p = {"params": [], "nodes": [
        {"id": "o", "kind": "read", "source": {"type": "sde", "connection": "本番", "name": "TBL_OBSERVATION"}},
        {"id": "r", "kind": "read", "source": {"type": "sde", "connection": "本番", "name": "TBL_AREA"}},
        {"id": "m", "kind": "merge", "label": "まとめる", "inputs": {"in": ["o", "r"]}},
        {"id": "w", "kind": "write", "inputs": {"in": "m"}, "target": {"type": "result", "format": "geojson"}}]}
    report = etl.Runner(a, p, None, "try", PLACES).run()
    assert report["failed"] == "m"
    assert report["messages"] == ["まとめる で止まった: 形の種類が違うもの（Point・Polygon）は縦につなげない"]


def test_a_run_with_problems_does_not_start():
    a = FakeArcpy()
    sample_data(a)
    p = _pipeline()
    p["nodes"][3]["where"] = ""
    report = _runner(a, p).run()
    assert not report["ok"] and report["problems"][0]["node"] == "recent"
    assert a.calls == []
    # 書く部品がないのは試しなら動く（途中を見たい）、本番どおりは不可
    p = _pipeline()
    p["nodes"] = p["nodes"][:-1]
    assert _runner(a, p).run()["ok"]
    assert not _runner(a, p, mode="full").run()["ok"]


# --- the web tool --------------------------------------------------------------------------------------------------------

def test_tool_files_hold_the_pipeline_with_paths_and_the_toolbox_holds_none():
    p = _pipeline()
    p["params"][1]["key"] = "days"
    files = etl.toolbox_files(p, PLACES)
    assert set(files) == {"MikageEtl.pyt", "spatial_etl.py", "etl_pipeline.py"}
    module = files["etl_pipeline.py"]
    tree = ast.parse(module)
    values = {t.targets[0].id: ast.literal_eval(t.value) for t in tree.body if isinstance(t, ast.Assign)}
    assert values["PIPELINE"]["nodes"][0]["source"]["placePath"] == SDE
    assert values["PIPELINE"]["nodes"][-1]["target"]["placePath"] == SDE
    assert [(x["name"], x["key"]) for x in values["PARAMS"]] == [("基準日時", "param1"), ("日数", "days")]
    assert repr(SDE) in module  # Pro が公開のときに見てデータストアに当てる
    assert "C:" not in files["MikageEtl.pyt"] and "/" not in files["MikageEtl.pyt"].split("import arcpy", 1)[1].replace("//", "")
    compile(files["MikageEtl.pyt"], "MikageEtl.pyt", "exec")
    assert files["spatial_etl.py"] == open(etl.__file__, encoding="utf-8").read()


def test_the_engine_needs_nothing_but_the_standard_library():
    tree = ast.parse(open(etl.__file__, encoding="utf-8").read())
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    names = {a.name.split(".")[0] for n in top if isinstance(n, ast.Import) for a in n.names} | \
        {n.module.split(".")[0] for n in top if isinstance(n, ast.ImportFrom)}
    assert names <= {"__future__", "datetime", "json", "math", "os", "re", "sys", "time", "typing"}


def test_tool_and_param_names():
    assert etl.tool_name("最近の観測 と地域") == "MikageEtl"
    assert etl.tool_name("Daily obs-join v2") == "Daily_obs_join_v2"
    p = {"params": [{"name": "days"}, {"name": "日数", "key": "days"}, {"name": "report"}, {"name": "r1"}, {"name": "x", "key": "1x"}]}
    assert [etl.param_key(p, k) for k in range(5)] == ["days", "param2", "param3", "param4", "x"]


def test_replacement_marks_only_the_manifest():
    text = ("<SVCManifest><Type>esriServiceDefinitionType_New</Type><State>esriSDState_Draft</State>"
            "<Resources><SVCResource><Type>esriServiceDefinitionType_New</Type></SVCResource></Resources></SVCManifest>")
    out = etl.mark_replacement(text)
    assert "<SVCManifest><Type>esriServiceDefinitionType_Replacement</Type><State>esriSDState_Published</State>" in out
    assert "<SVCResource><Type>esriServiceDefinitionType_New</Type>" in out


@pytest.fixture
def clean_modules():
    yield
    for m in ("spatial_etl", "etl_pipeline", "arcpy"):
        sys.modules.pop(m, None)


def test_stage_runs_the_tool_without_writing_and_makes_the_sd(tmp_path, clean_modules):
    a = FakeArcpy()
    sample_data(a)
    out = os.path.join(SDE, "TBL_OUT")
    before = a.rows(out)
    done = etl.stage(a, _pipeline(), PLACES, str(tmp_path), {"name": "RecentObs", "tags": "MIKAGE", "overwrite": True})
    assert done["sd"] == str(tmp_path / "RecentObs.sd") and os.path.exists(done["sd"])
    assert a.dry_seen == "1" and "MIKAGE_ETL_DRY" not in os.environ
    assert a.rows(out) == before  # 公開のための 1 回は書かない
    assert sorted(os.listdir(tmp_path / "RecentObs")) == ["MikageEtl.pyt", "etl_pipeline.py", "spatial_etl.py"]
    (_, name, kw), = [c for c in a.calls if c[0] == "CreateGPSDDraft"]
    assert name == "RecentObs" and kw["server_type"] == "MY_HOSTED_SERVICES" and kw["copy_data_to_server"] is False
    assert kw["executionType"] == "Asynchronous" and kw["tags"] == "MIKAGE"
    assert "esriServiceDefinitionType_Replacement" in open(tmp_path / "RecentObs.sddraft", encoding="utf-8").read()
    report = json.loads(a.gp_result.params[2].value)
    assert report["ok"] is True
    assert [p.name for p in a.gp_result.params] == ["param1", "param2", "report"]
    assert any(m.startswith("書く: ") and m.endswith(" 件（中身を入れ替える）") for m in a.messages)


def test_stage_refuses_data_the_server_would_copy(tmp_path, clean_modules):
    a = FakeArcpy()
    sample_data(a)
    a.analysis_result = {"messages": {}, "errors": {},
                         "warnings": {("Data source is not registered with the server and data will be copied to the server", 24011):
                                      ["TBL_OBSERVATION"]}}
    with pytest.raises(etl.EtlError, match="サーバーに登録されていないデータ.*TBL_OBSERVATION"):
        etl.stage(a, _pipeline(), PLACES, str(tmp_path), {"name": "RecentObs"})
    assert not os.path.exists(tmp_path / "RecentObs.sd")


def test_stage_refuses_an_unfinished_pipeline(tmp_path):
    p = _pipeline()
    p["nodes"].append({"id": "spare", "kind": "buffer", "inputs": {"in": "obs"}, "distance": 100})
    with pytest.raises(etl.EtlError, match="先がどこにもつながっていない"):
        etl.stage(FakeArcpy(), p, PLACES, str(tmp_path), {"name": "x"})


def test_the_web_tool_writes_when_called(tmp_path, clean_modules):
    """公開した Web ツールを外から呼んだとき（本番どおり、実行時の値はツールの入力）."""
    a = FakeArcpy()
    sample_data(a)
    p = _pipeline()
    p["nodes"].append({"id": "res", "kind": "write", "label": "結果", "inputs": {"in": "named"},
                       "target": {"type": "result", "format": "csv"}})
    a.env.scratchFolder = str(tmp_path)
    folder = tmp_path / "tool"
    folder.mkdir()
    for name, text in etl.toolbox_files(p, PLACES).items():
        (folder / name).write_text(text, encoding="utf-8")
    days = (dt.datetime.now() - NOW).days + 40  # 呼んだ日時から数える
    result = a.ImportToolbox(str(folder / "MikageEtl.pyt")).Run(param2=days)
    assert len(a.rows(os.path.join(SDE, "TBL_OUT"))) == 5  # NOW の 40 日前からなので A4 も入る
    assert result.params[3].value == str(tmp_path / "結果.csv")
    assert os.path.exists(tmp_path / "結果.csv")


# --- the command MIKAGE runs ---------------------------------------------------------------------------------------------

def test_the_command_answers_in_a_file_with_progress_on_stdout(tmp_path, monkeypatch, capsys):
    a = FakeArcpy()
    sample_data(a)
    monkeypatch.setitem(sys.modules, "arcpy", a)
    req, ans = tmp_path / "req.json", tmp_path / "ans.json"
    req.write_text(json.dumps({"pipeline": _pipeline(), "places": PLACES, "mode": "try", "limit": 3,
                               "values": {"基準日時": "2026-12-20 09:00"}}, ensure_ascii=False), encoding="utf-8")
    assert etl.main(["run", str(req), str(ans)]) == 0
    answer = json.loads(ans.read_text(encoding="utf-8"))
    assert answer["ok"] and answer["nodes"]["obs"]["count"] == 3
    assert answer["values"] == {"基準日時": "2026-12-20 09:00:00", "日数": 7.0}
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[0]["progress"]["state"] == "running"
    req.write_text(json.dumps({"place": "本番", "places": PLACES}, ensure_ascii=False), encoding="utf-8")
    a.env.workspace = None
    assert etl.main(["describe", str(req), str(ans)]) == 0
    items = json.loads(ans.read_text(encoding="utf-8"))["items"]
    assert {"name": "TBL_AREA", "kind": "features", "geometry": "Polygon"} in items
    assert {"name": "TBL_KIND", "kind": "table"} in items
    req.write_text(json.dumps({"place": "ない"}, ensure_ascii=False), encoding="utf-8")
    etl.main(["describe", str(req), str(ans)])
    assert json.loads(ans.read_text(encoding="utf-8")) == {"ok": False, "error": "設定ファイルに「ない」がない（spatialEtl）",
                                                         "kind": "EtlError"}
    assert etl.main(["walk", str(req), str(ans)]) == 2
