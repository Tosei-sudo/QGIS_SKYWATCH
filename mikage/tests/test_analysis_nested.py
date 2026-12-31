"""
「データ分析」 の読み込みの計画 of subqueries in subqueries (core/analysis_tree.py,
core/analysis_plan.py): in any shape the answer is the one of reading everything,
and the rows read are those it needs. The same scenes as mikage-analysis'
tests/unit/plan-nested.test.ts.
"""
from datetime import datetime, timedelta, timezone

import pytest

from mikage.core import analysis_cache
from mikage.core.analysis import Table
from mikage.core.analysis_plan import describe, prepare_reads
from mikage.core.esri import EsriClient
from mikage.tests.fake_esri import FakeLayer
from mikage.tests.test_analysis_plan import D, S, T, OracleEsri, run

URL = "https://example.com/arcgis/rest/services/Nested/FeatureServer/"
NAMES = ["OPT1", "OPT2", "SAR1", "SAR2"]


def _day(n):
    return int((datetime(2026, 1, 1, 3, tzinfo=timezone.utc) + timedelta(days=n)).timestamp() * 1000)


@pytest.fixture(scope="module")
def world():
    """600 records (3 on each image, every half day), 200 images (every 1.5 days, 4 satellites in turn), 800 AI results (4 on each), 4 satellites."""
    fake = OracleEsri()

    def add(i, fields, rows):
        layer = fake.add_layer(URL + str(i), FakeLayer(fields, max_record_count=60))
        for row in rows:
            layer.add(row)

    add(0, {"OBS_ID": S, "KIND": S, "IMAGE_ID": S, "MEMBER_ID": S, "AT": T},
        [{"OBS_ID": f"O{n}", "KIND": ["船舶", "航空機", "車両"][n % 3], "IMAGE_ID": None if n % 100 == 99 else f"I{n // 3}",
          "MEMBER_ID": f"M{n % 40}", "AT": _day(n / 2)} for n in range(600)])
    add(1, {"IMG_ID": S, "SAT": S, "ACQ": T, "CLOUD": D},
        [{"IMG_ID": f"I{n}", "SAT": NAMES[n % 4], "ACQ": _day(n * 1.5), "CLOUD": n % 100} for n in range(200)])
    add(2, {"IMAGE_ID": S, "MODEL": S, "SCORE": D},
        [{"IMAGE_ID": f"I{n // 4}", "MODEL": f"m{n % 3}", "SCORE": (n % 100) / 100} for n in range(800)])
    add(3, {"SAT_NAME": S, "SYSTEM": S}, [{"SAT_NAME": n, "SYSTEM": n[:3]} for n in NAMES])
    return fake, [Table(n, n, "esri", "", URL + str(i)) for i, n in enumerate(["OBS", "IMG", "AI", "SATS"])]


class _Read:
    """A SQL read by its plan (the answer is checked against reading everything)."""

    def __init__(self, world, sql, values=None):
        fake, tables = world
        analysis_cache.clear()
        plain = run(fake, tables, sql, values, plan=False)[0]
        self.text = _text(world, sql, values)
        analysis_cache.clear()
        fake.asked.clear()
        answer, reads = run(fake, tables, sql, values)
        assert answer == plain, sql
        self.answer = len(answer)
        self.rows = {name: n for name, (n, _note) in reads.items()}
        self.notes = {name: note for name, (_n, note) in reads.items()}
        self.where = [form.get("where") for url, form in fake.asked if url.endswith("/query") and form.get("returnCountOnly") != "true"]


def _text(world, sql, values=None):
    fake, tables = world
    return describe(prepare_reads(EsriClient(fake), [(t, None) for t in tables], sql, values or {}, {}, False), {})


@pytest.fixture
def read(world):
    yield lambda sql, values=None: _Read(world, sql, values)
    analysis_cache.clear()


@pytest.fixture
def rows(read):
    def rows_of(sql, values=None):
        got = read(sql, values)
        assert got.answer, sql
        return got.rows
    return rows_of


def test_a_subquery_in_a_subquery_extra_brackets_and_a_join_in_brackets_are_read_through(rows):
    recent = "WHERE KIND = '船舶' AND AT >= '2026-10-20'"
    assert rows(f"SELECT * FROM (SELECT * FROM (SELECT * FROM OBS) a) b {recent}") == {"OBS": 6}
    assert rows(f"SELECT * FROM ((SELECT * FROM OBS)) b {recent}") == {"OBS": 6}
    assert rows("WITH a AS (WITH b AS (SELECT * FROM OBS) SELECT * FROM b WHERE KIND = '船舶') SELECT * FROM a WHERE AT >= '2026-10-20'") == {"OBS": 6}
    joined = {"OBS": 8, "IMG": 3}
    assert rows("SELECT * FROM (OBS o JOIN IMG i ON i.IMG_ID = o.IMAGE_ID) WHERE o.AT >= '2026-10-25'") == joined
    assert rows("SELECT * FROM (SELECT * FROM OBS JOIN IMG ON IMG_ID = IMAGE_ID) x WHERE AT >= '2026-10-25'") == joined
    assert rows("SELECT OBS_ID, x.SAT FROM (OBS o JOIN IMG i ON i.IMG_ID = o.IMAGE_ID) x WHERE AT >= '2026-10-25'") == joined
    # On the right of a LEFT JOIN: the tables inside narrow each other, not the left one.
    assert rows("SELECT i.IMG_ID, a.SCORE FROM IMG i LEFT JOIN (AI a JOIN OBS o ON o.IMAGE_ID = a.IMAGE_ID) "
                "ON a.IMAGE_ID = i.IMG_ID AND a.SCORE > 0.98 WHERE i.ACQ >= '2026-10-01'") == {"IMG": 18, "AI": 1, "OBS": 2}


def test_the_same_table_inside_and_outside_is_read_once_for_each_use(read, rows):
    r = read("SELECT * FROM OBS WHERE MEMBER_ID IN (SELECT MEMBER_ID FROM OBS WHERE IMAGE_ID = 'I190')")
    assert (r.answer, r.rows) == (45, {"OBS": 45})
    assert r.where == ["(IMAGE_ID = 'I190')", "MEMBER_ID IN ('M10', 'M11', 'M12')"]
    assert r.notes["OBS"].startswith("サーバーで絞り込み: 2 回に分けて（条件／結合キー 3 件）")
    assert "使い方ごとに、2 回に分けて読み込み（1 つの表に統合）" in r.text
    assert "結合キー: 先に読み込む この表 の MEMBER_ID の値で MEMBER_ID を絞り込み" in r.text
    # Each use of a WITH has its own conditions and keys.
    assert rows("WITH w AS (SELECT * FROM OBS) SELECT x.OBS_ID, y.OBS_ID FROM w x JOIN w y ON y.IMAGE_ID = x.IMAGE_ID "
                "WHERE x.OBS_ID IN ('O3', 'O30')") == {"OBS": 6}
    assert rows("WITH w AS (SELECT * FROM IMG) SELECT o.OBS_ID, a.SAT, b.SAT FROM OBS o JOIN w a ON a.IMG_ID = o.IMAGE_ID "
                "LEFT JOIN w b ON b.IMG_ID = o.MEMBER_ID WHERE o.AT >= '2026-10-25'") == {"OBS": 8, "IMG": 3}
    # A use without either: every row, once.
    assert rows("SELECT (SELECT COUNT(*) FROM OBS), o.OBS_ID FROM OBS o WHERE o.OBS_ID = 'O1'") == {"OBS": 600}


def test_the_latest_one_of_each_group_reads_the_groups_only(read, rows):
    latest = "SELECT o.*, ROW_NUMBER() OVER (PARTITION BY MEMBER_ID ORDER BY AT DESC) AS rn FROM (SELECT * FROM OBS) o"
    assert rows(f"SELECT * FROM ({latest}) WHERE rn = 1 AND MEMBER_ID = 'M7'") == {"OBS": 15}
    # A column that is not of the groups: not sent (the latest one would be another).
    r = read(f"SELECT * FROM ({latest}) WHERE rn = 1 AND KIND = '船舶'")
    assert r.answer and r.rows == {"OBS": 600}
    assert "窓関数（OVER）のある WITH・副問い合わせの外の条件（PARTITION BY の列の条件か、中の WHERE に書くと送信可能）" in r.text
    assert rows("SELECT * FROM (SELECT OBS_ID, MEMBER_ID, COUNT(*) OVER w AS n, SUM(1) OVER (w ORDER BY AT) AS m FROM OBS "
                "WINDOW w AS (PARTITION BY MEMBER_ID)) WHERE MEMBER_ID = 'M7'") == {"OBS": 15}
    assert rows("SELECT o.* FROM OBS o JOIN (SELECT MEMBER_ID, MAX(AT) AS m FROM OBS GROUP BY MEMBER_ID) x "
                "ON x.MEMBER_ID = o.MEMBER_ID AND x.m = o.AT WHERE o.MEMBER_ID = 'M7'") == {"OBS": 15}
    assert rows("SELECT * FROM OBS o WHERE o.MEMBER_ID = 'M7' AND o.AT = (SELECT MAX(AT) FROM OBS p WHERE p.MEMBER_ID = o.MEMBER_ID)") == {"OBS": 15}


def test_the_answer_of_a_subquery_that_stands_alone_is_worked_out_first(read, rows):
    newest = "SELECT IMG_ID FROM IMG WHERE SAT = 'SAR1' ORDER BY ACQ DESC LIMIT"
    r = read(f"SELECT * FROM OBS WHERE IMAGE_ID IN ({newest} 2)")
    assert (r.answer, r.rows) == (6, {"IMG": 50, "OBS": 6})
    assert r.where[0] == "(SAT = 'SAR1')" and sorted(r.where[1][len("IMAGE_ID IN ("):-1].split(", ")) == ["'I194'", "'I198'"]
    assert f"結合キー: 先に求める 副問い合わせ {newest} 2 の結果の値で IMAGE_ID を絞り込み" in r.text
    r = read(f"SELECT * FROM OBS WHERE IMAGE_ID = ({newest} 1)")
    assert (r.answer, r.where) == (3, ["(SAT = 'SAR1')", "(IMAGE_ID = 'I198')"])
    assert f"先に結果を求めて送る条件: IMAGE_ID = ({newest} 1)（副問い合わせの表の読み込み後に、その値で絞り込み）" in r.text
    r = read("SELECT * FROM OBS WHERE AT >= (SELECT MAX(ACQ) FROM IMG WHERE SAT = 'SAR1')")
    assert (r.answer, r.where[1]) == (6, "(AT >= TIMESTAMP '2026-10-24 00:00:00')")
    # A UNION, a count of a group, the images chosen by a table joined to theirs.
    assert rows("SELECT * FROM OBS WHERE IMAGE_ID IN (SELECT IMG_ID FROM IMG WHERE ACQ >= '2026-10-25' "
                "UNION SELECT IMAGE_ID FROM AI WHERE SCORE > 0.98)") == {"AI": 8, "IMG": 2, "OBS": 25}
    assert rows("SELECT * FROM OBS JOIN (SELECT IMAGE_ID AS G FROM AI WHERE SCORE > 0.9 GROUP BY IMAGE_ID HAVING COUNT(*) >= 4) x "
                "ON x.G = IMAGE_ID") == {"AI": 72, "OBS": 46}
    assert rows("WITH x AS (SELECT i.IMG_ID, a.SCORE FROM IMG i JOIN AI a ON a.IMAGE_ID = i.IMG_ID WHERE i.SAT = 'SAR1' AND a.SCORE > 0.98) "
                "SELECT o.* FROM OBS o JOIN x ON x.IMG_ID = o.IMAGE_ID") == {"AI": 8, "IMG": 2, "OBS": 6}
    # In an OR too.
    r = read("SELECT * FROM OBS WHERE OBS_ID = 'O1' OR IMAGE_ID IN (SELECT IMG_ID FROM IMG WHERE ACQ >= '2026-10-25')")
    assert (r.answer, r.rows) == (6, {"IMG": 2, "OBS": 6})


@pytest.mark.parametrize("sql", [
    "SELECT * FROM OBS o WHERE AT > (SELECT MAX(ACQ) FROM IMG WHERE IMG_ID = o.IMAGE_ID)",
    "SELECT * FROM OBS WHERE IMAGE_ID = (SELECT IMG_ID FROM IMG ORDER BY RANDOM() LIMIT 1)",
    "SELECT * FROM OBS WHERE AT > (SELECT MAX(date('now', '-9 years')) FROM IMG)",
    "SELECT * FROM OBS WHERE IMAGE_ID = (SELECT i.IMG_ID FROM IMG i JOIN AI a ON a.IMAGE_ID = i.IMG_ID ORDER BY i.SAT LIMIT 1)"])
def test_a_subquery_of_the_outer_row_of_the_moment_or_of_the_order_is_not_answered_first(world, read, sql):
    text = _text(world, sql)
    assert "1. " in text and "先に求め" not in text and "先に答えを求め" not in text
    if "RANDOM" not in sql:
        assert read(sql).rows["OBS"] > 590


def test_a_condition_on_one_side_of_a_join_holds_for_the_column_it_is_joined_to(rows):
    assert rows("SELECT * FROM OBS o JOIN IMG i ON i.IMG_ID = o.IMAGE_ID WHERE o.IMAGE_ID IN ('I2', 'I6')") == {"IMG": 2, "OBS": 6}
    assert rows("SELECT * FROM (SELECT o.IMAGE_ID, i.SAT, COUNT(*) AS n FROM OBS o JOIN (SELECT * FROM IMG WHERE CLOUD < 50) i "
                "ON i.IMG_ID = o.IMAGE_ID GROUP BY o.IMAGE_ID, i.SAT) WHERE IMAGE_ID IN ('I2', 'I66')") == {"IMG": 1, "OBS": 5}
    # Three tables: every key that can be used, together.
    assert rows("SELECT * FROM (SELECT x.*, s.SYSTEM FROM (SELECT o.*, i.SAT FROM OBS o JOIN IMG i ON i.IMG_ID = o.IMAGE_ID) x "
                "JOIN SATS s ON s.SAT_NAME = x.SAT) y WHERE y.SYSTEM = 'SAR' AND y.AT >= '2026-10-01'") == {"SATS": 2, "OBS": 56, "IMG": 10}
    assert rows("SELECT * FROM OBS WHERE IMAGE_ID IN (SELECT IMAGE_ID FROM AI WHERE MODEL = 'm1' AND IMAGE_ID IN (SELECT IMG_ID FROM IMG "
                "WHERE SAT IN (SELECT SAT_NAME FROM SATS WHERE SYSTEM = 'SAR') AND ACQ >= '2026-10-01'))") == {
        "SATS": 2, "IMG": 10, "AI": 13, "OBS": 29}


def test_a_table_of_values_a_month_a_default_for_null_and_not_in(read, rows):
    p = "WITH p AS (SELECT :d AS d, 'SAR1' AS s)"
    assert rows(f"{p} SELECT * FROM OBS, p WHERE AT >= p.d", {"d": "2026-10-25"}) == {"OBS": 8}
    assert rows(f"{p} SELECT * FROM (SELECT * FROM OBS) WHERE AT >= (SELECT d FROM p)", {"d": "2026-10-25"}) == {"OBS": 8}
    assert rows(f"{p}, q AS (SELECT * FROM IMG JOIN p ON SAT = p.s) SELECT o.* FROM OBS o JOIN q ON q.IMG_ID = o.IMAGE_ID AND o.AT >= q.d",
                {"d": "2026-10-23"}) == {"OBS": 12, "IMG": 50}
    assert rows("SELECT * FROM (SELECT OBS_ID, substr(AT, 1, 7) AS M FROM OBS) WHERE M = '2026-10'") == {"OBS": 56}
    assert rows("SELECT * FROM (SELECT OBS_ID, COALESCE(KIND, '不明') AS KIND, AT FROM (SELECT * FROM OBS)) "
                "WHERE KIND = '船舶' AND AT >= '2026-10-20'") == {"OBS": 6}
    # Inside a NOT IN: the rows of the values compared, and those of NULL (one, and no row stays).
    inside = "SELECT * FROM IMG WHERE ACQ >= '2026-10-01' AND IMG_ID NOT IN (SELECT IMAGE_ID FROM OBS"
    r = read(f"{inside} WHERE KIND = '船舶' AND IMAGE_ID IS NOT NULL)")
    assert r.rows == {"IMG": 18, "OBS": 18}
    assert r.where[1].startswith("(KIND = '船舶') AND (IMAGE_ID IS NOT NULL) AND IMAGE_ID IN ('I182', ")
    assert r.where[2:] == ["(KIND = '船舶') AND (IMAGE_ID IS NOT NULL) AND (IMAGE_ID IS NULL)"]
    assert read(f"{inside})").answer == 0
