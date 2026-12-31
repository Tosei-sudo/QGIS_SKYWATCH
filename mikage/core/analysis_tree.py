"""
「データ分析」 の読み込みの計画: the SQL as a tree of its SELECTs (WITH,
subqueries, UNION, joins), and its conditions and join keys brought down to
the tables they are about (tsudo, 2026-12-22: 「With文とか、SELECTしたテーブルを
フルセレクトするだけのSELECT文とかが、全件取得になりがち」).

Each use of a table (one name in a FROM) gets only conditions whose other
rows may be there or not without changing the answer of the SQL:

- the parts of the WHERE and of the ON of inner joins about that table only;
  for the right table of a LEFT JOIN, the parts not true for a missing row
  (all NULL), and the parts of its own ON;
- a condition of an outer SELECT on a column of an inner one that is a
  table's column as it is (or its day, or a value): the same as written in
  the inner WHERE. Of an inner SELECT that groups, its GROUP BY columns
  only; of one with window functions, the columns of every PARTITION BY
  (whole partitions go, the others keep their values); never through a LIMIT
  or WITH RECURSIVE (fewer rows there would change the rest);
- UNION and the like: each SELECT of it. A WITH used more than once is read
  as a subquery of its own at each place;
- a column whose value is one of another's (a join key) gets the conditions
  on that one too (`_Flow._infer`);
- a subquery that uses no column from outside can be answered as soon as its
  tables are read (`Ask`: core/analysis_plan.py takes the answer for keys
  and for values compared with).

A SELECT not understood wants every row of the tables (and WITHs) it names
(`Plan.stray`). The page of 統合データ分析 has the same in src/sql/tree.ts.
(tsudo, 2026-12-23: 「副問合せがネストされてるとき立案が微妙かも」)
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterator, Optional, Union

from .analysis import fold
from .analysis_condition import (
    Parser, Token, closes, columns_of, constant_of, each, flat, has, null_rejected, opened, opens, operands, selects, settle, split_and,
    sqlite_operand, token_name, token_text, tokens, tree_sql,
)

# Why a condition stays on the PC (「読み込み計画」).
WHY_PARSE = "関数・計算・副問い合わせなどを含む（PC で計算）"
WHY_TWO = "2 つ以上の表にまたがる"
WHY_WHICH = "どの表の列か特定できない（表の別名を付けると送信可能）"
WHY_NULL = "LEFT JOIN の右の表で、結合する行がないとき（NULL）も真になる"
WHY_ON = "LEFT JOIN の条件で、右の表以外の列（左の表の行は減らない）"
WHY_JOIN = "RIGHT JOIN・FULL JOIN のある SELECT（行を減らすと結合の結果が変わる）"
WHY_OUTER = "外側の SELECT の列との比較"
WHY_CALC = "WITH・副問い合わせで計算した列（中の WHERE に書くと送信可能）"
WHY_GROUP = "集計後の値（GROUP BY・集計関数）の条件（まとめる列の条件なら送信可能）"
WHY_WINDOW = "窓関数（OVER）のある WITH・副問い合わせの外の条件（PARTITION BY の列の条件か、中の WHERE に書くと送信可能）"
WHY_LIMIT = "LIMIT のある WITH・副問い合わせの外の条件（中の WHERE に書くと送信可能）"
WHY_RECURSIVE = "WITH RECURSIVE の外の条件（中の WHERE に書くと送信可能）"
WHY_UNREAD = "解析できない書き方の中"

#: The tables: folded name → (name, its columns). Those folded, in the table's order, with their SQLite types; a set of
#: them when neither is known, None when they are not.
Known = dict[str, tuple[str, Union[dict[str, str], set[str], None]]]


@dataclass
class Part:
    """A condition on the columns of one table (one use of it)."""
    alias: str
    #: The part as the SQL has it (for messages).
    text: str
    tree: tuple = field(repr=False, default=())
    #: Known from a join key's other side (nothing is said when it cannot be sent).
    derived: bool = False


@dataclass
class Key:
    """
    A join key the rows of `target` can be read for: the values of `source`'s
    column (read before; "" for none), or the answer of a subquery (`ask`, a
    number of Plan.asks: fewer, once its tables are read).
    """
    source: str
    source_column: str
    target: str
    target_column: str
    ask: Optional[int] = None
    #: The rows of the values and those of NULL, when no value is NULL (inside a NOT IN (SELECT …)).
    nulls: bool = False


@dataclass
class Ask:
    """A subquery that uses no column from outside: its answer can be had once the tables of `uses` are read."""
    #: A SQL that gives the values as its first column.
    sql: str
    #: 「副問い合わせ SELECT …」 or 「WITH の 名前」 (for messages).
    text: str
    uses: list[str]
    #: The type its values are compared by ("text", "number", or "none": worked out, so the other side's).
    kind: str


@dataclass
class Plan:
    """What each use of a table wants. A use is named by its alias (folded; 「alias 2」 for a second one of the same alias)."""
    #: Use → table name.
    tables: dict[str, str] = field(default_factory=dict)
    parts: dict[str, list[Part]] = field(default_factory=dict)
    keys: list[Key] = field(default_factory=list)
    #: The subqueries answered first (("late", number, "value" / "list") in a tree, Key.ask).
    asks: list[Ask] = field(default_factory=list)
    #: Use ("" for none) → the conditions not sent and why.
    kept: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    #: The aliases as the SQL writes them.
    names: dict[str, str] = field(default_factory=dict)
    #: The uses that want no row (a condition never true, a WITH not used).
    dead: set[str] = field(default_factory=set)
    #: The tables named where the SQL is not understood: every row is wanted.
    stray: set[str] = field(default_factory=set)


# ---- the tree ----------------------------------------------------------------------------------

@dataclass
class _Cond:
    """One condition; its columns ("col", qualifier, name, source). `derived`: from a join key's other side."""
    tree: tuple
    text: str
    seq: int
    derived: bool = False


@dataclass(eq=False)
class _From:
    """The other side of a join key: a column of `source`, or column `index` of the subquery `query` of an expression."""
    source: Optional["_Source"] = None
    column: str = ""
    query: Optional["_Query"] = None
    index: int = 0
    nulls: bool = False


class _Left:
    """One LEFT JOIN (its right side is one table, or a join in parentheses)."""


@dataclass(eq=False)
class _Source:
    """One of a FROM: a table, a subquery or a WITH (none of them: something not known)."""
    core: "_Core"
    #: The LEFT JOINs it is on the right of, the outer first.
    lefts: list[_Left]
    alias: str = ""
    using: bool = False
    table: Optional[str] = None
    query: Optional["_Query"] = None
    #: A WITH no longer read (used at too many places).
    lost: bool = False
    conds: list[_Cond] = field(default_factory=list)
    dead: bool = False
    #: The conditions known from join keys (none is added twice).
    known: Optional[set[str]] = None


@dataclass
class _Out:
    """A column of a result; `node` a column of the FROM, its day, its COALESCE or a value (None: worked out)."""
    name: str
    node: Optional[tuple]
    item: list[Token]
    #: The name given to it ("" for none).
    title: str = ""


_UNSET: Any = object()


@dataclass(eq=False)
class _Core:
    """One SELECT (each of a UNION)."""
    #: The SELECT around it, when it is a subquery of an expression.
    parent: Optional["_Core"]
    span: tuple[int, int]
    items: list[list[Token]] = field(default_factory=list)
    sources: list[_Source] = field(default_factory=list)
    #: The ONs, each with the LEFT JOIN whose right rows it chooses (an inner join: the one it is on the right of).
    ons: list[tuple[list[Token], Optional[_Left]]] = field(default_factory=list)
    where: list[Token] = field(default_factory=list)
    group: list[list[Token]] = field(default_factory=list)
    having: list[Token] = field(default_factory=list)
    #: GROUP BY, HAVING or an aggregate.
    grouped: bool = False
    windowed: bool = False
    #: The names of its WINDOW (folded) → what is in their parentheses.
    named: dict[str, list[Token]] = field(default_factory=dict)
    #: A RIGHT or FULL JOIN (its conditions stay).
    blocked: bool = False
    #: Not understood.
    opaque: bool = False
    #: The subqueries of its expressions, by the place of their "(".
    subs: dict[int, "_Query"] = field(default_factory=dict)
    #: Where the subqueries of its FROM are.
    froms: list[tuple[int, int]] = field(default_factory=list)
    outs: Any = _UNSET


@dataclass(eq=False)
class _Query:
    span: tuple[int, int]
    scope: Optional["_Scope"]
    cores: list[_Core] = field(default_factory=list)
    limited: bool = False
    #: The column names a WITH gives it.
    columns: Optional[list[str]] = None
    recursive: bool = False
    #: The conditions from outside (None: not yet, or used nowhere).
    given: Optional[list[_Cond]] = None
    #: No row is wanted.
    dead: bool = False
    #: Named where the SQL is not understood.
    stray: bool = False
    #: The keys of a subquery of an expression (values of the tables outside).
    semi: list[_Cond] = field(default_factory=list)
    names: Any = _UNSET
    cte: Optional["_Cte"] = None
    #: A join in parentheses with a name (read with SELECT * FROM before it).
    joined: bool = False
    asks: dict[int, int] = field(default_factory=dict)


@dataclass(eq=False)
class _Cte:
    """One of a WITH, read at each place that uses it."""
    name: str
    scope: "_Scope"
    parent: Optional[_Core]
    columns: Optional[list[str]] = None
    span: tuple[int, int] = (0, 0)
    #: The one being read (it is a WITH RECURSIVE when it uses itself).
    open: Optional[_Query] = None
    used: bool = False
    #: Read as one used from where the SQL is not understood ("stray"), or used nowhere ("unused").
    extra: str = ""


@dataclass
class _Scope:
    ctes: dict[str, _Cte]
    up: Optional["_Scope"]


class _Unreadable(Exception):
    pass


_CLAUSES = ["SELECT", "FROM", "WHERE", "GROUP", "HAVING", "WINDOW", "ORDER", "LIMIT"]
_SETS = {"UNION", "INTERSECT", "EXCEPT"}
#: At how many places WITHs are read (the tables of the rest are read whole).
_MOST = 100
_JOIN_WORDS = {"JOIN", "INNER", "LEFT", "CROSS", "NATURAL", "RIGHT", "FULL", "OUTER"}
#: Functions of many rows (with fewer rows first, the rows left would have other values).
_AGGREGATES = {"count", "sum", "total", "avg", "min", "max", "group_concat", "string_agg", "json_group_array", "json_group_object",
               "jsonb_group_array", "jsonb_group_object", "median", "percentile", "percentile_cont", "percentile_disc"}
_NONE: Token = ("", "")
_OPEN: Token = ("punct", "(")
_CLOSE: Token = ("punct", ")")
_STAR: Token = ("other", "*")


def _named(t: Token) -> bool:
    return t[0] in ("word", "qid")


def _at(toks: list[Token], i: int) -> Token:
    return toks[i] if 0 <= i < len(toks) else _NONE


def _word(t: Token, *words: str) -> bool:
    return t[0] == "word" and t[1].upper() in words


def _closing(toks: list[Token], at: int, end: Optional[int] = None) -> int:
    """The place of the ")" of the "(" at `at` (-1 for none)."""
    depth = 0
    for i in range(at, len(toks) if end is None else end):
        depth += (toks[i] == _OPEN) - (toks[i] == _CLOSE)
        if not depth:
            return i
    return -1


def _over(toks: list[Token], at: int) -> bool:
    """Whether the function whose "(" is at `at` is a window function (… OVER, a FILTER (…) between them too)."""
    i = _closing(toks, at) + 1
    if _word(_at(toks, i), "FILTER") and _at(toks, i + 1) == _OPEN:
        i = _closing(toks, i + 1) + 1
    return _word(_at(toks, i), "OVER")


def _unwrap(toks: list[Token]) -> list[Token]:
    """The tokens without the parentheses around them all."""
    while len(toks) > 2 and toks[0] == _OPEN and not selects(toks[1]) and _closing(toks, 0) == len(toks) - 1:
        toks = toks[1:-1]
    return toks


def _column_at(toks: list[Token], i: int) -> Optional[tuple[tuple, int]]:
    """The column (or alias.column) that starts at `i`, and the place after it."""
    if not _named(_at(toks, i)):
        return None
    if _at(toks, i + 1) == ("punct", "."):
        return (("col", token_name(*toks[i]), token_name(*toks[i + 2])), i + 3) if _named(_at(toks, i + 2)) else None
    return ("col", None, token_name(*toks[i])), i + 1


def _commas(toks: list[Token]) -> list[list[Token]]:
    out: list[list[Token]] = [[]]
    depth = 0
    for t in toks:
        depth += opens(t) - closes(t)
        if not depth and t == ("punct", ","):
            out.append([])
        else:
            out[-1].append(t)
    return out


class _Reader:
    """Reads the tokens of a SQL as a tree."""

    def __init__(self, toks: list[Token], known: Known):
        self.toks = toks
        self.known = known
        #: The uses, in the order read.
        self.sources: list[_Source] = []
        self.ctes: list[_Cte] = []
        #: The names (folded) of where the SQL is not understood.
        self.loose: set[str] = set()
        #: The WITHs used from there (every row is wanted).
        self.strays: list[_Query] = []
        self._copies = 0
        #: Where each token is (a piece of the SQL has the SQL's own token objects).
        self._places = {id(t): i for i, t in enumerate(toks)}

    def place(self, t: Token) -> int:
        return self._places.get(id(t), -1)

    def all(self, end: int) -> _Query:
        """The whole SQL."""
        root = self.query(0, end, None, None)
        again = True
        while again:
            again = False
            for cte in list(self.ctes):
                extra = "stray" if cte.name in self.loose else "" if cte.used else "unused"
                if not extra or cte.extra in ("stray", extra):
                    continue
                cte.extra, again = extra, True
                try:
                    q = self._copy(cte)
                except _Unreadable:
                    self._lose(*cte.span)
                    continue
                q.stray = extra == "stray"
                if q.stray:
                    self.strays.append(q)
        return root

    def _lose(self, start: int, end: int) -> None:
        self.loose |= {fold(token_name(*t)) for t in self.toks[start:end] if _named(t)}

    def _copy(self, cte: _Cte) -> _Query:
        q = cte.open = _Query(cte.span, cte.scope)
        try:
            read = self.query(*cte.span, cte.scope, cte.parent)
        finally:
            cte.open = None
        q.cores, q.limited, q.columns, q.cte = read.cores, read.limited, cte.columns, cte
        return q

    def _use(self, cte: _Cte) -> Optional[_Query]:
        """What is in a WITH, for one place that uses it (the same one inside itself; None when there are too many)."""
        cte.used = True
        if cte.open:
            return cte.open
        self._copies += 1
        if self._copies > _MOST:
            self.loose.add(cte.name)
            return None
        return self._copy(cte)

    def query(self, start: int, end: int, up: Optional[_Scope], parent: Optional[_Core]) -> _Query:
        toks, scope, i = self.toks, up, start
        if _at(toks, i) == ("kw", "WITH"):
            i, scope = self._with(i + 1, end, up, parent)
        q, depth, first = _Query((start, end), up), 0, i
        for j in range(i, end + 1):
            if j < end:
                depth += opens(toks[j]) - closes(toks[j])
                if depth < 0:
                    raise _Unreadable
                if depth or toks[j][0] != "kw" or toks[j][1] not in _SETS:
                    continue
            elif depth:
                raise _Unreadable
            q.cores.append(self.core(first, j, scope, parent))
            first = j + 2 if _at(toks, j + 1) == ("kw", "ALL") else j + 1
        depth = 0
        for j in range(i, end):
            depth += opens(toks[j]) - closes(toks[j])
            q.limited = q.limited or (not depth and toks[j] == ("kw", "LIMIT"))
        return q

    def _with(self, i: int, end: int, up: Optional[_Scope], parent: Optional[_Core]) -> tuple[int, _Scope]:
        toks = self.toks
        if _word(_at(toks, i), "RECURSIVE") and _at(toks, i + 1) not in (("kw", "AS"), _OPEN):
            i += 1
        scope = _Scope({}, up)
        while True:
            if i >= end or not _named(toks[i]):
                raise _Unreadable
            cte = _Cte(fold(token_name(*toks[i])), scope, parent)
            i += 1
            if _at(toks, i) == _OPEN:
                close = _closing(toks, i, end)
                names = _commas(toks[i + 1:close])
                if close < 0 or any(len(x) != 1 or not _named(x[0]) for x in names):
                    raise _Unreadable
                cte.columns = [token_name(*x[0]) for x in names]
                i = close + 1
            if _at(toks, i) != ("kw", "AS"):
                raise _Unreadable
            i += 1
            if _at(toks, i) == ("kw", "NOT"):
                i += 1
            if _word(_at(toks, i), "MATERIALIZED"):
                i += 1
            close = _closing(toks, i, end) if _at(toks, i) == _OPEN else -1
            if close < 0 or cte.name in scope.ctes:
                raise _Unreadable
            scope.ctes[cte.name] = cte
            cte.span = (i + 1, close)
            self.ctes.append(cte)
            i = close + 1
            if _at(toks, i) != ("punct", ","):
                return i, scope
            i += 1

    def core(self, start: int, end: int, scope: Optional[_Scope], parent: Optional[_Core]) -> _Core:
        """One SELECT; one not understood is opaque, all its names loose."""
        core = _Core(parent, (start, end))
        before = len(self.sources)
        try:
            if _at(self.toks, start) == ("kw", "VALUES"):
                self._subqueries(core, start + 1, end, scope)
            else:
                self._select(core, start, end, scope)
            return core
        except _Unreadable:
            del self.sources[before:]
            self._lose(start, end)
            return _Core(parent, (start, end), opaque=True)

    def _select(self, core: _Core, start: int, end: int, scope: Optional[_Scope]) -> None:
        toks = self.toks
        marks: list[tuple[str, int]] = []
        depth = 0
        for i in range(start, end):
            t = toks[i]
            if opens(t):
                depth += 1
            elif closes(t):
                depth -= 1
            elif not depth:
                if t == ("punct", ";"):
                    raise _Unreadable
                if t[0] == "kw" and (t[1] in _CLAUSES or t[1] in ("WITH", "VALUES")):
                    marks.append((t[1], i))
        # Each clause once and in order (an IS DISTINCT FROM, a column named window … are not understood here).
        order = [_CLAUSES.index(n) if n in _CLAUSES else -1 for n, _i in marks]
        if not marks or marks[0] != ("SELECT", start) or -1 in order or any(b <= a for a, b in zip(order, order[1:])):
            raise _Unreadable
        spans: dict[str, tuple[int, int]] = {}
        for k, (n, i) in enumerate(marks):
            if n in ("GROUP", "ORDER") and _at(toks, i + 1) != ("kw", "BY"):
                raise _Unreadable
            # WINDOW may also be a column's name: only `WINDOW w AS (` is the clause.
            if n == "WINDOW" and not (_named(_at(toks, i + 1)) and _at(toks, i + 2) == ("kw", "AS")):
                raise _Unreadable
            spans[n] = (i + (2 if n in ("GROUP", "ORDER") else 1), marks[k + 1][1] if k + 1 < len(marks) else end)
        a, b = spans["SELECT"]
        if _at(toks, a) in (("kw", "DISTINCT"), ("kw", "ALL")):
            a += 1
        spans["SELECT"] = (a, b)
        core.items = _commas(toks[a:b])
        if "FROM" in spans:
            self._from(core, *spans["FROM"], scope)
        if "WHERE" in spans:
            core.where = toks[slice(*spans["WHERE"])]
        if "GROUP" in spans:
            core.group = _commas(toks[slice(*spans["GROUP"])])
        if "HAVING" in spans:
            core.having = toks[slice(*spans["HAVING"])]
        core.grouped = "GROUP" in spans or "HAVING" in spans
        for w in _commas(toks[slice(*spans["WINDOW"])]) if "WINDOW" in spans else []:
            if not _named(w[0]) or w[1:3] != [("kw", "AS"), _OPEN] or _closing(w, 2) != len(w) - 1:
                raise _Unreadable
            core.named[fold(token_name(*w[0]))] = w[3:-1]
        for n, r in spans.items():
            if n == "FROM":
                continue
            self._subqueries(core, *r, scope)
            for i in self.outside(core, r):
                if toks[i][0] != "word":
                    continue
                after = _at(toks, i + 1)
                if _word(toks[i], "OVER") and (after == _OPEN or _named(after)):
                    core.windowed = True
                elif after == _OPEN and toks[i][1].lower() in _AGGREGATES and not _over(toks, i + 1):
                    core.grouped = True

    def outside(self, core: _Core, span: tuple[int, int]) -> Iterator[int]:
        """The places of the tokens of the span, those of its subqueries left out."""
        i, end = span
        while i < end:
            if i in core.subs:
                i = _closing(self.toks, i)
            else:
                yield i
            i += 1

    def _subqueries(self, core: _Core, start: int, end: int, scope: Optional[_Scope]) -> None:
        """The subqueries of an expression, and the names of its `IN table`s."""
        toks, i = self.toks, start
        while i < end:
            if toks[i] == ("kw", "IN") and _named(_at(toks, i + 1)):
                self.loose.add(fold(token_name(*toks[i + 1])))
            if toks[i] == _OPEN and selects(_at(toks, i + 1)):
                close = _closing(toks, i, end)
                if close < 0:
                    raise _Unreadable
                core.subs[i] = self.query(i + 1, close, scope, core)
                i = close
            i += 1

    def _from(self, core: _Core, start: int, end: int, scope: Optional[_Scope], lefts: tuple[_Left, ...] = ()) -> None:
        """The tables of a FROM (or of parentheses in it). `lefts`: the LEFT JOINs they are on the right of."""
        toks, i = self.toks, start
        left: Optional[_Left] = None
        using, first = False, True

        def at(j: int) -> Token:
            return toks[j] if j < end else _NONE

        while True:
            before = len(core.sources)
            i = self._item(core, i, end, scope, (*lefts, left) if left else lefts)
            if at(i) in (("kw", "INDEXED"), ("kw", "NOT")):
                raise _Unreadable
            if at(i) == ("kw", "ON"):
                i += 1
                on, depth = i, 0
                while i < end:
                    t = toks[i]
                    if opens(t):
                        depth += 1
                    elif closes(t):
                        depth -= 1
                    elif not depth and (t == ("punct", ",") or (t[0] == "kw" and t[1] in _JOIN_WORDS)):
                        break
                    i += 1
                if i == on or first:
                    raise _Unreadable
                core.ons.append((toks[on:i], left or (lefts[-1] if lefts else None)))
                self._subqueries(core, on, i, scope)
            elif at(i) == ("kw", "USING"):
                close = _closing(toks, i + 1, end) if at(i + 1) == _OPEN else -1
                if close < 0 or first:
                    raise _Unreadable
                i = close + 1
                using = True
            for s in core.sources[before:]:
                s.using = s.using or using
            if i >= end:
                return
            first, left, using = False, None, False
            if at(i) == ("punct", ","):
                i += 1
                continue
            if at(i) == ("kw", "NATURAL"):
                using = True
                i += 1
            if at(i) in (("kw", "INNER"), ("kw", "CROSS")):
                i += 1
            elif at(i) in (("kw", "LEFT"), ("kw", "RIGHT"), ("kw", "FULL")):
                if at(i) == ("kw", "LEFT"):
                    left = _Left()
                else:
                    core.blocked = True
                i += 1
                if at(i) == ("kw", "OUTER"):
                    i += 1
            if at(i) != ("kw", "JOIN"):
                raise _Unreadable
            i += 1

    def _item(self, core: _Core, i: int, end: int, scope: Optional[_Scope], lefts: tuple[_Left, ...]) -> int:
        """One of a FROM (a table, a WITH, a subquery, a join in parentheses) with its alias; the place after it."""
        toks = self.toks
        s = _Source(core, list(lefts))

        def at(j: int) -> Token:
            return toks[j] if j < end else _NONE

        def alias(j: int) -> tuple[Optional[str], int]:
            if at(j) == ("kw", "AS"):
                j += 1
                if not _named(at(j)):
                    raise _Unreadable
            return (token_name(*at(j)), j + 1) if _named(at(j)) else (None, j)

        if at(i) == _OPEN:
            close = _closing(toks, i, end)
            if close < 0:
                raise _Unreadable
            inner = i + 1
            name, i = alias(close + 1)
            s.alias = name or ""
            if name is not None or selects(_at(toks, inner)):
                core.froms.append((inner, close))
            if selects(_at(toks, inner)):
                # A subquery of a FROM does not see the tables next to it (only the SELECTs around).
                s.query = self.query(inner, close, scope, core.parent)
            elif name is None:
                # (A JOIN B ON …), ((SELECT …)): the same as its tables written here.
                self._from(core, inner, close, scope, lefts)
                return i
            else:
                # (A JOIN B ON …) x is (SELECT * FROM A JOIN B ON …) x.
                joined = _Core(core.parent, (inner, close), items=[[_STAR]])
                s.query = _Query((inner, close), scope, [joined], joined=True)
                self._from(joined, inner, close, scope)
        else:
            if not _named(at(i)):
                raise _Unreadable
            name = token_name(*at(i))
            i += 1
            if at(i) == ("punct", "."):
                raise _Unreadable  # main.T
            if at(i) == _OPEN:
                # A table-valued function (json_each …).
                close = _closing(toks, i, end)
                if close < 0:
                    raise _Unreadable
                self._subqueries(core, i + 1, close, scope)
                i = close + 1
            else:
                cte, e = None, scope
                while e is not None and cte is None:
                    cte, e = e.ctes.get(fold(name)), e.up
                if cte is not None:
                    s.query = self._use(cte)
                    s.lost = s.query is None
                elif fold(name) in self.known:
                    s.table = fold(name)
            given, i = alias(i)
            s.alias = name if given is None else given
        core.sources.append(s)
        self.sources.append(s)
        return i


# ---- the conditions, down to the tables --------------------------------------------------------

#: The column's place in a condition known from a join key's other side.
_HOLE = ("col", None, "", None, 0)
#: Functions whose answer changes by themselves (a subquery with one is not answered first).
_MOVING = {"now", "random", "randomblob", "current_date", "current_time", "current_timestamp", "changes", "last_insert_rowid", "total_changes"}
#: Functions of the time now when they have no argument.
_CLOCKS = {"date", "time", "datetime", "julianday", "unixepoch", "strftime", "timediff"}
#: Aggregates whose answer has the order of the rows.
_LISTS = {"group_concat", "string_agg", "json_group_array", "json_group_object", "jsonb_group_array", "jsonb_group_object"}


class _Flow:
    """Brings each condition from where it is written to the tables it is about."""

    def __init__(self, toks: list[Token], known: Known, values: dict[str, Any]):
        self.reader = _Reader(toks, known)
        self.known = known
        self.values = values
        self.root: Optional[_Query] = None
        self.seq = 0
        self.kept: list[tuple[str, str]] = []
        #: The conditions of one use that are not sent.
        self.kept_of: dict[_Source, list[tuple[str, str]]] = {}
        #: The subqueries answered first: (SQL, text, the tables' uses, kind).
        self.asks: list[tuple[str, str, list[_Source], str]] = []
        self._busy: set[_Core] = set()
        end = len(toks) - 1 if toks and toks[-1] == ("punct", ";") else len(toks)
        try:
            if selects(_at(toks, 0)):
                self.root = self.reader.all(end)
        except _Unreadable:
            return

    # .... columns ....

    def columns(self, q: _Query) -> Optional[list[str]]:
        """The (folded) names of a query's columns; None when not known."""
        if q.columns is not None:
            return [fold(c) for c in q.columns]
        if q.names is _UNSET:
            outs = self.outs(q.cores[0])
            q.names = None if outs is None else [o.name for o in outs]
        return q.names

    def _names(self, s: _Source) -> Optional[Any]:
        """The names (folded) of a FROM's columns; None when not known."""
        if s.table is not None:
            return self.known[s.table][1]
        return self.columns(s.query) if s.query else None

    def outs(self, core: _Core) -> Optional[list[_Out]]:
        """The columns of a SELECT's result (its * written out); None when not known."""
        if core.outs is not _UNSET:
            return core.outs
        if core.opaque or not core.items or core in self._busy:
            return None
        self._busy.add(core)
        try:
            core.outs = self._expand(core)
            return core.outs
        finally:
            self._busy.discard(core)

    def _expand(self, core: _Core) -> Optional[list[_Out]]:
        out: list[_Out] = []

        def star(sources: list[_Source]) -> bool:
            for s in sources:
                names = self._names(s)
                # (The order of a set's names is not the table's.)
                if not names or isinstance(names, set):
                    return False
                times = Counter(list(names))
                out.extend(_Out(n, (self._fixed(s, n) or ("col", s.alias, n, s)) if times[n] == 1 else None, []) for n in names)
            return bool(sources)

        for item in core.items:
            if item == [_STAR]:
                # The * of a USING or a NATURAL JOIN has their columns once.
                if any(s.using for s in core.sources) or not star(core.sources):
                    return None
                continue
            if len(item) == 3 and _named(item[0]) and item[1:] == [("punct", "."), _STAR]:
                alias = fold(token_name(*item[0]))
                if not star([s for s in core.sources if fold(s.alias) == alias]):
                    return None
                continue
            expr, name = item, ""
            if len(item) > 1:
                last, before = item[-1], item[-2]
                if before == ("kw", "AS"):
                    name = last[1][1:-1] if last[0] == "str" else token_name(*last)
                    expr = item[:-2]
                elif _named(last) and before[0] not in ("op", "other") and before != ("punct", ".") \
                        and before not in [("kw", k) for k in ("AND", "OR", "NOT", "LIKE", "IN", "COLLATE", "IS")]:
                    name = token_name(*last)
                    expr = item[:-1]
            node = self._operand(expr, ("col", "head", "coal", "str", "num", "param", "now"))
            shown = name or (node[2] if node and node[0] == "col" else token_text(expr))
            out.append(_Out(fold(shown), node and self._bind(core, node, False), expr, name))
        return out

    def _operand(self, toks: list[Token], kinds: tuple[str, ...]) -> Optional[tuple]:
        """The tokens as one column or value of `kinds`; None for anything else."""
        try:
            parser = Parser(toks)
            node = settle(parser.operand(), self.values)
        except ValueError:
            return None
        return node if parser.i == len(toks) and node[0] in kinds else None

    def _find(self, core: _Core, c: tuple, aliases: bool) -> Optional[tuple]:
        """
        The column with the FROM it is of (of a SELECT around it too); None
        when that is not sure. `aliases`: the names given in the SELECT too
        (WHERE, GROUP BY).
        """
        _kind, qualifier, name = c[:3]
        k: Optional[_Core] = core

        def at(s: _Source) -> tuple:
            return self._fixed(s, name) or ("col", qualifier, name, s)

        while k is not None:
            if k.opaque:
                return None
            if qualifier is not None:
                mine = [s for s in k.sources if fold(s.alias) == fold(qualifier)]
                if mine:
                    return at(mine[0]) if len(mine) == 1 else None
                k = k.parent
                continue
            lists = [self._names(s) for s in k.sources]
            if any(x is None for x in lists):
                return at(k.sources[0]) if len(k.sources) == 1 and k.parent is None else None
            found = [s for s, names in zip(k.sources, lists) if fold(name) in names]
            if found:
                return at(found[0]) if len(found) == 1 else None
            if aliases or k is not core:
                outs = [o for o in self.outs(k) or [] if o.name == fold(name)]
                if outs:
                    return outs[0].node if k is core and len(outs) == 1 else None
            k = k.parent
        # A name of nothing (rowid …) is taken as the only table's (it says why it is not sent).
        return at(core.sources[0]) if core.parent is None and len(core.sources) == 1 else None

    def _single(self, q: _Query) -> bool:
        """Whether the query has always one row, of values only (SELECT :d AS d)."""
        c = q.cores[0]
        return len(q.cores) == 1 and not (q.limited or q.recursive or c.opaque or c.blocked or c.where or c.ons or c.grouped) \
            and all(s.query is not None and not s.lefts and self._single(s.query) for s in c.sources)

    def _fixed(self, s: _Source, name: str) -> Optional[tuple]:
        """The value of a column that is the same in every row (`d` of WITH p AS (SELECT :d AS d)); None where a join may make it NULL."""
        q = s.query
        if q is None or s.lefts or s.core.blocked or len(q.cores) != 1 or q.recursive or q.cores[0].opaque:
            return None
        i = self._only(q, name)
        outs = self.outs(q.cores[0]) if i >= 0 else None
        node = outs[i].node if outs and i < len(outs) else None
        return node if node and not columns_of(node) else None

    def _bind(self, core: _Core, tree: tuple, aliases: bool = True) -> Optional[tuple]:
        """The tree with the FROM of each column (None when one is not sure)."""
        return _swap(tree, lambda c: c if len(c) > 3 else self._find(core, c, aliases))

    def _index(self, q: _Query, name: str) -> int:
        names = self.columns(q) or []
        return names.index(fold(name)) if fold(name) in names else -1

    def _only(self, q: _Query, name: str) -> int:
        """The place of the only column of that name (-1 for none, or two)."""
        return self._index(q, name) if (self.columns(q) or []).count(fold(name)) == 1 else -1

    def origin(self, s: _Source, name: str) -> Optional[tuple[_Source, str, bool]]:
        """
        The use of a table and its column whose values the column's all are
        (through a GROUP BY or a LIMIT too), and whether a LEFT JOIN adds NULLs.
        """
        if s.table is not None:
            return s, name, False
        return self._origin_of(s.query, self._index(s.query, name)) if s.query else None

    def _origin_of(self, q: _Query, index: int) -> Optional[tuple[_Source, str, bool]]:
        if index < 0 or len(q.cores) != 1 or q.recursive or q.cores[0].opaque:
            return None
        outs = self.outs(q.cores[0])
        node = outs[index].node if outs and index < len(outs) else None
        if not node or node[0] != "col" or node[3].core is not q.cores[0]:
            return None
        found = self.origin(node[3], node[2])
        return found and (found[0], found[1], found[2] or q.cores[0].blocked or bool(node[3].lefts))

    def _origin_from(self, f: _From) -> Optional[tuple[_Source, str, bool]]:
        return self.origin(f.source, f.column) if f.source else self._origin_of(f.query, f.index)

    def _kind(self, node: Optional[tuple], solid: bool = False) -> str:
        """
        What the values are (whether the SELECTs of a UNION compare the same):
        "number", "value" (a number written), "text", "null", "". `solid`: of
        columns of a type only (a value, or one worked out, is compared by the
        type of the other side).
        """
        if node is None:
            return ""
        if node[0] != "col":
            return "" if solid else {"head": "text", "str": "text", "num": "value"}.get(node[0], "")
        name, s = node[2], node[3]
        if s.table is not None:
            names = self.known[s.table][1]
            kind = names.get(fold(name)) if isinstance(names, dict) else None
            return "text" if kind == "TEXT" else "number" if kind in ("INTEGER", "REAL") else ""
        i = self._index(s.query, name) if s.query and not s.query.recursive else -1
        return self._kind_of(s.query, i, solid) if i >= 0 else ""

    def _kind_of(self, q: _Query, index: int, solid: bool = False) -> str:
        """That of a column of a query's result, when it is the same in all its SELECTs."""
        kinds = set() if q.recursive else {self._kind_at(c, index, solid) for c in q.cores}
        return kinds.pop() if len(kinds) == 1 else ""

    def _kind_at(self, core: _Core, index: int, solid: bool = False) -> str:
        outs = self.outs(core)
        o = outs[index] if outs and 0 <= index < len(outs) else None
        if not solid and o is not None and o.item == [("kw", "NULL")]:
            return "null"
        return self._kind(o.node if o else None, solid)

    # .... conditions ....

    def run(self) -> None:
        """
        From the inside out, each query's own WHERE and ONs to its FROM; then
        from the outside in, what comes from outside added and handed on. Each
        time a join key's side gets the conditions of the other (those of an
        inner WHERE go out the first time, those from outside in the second).
        """
        if self.root is None:
            return
        self.root.given = []
        order: list[_Query] = []
        state: dict[_Query, str] = {}

        def visit(q: _Query) -> None:
            state[q] = "open"
            for c in q.cores:
                for n in [s.query for s in c.sources] + list(c.subs.values()):
                    if n is None:
                        continue
                    if state.get(n) == "open":
                        n.recursive = True
                    elif n not in state:
                        visit(n)
            state[q] = "done"
            order.append(q)

        visit(self.root)
        for q in self.reader.strays:
            if q not in state:
                visit(q)
        # A WITH nobody uses wants no row.
        used = {c for q in order for c in q.cores}
        for s in self.reader.sources:
            if s.core not in used:
                s.dead = True
        for q in order:
            for c in q.cores:
                self._own(c)
                self._infer(c)
        for q in reversed(order):
            self._deliver(q)
            for c in q.cores:
                self._infer(c)
                for s in c.sources:
                    if s.query and s.query.given is None:
                        s.query.given, s.query.dead = s.conds, s.dead
                for sub in c.subs.values():
                    sub.given = [*sub.semi, *self._inside(sub)]

    # .... what a join key's other side says ....

    def _facts(self, f: _From, depth: int = 0) -> list[tuple[tuple, bool]]:
        """
        The conditions a column's values always meet (_HOLE for the column),
        each with whether it says the value itself (the same whatever the
        column's type).
        """
        out: list[tuple[tuple, bool]] = []
        if depth > 12:
            return out
        if f.source:
            s, name = f.source, fold(f.column)
            for c in s.conds:
                if c.tree[0] != "key" and all(x[3] is s and fold(x[2]) == name for x in columns_of(c.tree)):
                    out.append((_swap(c.tree, lambda _c: _HOLE), False))
            if s.query and not s.query.recursive:
                out += self._facts(_From(query=s.query, index=self._index(s.query, name)), depth + 1)
            return out
        q = f.query
        if f.index < 0 or q.recursive:
            return out
        arms: list[list[tuple[tuple, bool]]] = []
        for core in q.cores:
            if core.opaque or core.blocked:
                return []
            if core.sources and all(s.dead for s in core.sources):
                continue  # a SELECT without rows
            outs = self.outs(core)
            node = outs[f.index].node if outs and f.index < len(outs) else None
            if node is None:
                return []
            if node[0] == "col":
                arms.append(self._facts(_From(node[3], node[2]), depth + 1) if node[3].core is core else [])
            else:
                arms.append([] if columns_of(node) else [(("cmp", "=", _HOLE, node), True)])
        if len(arms) == 1:
            return arms[0]
        if not arms or len(arms) > 6 or not all(arms):
            return []
        fixed = all(any(x[1] for x in a) for a in arms)
        if not fixed and any(x[1] for a in arms for x in a):
            return []
        return [(("or", [("and", [x[0] for x in a]) if len(a) > 1 else a[0][0] for a in arms]), fixed)]

    @staticmethod
    def _same_way(fact: tuple[tuple, bool], mine: str, theirs: str) -> bool:
        """Whether a condition of one column means the same for the other (of the same type; a LIKE of numbers depends on how they are written)."""
        return fact[1] or bool(mine and mine == theirs and not (mine == "number" and has(fact[0], "like")))

    def _infer(self, core: _Core) -> None:
        """The conditions of a join key's other side, for its own (A.K = B.K and A.K = 3: B.K = 3; to the next one's too)."""
        for _n in range(8):
            again = False
            for s in core.sources:
                for c in list(s.conds):
                    if c.tree[0] != "key" or c.tree[2].nulls:
                        continue
                    target, f = c.tree[1], c.tree[2]
                    mine = self._kind(target, True)
                    theirs = self._kind(("col", None, f.column, f.source), True) if f.source else self._kind_of(f.query, f.index, True)
                    for fact in self._facts(f):
                        if not self._same_way(fact, mine, theirs):
                            continue
                        if s.known is None:
                            s.known = set()
                            for x in s.conds:
                                names = {fold(y[2]) for y in columns_of(x.tree)} if x.tree[0] != "key" else set()
                                if len(names) == 1:
                                    s.known.add(f"{names.pop()} {_swap(x.tree, lambda _c: _HOLE)!r}")
                        sign = f"{fold(target[2])} {fact[0]!r}"
                        if sign in s.known or len(s.known) > 40:
                            continue
                        s.known.add(sign)
                        s.conds.append(_Cond(_swap(fact[0], lambda _c, t=target: t), "", self._next(), True))
                        again = True
            if not again:
                return

    def _inside(self, sub: _Query) -> list[_Cond]:
        """The conditions of F for the column of the subquery of an `F IN (SELECT G …)`."""
        out: list[_Cond] = []
        for c in sub.semi:
            f = c.tree[2]
            mine = self._kind_of(sub, 0, True)
            theirs = self._kind(("col", None, f.column, f.source), True) if f.source else ""
            for fact in self._facts(f):
                if not self._same_way(fact, mine, theirs):
                    continue
                tree = fact[0]
                if f.nulls:
                    # NOT IN: only when F is not NULL (its conditions leave NULL out); the rows of NULL stay.
                    found = self._origin_from(f)
                    if found is None or found[2] or not null_rejected(tree, self.values):
                        continue
                    tree = ("or", [tree, ("null", _HOLE, False)])
                out.append(_Cond(tree, "", self._next(), True))
        return out

    # .... subqueries answered first ....

    def _ask(self, q: _Query, index: int) -> int:
        """The number (of `asks`) of a SQL for the values of a column of the query's result; -1 when it cannot be answered alone."""
        if index not in q.asks:
            made = self._ask_of(q, index)
            q.asks[index] = len(self.asks) if made else -1
            if made:
                self.asks.append(made)
        return q.asks[index]

    def _ask_of(self, q: _Query, index: int) -> Optional[tuple[str, str, list[_Source], str]]:
        if index < 0 or q.recursive or q.stray:
            return None
        toks = self.reader.toks
        kind, sources = self._ask_kind(q, index), self._uses(q)
        if not kind or not sources or not self._steady(q):
            return None
        first = self.outs(q.cores[0])
        alone = not q.cte and not q.joined and all(len(self.outs(c) or []) == 1 for c in q.cores)
        names = self.columns(q) or []
        name = names[index] if index < len(names) else ""

        def plain(n: str) -> bool:
            return bool(n) and "]" not in n

        # Only a column that can be chosen by its name (one given to it, or a column's own).
        if q.columns is not None:
            own = q.columns[index] if index < len(q.columns) else ""
        else:
            o = first[index] if first and index < len(first) else None
            own = o.title or (name if o.node and o.node[0] == "col" else "") if o else ""
        if not alone and (not plain(own) or names.count(name) != 1):
            return None

        def write(part: list[Token]) -> str:
            return " ".join(f"[{token_name(k, v)}]" if k == "qid" else v for k, v in part)

        used_toks = [] if q.cte else list(toks[slice(*q.span)])
        if q.cte:
            scope, sql, wanted = q.cte.scope, f"SELECT DISTINCT [{own}] FROM [{q.cte.name}]", {q.cte.name}
        else:
            scope, sql, wanted = q.scope, write(used_toks), set()
        if q.joined:
            sql = f"SELECT * FROM {sql}"
        if not alone and not q.cte:
            sql = f"SELECT DISTINCT [{own}] FROM ({sql})"
        wanted |= {fold(token_name(*t)) for t in used_toks if _named(t)}
        while scope is not None:
            used: list[_Cte] = []
            again = True
            while again:
                again = False
                for c in scope.ctes.values():
                    if c.name in wanted and c not in used:
                        used.append(c)
                        again = True
                        inner = toks[slice(*c.span)]
                        used_toks += inner
                        wanted |= {fold(token_name(*t)) for t in inner if _named(t)}
            if used:
                if any(not plain(c.name) or any(not plain(n) for n in c.columns or []) for c in used):
                    return None
                heads = [f"[{c.name}]{'(' + ', '.join(f'[{n}]' for n in c.columns) + ')' if c.columns else ''} AS ({write(toks[slice(*c.span)])})"
                         for c in scope.ctes.values() if c in used]
                sql = f"WITH {', '.join(heads)} " + (f"SELECT * FROM ({sql})" if sql.startswith("WITH ") else sql)
            scope = scope.up
        if any(self._moving(used_toks, i) for i in range(len(used_toks))):
            return None
        return sql, f"WITH の {q.cte.name}" if q.cte else f"副問い合わせ {token_text(toks[slice(*q.span)])}", sources, kind

    def _moving(self, toks: list[Token], i: int) -> bool:
        """Whether the token's answer may change each time (or it cannot be written again)."""
        kind, value = toks[i]
        if kind == "qid":
            return "]" in token_name(kind, value)
        if kind == "str":
            return value[1:-1].strip().lower() == "now"
        if kind == "param":
            return not value.startswith(":") or str(self.values.get(value[1:]) or "").strip().lower() == "now"
        if (kind, value) == ("kw", "IN"):
            return _named(_at(toks, i + 1))  # IN table (which one is not known here)
        if kind != "word":
            return False
        name = value.lower()
        if name in _MOVING:
            return True
        return name in _CLOCKS and _at(toks, i + 1) == _OPEN and _CLOSE in (_at(toks, i + 2), _at(toks, i + 3) if name == "strftime" else _NONE)

    def _ask_kind(self, q: _Query, index: int) -> str:
        """The type the values of a column of the result are compared by ("" when it is not one)."""
        solid = self._kind_of(q, index, True)
        if solid in ("text", "number"):
            return solid

        def loose(core: _Core) -> bool:
            outs = self.outs(core)
            o = outs[index] if outs and index < len(outs) else None
            if o is None:
                return False
            if o.node:
                if o.node[0] != "col":
                    return True
                s = o.node[3]
                return s.core is core and s.query is not None and self._ask_kind(s.query, self._index(s.query, o.node[2])) == "none"
            # A function, something worked out, a value: no type (a CAST, a column in parentheses, a COLLATE are not looked into).
            a, b = _at(o.item, 0), _at(o.item, 1)
            return ("kw", "COLLATE") not in o.item and ((a[0] == "word" and b == _OPEN) or a == ("kw", "CASE")
                                                        or (_named(a) and b[0] in ("op", "other")))

        return "none" if index >= 0 and not q.recursive and q.cores and all(loose(c) for c in q.cores) else ""

    def _uses(self, q: _Query) -> Optional[list[_Source]]:
        """The tables used inside the query (None when something in it is not known)."""
        out: list[_Source] = []
        for c in q.cores:
            if c.opaque:
                return None
            for s in c.sources:
                if s.lost or (s.table is not None and s.table in self.reader.loose):
                    return None
                if s.table is not None:
                    out.append(s)
            for n in [s.query for s in c.sources] + list(c.subs.values()):
                if n is None:
                    continue
                inner = None if n.recursive else self._uses(n)
                if inner is None:
                    return None
                out += inner
        return out

    def _steady(self, q: _Query, first: bool = False) -> bool:
        """
        Whether the rows chosen do not depend on the order the tables are
        gone through: what does (LIMIT, a window function, a column neither
        grouped nor aggregated) only in a query without joins. `first`: only
        its first row is used (compared with as a value).
        """
        def chain(x: _Query) -> bool:
            return all(len(c.sources) <= 1 and not c.subs and all(s.query is None or chain(s.query) for s in c.sources) for c in x.cores)

        for c in q.cores:
            loose = q.limited or self._windows(c) is not None or ((self._bare(c) or (first and bool(c.group))) if self._gathers(c) else first)
            if loose and not chain(q):
                return False
            if any(n is not None and not self._steady(n) for n in [s.query for s in c.sources] + list(c.subs.values())):
                return False
        return True

    def _bare(self, core: _Core) -> bool:
        """Whether a SELECT that groups has a column neither grouped nor aggregated (of some row), or an aggregate with an order."""
        keys, outs = self._group_keys(core), self.outs(core)
        if outs is None:
            lists = [[t for item in core.items for t in item]]
        else:
            lists = [o.item for o in outs]
            if any(not o.item and (o.node is None or (columns_of(o.node) and self._same(o.node) not in keys)) for o in outs):
                return True  # a column of a *
        for toks in [*lists, core.having]:
            i = 0
            while i < len(toks):
                if self.reader.place(toks[i]) in core.subs:
                    return True
                if toks[i][0] == "word" and _at(toks, i + 1) == _OPEN:
                    name = toks[i][1].lower()
                    if name in _LISTS:
                        return True
                    if name in _AGGREGATES:
                        i = _closing(toks, i + 1)
                    i += 1
                    continue
                at = _column_at(toks, i)
                if at is None:
                    i += 1
                    continue
                node = self._bind(core, at[0])
                if node is None or (columns_of(node) and self._same(node) not in keys):
                    return True
                i = at[1]
        return False

    # .... each condition to its table ....

    def _keep(self, text: str, why: str, s: Optional[_Source] = None) -> None:
        (self.kept_of.setdefault(s, []) if s is not None and s.table is not None else self.kept).append((text, why))

    def _next(self) -> int:
        self.seq += 1
        return self.seq

    def _own(self, core: _Core) -> None:
        if core.blocked:
            for toks in [core.where] + [on for on, _left in core.ons]:
                if toks:
                    self._keep(token_text(toks), WHY_JOIN)
            return
        for piece in split_and(core.where):
            self._add(core, piece, None)
        # The ON of an inner join is a WHERE; that of a LEFT JOIN narrows its right table only.
        for on, left in core.ons:
            for piece in split_and(on):
                self._add(core, piece, left)

    def _add(self, core: _Core, whole: list[Token], right: Optional[_Left]) -> None:
        """One condition; `right`: it is of the ON of that LEFT JOIN (it chooses the rows of its right side)."""
        piece = _unwrap(whole)
        if len(piece) < len(whole):
            inner = split_and(piece)
            if len(inner) > 1:
                for x in inner:
                    self._add(core, x, right)
                return
        if ("kw", "SELECT") in piece and self._semi(core, piece, right):
            return
        try:
            tree = settle(Parser(piece, lambda i, many: self._sub(core, piece[i], many)).parse(), self.values)
        except ValueError:
            return self._keep(token_text(piece), WHY_PARSE)
        for p in flat(tree):
            self._put(core, _Cond(p, tree_sql(p, sqlite_operand) or token_text(piece), self._next()), right)

    def _sub(self, core: _Core, start: Token, many: bool) -> tuple:
        """A subquery in a condition: a value (SELECT d FROM p), or one answered first; ValueError for others."""
        q = core.subs.get(self.reader.place(start))
        if q is None:
            raise ValueError("subquery")
        outs = self.outs(q.cores[0]) if not many and self._single(q) else None
        if outs and len(outs) == 1 and outs[0].node and not columns_of(outs[0].node):
            return outs[0].node
        number = self._ask(q, 0)
        if number < 0 or not (many or self._steady(q, True)):
            raise ValueError("subquery")
        return ("late", number, "list" if many else "value")

    def _alike(self, p: tuple) -> bool:
        """Whether a condition with an answer had first is the same as with the value written (the types are alike)."""
        good = True

        def see(x: tuple, _positive: bool) -> tuple:
            nonlocal good
            every = operands(x)
            for o in every:
                if o[0] != "late":
                    continue
                kind = self.asks[o[1]][3]
                for y in every:
                    if columns_of(y) and kind != "none" and (self._kind(y, True) != kind if y[0] == "col" else kind != "text"):
                        good = False
            return x

        each(p, see)
        return good

    def _put(self, core: _Core, cond: _Cond, right: Optional[_Left]) -> None:
        """A condition of the WHERE (or of the ON of the LEFT JOIN `right`) to one of the FROM."""
        def keep(why: str, s: Optional[_Source] = None) -> None:
            if not cond.derived and cond.tree[0] != "key":
                self._keep(cond.text, why, s)

        if not columns_of(cond.tree):
            # Of values only, and not true: no row of this SELECT (of the right side) is wanted.
            if constant_of(cond.tree, self.values) in (0, None):
                for s in core.sources:
                    s.dead = s.dead or right is None or right in s.lefts
            return None
        p = self._bind(core, cond.tree)
        if p is None:
            return keep(WHY_WHICH)
        if p[0] != "key":
            p = opened(p, self.values, lambda c: self._kind(c, True))
            if p is None or not self._alike(p):
                return keep(WHY_PARSE)
        if not columns_of(p):
            # The name given to a value (SELECT 3 AS X … WHERE X = 3).
            return self._put(core, replace(cond, tree=p), right)
        found = [c[3] for c in columns_of(p)]
        if p[0] == "cmp" and p[1] == "=" and p[2][0] == "col" and p[3][0] == "col" and found[0] is not found[1]:
            for mine, other in ((p[3], p[2]), (p[2], p[3])):
                if mine[3].core is core and (right is None or right in mine[3].lefts):
                    self._key(mine, _From(other[3], other[2]))
            return None
        if any(s.core is not core for s in found):
            return keep(WHY_OUTER)
        s = found[0]
        if any(x is not s for x in found):
            return keep(WHY_TWO)
        if right is not None and right not in s.lefts:
            return keep(WHY_ON, s)
        # A LEFT JOIN after this condition fills the missing rows with NULL.
        if len(s.lefts) > (s.lefts.index(right) + 1 if right else 0) and p[0] != "key" and not null_rejected(p, self.values):
            return keep(WHY_NULL, s)
        s.conds.append(replace(cond, tree=p))
        return None

    def _key(self, target: tuple, f: _From) -> None:
        """A join key: the target's value is one of those of `f`."""
        target[3].conds.append(_Cond(("key", target, f), "", self._next()))

    def _semi(self, core: _Core, piece: list[Token], right: Optional[_Left]) -> bool:
        """
        `F IN (SELECT G …)` and `EXISTS (SELECT … WHERE G = F)`: the table of
        F and the one inside are each read for the other's values. False for
        anything else; `F NOT IN (SELECT G …)` narrows the inner table only
        (and is False). `F = (SELECT G …)`: the table of F for the values of
        G, when the subquery cannot be answered first.
        """
        def mine(c: Optional[tuple]) -> bool:
            return c is not None and c[0] == "col" and c[3].core is core and (right is None or right in c[3].lefts)

        def whole(at: int) -> Optional[_Query]:
            if _at(piece, at) != _OPEN or _closing(piece, at) != len(piece) - 1:
                return None
            return core.subs.get(self.reader.place(piece[at]))

        if piece[0] == ("kw", "EXISTS"):
            q = whole(1)
            inner = q.cores[0] if q and len(q.cores) == 1 else None
            if inner is None or inner.opaque or inner.blocked or self._gathers(inner):
                return False
            found = False
            todo = split_and(inner.where)
            while todo:
                x = _unwrap(todo.pop(0))
                pieces = split_and(x)
                if len(pieces) > 1:
                    todo = pieces + todo
                    continue
                try:
                    p = self._bind(inner, Parser(x).parse())
                except ValueError:
                    continue
                if p is None or p[0] != "cmp" or p[1] != "=" or p[2][0] != "col" or p[3][0] != "col":
                    continue
                for a, b in ((p[2], p[3]), (p[3], p[2])):
                    if a[3].core is inner and mine(b):
                        self._key(b, _From(a[3], a[2]))
                        found = True
            return found
        negated = piece[0] == ("kw", "NOT")
        c = _column_at(piece, int(negated))
        if c is None:
            return False
        i = c[1]
        if _at(piece, i) == ("kw", "NOT"):
            if negated:
                return False
            negated = True
            i += 1
        equal = not negated and _at(piece, i) in (("op", "="), ("op", "=="))
        q = whole(i + 1) if equal or _at(piece, i) == ("kw", "IN") else None
        f = self._bind(core, c[0]) if q else None
        if q is None or not mine(f):
            return False
        asked, found = self._ask(q, 0) >= 0, self._origin_of(q, 0) is not None
        keyed = not negated and (found and not asked if equal else found or asked)
        if keyed:
            self._key(f, _From(query=q))
        if equal or (negated and (f[3].lefts or core.blocked)):  # (the rows of NULL a join adds are compared too)
            return keyed
        q.semi.append(_Cond(("key", _HOLE, _From(f[3], f[2], nulls=negated)), "", self._next()))
        return keyed

    def _gathers(self, core: _Core) -> bool:
        """Whether the SELECT makes one row of many (an aggregate of its columns written in a subquery of it too)."""
        if core.grouped:
            return True
        toks = self.reader.toks

        def inside(q: _Query) -> bool:
            for c in q.cores:
                if c.opaque:
                    return True
                for i in self.reader.outside(c, c.span):
                    if toks[i][0] != "word" or toks[i][1].lower() not in _AGGREGATES or _at(toks, i + 1) != _OPEN:
                        continue
                    for j in range(i + 2, _closing(toks, i + 1)):
                        at = None if toks[j - 1] == ("punct", ".") else _column_at(toks, j)
                        if at and _at(toks, at[1]) != _OPEN:
                            bound = self._bind(c, at[0], False)
                            if bound is None or bound[0] != "col" or bound[3].core is not c:
                                return True
                if any(inside(n) for n in c.subs.values()):
                    return True
            return False

        core.grouped = any(inside(q) for q in core.subs.values())
        return core.grouped

    def _group_keys(self, core: _Core) -> set[tuple]:
        return self._list_keys(core, core.group, self.outs(core))

    def _windows(self, core: _Core) -> Optional[set[tuple]]:
        """The columns of every PARTITION BY of the SELECT's window functions (None when it has none)."""
        toks = self.reader.toks
        if not core.windowed or core.opaque:
            return None

        def spec(part: list[Token], depth: int = 0) -> set[tuple]:
            own = _named(_at(part, 0)) and not _word(part[0], "PARTITION", "RANGE", "ROWS", "GROUPS")
            i = int(own)
            if not _word(_at(part, i), "PARTITION") or _at(part, i + 1) != ("kw", "BY"):
                base = core.named.get(fold(token_name(*part[0]))) if own and depth < 5 else None
                return spec(base, depth + 1) if base else set()
            end, deep = i + 2, 0
            while end < len(part):
                deep += opens(part[end]) - closes(part[end])
                if not deep and (part[end] == ("kw", "ORDER") or _word(part[end], "RANGE", "ROWS", "GROUPS")):
                    break
                end += 1
            return self._list_keys(core, _commas(part[i + 2:end]), None)

        every: list[set[tuple]] = []
        for i in self.reader.outside(core, core.span):
            if not _word(toks[i], "OVER") or any(a <= i < b for a, b in core.froms):
                continue
            if _at(toks, i + 1) == _OPEN:
                every.append(spec(toks[i + 2:_closing(toks, i + 1)]))
            elif _named(_at(toks, i + 1)):
                every.append(spec([toks[i + 1]]))
        return set.intersection(*every) if every else set()

    def _list_keys(self, core: _Core, lists: list[list[Token]], outs: Optional[list[_Out]]) -> set[tuple]:
        """The columns, days and COALESCEs of a list (a number: that column of the result), as what `_same` gives."""
        out = set()
        for g in lists:
            if len(g) == 1 and g[0][0] == "num":
                i = int(g[0][1]) - 1 if g[0][1].isdigit() else -1
                node = outs[i].node if outs and 0 <= i < len(outs) else None
            else:
                node = self._operand(g, ("col", "head", "coal"))
                node = node and self._bind(core, node)
            if node:
                out.add(self._same(node))
        return out

    @staticmethod
    def _same(node: tuple) -> tuple:
        """What two writings of one column (or of its day, or of its COALESCE) share."""
        columns = columns_of(node)
        how = node[3] if node[0] == "head" else repr(node[2]) if node[0] == "coal" and node[1][0] == "col" else "" if node[0] == "col" else "?"
        return (node[0], how, id(columns[0][3]), fold(columns[0][2])) if columns else ()

    def _grouped_by(self, keys: set[tuple], node: tuple) -> bool:
        """Whether the value is told by one of those columns (the column itself, its day, its COALESCE)."""
        return self._same(node) in keys or self._same(columns_of(node)[0]) in keys

    def _through(self, q: _Query, k: int, index: int) -> Union[tuple, str]:
        """The column of SELECT `k` that column `index` of the query's result is, for a condition on it; or why it stays outside."""
        core = q.cores[k]
        if core.opaque:
            return WHY_UNREAD
        if core.blocked:
            return WHY_JOIN
        windows, outs = self._windows(core), self.outs(core)
        if outs is None or not 0 <= index < len(outs) or any(len(self.outs(c) or []) != len(outs) for c in q.cores):
            return WHY_WHICH
        node = outs[index].node
        if node is None:
            return WHY_WINDOW if windows is not None else WHY_GROUP if self._gathers(core) else WHY_CALC
        if columns_of(node) and windows is not None and not self._grouped_by(windows, node):
            return WHY_WINDOW
        if columns_of(node) and self._gathers(core) and not self._grouped_by(self._group_keys(core), node):
            return WHY_GROUP
        if len(q.cores) > 1:
            # How SQLite compares a column of a UNION depends on its version: by the type of its first SELECT, or by none when
            # they differ. So all SELECTs have the same, the first a column's (a value written has no type) or a text.
            first, *rest = [self._kind_at(c, index) for c in q.cores]
            if first not in ("number", "text") or set(rest) - ({"number", "value", "null"} if first == "number" else {"text", "null"}):
                return WHY_CALC
        return node

    def _deliver(self, q: _Query) -> None:
        """What comes from outside, into the query's SELECTs."""
        if q.stray:
            return
        if q.given is None or q.dead:
            for c in q.cores:
                for s in c.sources:
                    s.dead = True
            return

        def lost(c: _Cond, why: str) -> None:
            if c.tree[0] != "key" and not c.derived:
                self._keep(c.text, why)

        barrier = WHY_RECURSIVE if q.recursive else WHY_LIMIT if q.limited else ""
        if barrier:
            for c in q.given:
                lost(c, barrier)
            return

        def inside(c: _Cond, k: int) -> Optional[_Cond]:
            why: list[str] = []

            def one(o: tuple) -> Optional[tuple]:
                node = self._through(q, k, o[4] if len(o) > 4 else self._only(q, o[2]))
                if isinstance(node, str):
                    why.append(node)
                    return None
                return node

            tree = _swap(c.tree, one)
            # A number against a text, both given: compared by the type of the UNION's column.
            if tree is None or (len(q.cores) > 1 and not columns_of(tree) and _mixed(tree)):
                lost(c, why[-1] if why else WHY_CALC)
                return None
            return replace(c, tree=tree)

        for k, core in enumerate(q.cores):
            for c in q.given:
                moved = inside(c, k)
                if moved:
                    self._put(core, moved, None)

    def key_of(self, f: _From) -> tuple[Optional[_Source], str, int]:
        """
        Where a join key's values come from: a table's column, and a subquery
        answered first (when it may have fewer than the table's column).
        """
        found = self._origin_from(f)
        q = f.query or (f.source.query if f.source else None)
        index = f.index if f.query else self._index(q, f.column) if q else -1

        def plain(x: _Query) -> bool:
            """Only shows columns of one table (its conditions are sent when the table is read)."""
            c = x.cores[0]
            return len(x.cores) == 1 and not x.limited and not c.where and not c.having and len(c.sources) == 1 \
                and all(s.query is None or plain(s.query) for s in c.sources)

        number = self._ask(q, index) if q and not (found and plain(q)) else -1
        if found is None or (f.nulls and found[2]):
            return None, "", number
        return found[0], found[1], number


def _mixed(tree: Any) -> bool:
    """Whether a tree of values has both numbers and texts."""
    kinds: set[str] = set()

    def walk(x: Any) -> None:
        if isinstance(x, tuple) and x and isinstance(x[0], str):
            kinds.add({"numx": "num", "param": "str"}.get(x[0], x[0]))
        if isinstance(x, (tuple, list)):
            for y in x:
                walk(y)

    walk(tree)
    return {"num", "str"} <= kinds


def _swap(tree: tuple, new: Callable[[tuple], Optional[tuple]]) -> Optional[tuple]:
    """The tree with its columns replaced (None when `new` gives None for one); the day of a day is one."""
    kind = tree[0]
    if kind == "col":
        return new(tree)
    if kind in ("head", "key"):
        c = new(tree[1])
        if c is None or c[0] not in (("col",) if kind == "key" else ("col", "head")):
            return None
        if kind == "key":
            return ("key", c, tree[2])
        if c[0] == "col":
            return ("head", c, *tree[2:])
        return ("head", c[1], tree[2], c[3] if c[3] == tree[3] else f"{tree[3]} {c[3]}", min(tree[4], c[4]))
    out: list[Any] = []
    for x in tree:
        if isinstance(x, tuple):
            x = _swap(x, new)
            if x is None:
                return None
        elif isinstance(x, list):
            x = [_swap(y, new) for y in x]
            if any(y is None for y in x):
                return None
        out.append(x)
    return tuple(out)


# ---- the plan ----------------------------------------------------------------------------------

def plan_of(sql: str, values: Optional[dict[str, Any]] = None, tables: Optional[Known] = None) -> Optional[Plan]:
    """What can be done on the server for the SQL; None when it is not a SELECT that uses one of `tables` (or is too deep to read)."""
    toks = tokens(sql)
    try:
        return _plan(toks, tables or {}, values or {}) if toks else None
    except RecursionError:
        return None


def _plan(toks: list[Token], tables: Known, values: dict[str, Any]) -> Optional[Plan]:
    flow = _Flow(toks, tables, values)
    flow.run()
    uses = [s for s in flow.reader.sources if s.table is not None]
    if flow.root is None or not uses:
        return None
    plan, ids = Plan(), {}
    for s in uses:
        use, n = fold(s.alias), 2
        while use in plan.tables:
            use, n = f"{fold(s.alias)} {n}", n + 1
        ids[s] = use
        plan.tables[use] = tables[s.table][0]
        plan.names[use] = s.alias
        if s.dead:
            plan.dead.add(use)
    plan.stray = {tables[n][0] for n in flow.reader.loose if n in tables}
    if flow.kept:
        plan.kept[""] = list(dict.fromkeys(flow.kept))
    keys: list[tuple[int, Key]] = []
    for s in uses:
        use = ids[s]
        if s in flow.kept_of:
            plan.kept[use] = list(dict.fromkeys(flow.kept_of[s]))
        for c in s.conds:
            if c.tree[0] != "key":
                plan.parts.setdefault(use, []).append(Part(use, c.text, c.tree, c.derived))
                continue
            source, column, number = flow.key_of(c.tree[2])
            if (source is None and number < 0) or source is s:
                continue
            key = Key(ids[source] if source else "", column, use, c.tree[1][2], number if number >= 0 else None, c.tree[2].nulls)
            if all(k != key for _n, k in keys):
                keys.append((c.seq, key))
    # (key_of may add to them.)
    plan.asks = [Ask(sql, text, [ids[s] for s in sources], kind) for sql, text, sources, kind in flow.asks]
    plan.keys = [k for _n, k in sorted(keys, key=lambda x: x[0])]
    return plan
