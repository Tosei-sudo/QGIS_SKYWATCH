"""
「データ分析」 の読み込みの計画 of SQLs with WITH, subqueries, UNION and tables
used more than once (core/analysis_tree.py): their conditions and join keys go
down to the tables, and never change the result.
"""
import random
import sqlite3

import pytest

from mikage.core import analysis_cache, analysis_plan, analysis_tree
from mikage.core.analysis import AnalysisError, Column, Table
from mikage.core.analysis_plan import WHY_ALWAYS, describe, esri_text, fields_of, plan_of, prepare_reads, read_columns
from mikage.core.esri import EsriClient
from mikage.tests.fake_esri import FakeLayer
from mikage.tests.test_analysis_plan import AI, D, I, S, T, OracleEsri, ai_and_catalog, asked, ms, run

COLUMNS = {"ID": "INTEGER", "K": "INTEGER", "NAME": "TEXT", "CODE": "TEXT", "V": "REAL", "AT": "TEXT"}
KNOWN = {f"r{i}": (f"R{i}", {c.lower(): t for c, t in {"OBJECTID": "INTEGER", **COLUMNS}.items()}) for i in range(3)}
ALL = ", ".join(COLUMNS)
IN_B = "IN ('b')"
#: RIGHT and FULL JOIN: SQLite 3.39 and later.
RIGHT = sqlite3.sqlite_version_info >= (3, 39)


@pytest.fixture(autouse=True)
def _no_cache():
    analysis_cache.clear()
    yield
    analysis_cache.clear()


def parts(sql, values=None):
    plan = plan_of(sql, values or {}, KNOWN)
    return {plan.tables[a] + " " + a: [p.text for p in ps] for a, ps in plan.parts.items()}


def test_a_condition_outside_goes_to_the_table_inside():
    assert parts("WITH w AS (SELECT ID AS X, NAME, V FROM R0) SELECT * FROM w WHERE X > 1 AND w.NAME = 'a'") == {
        "R0 r0": ['"X" > 1', "w.\"NAME\" = 'a'"]}
    plan = plan_of("WITH w AS (SELECT ID AS X FROM R0 WHERE V > 1) SELECT * FROM w WHERE X > 1", {}, KNOWN)
    assert sorted(p.tree[2][2] for p in plan.parts["r0"]) == ["ID", "V"]
    # Each SELECT of a UNION; only the columns of a GROUP BY; a day of a day is the day.
    union = "SELECT * FROM (SELECT ID, 'a' AS N FROM R0 UNION ALL SELECT K, 'b' FROM R1) WHERE ID = 2 AND N = 'b'"
    assert parts(union) == {"R0 r0": ['"ID" = 2'], "R1 r1": ['"ID" = 2']}
    # (Its first SELECT has no such row: that table is not read.)
    assert plan_of(union, {}, KNOWN).dead == {"r0"}
    assert parts("SELECT * FROM (SELECT K, substr(AT, 1, 10) AS D, COUNT(*) AS N FROM R0 GROUP BY K, D) "
                 "WHERE K = 1 AND D >= '2026-11-01' AND date(D) < '2026-12-01' AND N > 3") == {
        "R0 r0": ['"K" = 1', '"D" >= \'2026-11-01\'', "date(D) < '2026-12-01'"]}
    # The uses of a WITH, and of a table, each.
    assert parts("WITH w AS (SELECT * FROM R0) SELECT * FROM w a, w b WHERE a.ID = 1 AND b.K = 2") == {"R0 r0": ['a."ID" = 1'], "R0 r0 2": ['b."K" = 2']}
    assert parts("SELECT * FROM R0 a, R0 b WHERE a.ID = 1 AND b.K = 2") == {"R0 a": ['a."ID" = 1'], "R0 b": ['b."K" = 2']}


@pytest.mark.parametrize("sql, why", [
    ("SELECT * FROM (SELECT * FROM R0 LIMIT 3) WHERE ID = 1", analysis_tree.WHY_LIMIT),
    ("SELECT * FROM (SELECT ID, ROW_NUMBER() OVER (ORDER BY V) AS N FROM R0) WHERE ID = 1", analysis_tree.WHY_WINDOW),
    ("SELECT * FROM (SELECT K, COUNT(*) AS N FROM R0 GROUP BY K) WHERE N = 1", analysis_tree.WHY_GROUP),
    ("SELECT * FROM (SELECT V * 2 AS W FROM R0) WHERE W = 1", analysis_tree.WHY_CALC),
    ("SELECT * FROM (SELECT ID AS X FROM R0 UNION ALL SELECT NAME FROM R1) WHERE X = 1", analysis_tree.WHY_CALC),
    ("WITH RECURSIVE t(ID) AS (SELECT ID FROM R0 UNION SELECT t.ID + 1 FROM t WHERE t.ID < 3) SELECT * FROM t WHERE ID = 1",
     analysis_tree.WHY_RECURSIVE),
    ("SELECT * FROM (SELECT a.ID FROM R0 a RIGHT JOIN R1 b ON a.ID = b.ID) WHERE ID = 1", analysis_tree.WHY_JOIN),
    ("SELECT * FROM (SELECT b.ID FROM R0 a LEFT JOIN R1 b ON a.ID = b.ID) WHERE ID IS NULL", analysis_tree.WHY_NULL),
    ("SELECT ID, (SELECT COUNT(*) FROM R1 b WHERE a.K > b.K) FROM R0 a", analysis_tree.WHY_OUTER),
])
def test_what_would_change_the_result_stays_outside(sql, why):
    plan = plan_of(sql, {}, KNOWN)
    assert why in {w for kept in plan.kept.values() for _t, w in kept}
    assert not any(p.text.endswith(("= 1", "NULL")) for ps in plan.parts.values() for p in ps)


def test_the_keys_of_in_and_exists():
    def keys(sql):
        return {(k.source, k.source_column, k.target, k.target_column) for k in plan_of(sql, {}, KNOWN).keys}

    both = {("b", "K", "a", "ID"), ("a", "ID", "b", "K")}
    assert keys("SELECT * FROM R0 a WHERE a.ID IN (SELECT b.K FROM R1 b WHERE b.V > 1)") == both
    assert keys("SELECT * FROM R0 a WHERE EXISTS (SELECT 1 FROM R1 b WHERE b.K = a.ID AND b.V > 1)") == both
    # Records without one stay; an aggregate has a row anyway; a table used twice is read for the keys of each use.
    assert keys("SELECT * FROM R0 a WHERE NOT EXISTS (SELECT 1 FROM R1 b WHERE b.K = a.ID)") == {("a", "ID", "b", "K")}
    assert keys("SELECT * FROM R0 a WHERE EXISTS (SELECT COUNT(*) FROM R1 b WHERE b.K = a.ID)") == {("a", "ID", "b", "K")}
    assert keys("SELECT * FROM R0 a WHERE a.ID IN (SELECT b.K FROM R0 b)") == both
    # What is inside a NOT IN: its values and NULL; a join in parentheses.
    [k] = plan_of("SELECT * FROM R0 a WHERE a.ID NOT IN (SELECT b.K FROM R1 b)", {}, KNOWN).keys
    assert (k.source, k.target, k.target_column, k.nulls) == ("a", "b", "K", True)
    assert keys("SELECT * FROM (R0 a JOIN R1 b ON b.K = a.ID) x WHERE x.V > 1") == both
    assert keys("WITH w AS (SELECT ID AS X FROM R0 WHERE V > 1) SELECT * FROM R1 b JOIN w ON w.X = b.K") == {
        ("r0", "ID", "b", "K"), ("b", "K", "r0", "ID")}


def test_what_is_not_understood_wants_every_row_of_the_tables_it_names():
    plan = plan_of("SELECT * FROM R0 a WHERE a.ID = 1 AND a.K IN (SELECT K FROM R1 b JOIN main.R2 c ON b.ID = c.ID) AND a.V IN R2", {}, KNOWN)
    assert plan.stray == {"R1", "R2"} and list(plan.parts) == ["a"]
    # A WITH not used, and a condition never true, want none.
    assert plan_of("WITH w AS (SELECT * FROM R0) SELECT * FROM R1", {}, KNOWN).dead == {"r0"}
    assert plan_of("SELECT * FROM R0 WHERE 1 = 0", {}, KNOWN).dead == {"r0"}
    # The name given to a value.
    assert plan_of("SELECT 3 AS X, ID FROM R0 WHERE X = 4", {}, KNOWN).dead == {"r0"}


def test_values_are_worked_out_first_and_the_day_of_a_date_is_sent():
    fields = fields_of([{"name": "MODEL", "type": S}, {"name": "SCORE", "type": D}, {"name": "AT", "type": T}])
    tables = {"t": ("T", {"model": "TEXT", "score": "REAL", "at": "TEXT"})}

    def esri(where, values=None):
        return [esri_text(p, fields, values or {}) for p in plan_of("SELECT * FROM T WHERE " + where, values or {}, tables).parts.get("t", [])]

    optional = "(:m = '' OR MODEL = :m) AND (:s = '' OR SCORE >= :s)"
    assert esri(optional, {"m": "m1", "s": ""}) == [("MODEL = 'm1'", ""), (None, WHY_ALWAYS)]
    assert esri(optional, {"m": "", "s": "0.5"}) == [(None, WHY_ALWAYS), ("SCORE >= 0.5", "")]
    assert esri("(:m = 'x' AND MODEL = 'a' OR :m = 'z' AND MODEL = 'b')", {"m": "y"}) == [("1=0", "")]
    assert esri("MODEL LIKE '%' || :w || '%'", {"w": "東"}) == [("MODEL LIKE '%東%'", "")]
    assert [t for t, _w in esri("substr(AT, 1, 10) >= '2026-11-01' AND substr(\"AT\", 1, 10) <= :to AND date(AT) = '2026-11-05'",
                                {"to": "2026-11-30"})] == [
        "AT >= TIMESTAMP '2026-10-31 00:00:00'", "AT < TIMESTAMP '2026-12-02 00:00:00'",
        "(AT >= TIMESTAMP '2026-11-04 00:00:00' AND AT < TIMESTAMP '2026-11-07 00:00:00')"]
    assert esri("AT >= date(:from, '-7 days')", {"from": "2026-11-10"}) == [("AT >= TIMESTAMP '2026-11-02 00:00:00'", "")]
    # A year, a month and the hour of a date; days in an IN, a LIKE; the start of a text is not one of a date.
    november = "(AT >= TIMESTAMP '2026-10-31 00:00:00' AND AT < TIMESTAMP '2026-12-02 00:00:00')"
    assert esri("substr(AT, 1, 7) >= '2026-11'") == [("AT >= TIMESTAMP '2026-10-31 00:00:00'", "")]
    assert esri("substr(AT, 1, 7) = '2026-11'") == esri("strftime('%Y-%m', AT) = '2026-11'") == esri("AT LIKE '2026-11%'") == [(november, "")]
    assert esri("substr(AT, 1, 7) < '2026-11'") == [("AT < TIMESTAMP '2026-12-02 00:00:00'", "")]
    assert esri("AT < '2026-11'") == [("AT < TIMESTAMP '2026-11-02 00:00:00'", "")]
    assert esri("substr(AT, 1, 4) = '2026'") == [("(AT >= TIMESTAMP '2025-12-31 00:00:00' AND AT < TIMESTAMP '2027-01-02 00:00:00')", "")]
    assert esri("date(AT) IN ('2026-11-05', '2026-11-20')")[0][0].count(" OR ") == 1 and esri("AT LIKE '%11'")[0][0] is None
    assert esri("substr(AT, 1, 3) = '202'") == [] and esri("substr(MODEL, 1, 10) = 'abc'")[0][0] is None
    # A value for NULL: the rows of NULL too, when the condition lets it through.
    assert esri("COALESCE(MODEL, 'm1') = 'm1'") == [("(MODEL = 'm1' OR MODEL IS NULL)", "")]
    assert esri("COALESCE(SCORE, 0) > 0.5") == [("SCORE > 0.5", "")]
    assert esri("NOT IFNULL(SCORE, 0) > 0.5") == [("(NOT (SCORE > 0.5 AND SCORE IS NOT NULL))", "")]


def test_the_columns_whose_values_the_sql_takes():
    schemas = {"R0": [Column(n, t) for n, t in COLUMNS.items()], "R1": [Column(n, t) for n, t in COLUMNS.items()]}
    assert read_columns("WITH w AS (SELECT * FROM R0) SELECT ID FROM w WHERE K = 1", schemas) == {"r0": {"id", "k"}, "r1": set()}
    assert read_columns("SELECT a.NAME FROM R0 a JOIN R1 USING (ID)", schemas) == {"r0": {"id", "name"}, "r1": {"id"}}
    assert read_columns("SELECT NOPE FROM R0", schemas) is None and read_columns("EXPLAIN SELECT ID FROM R0", schemas) is None


def test_a_with_reads_what_it_uses_only_and_the_plan_says_so():
    fake, tables = ai_and_catalog(page=5)

    def text_of(sql):
        return describe(prepare_reads(EsriClient(fake), [(t, None) for t in tables], sql, {}, {}, False), {})

    sql = "WITH w AS (SELECT * FROM TBL_AI_RESULT) SELECT IMAGE_ID FROM w WHERE MODEL = 'm1'"
    rows, reads = run(fake, tables, sql)
    assert rows == [("I1",), ("I1",), ("I2",)] and reads == {"TBL_AI_RESULT": (3, "サーバーで絞り込み: 条件・列 3/5")}
    assert asked(fake, AI) == ["(MODEL = 'm1')"] and asked(fake, AI, "outFields") == ["OBJECTID,IMAGE_ID,MODEL"]
    assert "すべての行を読み込む理由" not in text_of(sql + " AND EXISTS (SELECT 1 FROM TBL_IMAGE_CATALOG c WHERE c.IMG_ID = w.IMAGE_ID)")
    twice = "SELECT COUNT(*) FROM TBL_AI_RESULT a JOIN TBL_AI_RESULT b ON a.IMAGE_ID = b.IMAGE_ID WHERE a.MODEL = 'm1'"
    text = text_of(twice + " AND b.MODEL = 'm2'")
    assert "1. TBL_AI_RESULT（AI）  SQL では a・b" in text and "((MODEL = 'm1') OR (MODEL = 'm2'))" in text
    # The other use has the keys of the first one only: worth a reading of its own in a table of many rows, not of 5.
    assert "すべての行を読み込む理由: SQL に同じ表が 2 回以上あり、使い方ごとに分けて読み込んでも速くならない（行数が少ない）" in text_of(twice)
    assert "すべての行を読み込む理由: SQL に同じ表が 2 回以上あり、条件のない（送信不可の）使い方を含む" in text_of(
        "SELECT COUNT(*) FROM TBL_AI_RESULT a, TBL_AI_RESULT b WHERE a.MODEL = 'm1'")
    text = text_of("SELECT * FROM (SELECT * FROM TBL_AI_RESULT LIMIT 3) WHERE MODEL = 'm1'")
    assert "すべての行を読み込む理由: SQL の条件に、サーバーへ送信できるものなし（理由は下に表示）" in text
    assert "PC のみで判定する条件: \"MODEL\" = 'm1' … LIMIT のある WITH" in text


# ---- the result never changes -------------------------------------------------------------------

def _tables(rng, most=18):
    """Random tables, as Oracle keeps them."""
    fake = OracleEsri()
    urls = [f"https://example.com/arcgis/rest/services/R/FeatureServer/{i}" for i in range(3)]
    fields = {"ID": I, "K": I, "NAME": S, "CODE": S, "V": D, "AT": T}
    days = [ms(f"2026-11-0{d} {h:02d}:30:00") for d in range(1, 10) for h in (0, 9, 15, 23)]
    for i, url in enumerate(urls):
        layer = fake.add_layer(url, FakeLayer({**fields, **({"EXTRA": S} if i == 2 else {})}, max_record_count=3))
        for _ in range(rng.randint(0, most)):
            layer.add({"ID": rng.choice([None, *range(8)]), "K": rng.choice([None, *range(8)]), "NAME": rng.choice([None, "a", "b", "c"]),
                       "CODE": rng.choice([None, "Ab", "ab", "AB", "x_y", "xay", "東京", "ä", "Ä", "10%", "2", "02"]),
                       "V": rng.choice([None, 0.5, 1.5, 2, 2.5]), "AT": rng.choice([None, *days]),
                       **({"EXTRA": rng.choice([None, "e1", "e2"])} if i == 2 else {})})
    return fake, [Table(f"R{i}", f"R{i}", "esri", "", u) for i, u in enumerate(urls)]


#: Where fewer rows would change the answer, or where the table of a column is easily taken wrong.
TRICKY = [
    # Conditions outside a GROUP BY, a window function, a LIMIT and WITH RECURSIVE.
    "SELECT * FROM (SELECT K, MAX(ID) AS ID, COUNT(*) AS N FROM R0 GROUP BY K) WHERE ID <= 3",
    "SELECT * FROM (SELECT K, NAME, COUNT(*) AS N FROM R0 GROUP BY K) WHERE K = 1 AND N > 1",
    "SELECT * FROM (SELECT COUNT(*) AS N, MAX(K) AS K FROM R0) WHERE K < 7",
    "SELECT * FROM (SELECT K, COUNT(*) AS N FROM R0 GROUP BY K HAVING COUNT(*) > 1) WHERE K IN (1, 3, 5)",
    "SELECT * FROM (SELECT substr(AT, 1, 10) AS D, COUNT(*) AS N FROM R0 GROUP BY D) WHERE D >= '2026-11-04'",
    "SELECT * FROM (SELECT substr(AT, 1, 13) AS D, MIN(ID) AS N FROM R0 GROUP BY substr(AT, 1, 10)) WHERE D >= '2026-11-04 12'",
    "SELECT * FROM (SELECT ID, K, ROW_NUMBER() OVER (ORDER BY OBJECTID) AS N FROM R0) WHERE K >= 3",
    "SELECT * FROM (SELECT ID, K, SUM(ID) OVER w AS N FROM R0 WINDOW w AS (PARTITION BY NAME)) WHERE K >= 3 AND N > 2",
    "SELECT * FROM (SELECT * FROM R0 ORDER BY OBJECTID LIMIT 5) WHERE K >= 3",
    "WITH w AS (SELECT ID, K FROM R0 LIMIT 4 OFFSET 2) SELECT * FROM R1 a JOIN w ON w.K = a.K AND a.ID = 2",
    ("WITH RECURSIVE t(ID, UP, N) AS (SELECT ID, K, 0 FROM R0 WHERE ID = 3 UNION SELECT c.ID, c.K, t.N + 1 FROM t JOIN R0 c ON "
     "c.K = t.ID AND t.N < 4) SELECT * FROM t WHERE N > 0 AND UP <> 3"),
    ("WITH RECURSIVE t(ID, N) AS (SELECT ID, 0 FROM R1 WHERE K < 3 UNION SELECT c.K, t.N + 1 FROM t JOIN R0 c ON c.ID = t.ID "
     "WHERE c.V > 1 AND t.N < 3) SELECT * FROM t WHERE ID > 2"),
    ("WITH t AS (SELECT 1 AS ID UNION ALL SELECT ID + 1 FROM t WHERE ID < 6) SELECT * FROM t LEFT JOIN R0 a ON a.ID = t.ID "
     "WHERE t.ID > 2"),
    # An aggregate of the outer SELECT's column is the outer SELECT's.
    "SELECT * FROM (SELECT K, (SELECT SUM(a.ID)) AS S FROM R0 a) WHERE K > 2",
    "SELECT * FROM (SELECT K, (SELECT MAX(a.ID) FROM R1 LIMIT 1) AS S FROM R0 a) WHERE K > 2",
    # LEFT, RIGHT and FULL JOIN and NULL.
    "SELECT * FROM (SELECT a.ID, b.NAME, b.V FROM R0 a LEFT JOIN R1 b ON a.K = b.K) WHERE NAME IS NULL",
    "SELECT * FROM (SELECT a.ID, b.NAME, b.V FROM R0 a LEFT JOIN R1 b ON a.K = b.K) WHERE NAME IS NULL OR V > 1",
    "SELECT * FROM R0 a LEFT JOIN (SELECT * FROM R1 WHERE V > 1) b ON a.K = b.K WHERE b.NAME IS NULL",
    ("SELECT * FROM R0 a LEFT JOIN (SELECT x.K, y.NAME FROM R1 x LEFT JOIN R2 y ON x.ID = y.ID) b ON a.K = b.K AND b.NAME IS "
     "NULL"),
    "SELECT * FROM (SELECT a.ID, a.K, b.NAME FROM R0 a RIGHT JOIN R1 b ON a.K = b.K) WHERE K IS NULL OR K > 3",
    "SELECT * FROM (SELECT a.ID, a.K, b.NAME, b.ID AS J FROM R0 a FULL JOIN R1 b ON a.K = b.K) WHERE J < 4 AND NAME = 'a'",
    "SELECT * FROM R0 a RIGHT JOIN R1 b ON a.K = b.K AND a.V > 1 WHERE a.ID IS NULL",
    "SELECT a.ID, b.ID, c.ID FROM R0 a LEFT JOIN R1 b ON a.K = b.K JOIN R2 c ON c.K = b.ID WHERE c.V > 1",
    "SELECT COUNT(*) FROM R0 a LEFT JOIN R1 b ON a.K = b.K AND 1 = 0",
    "SELECT COUNT(*), MAX(a.ID) FROM R0 a, R1 b WHERE 1 = 0 AND a.K = b.K",
    "SELECT * FROM (SELECT K, V FROM R0) NATURAL JOIN (SELECT K, NAME FROM R1) WHERE K > 2",
    "SELECT * FROM R0 a JOIN R1 b USING (K) WHERE a.V > 1",
    "SELECT * FROM (SELECT * FROM R0 JOIN R1 USING (K)) WHERE K > 2",
    # The types and values of a UNION.
    "SELECT * FROM (SELECT K AS X FROM R0 UNION ALL SELECT NAME FROM R1) WHERE X < '3'",
    "SELECT * FROM (SELECT K AS X FROM R0 UNION ALL SELECT CODE FROM R1) WHERE X >= '3'",
    "SELECT * FROM (SELECT NAME AS X FROM R0 UNION ALL SELECT K FROM R1) WHERE X < :p",
    "SELECT * FROM (SELECT K AS X FROM R0 UNION ALL SELECT NULL UNION ALL SELECT V FROM R1) WHERE X > '1'",
    "SELECT * FROM (SELECT 'r0' AS SRC, ID FROM R0 UNION ALL SELECT 'r1', ID FROM R1) WHERE SRC = 'r1' AND ID > 2",
    ("SELECT * FROM (SELECT 1 AS SRC, ID FROM R0 UNION ALL SELECT '1', ID FROM R1 UNION ALL SELECT K, ID FROM R2) WHERE SRC = "
     "'1'"),
    "SELECT * FROM (SELECT ID, NAME FROM R0 EXCEPT SELECT ID, NAME FROM R1) WHERE ID > 1 AND NAME IN ('a', 'b')",
    "SELECT K FROM R0 EXCEPT SELECT K FROM R1 WHERE V > 1",
    "SELECT K FROM R0 WHERE V > 1 INTERSECT SELECT K FROM R1",
    "SELECT * FROM (SELECT * FROM R0 UNION ALL SELECT * FROM R1) WHERE K = 1",
    "SELECT * FROM (SELECT ID AS A, K AS B FROM R0 UNION SELECT K, ID FROM R0) WHERE A = 2",
    # A WITH used more than once, a self join, a WITH not used.
    "WITH w AS (SELECT * FROM R0) SELECT x.ID, y.ID FROM w x JOIN w y ON x.K = y.K WHERE x.NAME = 'a' AND y.V > 1",
    "WITH w AS (SELECT * FROM R0) SELECT x.ID, y.ID FROM w x JOIN w y ON x.K = y.K WHERE x.NAME = 'a'",
    "WITH w AS (SELECT * FROM R0 WHERE V > 1) SELECT ID FROM w WHERE NAME = 'a' UNION ALL SELECT K FROM w WHERE ID = 3",
    ("WITH w AS (SELECT a.ID, a.K, b.NAME FROM R0 a LEFT JOIN R1 b ON a.K = b.ID) SELECT * FROM w x, w y WHERE x.ID = 1 AND "
     "y.ID = 2 AND x.NAME = 'a' AND y.NAME IS NULL"),
    ("WITH w AS (SELECT * FROM R0 WHERE K > 2), z AS (SELECT * FROM w WHERE V > 1) SELECT (SELECT COUNT(*) FROM w), z.ID FROM z "
     "WHERE z.ID < 5"),
    "WITH w AS (SELECT * FROM R0), z AS (SELECT * FROM R1) SELECT * FROM z WHERE ID = 1",
    "WITH w AS (SELECT K FROM R0 WHERE V > 1) SELECT * FROM R1 WHERE K IN w",
    "SELECT a.ID, b.ID FROM R0 a JOIN R0 b ON a.K = b.ID WHERE a.V > 1 AND b.NAME = 'a'",
    "SELECT * FROM R0 WHERE ID = (SELECT MAX(ID) FROM R0 WHERE V > 1) AND K > 1",
    "WITH R1 AS (SELECT * FROM R0 WHERE K = 2) SELECT * FROM R1",
    # The values of the tables in and around a subquery.
    "SELECT * FROM R0 a WHERE EXISTS (SELECT COUNT(*) FROM R1 b WHERE b.K = a.K)",
    "SELECT * FROM R0 a WHERE EXISTS (SELECT 1 FROM R1 b WHERE b.K = a.K AND b.V > 1) AND a.ID > 1",
    "SELECT * FROM R0 a WHERE NOT EXISTS (SELECT 1 FROM R1 b WHERE b.K = a.K AND b.V > 1)",
    "SELECT * FROM R0 a WHERE EXISTS (SELECT 1 FROM R1 b WHERE b.K = a.K OR b.V > 2)",
    "SELECT * FROM R0 a LEFT JOIN R2 c ON a.K = c.K AND EXISTS (SELECT 1 FROM R1 b WHERE b.K = a.K)",
    "SELECT * FROM R0 a WHERE a.K NOT IN (SELECT K FROM R1 WHERE K IS NOT NULL AND V > 1)",
    "SELECT * FROM R0 a WHERE a.K IN (SELECT MAX(K) FROM R1 GROUP BY NAME)",
    "SELECT * FROM R0 a WHERE a.K IN (SELECT K FROM R1 ORDER BY OBJECTID LIMIT 3)",
    "SELECT * FROM R0 a WHERE a.K IN (SELECT K FROM R1 UNION SELECT ID FROM R2 WHERE V > 1)",
    "SELECT * FROM R0 a WHERE a.ID > 5 OR a.K IN (SELECT K FROM R1 WHERE V > 1)",
    "SELECT a.ID, (SELECT GROUP_CONCAT(b.ID) FROM R1 b WHERE b.K = a.K AND b.V > 1) FROM R0 a WHERE a.K > 2",
    "SELECT a.ID, (SELECT COUNT(*) FROM R1 WHERE K = a.K AND NAME = a.NAME) FROM R0 a",
    "SELECT * FROM R0 a WHERE (SELECT COUNT(*) FROM (SELECT * FROM R1 WHERE V > 1) b WHERE b.K = a.K) = 0",
    # The names of columns.
    "SELECT * FROM (SELECT a.*, b.* FROM R0 a JOIN R1 b ON a.K = b.ID) WHERE NAME = 'a' AND K > 1",
    "SELECT * FROM (SELECT ID AS K, K AS ID FROM R0) WHERE K = 2",
    "SELECT ID AS K, K AS ID FROM R0 WHERE K = 2",
    "SELECT ID AS Q FROM R0 WHERE Q = 2 AND V > 1",
    "SELECT 3 AS X, ID FROM R0 WHERE X = 3 AND ID > 1",
    "SELECT 3 AS X, COUNT(*) FROM R0 WHERE X = 4",
    "SELECT 'a' AS X, ID FROM R0 WHERE X = NAME AND ID > 1",
    "SELECT 3 AS X, COUNT(*) FROM R0 GROUP BY X HAVING COUNT(*) > 1",
    "SELECT a.ID, b.X FROM R1 a LEFT JOIN (SELECT 3 AS X, ID, K FROM R0) b ON b.X = 3 AND a.K = b.K WHERE b.X = 3 OR a.V > 1",
    "SELECT a.ID, b.X FROM R1 a LEFT JOIN (SELECT 3 AS X, ID, K FROM R0) b ON b.X = 4 AND a.K = b.K",
    "SELECT a.ID, b.K FROM (SELECT 3 AS X, ID FROM R0) a JOIN R1 b ON b.K = a.X",
    "SELECT V * 2 AS W, ID FROM R0 WHERE W > 2 AND ID > 1",
    "SELECT * FROM (SELECT ID, V * 2 AS V FROM R0) WHERE V > 3",
    "WITH w(K, ID) AS (SELECT ID, K FROM R0) SELECT * FROM w WHERE K = 1",
    "SELECT * FROM (SELECT K, EXTRA, rowid AS R FROM R2) WHERE EXTRA = 'e1' AND R > 0",
    "SELECT rowid, ID FROM R0 WHERE K > 2",
    "SELECT * FROM R0, json_each('[1, 2, 3]') j WHERE j.value = R0.ID AND R0.V > 1",
    "SELECT * FROM (R0 a JOIN R1 b ON a.K = b.K) WHERE a.V > 1",
    "SELECT * FROM (SELECT * FROM (SELECT * FROM R0 WHERE V > 1) WHERE NAME = 'a') WHERE K > 1",
    "SELECT * FROM (SELECT DISTINCT NAME, K FROM R0) WHERE NAME = 'a'",
    "SELECT NAME FROM (SELECT * FROM R0) UNION SELECT CODE FROM (SELECT * FROM R1 WHERE K > 2)",
    "SELECT COUNT(*) FROM (SELECT * FROM R0)",
    "SELECT * FROM (SELECT ID, NAME FROM R0 WHERE V IS NOT DISTINCT FROM 1.5) WHERE ID > 1",
    # A condition moves along a join key only between columns of the same type (a number and a text, a LIKE of numbers differ).
    "SELECT a.ID, b.ID FROM R0 a JOIN R1 b ON a.K = b.CODE WHERE a.K = 2",
    "SELECT a.ID, b.ID FROM R0 a JOIN R1 b ON a.K = b.V WHERE b.V LIKE '2.0'",
    "SELECT a.ID, b.ID FROM R0 a JOIN R1 b ON a.K = b.V WHERE a.K LIKE '2'",
    "SELECT a.ID, b.ID FROM R0 a LEFT JOIN R1 b ON a.K = b.K AND b.K = 2",
    "SELECT a.ID, b.ID FROM R0 a LEFT JOIN R1 b ON a.K = b.K WHERE a.K = 2 OR b.K IS NULL",
    "SELECT a.ID, b.ID, c.ID FROM R0 a LEFT JOIN R1 b ON a.K = b.K LEFT JOIN R2 c ON c.K = b.K AND c.K > 2",
    # NOT IN: one NULL inside, and no row stays.
    "SELECT * FROM R0 WHERE K NOT IN (SELECT K FROM R1 WHERE V > 2)",
    "SELECT * FROM R0 WHERE K NOT IN (SELECT K FROM R1 WHERE V > 2) AND K IN (1, 3, 5)",
    "SELECT * FROM R0 WHERE K IN (1, 3, 5) AND K NOT IN (SELECT ID FROM (SELECT ID, K FROM R1 WHERE V > 2) WHERE K > 1)",
    "SELECT * FROM R0 WHERE K IN (1, 3, 5) AND K NOT IN (SELECT b.K FROM R1 a LEFT JOIN R2 b ON a.ID = b.ID WHERE a.V > 2)",
    "SELECT * FROM R0 WHERE K IN (1, 3, 5) AND K NOT IN (SELECT b.K FROM R1 a LEFT JOIN R2 b ON a.ID = b.ID WHERE a.V > 2 AND a.K > 3)",
    "SELECT * FROM R0 WHERE K IN (1, 3, 5) AND NOT K IN (SELECT K FROM R1 WHERE V > 2 UNION SELECT ID FROM R2 WHERE V > 2)",
    "SELECT a.ID, b.K FROM R0 a LEFT JOIN R1 b ON a.K = b.K WHERE a.V > 1 AND b.K NOT IN (SELECT K FROM R2 WHERE V > 2)",
    "SELECT a.ID, b.K FROM R0 a LEFT JOIN R1 b ON a.K = b.K AND b.ID NOT IN (SELECT ID FROM R2 WHERE V > 2)",
    "SELECT * FROM R0 WHERE K IN (1, 3, 5) AND COALESCE(K NOT IN (SELECT K FROM R1 WHERE V > 2), 1)",
    # NOT IN: a NULL compared goes when there is any row inside (which is not to be emptied by the values).
    "SELECT * FROM R0 WHERE (K IS NULL OR K = 3) AND K NOT IN (SELECT ID FROM R1 WHERE ID > 3) OR ID = 1",
    "SELECT * FROM R0 WHERE COALESCE(K, 3) = 3 AND K NOT IN (SELECT ID FROM R1 WHERE ID > 3)",
    "SELECT * FROM R0 WHERE K NOT IN (SELECT ID FROM R1 WHERE ID > 6)",
    "SELECT a.ID, b.K FROM R0 a LEFT JOIN (SELECT K FROM R1 WHERE K < 3) b ON a.K = b.K WHERE b.K NOT IN (SELECT ID FROM R2 WHERE ID > 3)",
    "SELECT * FROM (SELECT a.ID, b.K FROM R0 a LEFT JOIN R1 b ON a.K = b.K AND b.K < 3) WHERE K NOT IN (SELECT ID FROM R2 WHERE ID > 3)",
    # Window functions of other partitions: only the columns of all of them.
    "SELECT * FROM (SELECT ID, K, NAME, COUNT(*) OVER (PARTITION BY K) AS A, COUNT(*) OVER (PARTITION BY NAME) AS B FROM R0) WHERE K = 2",
    ("SELECT * FROM (SELECT ID, K, NAME, COUNT(*) OVER (PARTITION BY K, NAME) AS A, COUNT(*) OVER (PARTITION BY NAME) AS B "
     "FROM R0) WHERE NAME = 'a' AND K > 2"),
    ("SELECT * FROM (SELECT ID, K, COUNT(*) OVER w AS A, SUM(ID) OVER (w ORDER BY ID) AS B FROM R0 WINDOW w AS (PARTITION "
     "BY K)) WHERE K = 2"),
    "SELECT * FROM (SELECT K, COUNT(*) FILTER (WHERE V > 1) OVER (PARTITION BY NAME) AS A FROM R0) WHERE K = 2",
    "SELECT * FROM (SELECT K, COUNT(*) AS N, RANK() OVER (PARTITION BY K ORDER BY COUNT(*)) AS A FROM R0 GROUP BY K, NAME) WHERE K = 2",
    "SELECT * FROM (SELECT K, COUNT(*) AS N, RANK() OVER (ORDER BY COUNT(*)) AS A FROM R0 GROUP BY K) WHERE K > 2",
    "SELECT a.ID, x.A FROM R0 a JOIN (SELECT K, COUNT(*) OVER (PARTITION BY NAME) AS A FROM R1) x ON x.K = a.ID WHERE a.V > 2",
    "SELECT ID, COUNT(*) OVER (PARTITION BY K) AS A FROM R0 WHERE K > 2 ORDER BY SUM(ID) OVER (PARTITION BY NAME)",
    # Joins in parentheses, and what fills their rows with NULL.
    "SELECT a.ID, b.ID, c.ID FROM R0 a LEFT JOIN (R1 b LEFT JOIN R2 c ON b.K = c.K) ON a.K = b.K AND c.NAME IS NULL",
    "SELECT a.ID, b.ID, c.ID FROM R0 a LEFT JOIN (R1 b LEFT JOIN R2 c ON b.K = c.K AND c.V > 1) ON a.K = b.K WHERE c.V IS NULL",
    "SELECT a.ID, b.ID, c.ID FROM R0 a LEFT JOIN (R1 b JOIN R2 c ON b.K = c.K) ON a.K = b.K AND a.V > 1",
    "SELECT a.ID, b.ID, c.ID FROM R0 a LEFT JOIN (R1 b JOIN R2 c) ON a.K = b.K AND b.ID = c.ID",
    "SELECT a.ID, b.ID, c.ID FROM R0 a LEFT JOIN (R1 b JOIN R2 c ON b.K = c.K AND 1 = 0) ON a.K = b.K",
    "SELECT a.ID, b.ID, c.ID FROM (R1 b RIGHT JOIN R2 c ON b.K = c.K) JOIN R0 a ON a.K = c.ID WHERE b.ID IS NULL",
    "SELECT a.ID, b.ID, c.ID FROM (R1 b LEFT JOIN R2 c ON b.K = c.K), R0 a WHERE a.K = b.ID AND (c.V > 1 OR c.ID IS NULL)",
    # COALESCE, a month, a year.
    "SELECT * FROM R0 WHERE NOT COALESCE(NAME, 'z') = 'a'",
    "SELECT * FROM R0 WHERE NOT (COALESCE(K, 0) > 2 AND V > 1)",
    "SELECT * FROM R0 WHERE COALESCE(K, '3') = '3'",
    "SELECT * FROM R0 WHERE COALESCE(CODE, 2) < 3 OR COALESCE(CODE, 2) = '2'",
    "SELECT * FROM R0 WHERE COALESCE(K, 3) IS NOT NULL AND COALESCE(NAME, 'a') IN ('a', 'b')",
    "SELECT * FROM (SELECT ID, COALESCE(K, 3) AS K FROM R0) x JOIN R1 b ON b.K = x.K WHERE x.K = 3",
    "SELECT * FROM (SELECT ID, substr(AT, 1, 7) AS M, substr(AT, 1, 4) AS Y FROM R0) WHERE M >= '2026-11' AND Y = '2026'",
    # A column of values only is NULL on the right of a LEFT JOIN too.
    "WITH p AS (SELECT 2 AS k, 'a' AS n) SELECT a.ID, p.n FROM R0 a LEFT JOIN p ON a.K = p.k WHERE p.n = 'a' OR p.n IS NULL",
    "WITH p AS (SELECT 2 AS k, 'a' AS n) SELECT a.ID, p.n FROM R0 a LEFT JOIN p ON a.K = p.k WHERE COALESCE(p.k, a.ID) > 2",
    "WITH p AS (SELECT 2 AS k WHERE 1 = 0) SELECT a.ID, (SELECT k FROM p) FROM R0 a WHERE COALESCE((SELECT k FROM p), 5) > a.K",
    "SELECT a.ID, x.C FROM R0 a LEFT JOIN (SELECT ID, 3 AS C FROM R1 WHERE V > 1) x ON x.ID = a.K WHERE x.C IS NULL OR a.K > x.C",
    # Subqueries answered first.
    "SELECT * FROM R0 WHERE K = (SELECT CODE FROM R1 WHERE CODE LIKE '%2' ORDER BY CODE LIMIT 1) OR ID = 1",
    "SELECT * FROM R0 WHERE CODE = (SELECT MAX(K) FROM R1 WHERE K < 3) OR ID = 1",
    "SELECT * FROM R0 WHERE CODE IN (SELECT K FROM R1 GROUP BY K) OR ID = 1",
    "SELECT * FROM R0 WHERE K NOT IN (SELECT MAX(K) FROM R1 WHERE V > 1 GROUP BY NAME)",
    "SELECT * FROM R0 WHERE K > (SELECT MIN(K) FROM R0 WHERE V > 1) AND K < (SELECT MAX(K) FROM R0 WHERE V < 2)",
    "SELECT * FROM R0 WHERE K >= (SELECT AVG(K) FROM R1 WHERE K IN (SELECT K FROM R2 WHERE V > 1))",
    "SELECT * FROM R0 WHERE ID IN (SELECT K FROM R1 WHERE K = (SELECT MAX(K) FROM R0 WHERE V > 1) UNION SELECT K FROM R2 WHERE V > 1)",
    "SELECT * FROM R0 WHERE K BETWEEN (SELECT MIN(K) FROM R1 WHERE V > 1) AND (SELECT MAX(K) FROM R2)",
]


class _Nested:
    """A random SQL of WITHs, subqueries, UNIONs, GROUP BYs, LIMITs, window functions, self joins and EXISTS."""

    def __init__(self, rng):
        self.rng = rng
        self.ctes = []
        #: A WITH of values only.
        self.fixed = rng.random() < 0.2
        if self.fixed:
            self.ctes.append(("p", f"p AS (SELECT {rng.randint(0, 7)} AS pk, '{rng.choice('ab')}' AS pn, '2026-11-0{rng.randint(1, 9)}' AS pd)"))
        for _ in range(rng.randint(0, 3)):
            text, name = self.select(1), f"w{len(self.ctes)}"
            how = rng.choice(["", "", "MATERIALIZED ", "NOT MATERIALIZED "]) if sqlite3.sqlite_version_info >= (3, 35) else ""
            self.ctes.append((name, f"{name}({ALL}) AS ({text})" if rng.random() < 0.2 else f"{name} AS {how}({text})"))
        body = rng.choice([
            lambda: self.select(2), lambda: self.select(2), lambda: f"SELECT a.ID, a.CODE, b.V, b.AT FROM {self.join(1)}",
            lambda: f"SELECT NAME, COUNT(*), SUM(V) FROM {self.source(2)} a{self.where('a')} GROUP BY NAME",
            lambda: f"SELECT COUNT(*) FROM {self.join(1)}", lambda: f"SELECT {rng.choice(list(COLUMNS))} FROM {self.source(2)} a{self.where('a', 3)}",
            lambda: f"SELECT a.ID, (SELECT COUNT(*) FROM {self.source(1)} e WHERE e.K = a.K AND {self.condition('e')}) "
                    f"FROM {self.source(1)} a{self.where('a')}"])()
        self.sql = (f"WITH {', '.join(x for _n, x in self.ctes)} " if self.ctes else "") + body
        values = {"p": str(rng.randint(0, 7)), "day": f"2026-11-0{rng.randint(1, 9)}", "c": rng.choice(["Ab", "ab", "東京", "", "x_y"]),
                  "none": ""}
        self.values = {k: v for k, v in values.items() if f":{k}" in self.sql}

    def condition(self, x):
        rng = self.rng
        return rng.choice([
            f"{x}.ID >= {rng.randint(0, 7)}", f"{x}.K IN (1, 3, 5)", f"{x}.V BETWEEN 1 AND 2", f"{x}.K IS NULL", f"{x}.NAME IS NOT NULL",
            f"{x}.NAME = '{rng.choice('abc')}'", f"{x}.NAME <> 'b'", f"{x}.NAME IN ('a', 'c')", f"{x}.NAME > 'a'", f"{x}.CODE LIKE 'a%'",
            f"{x}.CODE LIKE '東%'", f"{x}.AT >= '2026-11-0{rng.randint(1, 9)}'", f"{x}.AT < '2026-11-0{rng.randint(1, 9)} 12:00'",
            f"date({x}.AT) = '2026-11-05'", f"substr({x}.AT, 1, 10) >= :day", f"NOT {x}.AT > '2026-11-06'", f"({x}.V > 1 OR {x}.NAME = 'a')",
            f"NOT ({x}.ID > 3 AND {x}.CODE LIKE 'a%')", f"({x}.ID = 1 OR ({x}.K = 2 AND {x}.NAME > 'a'))", f"{x}.ID + 1 > 3", f"{x}.ID <> :p",
            f"{x}.CODE = :c", f"(:c = '' OR {x}.CODE = :c)", f"(:none = '' OR {x}.AT <= :none)", f"substr({x}.CODE, 1, 10) = 'ab'",
            # The start of a date, dates in an IN and a LIKE, a value for NULL.
            rng.choice([f"substr({x}.AT, 1, 7) = '2026-11'", f"substr({x}.AT, 1, 7) > '2026-10'", f"strftime('%Y-%m-%d', {x}.AT) >= :day",
                        f"substr({x}.AT, 1, 4) < '2026'", f"strftime('%Y', {x}.AT) IN ('2025', '2026')"]),
            rng.choice([f"{x}.AT < '2026-11'", f"{x}.AT >= '2026'", f"{x}.AT <= '2026-12'", f"{x}.AT BETWEEN '2026-10' AND '2026-11-04'",
                        f"{x}.AT LIKE '2026-11-0{rng.randint(1, 9)}%'", f"{x}.AT LIKE '2026-1%'"]),
            f"date({x}.AT) IN ('2026-11-02', :day)", f"COALESCE({x}.NAME, '{rng.choice('az')}') {rng.choice(['=', '<>', '>', '<='])} 'a'",
            f"NOT COALESCE({x}.NAME, '{rng.choice('az')}') = 'a'",
            f"IFNULL({x}.K, {rng.randint(0, 7)}) {rng.choice(['=', '>=', '<'])} {rng.randint(0, 7)}",
            f"NOT (IFNULL({x}.K, 9) BETWEEN 2 AND 9 AND {x}.V > 1)", f"COALESCE({x}.K, 1) = '1'",
            f"COALESCE({x}.NAME, 'b') {rng.choice(['IS NULL', 'IS NOT NULL', IN_B, 'NOT ' + IN_B])}"])

    def where(self, x, most=2):
        out = [self.condition(x) if self.rng.random() > 0.25 else self.rng.choice([
            f"EXISTS (SELECT 1 FROM {self.source(0)} e WHERE e.K = {x}.K AND {self.condition('e')})",
            f"NOT EXISTS (SELECT * FROM {self.source(0)} e WHERE e.ID = {x}.ID AND e.V > 1)",
            f"EXISTS (SELECT COUNT(*) FROM {self.source(0)} e WHERE e.K = {x}.K)",
            f"{x}.K IN (SELECT K FROM {self.source(0)} e WHERE {self.condition('e')})",
            f"{x}.V >= (SELECT AVG(e.V) FROM {self.source(0)} e WHERE e.K = {x}.K AND e.ID > 1)",
            f"{x}.ID IN (SELECT MAX(ID) FROM {self.source(0)} GROUP BY K)",
            f"(SELECT COUNT(*) FROM {self.source(0)} e WHERE e.CODE = {x}.CODE) > 1", *self.answered(x)]) for _ in range(self.rng.randint(0, most))]
        return " WHERE " + " AND ".join(out) if out else ""

    def answered(self, x):
        """Subqueries that can be answered first, NOT IN, a table inside and outside."""
        rng, any_of = self.rng, self.rng.choice
        inner = f"FROM {self.source(0)} e WHERE {self.condition('e')}"
        return [
            f"{x}.{any_of(['K', 'ID', 'CODE'])} NOT IN (SELECT {any_of(['K', 'ID', 'CODE'])} {inner if rng.random() < 0.6 else 'FROM ' + self.source(0)})",
            f"{x}.K IN (SELECT K {inner} {any_of(['UNION', 'UNION ALL', 'EXCEPT', 'INTERSECT'])} SELECT {any_of(['ID', 'K'])} FROM {self.source(0)})",
            f"{x}.ID IN (SELECT K FROM {self.source(0)} e ORDER BY {ALL} LIMIT {rng.randint(1, 4)})",
            f"{x}.K IN (SELECT K {inner} GROUP BY K HAVING COUNT(*) > 1)", f"{x}.K = (SELECT K {inner} ORDER BY {ALL} LIMIT 1)",
            f"{x}.K {any_of(['=', '>=', '<'])} (SELECT MAX(K) {inner})", f"{x}.K = (SELECT K {inner})",
            f"{x}.AT {any_of(['>=', '<', '='])} (SELECT {any_of(['MAX(AT)', 'MIN(AT)', 'substr(MIN(AT), 1, 10)'])} {inner})",
            f"({x}.K IN (SELECT K {inner}) OR {self.condition(x)})", f"NOT {x}.K IN (SELECT ID {inner})",
            f"{x}.NAME = (SELECT NAME FROM {self.source(0)} e WHERE e.K = {x}.K AND e.ID > 3)",
            f"{x}.K IN (SELECT a.K FROM {self.source(0)} a JOIN {self.source(0)} b ON a.K = b.ID WHERE {self.condition('b')})",
            *([f"{x}.K >= (SELECT pk FROM p)", f"{x}.AT >= (SELECT pd FROM p)", f"{x}.NAME = (SELECT pn FROM p)", f"{x}.K IN (SELECT pk FROM p)"]
              if self.fixed else [])]

    def source(self, depth):
        if depth > 0 and self.rng.random() < 0.6:
            return f"(({self.select(depth - 1)}))" if self.rng.random() < 0.1 else f"({self.select(depth - 1)})"
        name = self.rng.choice(["R0", "R1", "R2"] + [n for n, _x in self.ctes if n != "p"] * 2)
        return f"(SELECT * FROM ({name}))" if self.rng.random() < 0.05 else name

    def join(self, depth):
        kinds = ["JOIN", "JOIN", "LEFT JOIN", "LEFT JOIN", ","] + (["RIGHT JOIN"] if RIGHT else [])
        kind = self.rng.choice(kinds)
        on = f"a.{self.rng.choice(['ID', 'K'])} = b.{self.rng.choice(['ID', 'K'])}"
        if self.rng.random() < 0.3:
            on += f" AND {self.condition(self.rng.choice('ab'))}"
        where = self.where(self.rng.choice("ab"))
        if self.fixed and self.rng.random() < 0.3:
            values = self.rng.choice([", p", " CROSS JOIN p", " JOIN p ON b.K = p.pk", " LEFT JOIN p ON a.K = p.pk"])
            more = self.rng.choice(["a.K >= p.pk", "b.AT >= p.pd", "(p.pn = a.NAME OR p.pn IS NULL)"])
            return f"{self.source(depth)} a JOIN {self.source(depth)} b ON {on}{values}{where}{' AND' if where else ' WHERE'} {more}"
        if self.rng.random() < 0.2:
            return self.bracketed(depth, on)
        if kind == ",":
            return f"{self.source(depth)} a, {self.source(depth)} b WHERE {on}{where.replace(' WHERE ', ' AND ', 1)}"
        return f"{self.source(depth)} a {kind} {self.source(depth)} b ON {on}{where}"

    def bracketed(self, depth, on):
        """A join in parentheses (b and c)."""
        rng = self.rng
        inner = (f"({self.source(0)} b {rng.choice(['JOIN', 'LEFT JOIN', 'JOIN'] + (['RIGHT JOIN'] if RIGHT else []))} {self.source(0)} c "
                 f"ON b.{rng.choice(['ID', 'K'])} = c.{rng.choice(['ID', 'K'])}"
                 + (f" AND {self.condition(rng.choice('bc'))}" if rng.random() < 0.3 else "") + ")")
        more = self.where(rng.choice("abc"))
        if rng.random() < 0.2:
            return f"{inner}, {self.source(depth)} a WHERE {on}{more.replace(' WHERE ', ' AND ', 1)}"
        extra = f" AND {self.condition(rng.choice('abc'))}" if rng.random() < 0.4 else ""
        return f"{self.source(depth)} a {rng.choice(['JOIN', 'LEFT JOIN', 'LEFT JOIN'])} {inner} ON {on}{extra}{more}"

    def one(self, depth):
        rng = self.rng
        kind = rng.randint(0, 11)
        if kind == 0:
            return f"SELECT a.ID, b.K, a.NAME, b.CODE, a.V, b.AT FROM {self.join(depth)}"
        rows = f"FROM {self.source(depth)} a{self.where('a')}"
        return [
            f"SELECT {ALL} {rows}", f"SELECT {rng.choice(['a.ID, K, NAME, a.CODE, V, AT', 'DISTINCT ' + ALL])} {rows}",
            f"SELECT K AS ID, a.ID AS K, CODE AS NAME, NAME CODE, V * 1 AS V, substr(AT, 1, 10) AS AT {rows}",
            f"SELECT ID, K, NAME, MAX(CODE) AS CODE, SUM(V) AS V, substr(AT, 1, 10) AS AT {rows} GROUP BY ID, 2, NAME, substr(AT, 1, 10)",
            f"SELECT ID, K, NAME, MAX(CODE) AS CODE, SUM(V) AS V, MIN(AT) AS AT {rows} GROUP BY ID, 2, NAME",
            f"SELECT MAX(ID) AS ID, COUNT(*) AS K, 'a' AS NAME, MIN(CODE) AS CODE, 1.5 AS V, MAX(AT) AS AT {rows}",
            f"SELECT ID, K, NAME, CODE, ROW_NUMBER() OVER (PARTITION BY {rng.choice(['K', 'K', 'NAME, K', 'ID', 'a.K, substr(AT, 1, 10)', 'COALESCE(K, 3)'])} "
            f"ORDER BY {ALL}) AS V, AT {rows}",
            f"SELECT ID, K, NAME, CODE, {rng.choice(['COUNT(*) OVER w', 'COUNT(*) OVER (w ORDER BY ID)', 'COUNT(*) OVER w + COUNT(*) OVER (PARTITION BY K)'])}"
            f" AS V, AT {rows} WINDOW w AS (PARTITION BY {rng.choice(['K', 'K, ID', 'NAME'])})",
            f"SELECT ID, COALESCE(K, {rng.randint(0, 7)}) AS K, COALESCE(NAME, 'a') AS NAME, CODE, V, substr(AT, 1, {rng.choice([4, 7, 10, 13])}) AS AT {rows}",
            f"SELECT ID, 2 AS K, '{rng.choice('ab')}' AS NAME, CODE, NULL AS V, AT {rows}", f"SELECT ID, NAME AS K, K AS NAME, CODE, V, AT {rows}",
        ][kind - 1]

    def select(self, depth):
        x = self.rng.random()
        if x < 0.25:
            return f"{self.one(depth)} {self.rng.choice(['UNION ALL', 'UNION ALL', 'UNION', 'INTERSECT', 'EXCEPT'])} {self.one(depth)}"
        if x < 0.35:
            return f"SELECT * FROM ({self.one(depth)}) ORDER BY {ALL} LIMIT {self.rng.randint(1, 6)}"
        if x < 0.55:
            return f"SELECT * FROM {self.source(depth)} a{self.where('a')}"
        return self.one(depth)


def test_the_plan_never_changes_the_result_of_nested_sql(monkeypatch):
    monkeypatch.setattr(analysis_plan, "CHUNK", 2)
    rng = random.Random(20261222)
    done = {"conditions": 0, "keys": 0, "or": 0, "fewer": 0, "wrong": 0}
    cases = 400
    for n in range(cases):
        fake, tables = _tables(rng, 40)
        case = _Nested(rng)
        try:
            plain = run(fake, tables, case.sql, case.values, plan=False)
        except AnalysisError:
            done["wrong"] += 1  # (a name of two columns …)
            continue
        fake.asked.clear()
        planned = run(fake, tables, case.sql, case.values)
        assert planned[0] == plain[0], (n, case.sql, case.values, planned[1])
        for name, (count, note) in planned[1].items():
            done["conditions"] += "条件" in note
            done["keys"] += "結合キー " in note
            done["fewer"] += count < plain[1][name][0]
        done["or"] += any(") OR (" in form.get("where", "") for _u, form in fake.asked)
    assert done["wrong"] < cases / 10 and done["conditions"] > cases / 4 and done["fewer"] > cases / 4
    assert done["keys"] > cases / 20 and done["or"] > cases / 40


def test_nor_in_the_shapes_where_fewer_rows_would_change_the_answer(monkeypatch):
    monkeypatch.setattr(analysis_plan, "CHUNK", 4)
    rng = random.Random(7)
    empty = []
    for sql in TRICKY:
        if not RIGHT and ("RIGHT JOIN" in sql or "FULL JOIN" in sql):
            continue
        rows = 0
        for n in range(40):
            if n >= 8 and rows:
                break
            fake, tables = _tables(rng)
            values = {"p": "3"} if ":p" in sql else {}
            plain = run(fake, tables, sql, values, plan=False)
            planned = run(fake, tables, sql, values)
            assert planned[0] == plain[0], (n, sql, planned[1])
            rows += len(plain[0])
        if not rows:
            empty.append(sql)
    # Tested where the answer has rows.
    assert empty == []


def test_a_broken_sql_never_breaks_the_plan():
    rng = random.Random(5)
    words = ("SELECT FROM WHERE ( ) , . * AND OR NOT IN EXISTS UNION ALL LIMIT AS WITH ON LEFT JOIN USING GROUP BY 1 'a' :p K ID R0 R1 w NULL = < || "
             "date substr OVER").split()
    planned = 0
    for _ in range(3000):
        toks = [v for _k, v in analysis_plan.tokens(rng.choice(TRICKY) if rng.random() < 0.5 else _Nested(rng).sql)]
        for _change in range(rng.randint(1, 3)):
            i, j, how = rng.randrange(len(toks)), rng.randrange(len(toks)), rng.randint(0, 3)
            if how == 0 and len(toks) > 1:
                del toks[i]
            elif how == 1:
                toks.insert(i, rng.choice(words))
            elif how == 2:
                toks[i] = rng.choice(words)
            else:
                toks[i], toks[j] = toks[j], toks[i]
        planned += plan_of(" ".join(toks), {"p": "3"}, KNOWN) is not None
    assert planned > 1000
    # Too deep to read: no plan (SQLite says what is wrong with it).
    assert plan_of("SELECT * FROM " + "(SELECT * FROM " * 3000 + "R0" + ")" * 3000 + " WHERE ID = 1", {}, KNOWN) is None
