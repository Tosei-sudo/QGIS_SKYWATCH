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
  only; never through a LIMIT, a window function or WITH RECURSIVE (fewer
  rows there would change the rest);
- UNION and the like: each SELECT of it. A WITH used more than once: the
  conditions of each use, joined by OR.

A SELECT not understood wants every row of the tables (and WITHs) it names
(`Plan.stray`). The page of 統合データ分析 has the same in src/sql/tree.ts.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional, Union

from .analysis import fold
from .analysis_condition import (
    Parser, Token, closes, columns_of, constant_of, flat, null_rejected, opens, settle, split_and, sqlite_operand, token_name, token_text,
    tokens, tree_sql,
)

# Why a condition stays on the PC (「読み込み計画」).
WHY_PARSE = "関数・計算・副問い合わせなどを含む（PC で計算）"
WHY_TWO = "2 つ以上の表にまたがる"
WHY_WHICH = "どの表の列か決まらない（表の別名を付けると送れる）"
WHY_NULL = "LEFT JOIN の右の表で、結合する行がないとき（NULL）も真になる"
WHY_ON = "LEFT JOIN の条件で、右の表以外の列（左の表の行は減らない）"
WHY_JOIN = "RIGHT JOIN・FULL JOIN のある SELECT（行を減らすと結合の結果が変わる）"
WHY_OUTER = "外側の SELECT の列と比べる"
WHY_CALC = "WITH・副問い合わせで計算した列（中の WHERE に書くと送れる）"
WHY_GROUP = "まとめた後（GROUP BY・集計関数）の値の条件（まとめる列の条件なら送れる）"
WHY_WINDOW = "窓関数（OVER）のある WITH・副問い合わせの外の条件（中の WHERE に書くと送れる）"
WHY_LIMIT = "LIMIT のある WITH・副問い合わせの外の条件（中の WHERE に書くと送れる）"
WHY_RECURSIVE = "WITH RECURSIVE の外の条件（中の WHERE に書くと送れる）"
WHY_USES = "WITH を 2 回以上使い、条件のない使い方がある"
WHY_UNREAD = "読み解けない書き方の中"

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


@dataclass
class Key:
    """A join key the rows of `target` can be read for: the values of `source`'s column (read before)."""
    source: str
    source_column: str
    target: str
    target_column: str


@dataclass
class Plan:
    """What each use of a table wants. A use is named by its alias (folded; 「alias 2」 for a second one of the same alias)."""
    #: Use → table name.
    tables: dict[str, str] = field(default_factory=dict)
    #: The uses whose table the SQL uses once (the table can be read for its join keys).
    own: set[str] = field(default_factory=set)
    parts: dict[str, list[Part]] = field(default_factory=dict)
    keys: list[Key] = field(default_factory=list)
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
    """One condition; its columns ("col", qualifier, name, source)."""
    tree: tuple
    text: str
    seq: int


@dataclass(eq=False)
class _Source:
    """One of a FROM: a table, a subquery or a WITH (none of them: something not known)."""
    #: "from" (the first), "inner", "cross" (a comma or CROSS JOIN) or "left".
    join: str
    core: "_Core"
    alias: str = ""
    on: list[Token] = field(default_factory=list)
    using: bool = False
    table: Optional[str] = None
    query: Optional["_Query"] = None
    cte: Optional["_Cte"] = None
    conds: list[_Cond] = field(default_factory=list)
    dead: bool = False

    @property
    def inner(self) -> Optional["_Query"]:
        return self.query or (self.cte.query if self.cte else None)


@dataclass
class _Out:
    """A column of a result; `node` a column of the FROM, its day or a value (None: worked out)."""
    name: str
    node: Optional[tuple]
    item: list[Token]


_UNSET: Any = object()


@dataclass(eq=False)
class _Core:
    """One SELECT (each of a UNION)."""
    #: The SELECT around it, when it is a subquery of an expression.
    parent: Optional["_Core"]
    span: tuple[int, int]
    items: list[list[Token]] = field(default_factory=list)
    sources: list[_Source] = field(default_factory=list)
    where: list[Token] = field(default_factory=list)
    group: list[list[Token]] = field(default_factory=list)
    #: GROUP BY, HAVING or an aggregate.
    grouped: bool = False
    windowed: bool = False
    #: A RIGHT or FULL JOIN (its conditions stay).
    blocked: bool = False
    #: Not understood.
    opaque: bool = False
    #: The subqueries of its expressions, by the place of their "(".
    subs: dict[int, "_Query"] = field(default_factory=dict)
    outs: Any = _UNSET


@dataclass(eq=False)
class _Query:
    cores: list[_Core]
    limited: bool
    #: The column names a WITH gives it.
    columns: Optional[list[str]] = None
    recursive: bool = False
    #: Of each use, what comes from outside: its conditions and whether it wants no row.
    refs: list[tuple[list[_Cond], bool]] = field(default_factory=list)
    #: Named where the SQL is not understood too.
    stray: bool = False
    #: The keys of a subquery of an expression (values of the tables outside).
    semi: list[_Cond] = field(default_factory=list)
    names: Any = _UNSET


@dataclass(eq=False)
class _Cte:
    name: str
    query: Optional[_Query] = None


@dataclass
class _Scope:
    ctes: dict[str, _Cte]
    up: Optional["_Scope"]


class _Unreadable(Exception):
    pass


_CLAUSES = ["SELECT", "FROM", "WHERE", "GROUP", "HAVING", "WINDOW", "ORDER", "LIMIT"]
_SETS = {"UNION", "INTERSECT", "EXCEPT"}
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


def _selects(t: Token) -> bool:
    return t in (("kw", "SELECT"), ("kw", "WITH"), ("kw", "VALUES"))


def _at(toks: list[Token], i: int) -> Token:
    return toks[i] if 0 <= i < len(toks) else _NONE


def _word(t: Token, word: str) -> bool:
    return t[0] == "word" and t[1].upper() == word


def _closing(toks: list[Token], at: int, end: Optional[int] = None) -> int:
    """The place of the ")" of the "(" at `at` (-1 for none)."""
    depth = 0
    for i in range(at, len(toks) if end is None else end):
        depth += (toks[i] == _OPEN) - (toks[i] == _CLOSE)
        if not depth:
            return i
    return -1


def _unwrap(toks: list[Token]) -> list[Token]:
    """The tokens without the parentheses around them all."""
    while len(toks) > 2 and toks[0] == _OPEN and not _selects(toks[1]) and _closing(toks, 0) == len(toks) - 1:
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
        #: The uses, in the order written.
        self.sources: list[_Source] = []
        self.ctes: list[_Cte] = []
        #: The names (folded) of where the SQL is not understood.
        self.loose: set[str] = set()

    def query(self, i: int, end: int, up: Optional[_Scope], parent: Optional[_Core]) -> _Query:
        toks, scope = self.toks, up
        if _at(toks, i) == ("kw", "WITH"):
            i, scope = self._with(i + 1, end, up, parent)
        cores, depth, start = [], 0, i
        for j in range(i, end + 1):
            if j < end:
                depth += opens(toks[j]) - closes(toks[j])
                if depth < 0:
                    raise _Unreadable
                if depth or toks[j][0] != "kw" or toks[j][1] not in _SETS:
                    continue
            elif depth:
                raise _Unreadable
            cores.append(self.core(start, j, scope, parent))
            start = j + 2 if _at(toks, j + 1) == ("kw", "ALL") else j + 1
        limited, depth = False, 0
        for j in range(i, end):
            depth += opens(toks[j]) - closes(toks[j])
            limited = limited or (not depth and toks[j] == ("kw", "LIMIT"))
        return _Query(cores, limited)

    def _with(self, i: int, end: int, up: Optional[_Scope], parent: Optional[_Core]) -> tuple[int, _Scope]:
        toks = self.toks
        if _word(_at(toks, i), "RECURSIVE") and _at(toks, i + 1) not in (("kw", "AS"), _OPEN):
            i += 1
        scope = _Scope({}, up)
        bodies: list[tuple[_Cte, Optional[list[str]], int, int]] = []
        while True:
            if i >= end or not _named(toks[i]):
                raise _Unreadable
            cte = _Cte(fold(token_name(*toks[i])))
            i += 1
            columns = None
            if _at(toks, i) == _OPEN:
                close = _closing(toks, i, end)
                names = _commas(toks[i + 1:close])
                if close < 0 or any(len(x) != 1 or not _named(x[0]) for x in names):
                    raise _Unreadable
                columns = [token_name(*x[0]) for x in names]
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
            bodies.append((cte, columns, i + 1, close))
            i = close + 1
            if _at(toks, i) != ("punct", ","):
                break
            i += 1
        for cte, columns, a, b in bodies:
            cte.query = self.query(a, b, scope, parent)
            cte.query.columns = columns
            self.ctes.append(cte)
        return i, scope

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
            self.loose |= {fold(token_name(*t)) for t in self.toks[start:end] if _named(t)}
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
        core.grouped = "GROUP" in spans or "HAVING" in spans
        core.windowed = "WINDOW" in spans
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
                elif after == _OPEN and toks[i][1].lower() in _AGGREGATES:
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
            if toks[i] == _OPEN and _selects(_at(toks, i + 1)):
                close = _closing(toks, i, end)
                if close < 0:
                    raise _Unreadable
                core.subs[i] = self.query(i + 1, close, scope, core)
                i = close
            i += 1

    def _from(self, core: _Core, start: int, end: int, scope: Optional[_Scope]) -> None:
        toks, i = self.toks, start
        join, using = "from", False

        def at(j: int) -> Token:
            return toks[j] if j < end else _NONE

        while True:
            s = _Source(join, core, using=using)
            if at(i) == _OPEN and _selects(at(i + 1)):
                close = _closing(toks, i, end)
                if close < 0:
                    raise _Unreadable
                # A subquery of a FROM does not see the tables next to it (only the SELECTs around).
                s.query = self.query(i + 1, close, scope, core.parent)
                i = close + 1
            else:
                if not _named(at(i)):
                    raise _Unreadable  # a parenthesised join …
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
                    e = scope
                    while e is not None and s.cte is None:
                        s.cte = e.ctes.get(fold(name))
                        e = e.up
                    if s.cte is None and fold(name) in self.known:
                        s.table = fold(name)
                s.alias = name
            if at(i) == ("kw", "AS"):
                i += 1
                if not _named(at(i)):
                    raise _Unreadable
            if _named(at(i)):
                s.alias = token_name(*at(i))
                i += 1
            if at(i) in (("kw", "INDEXED"), ("kw", "NOT")):
                raise _Unreadable
            if at(i) == ("kw", "ON"):
                i += 1
                first, depth = i, 0
                while i < end:
                    t = toks[i]
                    if opens(t):
                        depth += 1
                    elif closes(t):
                        depth -= 1
                    elif not depth and (t == ("punct", ",") or (t[0] == "kw" and t[1] in _JOIN_WORDS)):
                        break
                    i += 1
                s.on = toks[first:i]
                if not s.on:
                    raise _Unreadable
                self._subqueries(core, first, i, scope)
            elif at(i) == ("kw", "USING"):
                close = _closing(toks, i + 1, end) if at(i + 1) == _OPEN else -1
                if close < 0:
                    raise _Unreadable
                i = close + 1
                s.using = True
            if not core.sources and (s.on or s.using):
                raise _Unreadable
            core.sources.append(s)
            self.sources.append(s)
            if i >= end:
                return
            using = False
            if at(i) == ("punct", ","):
                join = "cross"
                i += 1
                continue
            if at(i) == ("kw", "NATURAL"):
                using = True
                i += 1
            join = "inner"
            if at(i) == ("kw", "INNER"):
                i += 1
            elif at(i) == ("kw", "CROSS"):
                join = "cross"
                i += 1
            elif at(i) in (("kw", "LEFT"), ("kw", "RIGHT"), ("kw", "FULL")):
                if at(i) == ("kw", "LEFT"):
                    join = "left"
                else:
                    core.blocked = True
                i += 1
                if at(i) == ("kw", "OUTER"):
                    i += 1
            if at(i) != ("kw", "JOIN"):
                raise _Unreadable
            i += 1


# ---- the conditions, down to the tables --------------------------------------------------------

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
        self._busy: set[_Core] = set()
        end = len(toks) - 1 if toks and toks[-1] == ("punct", ";") else len(toks)
        try:
            if _selects(_at(toks, 0)):
                self.root = self.reader.query(0, end, None, None)
        except _Unreadable:
            return
        for c in self.reader.ctes:
            if c.name in self.reader.loose:
                c.query.stray = True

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
        return self.columns(s.inner) if s.inner else None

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
                out.extend(_Out(n, ("col", s.alias, n, s) if times[n] == 1 else None, []) for n in names)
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
            node = self._operand(expr, ("col", "head", "str", "num"))
            shown = name or (node[2] if node and node[0] == "col" else token_text(expr))
            out.append(_Out(fold(shown), node and self._bind(core, node, False), expr))
        return out

    @staticmethod
    def _operand(toks: list[Token], kinds: tuple[str, ...]) -> Optional[tuple]:
        """The tokens as one column or value of `kinds`; None for anything else."""
        try:
            parser = Parser(toks)
            node = parser.operand()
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
        while k is not None:
            if k.opaque:
                return None
            if qualifier is not None:
                mine = [s for s in k.sources if fold(s.alias) == fold(qualifier)]
                if mine:
                    return ("col", qualifier, name, mine[0]) if len(mine) == 1 else None
                k = k.parent
                continue
            lists = [self._names(s) for s in k.sources]
            if any(x is None for x in lists):
                return ("col", None, name, k.sources[0]) if len(k.sources) == 1 and k.parent is None else None
            found = [s for s, names in zip(k.sources, lists) if fold(name) in names]
            if found:
                return ("col", None, name, found[0]) if len(found) == 1 else None
            if aliases or k is not core:
                outs = [o for o in self.outs(k) or [] if o.name == fold(name)]
                if outs:
                    return outs[0].node if k is core and len(outs) == 1 else None
            k = k.parent
        # A name of nothing (rowid …) is taken as the only table's (it says why it is not sent).
        return ("col", qualifier, name, core.sources[0]) if core.parent is None and len(core.sources) == 1 else None

    def _bind(self, core: _Core, tree: tuple, aliases: bool = True) -> Optional[tuple]:
        """The tree with the FROM of each column (None when one is not sure)."""
        return _swap(tree, lambda c: c if len(c) > 3 else self._find(core, c, aliases))

    def _index(self, q: _Query, name: str) -> int:
        names = self.columns(q) or []
        return names.index(fold(name)) if fold(name) in names else -1

    def origin(self, s: _Source, name: str) -> Optional[tuple[_Source, str]]:
        """The use of a table and its column whose values the column's all are (through a GROUP BY or a LIMIT too)."""
        if s.table is not None:
            return s, name
        return self._origin_of(s.inner, self._index(s.inner, name)) if s.inner else None

    def _origin_of(self, q: _Query, index: int) -> Optional[tuple[_Source, str]]:
        if index < 0 or len(q.cores) != 1 or q.recursive or q.cores[0].opaque:
            return None
        outs = self.outs(q.cores[0])
        node = outs[index].node if outs and index < len(outs) else None
        return self.origin(node[3], node[2]) if node and node[0] == "col" and node[3].core is q.cores[0] else None

    def _kind(self, node: Optional[tuple]) -> str:
        """What the values are (whether the SELECTs of a UNION compare the same): "number", "value" (a number written), "text", "null", ""."""
        if node is None:
            return ""
        if node[0] in ("head", "str"):
            return "text"
        if node[0] == "num":
            return "value"
        name, s = node[2], node[3]
        if s.table is not None:
            names = self.known[s.table][1]
            kind = names.get(fold(name)) if isinstance(names, dict) else None
            return "text" if kind == "TEXT" else "number" if kind in ("INTEGER", "REAL") else ""
        q = s.inner
        i = self._index(q, name) if q and not q.recursive else -1
        kinds = {self._kind_at(c, i) for c in q.cores} if i >= 0 else set()
        return kinds.pop() if len(kinds) == 1 else ""

    def _kind_at(self, core: _Core, index: int) -> str:
        outs = self.outs(core)
        o = outs[index] if outs and index < len(outs) else None
        if o is not None and o.item == [("kw", "NULL")]:
            return "null"
        return self._kind(o.node if o else None)

    # .... conditions ....

    def run(self) -> None:
        """Each query after those that use it: its own WHERE and ONs, and what comes from outside, to its FROM."""
        if self.root is None:
            return
        self.root.refs.append(([], False))
        order: list[_Query] = []
        state: dict[_Query, str] = {}

        def visit(q: _Query) -> None:
            state[q] = "open"
            for c in q.cores:
                for n in [s.inner for s in c.sources] + list(c.subs.values()):
                    if n is None:
                        continue
                    if state.get(n) == "open":
                        n.recursive = True
                    elif n not in state:
                        visit(n)
            state[q] = "done"
            order.append(q)

        visit(self.root)
        for cte in self.reader.ctes:
            if cte.query.stray and cte.query not in state:
                visit(cte.query)
        # A WITH nobody uses wants no row.
        used = {c for q in order for c in q.cores}
        for s in self.reader.sources:
            if s.core not in used:
                s.dead = True
        for q in reversed(order):
            for c in q.cores:
                self._own(c)
            self._deliver(q)
            for c in q.cores:
                for s in c.sources:
                    if s.inner:
                        s.inner.refs.append((s.conds, s.dead))
                for sub in c.subs.values():
                    sub.refs.append((sub.semi, False))

    def _keep(self, text: str, why: str, s: Optional[_Source] = None) -> None:
        (self.kept_of.setdefault(s, []) if s is not None and s.table is not None else self.kept).append((text, why))

    def _next(self) -> int:
        self.seq += 1
        return self.seq

    def _own(self, core: _Core) -> None:
        if core.blocked:
            for toks in [core.where] + [s.on for s in core.sources]:
                if toks:
                    self._keep(token_text(toks), WHY_JOIN)
            return
        for piece in split_and(core.where):
            self._add(core, piece, None)
        # The ON of an inner join is a WHERE; that of a LEFT JOIN narrows its right table only.
        for s in core.sources:
            for piece in split_and(s.on):
                self._add(core, piece, s if s.join == "left" else None)

    def _add(self, core: _Core, whole: list[Token], right: Optional[_Source]) -> None:
        piece = _unwrap(whole)
        if len(piece) < len(whole):
            inner = split_and(piece)
            if len(inner) > 1:
                for x in inner:
                    self._add(core, x, right)
                return
        try:
            tree = settle(Parser(piece).parse(), self.values)
        except ValueError:
            if not self._semi(core, piece, right):
                self._keep(token_text(piece), WHY_PARSE)
            return
        for p in flat(tree):
            self._put(core, _Cond(p, tree_sql(p, sqlite_operand) or token_text(piece), self._next()), right)

    def _put(self, core: _Core, cond: _Cond, right: Optional[_Source]) -> None:
        """A condition of the WHERE (or of the ON of the LEFT JOIN of `right`) to one of the FROM."""
        if not columns_of(cond.tree):
            # Of values only, and not true: no row of this SELECT (of the right table) is wanted.
            if constant_of(cond.tree, self.values) in (0, None):
                for s in [right] if right else core.sources:
                    s.dead = True
            return
        p = self._bind(core, cond.tree)
        if p is None:
            return self._keep(cond.text, WHY_WHICH)
        if not columns_of(p):
            # The name given to a value (SELECT 3 AS X … WHERE X = 3).
            return self._put(core, _Cond(p, cond.text, cond.seq), right)
        found = [c[3] for c in columns_of(p)]
        if p[0] == "cmp" and p[1] == "=" and p[2][0] == "col" and p[3][0] == "col" and found[0] is not found[1]:
            for mine, other in ((p[3], p[2]), (p[2], p[3])):
                if mine[3].core is core and right in (None, mine[3]):
                    self._key(mine, other[3], other[2], cond.text)
            return None
        if any(s.core is not core for s in found):
            return None if p[0] == "key" else self._keep(cond.text, WHY_OUTER)
        s = found[0]
        if any(x is not s for x in found):
            return self._keep(cond.text, WHY_TWO)
        if right is not None and s is not right:
            return self._keep(cond.text, WHY_ON, s)
        if right is None and s.join == "left" and p[0] != "key" and not null_rejected(p, self.values):
            return self._keep(cond.text, WHY_NULL, s)
        s.conds.append(_Cond(p, cond.text, cond.seq))

    def _key(self, target: tuple, source: _Source, column: str, text: str) -> None:
        """A join key: the target's value is one of the source's column."""
        target[3].conds.append(_Cond(("key", target, (source, column)), text, self._next()))

    def _semi(self, core: _Core, piece: list[Token], right: Optional[_Source]) -> bool:
        """
        `F IN (SELECT G …)` and `EXISTS (SELECT … WHERE G = F)`: the table of
        F and the one inside are each read for the other's values. False for
        anything else.
        """
        text = token_text(piece)

        def mine(c: Optional[tuple]) -> bool:
            return c is not None and c[0] == "col" and c[3].core is core and right in (None, c[3])

        def whole(at: int) -> Optional[_Query]:
            if _at(piece, at) != _OPEN or _closing(piece, at) != len(piece) - 1:
                return None
            # (The piece is a run of the SQL's own tokens: the same objects.)
            toks = self.reader.toks
            return next((q for i, q in core.subs.items() if toks[i] is piece[at] and toks[i + 1] is piece[at + 1]), None)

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
                        self._key(b, a[3], a[2], text)
                        found = True
            return found
        c = _column_at(piece, 0)
        q = whole(c[1] + 1) if c and _at(piece, c[1]) == ("kw", "IN") else None
        f = self._bind(core, c[0]) if c and q else None
        if q is None or not mine(f):
            return False
        origin = self._origin_of(q, 0)
        if origin:
            self._key(f, origin[0], origin[1], text)
        q.semi.append(_Cond(("key", ("col", None, "", None, 0), (f[3], f[2])), text, self._next()))
        return True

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
        outs, out = self.outs(core), set()
        for g in core.group:
            if len(g) == 1 and g[0][0] == "num":
                i = int(g[0][1]) - 1 if g[0][1].isdigit() else -1
                node = outs[i].node if outs and 0 <= i < len(outs) else None
            else:
                node = self._operand(g, ("col", "head"))
                node = node and self._bind(core, node)
            if node:
                out.add(self._same(node))
        return out

    @staticmethod
    def _same(node: tuple) -> tuple:
        """What two writings of one column (or of its day) share."""
        columns = columns_of(node)
        return (node[3] if node[0] == "head" else "", id(columns[0][3]), fold(columns[0][2])) if columns else ()

    def _through(self, q: _Query, k: int, index: int) -> Union[tuple, str]:
        """The column of SELECT `k` that column `index` of the query's result is, for a condition on it; or why it stays outside."""
        core = q.cores[k]
        if core.opaque:
            return WHY_UNREAD
        if core.blocked:
            return WHY_JOIN
        if core.windowed:
            return WHY_WINDOW
        outs = self.outs(core)
        if outs is None or not 0 <= index < len(outs) or any(len(self.outs(c) or []) != len(outs) for c in q.cores):
            return WHY_WHICH
        node = outs[index].node
        if node is None:
            return WHY_GROUP if self._gathers(core) else WHY_CALC
        if columns_of(node) and self._gathers(core):
            keys = self._group_keys(core)
            if self._same(node) not in keys and not (node[0] == "head" and self._same(node[1]) in keys):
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
        refs = [conds for conds, dead in q.refs if not dead]
        if not refs:
            for c in q.cores:
                for s in c.sources:
                    s.dead = True
            return

        def lost(c: _Cond, why: str) -> None:
            if c.tree[0] != "key":
                self._keep(c.text, why)

        barrier = WHY_RECURSIVE if q.recursive else WHY_LIMIT if q.limited else ""
        if barrier:
            for conds in refs:
                for c in conds:
                    lost(c, barrier)
            return
        names = self.columns(q) or []

        def inside(c: _Cond, k: int) -> Optional[_Cond]:
            why: list[str] = []

            def one(o: tuple) -> Optional[tuple]:
                at = o[4] if len(o) > 4 else names.index(fold(o[2])) if names.count(fold(o[2])) == 1 else -1
                node = self._through(q, k, at)
                if isinstance(node, str):
                    why.append(node)
                    return None
                return node

            tree = _swap(c.tree, one)
            # A number against a text, both given: compared by the type of the UNION's column.
            if tree is None or (len(q.cores) > 1 and not columns_of(tree) and _mixed(tree)):
                lost(c, why[-1] if why else WHY_CALC)
                return None
            return _Cond(tree, c.text, c.seq)

        for k, core in enumerate(q.cores):
            moved = [[x for x in (inside(c, k) for c in conds) if x] for conds in refs]
            if len(moved) == 1:
                for c in moved[0]:
                    self._put(core, c, None)
                continue
            # A WITH used more than once: for each of its FROM, the conditions of each use by OR.
            alive = [conds for conds in moved
                     if not any(not columns_of(c.tree) and constant_of(c.tree, self.values) in (0, None) for c in conds)]
            if not alive:
                for s in core.sources:
                    s.dead = True
                continue
            lists = [[c for c in conds if c.tree[0] != "key" and columns_of(c.tree)] for conds in alive]
            for s in core.sources:
                mine = [[c for c in conds if all(x[3] is s for x in columns_of(c.tree))] for conds in lists]
                if not all(mine):
                    for c in [c for conds in mine for c in conds]:
                        self._keep(c.text, WHY_USES)
                    continue
                texts = list(dict.fromkeys(" AND ".join(c.text for c in conds) for conds in mine))
                tree = ("or", [("and", [c.tree for c in conds]) if len(conds) > 1 else conds[0].tree for conds in mine])
                self._put(core, _Cond(tree, " OR ".join(f"({t})" for t in texts) if len(texts) > 1 else texts[0], self._next()), None)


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
            return ("head", c, tree[2], tree[3])
        return ("head", c[1], tree[2], c[3] if c[3] == tree[3] else f"{tree[3]} {c[3]}")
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
    times = Counter(s.table for s in uses)
    keys: list[tuple[int, Key]] = []
    for s in uses:
        use = ids[s]
        alone = times[s.table] == 1 and s.table not in flow.reader.loose
        if alone:
            plan.own.add(use)
        if s in flow.kept_of:
            plan.kept[use] = list(dict.fromkeys(flow.kept_of[s]))
        for c in s.conds:
            if c.tree[0] != "key":
                plan.parts.setdefault(use, []).append(Part(use, c.text, c.tree))
                continue
            origin = flow.origin(*c.tree[2]) if alone else None
            if origin and origin[0] in ids:
                key = Key(ids[origin[0]], origin[1], use, c.tree[1][2])
                if all(k != key for _n, k in keys):
                    keys.append((c.seq, key))
    plan.keys = [k for _n, k in sorted(keys, key=lambda x: x[0])]
    return plan
