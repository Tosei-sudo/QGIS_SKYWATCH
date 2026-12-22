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
   a–z) and dates (or their day, `substr(F, 1, 10)`, `date(F)`) against
   'YYYY-MM-DD…' or `date('now', …)` (a day more each side: the PC's text
   is local time, the server's an instant). Parts of values only are worked
   out first (`(:kind = '' OR KIND = :kind)`). Not sent: the order of texts
   (< >), text <> and NOT IN, '' (NULL on Oracle), other functions,
   arithmetic. What of an AND inside a part cannot go is left out (the rest
   keeps more rows). The right table of a LEFT JOIN gets a WHERE part only
   when the part is not true for its missing rows (all NULL), and the parts
   of its own ON. The conditions in and around a WITH, a subquery and a
   UNION go down to their tables too (core/analysis_tree.py, tsudo,
   2026-12-22), and a table used more than once is read once, for the
   conditions of its uses joined by OR.
3. 結合キー: the Esri tables are read smallest first (a count asked of the
   server), a joined table only for the keys of a table read before it:
   `KEY IN (…)` (CHUNK values a request), or `KEY BETWEEN min AND max` when
   that takes fewer requests. Both ways along an inner join (or an
   `a.X = b.Y` of the WHERE), from the kept side to the other along a LEFT
   JOIN; `F IN (SELECT G …)` and `EXISTS (SELECT … WHERE G = F)` too. Only
   for a table the SQL uses once, when it takes fewer requests than the
   table (or the table is over its limit).
4. Answers kept a few minutes: core/analysis_cache.py.

A statement not understood (a parenthesised join, main.T …) keeps all rows
(only the columns are left out). The page of 統合データ分析 (mikage-analysis)
has the same rules in src/sql/plan.ts: change both.
"""
from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable, Optional, Sequence

from . import analysis_cache, sql
from .analysis import SHAPE, AnalysisError, Column, Database, Table, _reading_only, _sql_message, esri_columns, fold, parameters, read_esri
from .analysis_condition import NUMBER, columns_of, simplify, sql_quote, tokens, tree_sql
from .analysis_tree import Key, Part, Plan, plan_of

#: Values in one `IN (…)` (Oracle takes up to 1,000).
CHUNK = 500
#: The most `IN` requests for a table whose size the server did not say.
UNKNOWN_CHUNKS = 10
#: The rows of one page when the layer says nothing (query_all's own).
PAGE = 2000

_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
#: The names SQLite gives a row's own number (a table without such a column).
_ROWID = {"rowid", "oid", "_rowid_"}
_ASCII_UPPER = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")

_NUMERIC_TYPES = {"esrifieldtypeoid", "esrifieldtypesmallinteger", "esrifieldtypeinteger", "esrifieldtypebiginteger",
                  "esrifieldtypesingle", "esrifieldtypedouble"}

# Why a table's conditions stay on the PC (「読み込み計画」; those of the SQL itself: analysis_tree.py).
WHY_TWICE = "SQL に同じ表が 2 回以上あり、条件のない（送れない）使い方がある"
WHY_STRAY = "SQL の読み解けない所でも、この表を使う"
WHY_ROWID = "rowid を読む（行を減らすと値が変わる）"
WHY_REFUSED = "サーバーが受け付けない"
WHY_ALWAYS = "指定なし（すべての行で真）"
WHY_NONE_SENT = "SQL の条件に、サーバーへ送れるものなし（理由は下に）"
WHY_NONE = "SQL に、この表の行を絞る条件なし"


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


def fields_of(info_fields: Sequence[dict]) -> dict[str, tuple[str, str]]:
    """Lower-case name → (name, type) of a layer's fields."""
    return {f["name"].lower(): (f["name"], str(f.get("type", ""))) for f in info_fields
            if isinstance(f, dict) and isinstance(f.get("name"), str)}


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



def esri_text(part: Part, fields: dict[str, tuple[str, str]], values: Optional[dict[str, Any]] = None) -> tuple[Optional[str], str]:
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
        text = value(o)
        if text is None:
            return no("未入力の値" if o[0] == "param" else "文字の列と数の比較")
        if text == "":
            return no("空文字（Oracle では NULL）")
        return sql_quote(text)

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
                return no(f"サーバーに送れない列名: {f[0]}")
            kinds.add(_kind(f[1]))
        if None in kinds:
            return no("数・文字・日付以外の列（GUID など）")
        if len(kinds) > 1:
            return no("型の違う列どうしの比較")
        kind = kinds.pop()
        if p[0] == "null":
            return f"{field_name(p[1])} IS {'NOT ' if p[2] else ''}NULL" if p[1][0] == "col" else no("列のない式")
        if kind == "number":
            if p[0] == "like":
                return no("数の列の LIKE")
            return tree_sql(p, number)
        if not positive or p[-1] is True:
            return no("NOT・<> の中の文字・日付の条件（Oracle で残る行が SQLite と違うことがある）")
        if kind == "text":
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
            return no("文字の大小比較・<>（Oracle の並び順や NULL の扱いが SQLite と違うことがある）")
        # Dates: the PC's text is local time ('YYYY-MM-DD HH:MM:SS'), the server's an instant: a day more each side.
        if p[0] == "cmp":
            column, op, other = p[2], p[1], p[3]
            if not is_column(column):
                column, op, other = other, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op), column
            name = field_name(column)
            text = date_value(other)
            low, high = _day(text, -1), _day(text, 2)
            if is_column(other) or low is None or high is None:
                return no("日付は 'YYYY-MM-DD…' の値と比べると送れる")
            if op in (">", ">="):
                return f"{name} >= {low}"
            if op in ("<", "<="):
                return f"{name} < {high}"
            if op == "=":
                return f"({name} >= {low} AND {name} < {high})"
            return no("日付の <>")
        if p[0] == "between" and is_column(p[1]):
            name = field_name(p[1])
            low, high = _day(date_value(p[2]), -1), _day(date_value(p[3]), 2)
            if low is None or high is None:
                return no("日付は 'YYYY-MM-DD…' の値と比べると送れる")
            return f"({name} >= {low} AND {name} < {high})"
        return no("日付の IN・LIKE")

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
    return (text, "") if text else (None, "、".join(dict.fromkeys(why)) or "送れない")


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
    from .analysis import plain
    at = next((i for i, c in enumerate(columns) if fold(c.name) == fold(name)), None)
    if at is None or _column_kind(columns[at]) != kind:
        return None
    out: dict[str, None] = {}
    for r in rows:
        v = plain(r[at]) if at < len(r) else None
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


@dataclass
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
    keys: list[Key] = field(default_factory=list)
    refused: bool = False

    @property
    def esri(self) -> bool:
        return self.reader is None


@dataclass
class Reading:
    sql: str
    plan: Optional[Plan]
    #: In the order they are read (project layers first).
    tables: list[TableRead]
    shape: bool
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


def _send(plan: Plan, r: TableRead, rowid: bool, values: dict[str, Any]) -> None:
    """What the uses of the table want: the conditions sent (`pushed`), its join keys, and what stays (`kept`)."""
    if rowid or r.table.name in plan.stray:
        r.whole = WHY_ROWID if rowid else WHY_STRAY
        r.kept += [(p.text, r.whole) for a in r.uses for p in plan.parts.get(a, [])]
        return
    alive = [a for a in r.uses if a not in plan.dead]
    if not alive:
        r.pushed += ["1=0"] if r.uses else []  # no row is wanted
        return
    sent: list[list[tuple[str, str]]] = []
    for a in alive:
        texts = []
        for p in plan.parts.get(a, []):
            text, why = esri_text(p, r.fields, values)
            if text:
                texts.append((text, p.text))
            else:
                r.kept.append((p.text, why))
        sent.append(texts)
    r.keys = [k for k in plan.keys if k.target == alive[0]]
    # The conditions of every use, then what is left of each, joined by OR.
    lists = [[text for text, _p in texts] for texts in sent]
    common = [x for x in dict.fromkeys(lists[0]) if all(x in one for one in lists)]
    r.pushed += lists[0] if len(alive) == 1 else common
    if len(alive) > 1:
        rest = [[x for x in one if x not in common] for one in lists]
        if all(rest):
            uses = dict.fromkeys(" AND ".join(f"({x})" if len(one) > 1 else x for x in one) for one in rest)
            r.pushed.append(" OR ".join(f"({x})" for x in uses))
        else:
            r.kept += [(p, WHY_TWICE) for texts in sent for text, p in texts if text not in common]
    if r.pushed or r.keys:
        return
    if any(sent):
        r.whole = WHY_TWICE
    else:
        r.whole = WHY_NONE_SENT if r.kept or plan.kept.get("") else WHY_NONE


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
            r.fields = fields_of(fields)
            r.columns = esri_columns(r.table, fields)
            if r.info.geometry_type and shape and not any(c.name.upper() == SHAPE for c in r.columns):
                r.columns.append(Column(SHAPE, "TEXT", "", "形状（WKT）"))
        else:
            r.columns = list(getattr(r.reader, "columns", None) or r.table.columns)
    used = seen = None
    if all(r.columns and not r.problem for r in reads):
        schemas = {r.table.name: r.columns for r in reads}
        used = used_columns(sql, schemas, values)
        seen = read_columns(sql, schemas, values)
    known = {fold(r.table.name): (r.table.name, {fold(c.name): c.type for c in r.columns} if r.columns else None) for r in reads}
    plan = plan_of(sql, values, known)
    for r in reads:
        if plan:
            r.uses = [a for a, t in plan.tables.items() if t == r.table.name]
            r.kept = [k for a in r.uses for k in plan.kept.get(a, [])]
        if not r.esri or r.info is None:
            continue
        names = {fold(c.name) for c in r.columns}
        mine = used.get(fold(r.table.name), set()) if used is not None else None
        rowid = bool((mine if mine is not None else {fold(v) for _k, v in tokens(sql) or []}) & _ROWID - names)
        r.wanted = mine
        if seen is not None:
            r.wanted = set(seen[fold(r.table.name)])
            if plan:
                # The values of a join key come from this table's rows.
                r.wanted |= {fold(k.source_column) for k in plan.keys if plan.tables[k.source] == r.table.name}
            r.blank = ((mine if mine is not None else names) & names) - r.wanted
        if plan:
            _send(plan, r, rowid, values)
    esri = [r for r in reads if r.esri and r.info is not None]
    keyed = any(r.keys for r in esri)
    if keyed or count_all:
        for r in esri:
            base = _base(r.table, conditions.get(r.table.name, ""))
            if base is None:
                continue
            token = None
            stamp = analysis_cache.stamp_of(r.info.raw)
            mine = [f"({p})" for p in r.pushed]
            r.count = _count(client, r.table, base + mine, token, stamp, cache_minutes)
            if r.count is None and mine:
                r.count = _count(client, r.table, base, token, stamp, cache_minutes)
                if r.count is not None:
                    # The server refuses the conditions: read as before.
                    r.kept += [(p, WHY_REFUSED) for p in r.pushed]
                    r.pushed, r.refused = [], True
    ordered = [r for r in reads if not r.esri]
    rest = [r for r in reads if r.esri]
    if keyed:
        # A table that only gives keys goes first (it is read the same anyway), then the smallest.
        sources = {plan.tables[k.source] for k in plan.keys}
        rest.sort(key=lambda r: (bool(r.keys) or r.table.name not in sources, r.count is None, r.count or 0))
    ordered += rest
    return Reading(sql, plan, ordered, shape, used is not None)


def read_tables(client: Any, reading: Reading, conditions: dict[str, str], limit: int,
                cancelled: Optional[Callable[[], bool]] = None, progress: Optional[Callable[[float], None]] = None,
                cache_minutes: float = 0) -> list[Read]:
    """Each table once, as planned; in the order read."""
    out: list[Read] = []
    read: dict[str, Read] = {}
    steps = len(reading.tables) + 1
    plan = reading.plan
    for r in reading.tables:
        if progress is not None:
            progress(100 * len(out) / steps)
        t = r.table
        if not r.esri:
            columns, rows = r.reader.read(cancelled)
            read[t.name] = Read(t, list(columns), list(rows))
            out.append(read[t.name])
            continue
        notes: list[str] = []
        key = None
        span = None
        token = None
        if r.keys and r.info is not None and plan is not None:
            best = None
            for k in r.keys:
                if plan.tables.get(k.source) not in read:
                    continue
                f = r.fields.get(k.target_column.lower())
                kind = _kind(f[1]) if f else None
                if kind not in ("number", "text") or not _FIELD.fullmatch(f[0]):
                    continue
                source = read[plan.tables[k.source]]
                found = key_values(source.columns, source.rows, k.source_column, kind)
                if found is not None and (best is None or len(found) < len(best[1])):
                    best = (f[0], found, kind)
            page = max(1, min(PAGE, r.info.max_record_count or PAGE))
            if best is not None:
                if best[2] == "number" and len(best[1]) > CHUNK:
                    span = _span(client, r, best[0], best[1], conditions, page, limit, token, cache_minutes)
                if span is None and worth(len(best[1]), r.count, page, limit):
                    key = (best[0], best[1])
        mine = list(r.pushed) + ([span[0]] if span else [])
        columns, rows = read_esri(client, t, conditions.get(t.name, ""), reading.shape, limit, token, cancelled,
                                  pushed=mine, key=key, notes=notes, fields=r.wanted, cache_minutes=cache_minutes)
        read[t.name] = Read(t, *_filled(columns, rows, r), _note(r, key, span, columns, notes))
        out.append(read[t.name])
    return out


def _filled(columns: list[Column], rows: list[list[Any]], r: TableRead) -> tuple[list[Column], list[list[Any]]]:
    """The table with the columns the SQL only names, NULL (in the layer's order)."""
    at = {fold(c.name): i for i, c in enumerate(columns)}
    full = [c for c in r.columns if fold(c.name) in at or fold(c.name) in r.blank]
    if len(full) == len(columns):
        return columns, rows
    places = [at.get(fold(c.name)) for c in full]
    return full, [[None if i is None else row[i] for i in places] for row in rows]


def _span(client: Any, r: TableRead, name: str, keys: Sequence[str], conditions: dict[str, str], page: int, limit: int,
          token: Optional[str], cache_minutes: float) -> Optional[tuple[str, str, str]]:
    """`F BETWEEN min AND max` of many number keys, when its rows take fewer requests than the keys' `IN`s."""
    numbers = sorted(keys, key=float)
    low, high = numbers[0], numbers[-1]
    clause = f"{name} BETWEEN {low} AND {high}"
    base = _base(r.table, conditions.get(r.table.name, ""))
    if base is None:
        return None
    n = _count(client, r.table, base + [f"({p})" for p in r.pushed] + [clause], token, analysis_cache.stamp_of(r.info.raw), cache_minutes)
    if n is None or n > limit:
        return None
    pages = max(1, math.ceil(n / page))
    whole = math.ceil(r.count / page) if r.count is not None and r.count <= limit else math.inf
    return (clause, low, high) if pages < math.ceil(len(keys) / CHUNK) and pages < whole else None


def _note(r: TableRead, key: Optional[tuple], span: Optional[tuple], columns: Sequence[Column], notes: Sequence[str]) -> str:
    if "fallback" in notes or r.refused:
        text = "サーバーで絞り込めず、読み込み条件だけで読み込み"
    elif key is not None and not key[1]:
        return "結合する行がないので読み込みなし"
    else:
        done = (["条件"] if r.pushed else []) + ([f"結合キー {len(key[1]):,} 件"] if key else []) \
            + ([f"結合キーの範囲 {span[1]}〜{span[2]}"] if span else [])
        if len(columns) < len(r.table.columns):
            done.append(f"列 {len(columns)}/{len(r.table.columns)}")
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
    lines = ["読み込み計画（実行前の見込み。結合キーの値は、前の表を読んでから決まる）", ""]
    if plan is None:
        lines += ["・SQL を読み解けないので、条件と結合キーはサーバーへ送らない（括弧でまとめた JOIN・main.表 など）。", ""]
    elif not reading.compiled:
        lines += ["・読む列は決められない（全部の列を読む）。", ""]
    names = plan.names if plan else {}
    for i, r in enumerate(reading.tables, 1):
        t = r.table
        title = f"{t.name}（{t.title}）" if t.title and t.title != t.name else t.name
        uses = list(dict.fromkeys(names[a] for a in r.uses))
        alias = f"  SQL では {'・'.join(uses)}" if any(fold(a) != fold(t.name) for a in uses) else ""
        lines.append(f"{i}. {title}{alias}")
        if not r.esri:
            lines.append("   プロジェクトのレイヤー（PC で読む）" + (f"。読み込み条件: {conditions[t.name]}" if conditions.get(t.name) else ""))
        elif r.info is None:
            lines.append(f"   レイヤーの情報を読めない: {r.problem}")
        else:
            base = _base(t, conditions.get(t.name, "")) or []
            where = " AND ".join(base + [f"({p})" for p in r.pushed]) or ("なし（結合キーだけ）" if r.keys else "なし（すべての行）")
            if r.count is not None:
                lines.append(f"   件数: {r.count:,} 行（サーバーの答え）")
            lines.append(f"   サーバーへ送る WHERE: {where}")
            if r.whole and not r.pushed and not base:
                lines.append(f"   すべての行を読む理由: {r.whole}")
            before = {x.table.name for x in reading.tables[:i - 1]}
            for k in r.keys:
                source = plan.tables.get(k.source, k.source) if plan else k.source
                if source in before:
                    lines.append(f"   結合キー: 先に読む {source} の {k.source_column} の値で {k.target_column} を絞る"
                                 f"（IN で {CHUNK} 件ずつ、数値で多いときは範囲。全部読むほうが早ければ使わない）")
            if r.wanted is not None:
                read = [c.name for c in r.columns if fold(c.name) in r.wanted or c.oid]
                lines.append(f"   読む列: {len(read)} / {len(r.columns)}（{', '.join(read)}）")
            else:
                lines.append(f"   読む列: すべて（{len(r.columns)}）")
            got = analysis_cache.age(t.url, analysis_cache.stamp_of(r.info.raw), cache_minutes)
            if got is not None:
                lines.append(f"   キャッシュ: {_ago(got)}に読んだ答えがある（同じ問い合わせはサーバーに聞かない）")
        for text, why in r.kept:
            lines.append(f"   送らない条件: {text} … {why}")
        lines.append("")
    if plan is not None:
        for text, why in plan.kept.get("", []):
            lines.append(f"・PC だけで見る条件: {text} … {why}")
    return "\n".join(lines).rstrip() + "\n"
