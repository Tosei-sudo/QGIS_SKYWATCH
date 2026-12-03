"""tools/arcgis/dashboard_views_oracle.sql（ArcGIS ダッシュボード用のビュー）がテーブルの定義と合っているか。

Oracle はないので、列の名前と作りの決まりだけを確かめる。列が実際にあるかは sqlglot（入っていれば）で
ビューを 1 本ずつ解析し、テーブルの属性（mikage_schema）と先に作ったビューの列に照らす。
"""
from __future__ import annotations

import os
import re
import sys

import pytest

TOOLS = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "arcgis")
sys.path.insert(0, os.path.abspath(TOOLS))

import mikage_schema as schema  # noqa: E402

SQL_PATH = os.path.join(TOOLS, "dashboard_views_oracle.sql")
DOC_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "arcgis-dashboards.md")

#: 作る順（ビューがビューを読むので、この順に流す）と、形状のあるビューの元のテーブル。
VIEWS = {
    "VW_PLAN_HISTORY": "TBL_REQUEST_HISTORY",
    "VW_PLAN_REQUEST_DAY": None,
    "VW_PLAN_SHOT": "TBL_REQUEST_SHOT",
    "VW_PLAN_QUOTA_USAGE": None,
    "VW_PLAN_QUOTA_MONTH": None,
    "VW_PLAN_FIXED_POINT": "TBL_IMAGING_REQUEST",
    "VW_OBS_RECORD": "TBL_OBSERVATION",
    "VW_OBS_THING": "TBL_OBSERVATION",
    "VW_OBS_IMAGE_WORK": None,
    "VW_ALERT_LOG": None,
    "VW_NAMED_AREA_WEEK": None,
    "VW_NAMED_AREA_THING": "TBL_OBSERVATION",
    "VW_NAMED_AREA_STATUS": "TBL_NAMED_AREA",
    "VW_OBS_PART": None,
}


def _text() -> str:
    with open(SQL_PATH, encoding="utf-8") as f:
        return f.read()


def _statements() -> dict:
    """ビューの名前 → コメントを除いた CREATE 文（; なし）。"""
    body = re.sub(r"--[^\n]*", "", _text())
    out = {}
    for stmt in (s.strip() for s in body.split(";")):
        if not stmt:
            continue
        m = re.match(r"CREATE OR REPLACE VIEW (\w+) AS\s", stmt)
        assert m, stmt[:80]
        out[m.group(1)] = stmt
    return out


def test_views_are_created_in_order_and_named_like_the_tables():
    stmts = _statements()
    assert list(stmts) == list(VIEWS)
    for name in stmts:
        assert re.fullmatch(r"VW_[A-Z0-9_]+", name) and len(name) <= 30, name
    # ほかのビューは先に作ったものだけを読む
    for i, (name, stmt) in enumerate(stmts.items()):
        used = set(re.findall(r"\b(VW_\w+)\b", stmt)) - {name}
        assert used <= set(list(VIEWS)[:i]), f"{name} が後のビューを読む: {used}"


def test_header_drops_every_view_in_reverse_order():
    header = _text().split("CREATE OR REPLACE VIEW", 1)[0]
    drops = re.findall(r"DROP VIEW (\w+);", header)
    assert drops == list(reversed(list(VIEWS)))


def test_spatial_views_take_objectid_and_shape_from_the_same_table():
    stmts = _statements()
    for name, table in VIEWS.items():
        # 最後の SELECT（ビューの列）の形状の行と、そのすぐ前の行
        final = stmts[name].rsplit("\nSELECT", 1)[1]
        shape = re.search(r"^\s+(\w+)\.SHAPE,$", final, re.MULTILINE)
        assert bool(shape) == bool(table), name
        if not table:
            continue  # 形状のないビューの OBJECTID は test_columns_exist で（最初の列であること）
        assert schema.BY_NAME[table].geometry, table
        alias = shape.group(1)
        assert re.search(rf"^\s+{alias}\.OBJECTID,\n\s+{alias}\.SHAPE,$", final, re.MULTILINE), name


def test_tables_read_by_the_views_exist():
    names = {t.name for t in schema.TABLES}
    for name, stmt in _statements().items():
        for table in set(re.findall(r"\b(TBL_\w+)\b", stmt)):
            assert table in names, f"{name}: {table}"


def test_doc_lists_every_view():
    with open(DOC_PATH, encoding="utf-8") as f:
        doc = f.read()
    for name in VIEWS:
        assert f"`{name}`" in doc, name


def test_columns_exist():
    """sqlglot でビューを解析し、読む列がテーブル（または先に作ったビュー）にあること。"""
    sqlglot = pytest.importorskip("sqlglot")
    from sqlglot.optimizer.qualify import qualify

    tables = {}
    for t in schema.TABLES:
        cols = {"OBJECTID": "INT"}
        if t.geometry:
            cols["SHAPE"] = "TEXT"
        cols.update({f.name: "TEXT" for f in schema.all_fields(t)})
        tables[t.name] = cols
    for name, stmt in _statements().items():
        # sqlglot が読めない Oracle の書き方（TO_DATE の DEFAULT … ON CONVERSION ERROR）を外して解析する
        tree = sqlglot.parse_one(stmt.replace("DEFAULT NULL ON CONVERSION ERROR", ""), dialect="oracle")
        query = qualify(tree.expression.copy(), schema=tables, dialect="oracle",
                        validate_qualify_columns=True, quote_identifiers=False)
        cols = [c.alias_or_name for c in query.selects]
        assert cols[0] == "OBJECTID", name
        assert len(cols) == len(set(cols)), name
        for c in cols:
            assert re.fullmatch(r"[A-Z][A-Z0-9_]*", c) and len(c) <= 30, f"{name}.{c}"
        tables[name] = {c: "TEXT" for c in cols}


def test_record_org_follows_the_plugins_order():
    """記録の組織（2026-12-02）: プラグインの resolve と同じ段（記録そのもの → モノ → 既知の個体 → 分類（2026-12-03））と、
    紐付けの期間の決め方。"""
    from mikage.core.organizations import CLASS, MEMBER, OBSERVATION, THING

    stmt = _statements()["VW_OBS_RECORD"]
    levels = re.findall(r"SELECT x\.OBJECTID(?: AS REC_OID)?, (\d)\b.*?JOIN TBL_OBSERVATION x ON x\.(\w+) = l\.ITEM_ID\s+"
                        r"WHERE l\.ITEM_TYPE = '(\w+)'", stmt, re.DOTALL)
    assert levels == [("1", "OBS_ID", OBSERVATION), ("2", "OBJECT_ID", THING), ("3", "MEMBER_ID", MEMBER)]
    # 分類: 種別がその分類か、その下（近い分類ほど先: パスの長さ）
    classes = re.findall(r"SELECT x\.OBJECTID, (\d), .*?, LENGTH\(t\.PATH\)\s+FROM TBL_ORG_LINK l\s+"
                         r"JOIN TBL_TAXONOMY t ON t\.CLASS_ID = l\.ITEM_ID\s+JOIN TBL_OBSERVATION x ON (.*?)\s+"
                         r"WHERE l\.ITEM_TYPE = '(\w+)'", stmt)
    assert classes == [("4", "x.KIND = t.PATH", CLASS),
                       ("4", "x.KIND LIKE t.PATH || ' > %' AND SUBSTR(x.KIND, 1, LENGTH(t.PATH) + 3) = t.PATH || ' > '", CLASS)]
    assert "k.ORG_LEVEL * 10000 - k.CLASS_DEPTH" in stmt and "WHEN 4 THEN '分類'" in stmt
    from mikage.core.obs.taxonomy import SEPARATOR
    assert SEPARATOR == " > "  # 記録の種別・分類のパスの書き方（ビューはこれで分類の下を見分ける）
    # いつまで はその日のうち（OrgLink.covers: END_AT + 1 日より前）、いつから はその時から
    assert "(k.START_AT IS NULL OR k.SEEN_AT >= k.START_AT) AND (k.END_AT IS NULL OR k.SEEN_AT < k.END_AT + 1)" in stmt
    final = stmt.rsplit("\nSELECT", 1)[1]
    for col in ("ORG_ID", "ORG_NAME", "ORG_LABEL", "ROOT_ORG_LABEL", "ORG_FROM"):
        assert re.search(rf"\b{col}\b", final), col
    thing = _statements()["VW_OBS_THING"].rsplit("\nSELECT", 1)[1]
    for col in ("LAST_ORG_ID", "LAST_ORG_NAME", "LAST_ORG_LABEL", "LAST_ROOT_ORG_LABEL"):
        assert f"AS {col}" in thing, col


# ---- 色・透明度（2026-12-03）-------------------------------------------------------------------------

HEX = re.compile(r"'(#[0-9a-f]{6})'")


def _final(name: str) -> str:
    """ビューの列（最後の SELECT）。"""
    return _statements()[name].rsplit("\nSELECT", 1)[1]


def _expr(text: str, alias: str) -> str:
    """最後の SELECT の、`AS alias` で終わる式（その前の列の , の後から）。"""
    m = re.search(rf",\n((?:(?!,\n    [a-zA-Z]).)*?)\s+AS {alias},?\n", text, re.DOTALL)
    assert m, alias
    return m.group(1)


def _pairs(expr: str) -> dict:
    """DECODE・CASE の「'値', '#色'」の組。"""
    return dict(re.findall(r"'([^'#]+)', '(#[0-9a-f]{6})'", expr))


def _schedule_colors() -> dict:
    """撮像予定ドック（ui/schedule_dock.py。Qt なしで読む）の STATE_COLORS を状態の言葉で。"""
    import ast

    from mikage.core.request import store

    path = os.path.join(os.path.dirname(__file__), "..", "ui", "schedule_dock.py")
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "STATE_COLORS")
    return {getattr(store, k.id): v.value for k, v in zip(node.value.keys, node.value.values)}


def test_color_columns_are_hex_texts():
    """色の列は '#rrggbb' の文字（Pro の属性による色・Dashboards の Arcade にそのまま渡せる）。"""
    cols = {
        "VW_PLAN_HISTORY": ["PLAN_COLOR"], "VW_PLAN_REQUEST_DAY": ["PLAN_COLOR"], "VW_PLAN_QUOTA_USAGE": ["QUOTA_COLOR"],
        "VW_PLAN_FIXED_POINT": ["GAP_COLOR"], "VW_OBS_RECORD": ["PLACE_COLOR", "FADE_PCT"],
        "VW_OBS_THING": ["AGE_COLOR", "FADE_PCT"], "VW_NAMED_AREA_THING": ["FADE_PCT"],
        "VW_NAMED_AREA_STATUS": ["PLACE_COLOR", "TREND_COLOR"], "VW_OBS_PART": ["STATE_COLOR"],
    }
    for name, wanted in cols.items():
        final = _final(name)
        for col in wanted:
            assert re.search(rf"\b{col}\b,?\n", final), f"{name}.{col}"
    body = "\n".join(_statements().values())  # コメントの #RRGGBB は除く
    for literal in re.findall(r"'#[^']*'", body):
        assert re.fullmatch(r"'#[0-9a-f]{6}'", literal), literal


def test_plan_colors_follow_the_schedule_dock():
    dock = _schedule_colors()
    assert _pairs(_expr(_final("VW_PLAN_HISTORY"), "PLAN_COLOR")) == dock
    # 依頼 × 対象日: 0 要求外・1 採用・2 不明・3 不採用・それ以外 見送り
    day = _expr(_final("VW_PLAN_REQUEST_DAY"), "PLAN_COLOR")
    order = dict(re.findall(r"(\d), '(#[0-9a-f]{6})'", day))
    assert order == {"0": dock["要求外"], "1": dock["採用"], "2": dock["不明"], "3": dock["不採用"]}
    assert day.rstrip(") ").endswith(f"'{dock['見送り']}'")


def test_state_color_cases_mirror_the_state_cases():
    """状態と色を別の CASE で出すものは、条件が同じ順で同じ（片方だけ直すと色がずれる）。"""
    for name, state, color in (("VW_PLAN_QUOTA_USAGE", "QUOTA_STATE", "QUOTA_COLOR"),
                               ("VW_PLAN_FIXED_POINT", "GAP_CLASS", "GAP_COLOR")):
        final = _final(name)
        whens = [re.findall(r"WHEN (.+?)\s+THEN", _expr(final, a)) for a in (state, color)]
        assert whens[0] and whens[0] == whens[1], name
        assert len(HEX.findall(_expr(final, color))) == len(whens[1]) + 1, name  # ELSE も色


def test_fade_follows_the_age_classes():
    """FADE_PCT（VW_OBS_RECORD）の区切りは VW_OBS_THING の AGE_CLASS と同じ。モノ・地名 × モノは最後の記録のもの。"""
    record, thing = _statements()["VW_OBS_RECORD"], _statements()["VW_OBS_THING"]
    month = re.compile(r"TRUNC\(ADD_MONTHS\(d\.TODAY, -1\), 'MM'\)\s+\+ LEAST\(.*?\) - 1 AS MONTH_AGO", re.DOTALL)
    assert month.search(record).group(0) == month.search(thing).group(0)
    fade = re.findall(r"WHEN o\.JST_DAY >= (.+?)\s+THEN (\d+)", _expr(_final("VW_OBS_RECORD"), "FADE_PCT"))
    ages = re.findall(r"WHEN r\.SEEN_DATE \+ 9 / 24 >= (.+?)\s+THEN '", _expr(_final("VW_OBS_THING"), "AGE_CLASS"))
    assert [b for b, _ in fade] == ages
    assert [int(v) for _, v in fade] == [0, 30, 60] and "ELSE 80" in _expr(_final("VW_OBS_RECORD"), "FADE_PCT")
    age_color = _expr(_final("VW_OBS_THING"), "AGE_COLOR")
    assert re.findall(r"(\d+), '#", age_color) == ["0", "30", "60"] and len(HEX.findall(age_color)) == 4
    for name in ("VW_OBS_THING", "VW_NAMED_AREA_THING"):
        assert re.search(r"^\s+v\.FADE_PCT,$", _statements()[name], re.MULTILINE), name
        assert re.search(r"^\s+r\.FADE_PCT$", _final(name), re.MULTILINE), name


def test_place_color_follows_the_plugin():
    """地名の色: 地名の COLOR → カテゴリー（とその上位）の COLOR → 既定（core/named_areas.py の area_color）。"""
    from mikage.core import named_areas, util

    record, status = _statements()["VW_OBS_RECORD"], _statements()["VW_NAMED_AREA_STATUS"]
    cat = re.compile(r"area_cat AS \(.*?GROUP BY k\.CAT_KEY\n\)", re.DOTALL)
    assert cat.search(record).group(0).split("\n", 2)[2] == cat.search(status).group(0).split("\n", 2)[2]
    patterns = set(re.findall(r"REGEXP_LIKE\([^,]+, '(\^\(#[^']+)'\)", record + status))
    assert len(patterns) == 1
    sql_color = re.compile(patterns.pop())
    for sample in ("#abc", "#0ea5e9", "#0ea5e980", "red", "SteelBlue", "#ab", "#abcd", "rgb(1,2,3)", "re", "a" * 31, "#0ea5e9 "):
        assert bool(sql_color.fullmatch(sample)) == bool(util._COLOR.fullmatch(sample)), sample
    for name in ("VW_OBS_RECORD", "VW_NAMED_AREA_STATUS"):
        expr = _expr(_final(name), "PLACE_COLOR")
        assert re.search(r"THEN TRIM\(TO_CHAR\(a\.COLOR\)\) END,\s+ac\.COLOR, '(#[0-9a-f]{6})'\)", expr).group(1) == \
            named_areas.DEFAULT_COLOR, name
    assert "CONNECT BY NOCYCLE UPPER(g.CATEGORY_ID) = UPPER(PRIOR g.PARENT_ID)" in record


def test_trend_colors():
    expr = _expr(_final("VW_NAMED_AREA_STATUS"), "TREND_COLOR")
    assert set(_pairs(expr)) == {"急に増えた", "急に減った", "平常"}  # 記録なしは空（塗らない）


def test_part_state_color_follows_the_plugin():
    """可動部の状態の色: 平面図の色 → 決まった状態の色 → 並び順の既定 → 灰（core/obs/parts.py の color_of）。"""
    from mikage.core.obs import parts

    stmt = _statements()["VW_OBS_PART"]
    expr = _expr(_final("VW_OBS_PART"), "STATE_COLOR")
    own, known, order, other = re.split(r",\n\s+(?=DECODE|'#)", expr.split("COALESCE(", 1)[1])
    assert own.strip() == "pc.OWN_COLOR"
    assert _pairs(known) == parts.STATE_COLORS
    assert tuple(HEX.findall(order)) == parts.DEFAULT_STATE_COLORS
    assert re.findall(r"(\d), '#", order) == [str(i + 1) for i in range(len(parts.DEFAULT_STATE_COLORS))]
    assert HEX.findall(other) == [parts.OTHER_STATE_COLOR]
    # 平面図で付けた色は #RRGGBB だけ（parts._COLOR）
    assert "REGEXP_LIKE(c.COLOR, '^#[0-9A-Fa-f]{6}$')" in stmt and parts._COLOR.pattern == "^#[0-9a-fA-F]{6}$"
    # JSON_TABLE の列（sqlglot は照合しない）: 読む j.〜 は COLUMNS にあるもの
    declared = set(re.findall(r"(\w+) (?:FOR ORDINALITY|VARCHAR2\(\d+\) PATH)", stmt))
    used = set(re.findall(r"\bj\.(\w+)", stmt))
    assert used and used <= declared, used - declared
    # 平面図の JSON の書き方はプラグインが書くもの（plan_json）と同じ
    plan = parts.plan_of({"parts": [{"id": "h1", "name": "ハッチ", "states": ["開", "閉"], "colors": ["#123456", ""]}]})
    written = __import__("json").loads(parts.plan_json(plan))
    assert set(written["parts"][0]) >= {"id", "name", "states", "colors"}
    assert "'$.parts[*]'" in stmt and "'$.states[*]'" in stmt and "'$.colors[*]'" in stmt
