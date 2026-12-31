"""
「データ分析」 の読み込みの計画 (tsudo, 2026-11-17: 「最適化が必要」, then
「第三段階以外実装して」): what of a query is done on the Esri server, so that
less comes to the PC.

The query still runs on the PC (core/analysis.py); the server only leaves out
rows and columns the query would leave out anyway. So the server may give
more than the query needs, never less: what it might read otherwise is not
sent, and what it refuses is no error (the table is read as before, with its
読み込み条件 only). The Esri tables are ArcSDE on Oracle (tsudo, 2026-11-17:
「SDEはオラクル上に対応していればいい」), and what is sent is written for it:
an empty text is NULL there, its LIKE minds the case, and its order of texts
may not be SQLite's.

Three steps: the SQL is read (`plan_of`: its tables, its conditions and its
join keys), the reading is planned (`prepare_reads`: the layers' fields, the
columns the SQL reads, what goes to the server, how many rows each table has
and the order), then the tables are read (`read_tables`). 「読み込み計画」
shows the second (`describe`).

1. 列: only the columns whose values the SQL takes (SQLite says which,
   compiling it on empty tables: `read_columns`), and the object id. A
   column only written (the SELECT * of a WITH) is NULL in the PC's table.
2. 条件: the WHERE and the ON of each join, split at their top-level ANDs. A
   part on the columns of one table goes to that table's Esri WHERE when the
   server keeps every row SQLite would: numbers (comparisons, IN, BETWEEN),
   IS [NOT] NULL, texts by = / IN / LIKE (not under a NOT: `UPPER(F) LIKE
   'X%'` when the pattern has letters, SQLite's LIKE ignoring the case of
   a–z) and dates (or their year, month, day …, `substr(F, 1, 7)`,
   `date(F)`) against 'YYYY-MM-DD…', 'YYYY-MM' or `date('now', …)` (a day
   more each side: the PC's text is local time, the server's an instant).
   Parts of values only are worked out first (`(:kind = '' OR KIND =
   :kind)`). Not sent: the order of texts (< >), text <> and NOT IN, ''
   (NULL on Oracle), other functions, arithmetic. What of an AND inside a
   part cannot go is left out (the rest keeps more rows). The right table of a LEFT JOIN gets a WHERE part only
   when the part is not true for its missing rows (all NULL), and the parts
   of its own ON. The conditions in and around a WITH, a subquery and a
   UNION go down to their tables too (core/analysis_tree.py, tsudo,
   2026-12-22).
3. 結合キー: a joined table is read only for the keys of a table read before
   it: `KEY IN (…)` (CHUNK values a request), or `KEY BETWEEN min AND max`
   when that takes fewer requests. Both ways along an inner join (or an
   `a.X = b.Y` of the WHERE), from the kept side to the other along a LEFT
   JOIN; `F IN (SELECT G …)` and `EXISTS (SELECT … WHERE G = F)` too. Only
   when it takes fewer requests than the table (or the table is over its
   limit). A subquery that uses no column from outside is answered as soon
   as its tables are read (`_Early`), for keys and values to compare with.
   First come the tables nothing else can narrow; when all wait for another,
   the one with the fewest rows for the keys known so far (`_pick`).
   A table used more than once is read for the conditions of its uses joined
   by OR, or once for each use (`Leg`), the rows put together by the object
   id: what takes fewer requests (tsudo, 2026-12-23).
4. Answers kept a few minutes: core/analysis_cache.py.

A column of names kept beside an ID (a request's チーム, core/name_links.py)
is read with the name the ID has now, which the server's row may not have:
what goes there asks for the IDs of the name too (`_or_ids`).

A statement not understood (main.T …) keeps all rows (only the columns are
left out). The page of 統合データ分析 (mikage-analysis)
has the same rules in src/sql/plan.ts: change both.
"""
from __future__ import annotations

import math
import re
import sqlite3
import time
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Callable, Iterable, Optional, Sequence

from . import analysis_cache, classification, name_links, sql
from .analysis import SHAPE, AnalysisError, Column, Database, Table, _reading_only, _sql_message, esri_columns, fold, parameters, read_esri
from .analysis_condition import NUMBER, columns_of, each, map_operands, operands, simplify, sql_quote, token_name, tokens, tree_sql
from .analysis_tree import WHY_PARSE, Key, Part, Plan, plan_of

#: Values in one `IN (…)` (Oracle takes up to 1,000).
CHUNK = 500
#: The most `IN` requests for a table whose size the server did not say.
UNKNOWN_CHUNKS = 10
#: The rows of one page when the layer says nothing (query_all's own).
PAGE = 2000

#: The most days of an IN on a date column (each is a range of its own).
DAYS = 40
#: How long the answer of a subquery is waited for (seconds; after that it is not used to narrow).
PATIENCE = 3.0

_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_PERIOD = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}).*)?)?", re.DOTALL)
#: The names SQLite gives a row's own number (a table without such a column).
_ROWID = {"rowid", "oid", "_rowid_"}
_ASCII_UPPER = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")

_NUMERIC_TYPES = {"esrifieldtypeoid", "esrifieldtypesmallinteger", "esrifieldtypeinteger", "esrifieldtypebiginteger",
                  "esrifieldtypesingle", "esrifieldtypedouble"}

# Why a table's conditions stay on the PC (「読み込み計画」; those of the SQL itself: analysis_tree.py).
WHY_TWICE = "SQL に同じ表が 2 回以上あり、条件のない（送信不可の）使い方を含む"
WHY_STRAY = "SQL の解析できない箇所でも、この表を使用"
WHY_ROWID = "rowid を参照（行を減らすと値が変わる）"
WHY_REFUSED = "サーバーが条件を拒否"
WHY_ALWAYS = "指定なし（すべての行で真）"
WHY_SMALL = "SQL に同じ表が 2 回以上あり、使い方ごとに分けて読み込んでも速くならない（行数が少ない）"
WHY_LATE = "副問い合わせの結果が、表の読み込み前に確定しない"
WHY_NOT = "NOT・<> の中の文字・日付の条件（Oracle で残る行が SQLite と異なる場合あり）"
WHY_NONE_SENT = "SQL の条件に、サーバーへ送信できるものなし（理由は下に表示）"
WHY_NONE = "SQL に、この表の行を絞り込む条件なし"


# ---- the columns the SQL reads -----------------------------------------------------------------

def used_columns(sql: str, schemas: dict[str, Sequence[Column]], values: Optional[dict[str, Any]] = None) -> Optional[dict[str, set[str]]]:
    """
    The columns (folded) the SQL reads of each table (folded name), as SQLite
    says compiling it on empty tables of `schemas`; None for SQL that cannot
    be read so (EXPLAIN …, a USING or NATURAL JOIN: SQLite's authorizer is
    not told of the columns they compare). An error of the SQL is raised
    (AnalysisError) before anything is read.
    """
    text = (sql or "").strip().rstrip(";").strip()
    toks = tokens(text)
    if not text or not toks or toks[0][1].upper() == "EXPLAIN":
        return None
    if ("kw", "USING") in toks or ("kw", "NATURAL") in toks:
        # SQLite does not say what a USING or a NATURAL JOIN compares (it would join on fewer columns).
        return None
    conn = sqlite3.connect(":memory:")
    try:
        for name, columns in schemas.items():
            spec = ", ".join('"' + c.name.replace('"', '""') + f'" {c.type}' for c in columns)
            if not spec:
                return None
            try:
                conn.execute(f'CREATE TABLE "{name.replace(chr(34), chr(34) * 2)}" ({spec})')
            except sqlite3.Error:
                return None
        found: dict[str, set[str]] = {fold(n): set() for n in schemas}
        read = getattr(sqlite3, "SQLITE_READ", 20)

        def authorizer(action: int, arg1: Any = None, arg2: Any = None, *rest) -> int:
            if action == read and isinstance(arg1, str) and isinstance(arg2, str) and arg2:
                found.setdefault(fold(arg1), set()).add(fold(arg2))
            return _reading_only(action, arg1, arg2, *rest)

        conn.set_authorizer(authorizer)
        try:
            conn.execute("EXPLAIN " + text, {n: (values or {}).get(n) for n in parameters(text)})
        except (sqlite3.Error, ValueError, OverflowError) as error:
            raise AnalysisError(_sql_message(error)) from None
        return found
    finally:
        conn.close()


def read_columns(sql: str, schemas: dict[str, Sequence[Column]], values: Optional[dict[str, Any]] = None) -> Optional[dict[str, set[str]]]:
    """
    The columns (folded) whose values the SQL really takes from each table
    (folded name): by the steps SQLite makes of it on empty tables (EXPLAIN).
    A column written but not used outside (the SELECT * of a WITH) is not
    among them. None when the steps are not understood.
    """
    text = (sql or "").strip().rstrip(";").strip()
    toks = tokens(text)
    if not toks or toks[0][1].upper() == "EXPLAIN":
        return None
    # The same database as the one the SQL runs on: the same steps.
    db = Database()
    try:
        for name, columns in schemas.items():
            db.add(name, columns, [])
        roots = dict(db.conn.execute("SELECT rootpage, name FROM sqlite_master WHERE type = 'table'"))
        db.conn.set_authorizer(_reading_only)
        steps = db.conn.execute("EXPLAIN " + text, {n: (values or {}).get(n) for n in parameters(text)}).fetchall()
    except (AnalysisError, sqlite3.Error, ValueError, OverflowError):
        return None
    finally:
        db.close()
    opened: dict[int, str] = {}
    for _at, op, cursor, page, base, *_rest in steps:
        if op == "OpenRead":
            name = roots.get(page) if base == 0 else None
            if name is None or opened.get(cursor, name) != name:
                return None
            opened[cursor] = name
    found: dict[str, set[str]] = {fold(n): set() for n in schemas}
    for _at, op, cursor, index, *_rest in steps:
        name = opened.get(cursor)
        if name is None:
            continue
        if op.startswith("Column"):
            if not 0 <= index < len(schemas[name]):
                return None
            found[fold(name)].add(fold(schemas[name][index].name))
        elif op in ("RowData", "RowCell"):
            return None  # a whole row
    return found


# ---- Esri text of a part -----------------------------------------------------------------------

def _kind(field_type: str) -> Optional[str]:
    """"number", "text", "date" or None (GUIDs, shapes …: not compared on the server)."""
    t = (field_type or "").lower()
    if t in _NUMERIC_TYPES:
        return "number"
    if t == "esrifieldtypestring":
        return "text"
    if t == "esrifieldtypedate":
        return "date"
    return None


#: In place of its type, a 機密区分 column read by the names or made of the row (classification.row_says): the server holds other
#: texts, so nothing is compared there (`_kind` None).
_LEVEL = "mikageSecurityLevel"
#: The same of a column of names whose IDs' names are not known (name_links.shown: a list of them, or no answer).
_NAMES = "mikageNames"


def fields_of(info_fields: Sequence[dict], levels: Iterable[str] = (),
              shown: Optional[dict[str, Optional[name_links.Shown]]] = None) -> dict[str, tuple]:
    """
    Lower-case name → (name, type) of a layer's fields; `levels`: its 機密区分
    columns read by the names or made of the row, `shown`: its columns of
    names kept beside an ID ((name, type, Shown)).
    """
    out: dict[str, tuple] = {f["name"].lower(): (f["name"], str(f.get("type", ""))) for f in info_fields
                             if isinstance(f, dict) and isinstance(f.get("name"), str)}
    for name, names in (shown or {}).items():
        if name.lower() in out:
            out[name.lower()] = (*out[name.lower()], names) if names is not None else (name, _NAMES)
    return {**out, **{n.lower(): (n, _LEVEL) for n in levels}}


def _or_ids(text: str, shown: Optional[name_links.Shown], holds: Callable[[str], bool]) -> str:
    """A condition on a column of names, or the ID of a row whose name now holds."""
    ids = [sql_quote(i) for i, name in shown.names.items() if holds(name)] if shown is not None else []
    if not ids:
        return text
    return f"({text} OR " + (f"UPPER({shown.id}) IN ({', '.join(ids)}))" if len(ids) <= CHUNK else f"{shown.id} IS NOT NULL)")


def among(name: str, values: Sequence[str], shown: Optional[name_links.Shown] = None) -> str:
    """`F IN (…)` of values as Esri literals."""
    return _or_ids(f"{name} IN ({', '.join(values)})", shown, lambda n: sql_quote(n) in values)


def _day(text: str, days: int) -> Optional[str]:
    """`TIMESTAMP '…'` of the day of 'YYYY-MM-DD…' moved by `days`, at 00:00."""
    m = _DATE.match(text or "")
    if not m:
        return None
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3))) + timedelta(days=days)
    except (ValueError, OverflowError):
        return None
    return sql.day_start(d)


def period(text: str, size: int = 19) -> Optional[tuple[str, str, bool]]:
    """
    Of a text a date is compared with (a year, a month, a day …): its first
    and last day, and whether it is a year or a month shorter than what is
    compared (then every time in it is greater). `size`: how many characters
    of YYYY-MM-DD HH:MM:SS are compared.
    """
    m = _PERIOD.fullmatch(text or "")
    if not m:
        return None
    y, mo, d = m.groups()
    first = f"{y}-{mo or '01'}-{d or '01'}"
    if mo and size >= 7:
        last = f"{y}-{mo}-{d}" if d and size >= 10 else _month_end(int(y), int(mo))
    else:
        last = f"{y}-12-31"
    return first, last, not d and (7 if mo else 4) < size


def _month_end(year: int, month: int) -> str:
    try:
        last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
    except (ValueError, OverflowError):
        last = 31
    return f"{year:04d}-{month:02d}-{last:02d}"


def like_text(name: str, pattern: str, escape: Optional[str]) -> tuple[Optional[str], str]:
    """
    `F LIKE 'p'` as Oracle keeps every row SQLite does (SQLite ignoring the
    case of a–z): `UPPER(F) LIKE 'P'` when the pattern has letters.
    """
    if pattern == "":
        return None, "空文字（Oracle では NULL）"
    if escape is not None and (len(escape) != 1 or escape.upper() != escape.lower()):
        return None, "ESCAPE は記号 1 文字"
    if any(ord(ch) > 127 and ch.upper() != ch.lower() for ch in pattern):
        return None, "大文字・小文字のある英字以外の文字（全角英字など）を含むパターン"
    end = f" ESCAPE {sql_quote(escape)}" if escape is not None else ""
    if any("a" <= ch.lower() <= "z" for ch in pattern if ord(ch) < 128):
        return f"UPPER({name}) LIKE {sql_quote(pattern.translate(_ASCII_UPPER))}{end}", ""
    return f"{name} LIKE {sql_quote(pattern)}{end}", ""


def _like(pattern: str, escape: Optional[str]) -> re.Pattern:
    """What `F LIKE pattern` matches (at least)."""
    parts, chars = [], iter(pattern)
    for ch in chars:
        parts.append(re.escape(next(chars, "")) if ch == escape else ".*" if ch == "%" else "." if ch == "_" else re.escape(ch))
    return re.compile("".join(parts), re.IGNORECASE | re.DOTALL)


def esri_text(part: Part, fields: dict[str, tuple], values: Optional[dict[str, Any]] = None) -> tuple[Optional[str], str]:
    """
    The part as an Esri WHERE for Oracle (field names as the layer has them,
    `:name` as its value), and "" — or None and why, when the server might
    leave out a row SQLite keeps.
    """
    values = values or {}
    why: list[str] = []

    def no(reason: str) -> None:
        why.append(reason)
        return None

    def value(o: tuple) -> Optional[str]:
        if o[0] == "str":
            return o[1]
        if o[0] == "param":
            v = values.get(o[1])
            return None if v is None else str(v)
        return None

    def field_name(o: tuple) -> str:
        return fields[(o[1] if o[0] == "head" else o)[2].lower()][0]

    def is_column(o: tuple) -> bool:
        return o[0] in ("col", "head")

    def date_value(o: tuple) -> str:
        # (A time worked out may go on until the tables are read: a day more each side.)
        return (o[1] if o[0] == "now" else value(o)) or ""

    def number(o: tuple) -> Optional[str]:
        if o[0] == "col":
            return field_name(o)
        if o[0] == "num":
            return o[1]
        if o[0] in ("head", "now"):
            return no("日付でない列の計算")
        if o[0] == "late":
            return no(WHY_LATE)
        text = value(o)
        if text is None:
            return no("未入力の値" if o[0] == "param" else "数の書き方（1e3 など）")
        # A number column compares a text that is a number as that number (SQLite's affinity).
        return text if NUMBER.fullmatch(text) else no("数の列と数でない値の比較")

    def text_value(o: tuple) -> Optional[str]:
        if o[0] == "col":
            return field_name(o)
        if o[0] in ("head", "now"):
            return no("日付でない列の計算")
        if o[0] == "late":
            return no(WHY_LATE)
        text = value(o)
        if text is None:
            return no("未入力の値" if o[0] == "param" else "文字の列と数の比較")
        if text == "":
            return no("空文字（Oracle では NULL）")
        return sql_quote(text)

    def compared(p: tuple) -> Optional[str]:
        """A condition on a text column."""
        if p[0] == "cmp" and p[1] == "=":
            return tree_sql(p, text_value)
        if p[0] == "in" and p[1][0] == "col" and all(o[0] != "col" for o in p[2]):
            return tree_sql(p, text_value)
        if p[0] == "like" and p[1][0] == "col":
            pattern = value(p[2])
            escape = value(p[3]) if p[3] else None
            if pattern is None or (p[3] and escape is None):
                return no("LIKE のパターンが値でない（未入力・列）")
            text, reason = like_text(field_name(p[1]), pattern, escape)
            return text if text else no(reason)
        return no("文字の大小比較・<>（Oracle の並び順や NULL の扱いが SQLite と異なる場合あり）")

    def by_id(p: tuple, positive: bool, shown: name_links.Shown) -> Optional[str]:
        """A condition on a column of names kept beside an ID: the rows with the name, and those whose ID has it now."""
        if not positive or p[0] != "null" and p[-1] is True:
            return no(WHY_NOT)
        if p[0] == "null":
            if p[1][0] != "col":
                return no("列のない式")
            name = field_name(p[1])
            return f"({name} IS NOT NULL OR {shown.id} IS NOT NULL)" if p[2] else _or_ids(f"{name} IS NULL", shown, lambda n: not n)
        text = compared(p)
        if text is None:
            return None
        if p[0] == "like":
            pattern = _like(value(p[2]) or "", value(p[3]) if p[3] else None)
            return _or_ids(text, shown, lambda n: pattern.fullmatch(n) is not None)
        given = {value(o) for o in (p[2] if p[0] == "in" else p[2:4])}
        return _or_ids(text, shown, lambda n: n in given)

    def predicate(p: tuple, positive: bool) -> Optional[str]:
        columns = columns_of(p)
        if not columns:
            return no("列のない式")
        kinds = set()
        for c in columns:
            f = fields.get(c[2].lower())
            if f is None:
                return no(f"表にない列: {c[2]}")
            if not _FIELD.fullmatch(f[0]):
                return no(f"サーバーに送信できない列名: {f[0]}")
            if f[1] == _LEVEL:
                return no("機密区分の列（区分の名前に読み替えてから比較）")
            if f[1] == _NAMES:
                return no("ID から名前を取得する列（現在の名前に置き換えてから比較）")
            kinds.add(_kind(f[1]))
        if None in kinds:
            return no("数・文字・日付以外の列（GUID など）")
        if len(kinds) > 1:
            return no("型の違う列どうしの比較")
        kind = kinds.pop()
        shown = next((f[2] for f in (fields[c[2].lower()] for c in columns) if len(f) > 2), None)
        if shown is not None:
            return by_id(p, positive, shown) if len(columns) == 1 else no("ID から名前を取得する列と、他の列の比較")
        if p[0] == "null":
            return f"{field_name(p[1])} IS {'NOT ' if p[2] else ''}NULL" if p[1][0] == "col" else no("列のない式")
        if kind == "number":
            if p[0] == "like":
                return no("数の列の LIKE")
            return tree_sql(p, number)
        if not positive or p[-1] is True:
            return no(WHY_NOT)
        if kind == "text":
            return compared(p)
        # Dates: the PC's text is local time ('YYYY-MM-DD HH:MM:SS'), the server's an instant: a day more each side. A text of
        # a year or a month only: the first and the last day of it.
        def bounds(o: tuple, column: tuple) -> Optional[tuple[str, str, str]]:
            """(from, before, before for a <) of what the column is compared with."""
            if is_column(o):
                return None
            days = period(date_value(o), column[4] if column[0] == "head" else 19)
            low, high = (_day(days[0], -1), _day(days[1], 2)) if days else (None, None)
            return None if low is None or high is None else (low, high, (_day(days[0], 1) if days[2] else None) or high)

        def within(name: str, low: str, high: str) -> str:
            return f"({name} >= {low} AND {name} < {high})"

        if p[0] == "cmp":
            column, op, other = p[2], p[1], p[3]
            if not is_column(column):
                column, op, other = other, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op), column
            if other[0] == "late":
                return no(WHY_LATE)
            name, b = field_name(column), bounds(other, column)
            if b is None:
                return no("日付は 'YYYY-MM-DD…' の値との比較なら送信可能")
            if op in (">", ">="):
                return f"{name} >= {b[0]}"
            if op in ("<", "<="):
                return f"{name} < {b[2]}"
            if op == "=":
                return within(name, b[0], b[1])
            return no("日付の <>")
        if p[0] == "between" and is_column(p[1]):
            low, high = bounds(p[2], p[1]), bounds(p[3], p[1])
            if low is None or high is None:
                return no("日付は 'YYYY-MM-DD…' の値との比較なら送信可能")
            return within(field_name(p[1]), low[0], high[2])
        if p[0] == "in" and is_column(p[1]):
            if any(o[0] == "late" for o in p[2]):
                return no(WHY_LATE)
            found = [bounds(o, p[1]) for o in p[2]]
            if len(found) > DAYS or None in found:
                return no(f"日付の IN（'YYYY-MM-DD…' の値 {DAYS} 個まで送信可能）")
            texts = list(dict.fromkeys(within(field_name(p[1]), b[0], b[1]) for b in found))
            return texts[0] if len(texts) == 1 else "(" + " OR ".join(texts) + ")"
        if p[0] == "like" and is_column(p[1]) and not p[3]:
            # '2026-12%': within the month.
            m = re.match(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", re.split("[%_]", value(p[2]) or "")[0], re.ASCII)
            b = bounds(("str", m.group(0)), p[1]) if m else None
            return within(field_name(p[1]), b[0], b[1]) if b else no("日付の LIKE（'2026-12%' のように先頭が年・月・日のパターンなら送信可能）")
        return no("日付の LIKE")

    def walk(t: tuple, positive: bool) -> Optional[str]:
        if t[0] in ("or", "and"):
            items = [walk(x, positive) for x in t[1]]
            # Leaving out a part of an AND keeps more rows (of an OR under NOT too).
            if (t[0] == "and") == positive:
                items = [x for x in items if x]
                if not items:
                    return None
            elif None in items:
                return None
            return items[0] if len(items) == 1 else "(" + f" {t[0].upper()} ".join(items) + ")"
        if t[0] == "not":
            inner = walk(t[1], not positive)
            return None if inner is None else f"(NOT {inner})"
        return predicate(t, positive)

    tree = simplify(part.tree, values)
    if tree == 1:
        return None, WHY_ALWAYS
    if not isinstance(tree, tuple):
        return "1=0", ""  # no row is left
    text = walk(tree, True)
    return (text, "") if text else (None, "、".join(dict.fromkeys(why)) or "送信不可")


# ---- join keys ---------------------------------------------------------------------------------

def _column_kind(column: Column) -> Optional[str]:
    return "number" if column.type in ("INTEGER", "REAL") else "text" if column.type == "TEXT" else None


def key_values(columns: Sequence[Column], rows: Sequence[Sequence[Any]], name: str, kind: str) -> Optional[list[str]]:
    """
    The values of column `name` as Esri literals of `kind` (each once; NULL
    and '' left out: they join nothing on Oracle), or None when one cannot be
    written so that the server matches what SQLite matches (a float in a text
    column …).
    """
    at = next((i for i, c in enumerate(columns) if fold(c.name) == fold(name)), None)
    if at is None or _column_kind(columns[at]) != kind:
        return None
    return _literals((r[at] if at < len(r) else None for r in rows), kind)


def _literals(values: Iterable[Any], kind: str) -> Optional[list[str]]:
    """Values as Esri literals to compare a column of `kind` with (as `key_values` says)."""
    from .analysis import plain
    out: dict[str, None] = {}
    for x in values:
        v = plain(x)
        if v is None:
            continue
        if kind == "number":
            if isinstance(v, int):
                out[str(v)] = None
            elif isinstance(v, float):
                if v.is_integer() and abs(v) < 2 ** 53:
                    out[str(int(v))] = None
                else:
                    text = repr(v)
                    if not NUMBER.fullmatch(text):
                        return None
                    out[text] = None
            elif isinstance(v, str):
                # Kept as text by SQLite unless it is a number: text never equals a number.
                if NUMBER.fullmatch(v.strip()):
                    out[v.strip()] = None
                elif _maybe_number(v):
                    return None
            else:
                return None
        else:
            if isinstance(v, str):
                if v:
                    out[sql_quote(v)] = None
            elif isinstance(v, int):
                out[sql_quote(str(v))] = None
            else:
                return None
    return list(out)


def _maybe_number(text: str) -> bool:
    """Whether SQLite might take a text for a number (1e3, +5 …) that `_NUMBER` does not write."""
    try:
        float(text)
    except ValueError:
        return False
    return True


def worth(keys: int, count: Optional[int], page: int, limit: int) -> bool:
    """Whether reading by `keys` values takes fewer requests than reading the table (or the table is over its limit)."""
    chunks = math.ceil(keys / CHUNK)
    if count is None:
        return chunks <= UNKNOWN_CHUNKS
    if count > limit:
        return True
    return chunks < math.ceil(count / max(1, page))


# ---- planning the reading ----------------------------------------------------------------------

@dataclass
class Read:
    table: Table
    columns: list[Column]
    rows: list[list[Any]]
    #: What was done on the server (Japanese, "" for nothing).
    note: str = ""


@dataclass(eq=False)
class Leg:
    """
    One reading of a table. A table the SQL uses more than once may be read
    once for each use (the rows are put together as one table).
    """
    uses: list[str]
    #: The conditions of this one, with those of the table (TableRead.pushed).
    pushed: list[str] = field(default_factory=list)
    #: The conditions sent once a subquery is answered.
    late: list[Part] = field(default_factory=list)
    keys: list[Key] = field(default_factory=list)
    count: Optional[int] = None

    @property
    def linked(self) -> bool:
        return bool(self.keys or self.late)


@dataclass(eq=False)
class TableRead:
    """How one table is read (what 「読み込み計画」 shows)."""
    table: Table
    reader: Any = None
    #: Its uses in the SQL (Plan.tables).
    uses: list[str] = field(default_factory=list)
    info: Any = None
    #: Why its layer information could not be read.
    problem: str = ""
    fields: dict = field(default_factory=dict)
    #: All its columns (SHAPE among them when the SQL reads shapes).
    columns: list[Column] = field(default_factory=list)
    #: The columns (folded) the SQL reads; None for all.
    wanted: Optional[set[str]] = None
    #: The columns (folded) the SQL names without using their values: not read, NULL in the table.
    blank: set[str] = field(default_factory=set)
    pushed: list[str] = field(default_factory=list)
    kept: list[tuple[str, str]] = field(default_factory=list)
    #: Why every row is read ("" when a condition or a join key is sent).
    whole: str = ""
    count: Optional[int] = None
    #: How it is read (once, when one of its uses has neither a condition nor a key).
    legs: list[Leg] = field(default_factory=list)
    refused: bool = False

    @property
    def esri(self) -> bool:
        return self.reader is None


@dataclass
class Reading:
    sql: str
    plan: Optional[Plan]
    #: In the order they are likely read (project layers first).
    tables: list[TableRead]
    shape: bool
    values: dict[str, Any] = field(default_factory=dict)
    #: Whether the SQL compiled on empty tables (its columns known).
    compiled: bool = False


def _base(table: Table, condition: str) -> Optional[list[str]]:
    """The settings file's `where` and the 読み込み条件 (None when that cannot be sent: read_esri says why)."""
    from .esri import EsriError, own_condition
    base = [f"({table.where})"] if table.where and table.where.strip() else []
    if condition and condition.strip():
        try:
            base.append(own_condition(condition))
        except EsriError:
            return None
    return base


def _count(client: Any, table: Table, clauses: Sequence[str], token: Optional[str], stamp: Optional[float] = None,
           minutes: float = 0) -> Optional[int]:
    from .esri import EsriError
    from .util import is_number
    where = " AND ".join(clauses) or "1=1"
    known = analysis_cache.count(table.url, where, token, stamp, minutes)
    if known is not None:
        return known
    since = analysis_cache.mark(table.url)
    try:
        n = client.ask(f"{table.url}/query", {"where": where, "returnCountOnly": "true"}, token).get("count")
    except EsriError:
        return None
    if not is_number(n):
        return None
    analysis_cache.keep_count(table.url, where, token, stamp, int(n), minutes, since=since)
    return int(n)


def _narrowed(r: TableRead) -> bool:
    """Whether something narrows each reading of the table (a condition sent, now or later, or a join key)."""
    return all(x.linked or r.pushed or x.pushed for x in r.legs)


def _lates(tree: tuple) -> list[int]:
    """The subqueries (numbers of Plan.asks) whose answers a condition needs."""
    out: list[int] = []

    def see(p: tuple, _positive: bool) -> tuple:
        out.extend(o[1] for o in operands(p) if o[0] == "late")
        return p

    each(tree, see)
    return out


#: A condition that is never true.
_NEVER = ("cmp", "=", ("num", "0"), ("num", "1"))


def _settled(tree: tuple, answer: Callable[[int], Optional[list[Any]]]) -> tuple:
    """
    The condition with the answers of its subqueries in it (left as it is
    where there is none, or too many values). One compared with NULL is never
    true (taken for false).
    """
    from .analysis import plain

    def value(v: Any) -> Optional[tuple]:
        x = plain(v)
        if x is None:
            return None
        if isinstance(x, str):
            return ("str", x)
        text = repr(x) if isinstance(x, float) else str(x)
        return ("num" if NUMBER.fullmatch(text) else "numx", text)

    def one(p: tuple, _positive: bool) -> tuple:
        every = operands(p)
        late = [o for o in every if o[0] == "late"]
        if not late:
            return p
        if p[0] == "in" and len(p[2]) == 1 and p[2][0][0] == "late" and p[2][0][2] == "list":
            got = answer(p[2][0][1])
            items = None if got is None else list(dict.fromkeys(x for x in map(value, got) if x is not None))
            if items is None or len(items) > CHUNK:
                return p
            return ("in", p[1], items, p[3]) if items else ("not", _NEVER) if p[3] else _NEVER
        answers = {o: answer(o[1]) for o in late}
        if None in answers.values():
            return p
        nodes = {o: value(got[0] if got else None) for o, got in answers.items()}
        if None in nodes.values():
            return _NEVER if p[0] in ("cmp", "like") else p
        return map_operands(p, lambda o: nodes.get(o, o) if o[0] == "late" else o)

    return each(tree, one)


def _either(sent: Sequence[Sequence[str]]) -> list[str]:
    """The conditions of rows that one use or another wants: those of every use, then what is left of each by OR (nothing left of one: only the first)."""
    common = [x for x in dict.fromkeys(sent[0]) if all(x in one for one in sent)]
    rest = [[x for x in one if x not in common] for one in sent]
    if not all(rest):
        return common
    texts = dict.fromkeys(" AND ".join(f"({x})" if len(one) > 1 else x for x in one) for one in rest)
    return [*common, " OR ".join(f"({x})" for x in texts)]


@dataclass
class _Use:
    """What one use of a table wants: the conditions sent (Esri text → the part), those sent later and the join keys."""
    name: str
    sent: dict[str, Part] = field(default_factory=dict)
    late: list[Part] = field(default_factory=list)
    keys: list[Key] = field(default_factory=list)

    def leg(self) -> Leg:
        return Leg([self.name], list(self.sent), self.late, self.keys)


def _use(plan: Plan, r: TableRead, name: str, values: dict[str, Any], usable: set[int], keep: Callable[[Part, str], None]) -> _Use:
    use = _Use(name)
    for p in sorted(plan.parts.get(name, []), key=lambda x: x.derived):
        asked = _lates(p.tree)
        if any(i not in usable for i in asked):
            keep(p, WHY_PARSE)
        elif asked:
            # With an answer made up: can it be sent once there is one?
            tried = [esri_text(replace(p, tree=_settled(p.tree, lambda _i, v=v: [v])), r.fields, values) for v in ("1", "2026-01-01")]
            why = "" if any(text for text, _why in tried) else WHY_LATE
            if why:
                keep(p, why)
            else:
                use.late.append(p)
        else:
            text, why = esri_text(p, r.fields, values)
            if text:
                use.sent.setdefault(text, p)
            else:
                keep(p, why)
    for k in plan.keys:
        f = r.fields.get(k.target_column.lower()) if k.target == name and (k.source or k.ask is not None) else None
        if f and _FIELD.fullmatch(f[0]) and _kind(f[1]) in ("number", "text"):
            use.keys.append(k)
    return use


def _send(plan: Plan, r: TableRead, rowid: bool, values: dict[str, Any], usable: set[int]) -> None:
    """
    What the uses of the table want: the conditions sent (`pushed`), how it
    is read (`legs`) and what stays (`kept`). `usable`: the subqueries that
    can be answered first.
    """
    def keep(p: Part, why: str) -> None:
        if not p.derived:
            r.kept.append((p.text, why))

    if rowid or r.table.name in plan.stray:
        r.whole = WHY_ROWID if rowid else WHY_STRAY
        for a in r.uses:
            for p in plan.parts.get(a, []):
                keep(p, r.whole)
        return
    uses = [_use(plan, r, a, values, usable, keep) for a in r.uses if a not in plan.dead]
    if not uses:
        r.pushed += ["1=0"] if r.uses else []  # no row is wanted
        return
    linked = [u for u in uses if u.keys or u.late]
    others = [u for u in uses if u not in linked]
    if len(uses) == 1:
        r.pushed += uses[0].sent
        r.legs = [replace(uses[0].leg(), uses=r.uses, pushed=[])]
    elif linked and all(u.sent for u in others) and any(c.oid for c in r.columns):
        # Each use with a key by itself, those with conditions only together.
        r.legs = ([Leg([u.name for u in others], _either([list(u.sent) for u in others]))] if others else []) + [u.leg() for u in linked]
    else:
        texts = _either([list(u.sent) for u in uses])
        r.pushed += texts
        if all(any(x in u.sent for u in uses) for x in texts):
            for u in uses:
                for text, p in u.sent.items():
                    if text not in texts:
                        keep(p, WHY_TWICE)
        for u in uses:
            for p in u.late:
                keep(p, WHY_TWICE)
    if r.pushed or _narrowed(r):
        return
    if any(u.sent for u in uses):
        r.whole = WHY_TWICE
    else:
        r.whole = WHY_NONE_SENT if r.kept or plan.kept.get("") else WHY_NONE


def _plan_read(values: Optional[dict[str, Any]], r, used, seen, plan, usable, early, written) -> None:
    """One table's part of the plan: the uses, the columns wanted, and what is sent."""
    r.legs = [Leg(r.uses)]
    if plan:
        r.uses += [a for a, t in plan.tables.items() if t == r.table.name]
        r.kept = [k for a in r.uses for k in plan.kept.get(a, [])]
    if not r.esri or r.info is None:
        return
    names = {fold(c.name) for c in r.columns}
    mine = used.get(fold(r.table.name), set()) if used is not None else None
    rowid = bool((written if mine is None else written and mine & _ROWID) - names)
    r.wanted = mine
    if seen is not None:
        r.wanted = seen[fold(r.table.name)] | early.get(fold(r.table.name), set())
        if plan:
            # The values of a join key come from this table's rows.
            r.wanted |= {fold(k.source_column) for k in plan.keys if plan.tables.get(k.source) == r.table.name}
        r.blank = ((mine if mine is not None else names) & names) - r.wanted
    if plan:
        _send(plan, r, rowid, values, usable)


def _likely_order(plan, rest: list) -> list:
    """The tables in the order likely (how many values a key has is not known before it is read)."""
    # The order likely (how many values a key has is not known before it is read).
    left, order = [_Step(r, leg) for r in rest for leg in r.legs], []
    while left:
        step = _next(left, plan, lambda x: x.leg.count)
        left.remove(step)
        if step.r not in order:
            order.append(step.r)
    rest = order
    return rest


def prepare_reads(client: Any, prepared: Sequence[tuple[Table, Any]], sql: str, values: Optional[dict[str, Any]],
                  conditions: dict[str, str], shape: bool, count_all: bool = False,
                  cache_minutes: float = 0) -> Reading:
    """
    The plan of reading the tables of `prepared` (a project layer by its
    reader, an Esri table by read_esri) for the SQL: their layer
    information, the columns read, the conditions sent and the order. An
    error of the SQL is raised here (AnalysisError), before anything is read.
    """
    from .esri import EsriError
    values = values or {}
    reads = [TableRead(t, reader) for t, reader in prepared]
    for r in reads:
        if r.esri:
            try:
                # Asked again (one of the last minute taken): its data's last change decides what is kept (analysis_cache).
                r.info = client.layer(r.table.url, refresh=True)
            except EsriError as error:
                # Read as before (read_esri says what is wrong).
                r.problem = str(error)
                continue
            fields = [f for f in r.info.raw.get("fields") or [] if isinstance(f, dict) and isinstance(f.get("name"), str)]
            said = classification.row_says(r.table.roles, r.table.level_words)
            r.fields = fields_of(fields, said.columns if said is not None else (),
                                 name_links.shown(client, r.table.url, [f["name"] for f in fields]))
            r.columns = esri_columns(r.table, fields)
            if r.info.geometry_type and shape and not any(c.name.upper() == SHAPE for c in r.columns):
                r.columns.append(Column(SHAPE, "TEXT", "", "形状（WKT）"))
        else:
            r.columns = list(getattr(r.reader, "columns", None) or r.table.columns)
    used = seen = None
    schemas = {}
    if all(r.columns and not r.problem for r in reads):
        schemas = {r.table.name: r.columns for r in reads}
        used = used_columns(sql, schemas, values)
        seen = read_columns(sql, schemas, values)
    known = {fold(r.table.name): (r.table.name, {fold(c.name): c.type for c in r.columns} if r.columns else None) for r in reads}
    plan = plan_of(sql, values, known)
    usable, early = _answerable(plan, schemas, values) if plan and seen is not None else (set(), {})
    if plan:
        for k in plan.keys:
            if k.ask not in usable:
                k.ask = None
    # (An alias on a join in parentheses makes SQLite say that its rowid is read.)
    written = {fold(token_name(k, v)) for k, v in tokens(sql) or [] if k in ("word", "qid")} & _ROWID
    for r in reads:
        _plan_read(values, r, used, seen, plan, usable, early, written)
    esri = [r for r in reads if r.esri and r.info is not None]
    keyed = any(x.linked for r in esri for x in r.legs)
    if keyed or count_all:
        for r in esri:
            _count_legs(client, r, conditions.get(r.table.name, ""), cache_minutes)
    rest = [r for r in reads if r.esri]
    if keyed:
        rest = _likely_order(plan, rest)
    return Reading(sql, plan, [r for r in reads if not r.esri] + rest, shape, values, used is not None)


def _answerable(plan: Plan, schemas: dict[str, Sequence[Column]], values: dict[str, Any]) -> tuple[set[int], dict[str, set[str]]]:
    """The subqueries that can be answered by themselves (no column from outside), and the columns they read."""
    usable: set[int] = set()
    columns: dict[str, set[str]] = {}
    for i, ask in enumerate(plan.asks):
        got = read_columns(ask.sql, schemas, values)
        if got is not None:
            usable.add(i)
            for name, found in got.items():
                columns.setdefault(name, set()).update(found)
    return usable, columns


def _count_legs(client: Any, r: TableRead, condition: str, cache_minutes: float) -> None:
    """How many rows each reading of the table has (as the server says); one the server refuses is read as before."""
    base = _base(r.table, condition)
    if base is None:
        return
    stamp = analysis_cache.stamp_of(r.info.raw)

    def count(clauses: Sequence[str]) -> Optional[int]:
        return _count(client, r.table, base + [f"({p})" for p in clauses], None, stamp, cache_minutes)

    if len(r.legs) > 1:
        every = _either([x.pushed for x in r.legs])
        r.count = count([*r.pushed, *every])
        if r.count is not None and math.ceil(r.count / _page(r)) > len(r.legs):
            for x in r.legs:
                x.count = count([*r.pushed, *x.pushed])
        if all(x.count is not None for x in r.legs):
            return
        # So small that reading it for each use takes no fewer requests, or conditions refused: once.
        r.legs = [Leg(r.uses)]
        r.pushed += every
        if not r.pushed:
            r.whole = WHY_SMALL
    else:
        r.count = count(r.pushed)
    if r.count is None and r.pushed:
        r.count = count([])
        if r.count is not None:
            # The server refuses the conditions: read as before.
            r.kept += [(p, WHY_REFUSED) for p in r.pushed]
            r.pushed, r.refused = [], True
    r.legs[0].count = r.count


def _page(r: TableRead) -> int:
    return max(1, min(PAGE, (r.info.max_record_count if r.info is not None else 0) or PAGE))


@dataclass(eq=False)
class _Step:
    """One reading of one table."""
    r: TableRead
    leg: Leg


def _asked(leg: Leg, plan: Optional[Plan]) -> list[list[str]]:
    """The uses whose rows give what narrows this reading: those of each join key and of each subquery answered first."""
    out = [[k.source] for k in leg.keys if k.source]
    asks = [k.ask for k in leg.keys if k.ask is not None] + [i for p in leg.late for i in _lates(p.tree)]
    return out + [plan.asks[i].uses for i in asks]


def _next(left: Sequence[_Step], plan: Optional[Plan], size: Callable[[_Step], Optional[int]]) -> _Step:
    """What to read next: what nothing not read yet narrows (it is read the same anyway), else any; the fewest rows first."""
    unread = {u for s in left for u in s.leg.uses}

    def waits(leg: Leg) -> bool:
        return any(any(u in unread for u in uses) and not any(u in leg.uses for u in uses) for uses in _asked(leg, plan))

    ready = [s for s in left if not waits(s.leg)]

    def rows(s: _Step) -> float:
        n = size(s)
        return math.inf if n is None else n

    return min(ready or left, key=rows)


class _Early:
    """The answers of subqueries, on the tables read so far."""

    def __init__(self, reading: Reading):
        self.reading = reading
        self.db: Optional[Database] = None
        self.tables: dict[str, tuple[Sequence[Column], Sequence[Sequence[Any]]]] = {}
        self.stale: set[str] = set()
        self.answers: dict[int, Optional[list[Any]]] = {}
        for r in reading.tables:
            self.put(r.table.name, r.columns, [])

    def put(self, name: str, columns: Sequence[Column], rows: Sequence[Sequence[Any]]) -> None:
        self.tables[name] = (columns, rows)
        self.stale.add(name)

    def answer(self, number: int) -> Optional[list[Any]]:
        """The values of the subquery (all its tables are read); None when they cannot be had."""
        if number in self.answers:
            return self.answers[number]
        ask = self.reading.plan.asks[number]
        got = None
        try:
            self.db = self.db or Database()
            for name in {self.reading.plan.tables[u] for u in ask.uses} & self.stale:
                self.db.add(name, *self.tables[name])
                self.stale.discard(name)
            end = time.monotonic() + PATIENCE
            result = self.db.run(ask.sql, self.reading.values, lambda: time.monotonic() > end)
            if not result.cut:
                got = [row[0] for row in result.rows]
        except (AnalysisError, sqlite3.Error, ValueError, OverflowError):
            got = None  # an error of the SQL is said by the SQL itself, at the end
        self.answers[number] = got
        return got

    def close(self) -> None:
        if self.db is not None:
            self.db.close()
            self.db = None


@dataclass
class _Values:
    """The values of a join key, as Esri literals; `nulls`: the rows of NULL too."""
    name: str
    kind: str
    values: list[str]
    nulls: bool
    #: The names' IDs, when the column is one of names.
    shown: Optional[name_links.Shown] = None

    def among(self, values: Sequence[str]) -> str:
        return among(self.name, values, self.shown)


@dataclass
class _Log:
    """What one reading did."""
    conditions: bool
    key: Optional[int]
    span: Optional[tuple[str, str]]
    columns: int
    notes: list[str]


def _merged(known: Sequence[_Values]) -> list[_Values]:
    """The keys, those of one column as the values all of them have; the fewest first."""
    out: dict[str, _Values] = {}
    for v in known:
        had = out.get(v.name)
        if had is None:
            out[v.name] = v
            continue
        same: Callable[[str], Any] = float if v.kind == "number" else str
        mine = {same(x) for x in v.values}
        out[v.name] = replace(had, values=[x for x in had.values if same(x) in mine])
    return sorted(out.values(), key=lambda v: len(v.values))


class _Tables:
    """The tables of a plan, as they are read."""

    def __init__(self, client: Any, reading: Reading, conditions: dict[str, str], limit: int, cancelled: Optional[Callable[[], bool]],
                 cache_minutes: float):
        self.client = client
        self.reading = reading
        self.conditions = conditions
        self.limit = limit
        self.cancelled = cancelled
        self.cache_minutes = cache_minutes
        self.early = _Early(reading)
        self.left = [_Step(r, leg) for r in reading.tables if r.esri for leg in r.legs]
        self.out: dict[TableRead, Read] = {}
        self.logs: dict[TableRead, list[_Log]] = {}
        #: Use → the rows read for it.
        self.rows: dict[str, tuple[list[Column], list[list[Any]]]] = {}

    def keep(self, r: TableRead, uses: Sequence[str], columns: list[Column], rows: list[list[Any]]) -> None:
        self.out[r] = Read(r.table, columns, rows)
        self.rows.update({u: (columns, rows) for u in uses})
        self.early.put(r.table.name, columns, rows)

    def _condition(self, r: TableRead) -> str:
        return self.conditions.get(r.table.name, "")

    def _unread(self) -> set[str]:
        return {u for s in self.left for u in s.leg.uses}

    def _values(self, s: _Step) -> list[_Values]:
        """The values of the reading's join keys (those not known yet, or that the server cannot compare, left out)."""
        plan, unread, out = self.reading.plan, self._unread(), []
        for k in s.leg.keys:
            name, field_type, *shown = s.r.fields[k.target_column.lower()]
            kind = _kind(field_type) or ""
            answer = None
            if k.ask is not None and plan.asks[k.ask].kind in ("none", kind) and unread.isdisjoint(plan.asks[k.ask].uses):
                answer = self.early.answer(k.ask)
            columns, rows = self.rows.get(k.source, (None, None))
            if k.nulls:
                # With a NULL among them, what is inside a NOT IN is wanted whole.
                at = next((i for i, c in enumerate(columns or []) if fold(c.name) == fold(k.source_column)), None)
                if None in answer if answer is not None else at is None or any(row[at] is None for row in rows):
                    continue
            if answer is not None:
                values = _literals(answer, kind)
            elif columns is not None:
                values = key_values(columns, rows, k.source_column, kind)
            else:
                values = [] if k.source in plan.dead else None
            if values is not None:
                out.append(_Values(name, kind, values, k.nulls, *shown))
        return out

    def pick(self) -> _Step:
        """
        What to read next. When each could still be narrowed by another, the
        server is asked how many rows each has for the keys known so far.
        """
        plan, sizes = self.reading.plan, {s: s.leg.count for s in self.left}
        if len(self.left) == 1:
            return self.left[0]
        unread = self._unread()
        waiting = all(any(not unread.isdisjoint(uses) and not set(uses) & set(s.leg.uses) for uses in _asked(s.leg, plan)) for s in self.left)
        for s in self.left if waiting else []:
            if s.leg.count is None or s.leg.count <= _page(s.r):
                continue
            key = next(iter(_merged([v for v in self._values(s) if not v.nulls])), None)
            base = _base(s.r.table, self._condition(s.r))
            if key is None or base is None:
                continue
            if not key.values or len(key.values) > CHUNK:
                sizes[s] = min(s.leg.count, len(key.values))
                continue
            clauses = base + [f"({p})" for p in [*s.r.pushed, *s.leg.pushed]] + [key.among(key.values)]
            n = _count(self.client, s.r.table, clauses, None, analysis_cache.stamp_of(s.r.info.raw), self.cache_minutes)
            if n is not None:
                sizes[s] = n
        return _next(self.left, plan, sizes.get)

    def step(self, s: _Step) -> None:
        """One reading; its rows go to those of the table read before, by the object id."""
        columns, rows, log, whole = self._read(s)
        self.left = [x for x in self.left if x is not s and not (whole and x.r is s.r)]
        self.logs.setdefault(s.r, []).append(log)
        columns, rows = _filled(columns, rows, s.r)
        had = self.out.get(s.r)
        self.keep(s.r, s.r.uses if whole else s.leg.uses, columns, rows)
        if had is None or whole:
            return
        at = next(i for i, c in enumerate(columns) if c.oid)
        by_id = {row[at]: row for row in [*had.rows, *rows]}
        if len(by_id) > self.limit:
            raise AnalysisError(f"{s.r.table.name}: 件数が上限（{self.limit:,} 件）を超えたため読み込みを中止（条件で絞り込むか、古い行を整理）", code="E_TOO_MANY")
        # In the order of the table, as read at once.
        self.out[s.r].rows = [by_id[i] for i in sorted(by_id)]
        self.early.put(s.r.table.name, columns, self.out[s.r].rows)

    def _feeds(self, s: _Step) -> bool:
        """Whether the rows of this reading narrow another one left."""
        return any(not set(uses).isdisjoint(s.leg.uses) for x in self.left if x is not s for uses in _asked(x.leg, self.reading.plan))

    def _read(self, s: _Step) -> tuple[list[Column], list[list[Any]], _Log, bool]:
        """(columns, rows, what was done, whether every row the table's uses want is among them)."""
        r, leg, unread, notes = s.r, s.leg, self._unread(), []
        plan = self.reading.plan
        sent = [*r.pushed, *leg.pushed]
        for p in leg.late:
            if all(unread.isdisjoint(plan.asks[i].uses) for i in _lates(p.tree)):
                text, _why = esri_text(replace(p, tree=_settled(p.tree, self.early.answer)), r.fields, self.reading.values)
                if text and text not in sent:
                    sent.append(text)
        conditions = bool(sent)
        known = self._values(s)
        every = _merged([v for v in known if not v.nulls])
        main = next(iter(every or _merged(known)), None)
        key = span = None
        if main is not None:
            n = len(main.values)
            if main.kind == "number" and n > CHUNK and not main.nulls:
                span = self._span(s, sent, main)
            # A table one request reads is read by its keys too, when its rows are the keys of another (as many requests, fewer keys).
            passed = n <= CHUNK and not main.nulls and self._feeds(s)
            if span is None and (passed or worth(n + (CHUNK if main.nulls else 0), leg.count, _page(r), self.limit)):
                key = (main.among, main.values)
        if span or (key and key[1]):
            # The keys of other columns too, when one request takes them.
            sent += [v.among(v.values) for v in every[1:] if len(v.values) <= CHUNK]

        def read(pushed: list[str], by: Optional[tuple[Callable[[Sequence[str]], str], list[str]]]) -> tuple[list[Column], list[list[Any]]]:
            return read_esri(self.client, r.table, self._condition(r), self.reading.shape, self.limit, None, self.cancelled, pushed=pushed,
                             key=by, notes=notes, fields=r.wanted, cache_minutes=self.cache_minutes)

        columns, rows = read(sent + ([span[0]] if span else []), key)
        if key and main.nulls and "fallback" not in notes:
            columns, more = read([*sent, _or_ids(f"{main.name} IS NULL", main.shown, lambda n: not n)], None)
            rows = more if "fallback" in notes else [*rows, *more]
        at = next((i for i, c in enumerate(columns) if c.oid), None)
        if key and at is not None:
            # In the order of the table: an answer told by it is the same as when read at once.
            rows = sorted(rows, key=lambda row: row[at])
        log = _Log(conditions, (len(key[1]) + int(main.nulls and not key[1])) if key else None, span and (span[1], span[2]), len(columns), notes)
        return columns, rows, log, "fallback" in notes or not (sent or key or span)

    def _span(self, s: _Step, sent: Sequence[str], key: _Values) -> Optional[tuple[str, str, str]]:
        """`F BETWEEN min AND max` of many number keys, when its rows take fewer requests than the keys' `IN`s."""
        numbers = sorted(key.values, key=float)
        low, high = numbers[0], numbers[-1]
        clause = f"{key.name} BETWEEN {low} AND {high}"
        base = _base(s.r.table, self._condition(s.r))
        if base is None:
            return None
        n = _count(self.client, s.r.table, base + [f"({p})" for p in sent] + [clause], None, analysis_cache.stamp_of(s.r.info.raw), self.cache_minutes)
        if n is None or n > self.limit:
            return None
        page = _page(s.r)
        pages = max(1, math.ceil(n / page))
        whole = math.ceil(s.leg.count / page) if s.leg.count is not None and s.leg.count <= self.limit else math.inf
        return (clause, low, high) if pages < math.ceil(len(key.values) / CHUNK) and pages < whole else None


def read_tables(client: Any, reading: Reading, conditions: dict[str, str], limit: int,
                cancelled: Optional[Callable[[], bool]] = None, progress: Optional[Callable[[float], None]] = None,
                cache_minutes: float = 0) -> list[Read]:
    """Each table as planned; in the order read."""
    tables = _Tables(client, reading, conditions, limit, cancelled, cache_minutes)

    def tell() -> None:
        if progress is not None:
            progress(100 * len(tables.out) / (len(reading.tables) + 1))

    try:
        for r in reading.tables:
            if not r.esri:
                tell()
                columns, rows = r.reader.read(cancelled)
                tables.keep(r, r.uses, list(columns), list(rows))
        while tables.left:
            step = tables.pick()
            tell()
            tables.step(step)
    finally:
        tables.early.close()
    for r, log in tables.logs.items():
        tables.out[r].note = _note(r, log)
    return list(tables.out.values())


def _filled(columns: list[Column], rows: list[list[Any]], r: TableRead) -> tuple[list[Column], list[list[Any]]]:
    """The table with the columns the SQL only names, NULL (in the layer's order)."""
    at = {fold(c.name): i for i, c in enumerate(columns)}
    full = [c for c in r.columns if fold(c.name) in at or fold(c.name) in r.blank]
    if len(full) == len(columns):
        return columns, rows
    places = [at.get(fold(c.name)) for c in full]
    return full, [[None if i is None else row[i] for i in places] for row in rows]


def _note(r: TableRead, logs: Sequence[_Log]) -> str:
    notes = [n for log in logs for n in log.notes]

    def what(log: _Log) -> list[str]:
        return (["条件"] if log.conditions else []) + ([f"結合キー {log.key:,} 件"] if log.key else []) \
            + ([f"結合キーの範囲 {log.span[0]}〜{log.span[1]}"] if log.span else [])

    if "fallback" in notes or r.refused:
        text = "サーバーでの絞り込み不可。読み込み条件のみで読み込み"
    elif all(log.key == 0 for log in logs):
        return "結合する行がないため読み込みなし"
    else:
        done = what(logs[0]) if len(logs) == 1 else \
            [f"{len(logs)} 回に分けて（{'／'.join('なし' if log.key == 0 else 'と'.join(what(log)) or 'すべて' for log in logs)}）"]
        columns = min(log.columns for log in logs)
        if columns < len(r.table.columns):
            done.append(f"列 {columns}/{len(r.table.columns)}")
        text = "サーバーで絞り込み: " + "・".join(done) if done else ""
    ages = [float(n.split(":", 1)[1]) for n in notes if n.startswith("cache:")]
    if ages:
        cached = f"キャッシュ（{_ago(max(ages))}）" if "read" not in notes else "一部キャッシュ"
        text = f"{text}、{cached}" if text else cached
    return text


def _ago(seconds: float) -> str:
    return "1 分以内" if seconds < 60 else f"{int(seconds // 60)} 分前"


# ---- 「読み込み計画」 ------------------------------------------------------------------------------

def describe(reading: Reading, conditions: dict[str, str], cache_minutes: float = 0) -> str:
    """The plan of reading, in Japanese (for 「読み込み計画」)."""
    plan = reading.plan
    lines = ["読み込み計画（実行前の見込み。結合キーの値は、前の表の読み込み後に確定）", ""]
    if plan is None:
        lines += ["・SQL を解析できないため、条件と結合キーはサーバーへ送信しない（main.表 など）。", ""]
    elif not reading.compiled:
        lines += ["・読み込む列を特定できないため、すべての列を読み込み。", ""]
    names = plan.names if plan else {}
    for i, r in enumerate(reading.tables, 1):
        t = r.table
        title = f"{t.name}（{t.title}）" if t.title and t.title != t.name else t.name
        uses = list(dict.fromkeys(names[a] for a in r.uses))
        alias = f"  SQL では {'・'.join(uses)}" if any(fold(a) != fold(t.name) for a in uses) else ""
        lines.append(f"{i}. {title}{alias}")
        if not r.esri:
            lines.append("   プロジェクトのレイヤー（PC で読み込み）" + (f"。読み込み条件: {conditions[t.name]}" if conditions.get(t.name) else ""))
        elif r.info is None:
            lines.append(f"   レイヤーの情報の取得に失敗: {r.problem}")
        else:
            base = _base(t, conditions.get(t.name, "")) or []
            if r.count is not None:
                lines.append(f"   件数: {r.count:,} 行（サーバーの応答）")
            if len(r.legs) > 1:
                lines.append(f"   使い方ごとに、{len(r.legs)} 回に分けて読み込み（1 つの表に統合）")
            before = {x.table.name for x in reading.tables[:i - 1]}
            for n, leg in enumerate(r.legs, 1):
                pad = "   "
                if len(r.legs) > 1:
                    pad = "     "
                    shown = "・".join(dict.fromkeys(names[a] for a in leg.uses))
                    lines.append(f"   ({n}) SQL では {shown}" + (f": 条件に合うのは {leg.count:,} 行" if leg.count is not None else ""))
                lines += dict.fromkeys(pad + x for x in _describe_leg(plan, r, leg, base, before))
            if r.whole and not r.pushed and not base:
                lines.append(f"   すべての行を読み込む理由: {r.whole}")
            if r.wanted is not None:
                read = [c.name for c in r.columns if fold(c.name) in r.wanted or c.oid]
                lines.append(f"   読み込む列: {len(read)} / {len(r.columns)}（{', '.join(read)}）")
            else:
                lines.append(f"   読み込む列: すべて（{len(r.columns)}）")
            got = analysis_cache.age(t.url, analysis_cache.stamp_of(r.info.raw), cache_minutes)
            if got is not None:
                lines.append(f"   キャッシュ: {_ago(got)}に取得した結果あり（同じ問い合わせはサーバーに送信しない）")
        lines += dict.fromkeys(f"   送らない条件: {text} … {why}" for text, why in r.kept)
        lines.append("")
    if plan is not None:
        for text, why in plan.kept.get("", []):
            lines.append(f"・PC のみで判定する条件: {text} … {why}")
    return "\n".join(lines).rstrip() + "\n"


def _describe_leg(plan: Optional[Plan], r: TableRead, leg: Leg, base: Sequence[str], before: set[str]) -> list[str]:
    """What narrows one reading of a table. `before`: the tables read before it."""
    where = " AND ".join([*base, *(f"({p})" for p in [*r.pushed, *leg.pushed])]) \
        or (f"なし（{'結合キーのみ' if leg.keys else '先に求める条件のみ'}）" if leg.linked else "なし（すべての行）")
    lines = [f"サーバーへ送る WHERE: {where}"]
    lines += [f"先に結果を求めて送る条件: {p.text or '結合の相手の列と同じ条件'}（副問い合わせの表の読み込み後に、その値で絞り込み）" for p in leg.late]
    for k in leg.keys:
        how = f"の値で {k.target_column} を絞り込み（IN で {CHUNK} 件ずつ、数値で件数が多い場合は範囲。すべて読み込むほうが速い場合は使用しない" \
            + ("。NULL の行も読み込み" if k.nulls else "") + "）"
        source = plan.tables.get(k.source)
        if k.ask is not None and all(plan.tables[u] in before or plan.tables[u] == r.table.name for u in plan.asks[k.ask].uses):
            text = plan.asks[k.ask].text
            lines.append(f"結合キー: 先に求める {text[:80] + '…' if len(text) > 80 else text} の結果{how}")
        elif source is not None and (source in before or source == r.table.name):
            lines.append(f"結合キー: 先に読み込む {'この表' if source == r.table.name else source} の {k.source_column} {how}")
    return lines
