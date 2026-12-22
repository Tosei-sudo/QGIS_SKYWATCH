"""
「データ分析」 の読み込みの計画: the SQL's tokens and its conditions as trees
(core/analysis_tree.py puts them on the tables, core/analysis_plan.py writes
them for the server). The page of 統合データ分析 has the same in
src/sql/condition.ts.

A tree is a tuple, its kind first: ("and" / "or", [trees]), ("not", tree),
("cmp", op, a, b), ("null", a, negated), ("in", a, [values], negated),
("between", a, low, high, negated), ("like", a, pattern, escape, negated),
and of operands ("col", qualifier, name), ("head", col, text, shape, size) —
the start of a date column, `substr(F, 1, 7)`, `date(F)` or
`strftime('%Y-%m', F)` —, ("coal", col, value) — `COALESCE(F, value)` —,
("num", text), ("numx", text), ("str", text), ("param", name), ("now", text),
("late", number, "value" / "list") — the answer of a subquery worked out
first — and, before `settle`, ("cat", [values]) and ("fn", text).
"""
from __future__ import annotations

import re
import sqlite3
from typing import Any, Callable, Optional, Sequence, Union

from .analysis import _reading_only

Token = tuple[str, str]

NUMBER = re.compile(r"-?(?:\d+(?:\.\d+)?|\.\d+)")
_KEYWORDS = frozenset("""
    SELECT FROM WHERE GROUP HAVING WINDOW ORDER LIMIT OFFSET UNION INTERSECT EXCEPT WITH VALUES JOIN INNER LEFT RIGHT FULL OUTER
    CROSS NATURAL ON USING AS INDEXED AND OR NOT IN BETWEEN IS NULL LIKE GLOB REGEXP MATCH ESCAPE CASE WHEN THEN ELSE END EXISTS
    COLLATE DISTINCT ALL BY ISNULL NOTNULL CAST
""".split())
_TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<comment>--[^\n]*|/\*.*?(?:\*/|\Z))
  | (?P<blob>[xX]'[^']*')
  | (?P<str>'(?:[^']|'')*')
  | (?P<qid>"(?:[^"]|"")*"|\[[^\]]*\]|`(?:[^`]|``)*`)
  | (?P<num>0[xX][0-9a-fA-F]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<param>:[^\W\d]\w*|[@$][^\W\d]\w*|\?\d*)
  | (?P<word>[^\W\d]\w*)
  | (?P<op>\|\||<<|>>|<=|>=|<>|!=|==|->>|->|[=<>])
  | (?P<punct>[(),.;])
  | (?P<other>[^'"\[`])
""", re.VERBOSE | re.DOTALL)
#: Functions of values only that may be worked out before asking (the same answer for the same arguments; the time
#: of now is taken in by the day more each side).
_CONSTANT_FUNCTIONS = {"date", "datetime", "time", "strftime", "substr", "substring", "coalesce", "ifnull", "nullif", "trim", "replace",
                       "printf", "format"}


#: The formats of strftime → how many characters of YYYY-MM-DD HH:MM:SS they keep.
_FORMATS = {"%Y": 4, "%Y-%m": 7, "%Y-%m-%d": 10, "%Y-%m-%d %H": 13, "%Y-%m-%d %H:%M": 16, "%Y-%m-%d %H:%M:%S": 19}


# ---- tokens ------------------------------------------------------------------------------------

def tokens(sql: str) -> Optional[list[Token]]:
    """(kind, text) of the SQL, comments left out (keywords upper case, kind "kw"); None for a quote left open."""
    out, i = [], 0
    while i < len(sql or ""):
        m = _TOKEN.match(sql, i)
        if not m or m.end() == i:
            return None
        kind = m.lastgroup
        if kind not in ("space", "comment"):
            value = m.group(0)
            if kind == "word" and value.upper() in _KEYWORDS:
                kind, value = "kw", value.upper()
            out.append((kind, value))
        i = m.end()
    return out


def token_name(kind: str, value: str) -> str:
    if kind != "qid":
        return value
    inner = value[1:-1]
    return inner.replace('""', '"') if value[0] == '"' else inner.replace("``", "`") if value[0] == "`" else inner


def opens(t: Token) -> bool:
    return t == ("punct", "(") or t == ("kw", "CASE")


def closes(t: Token) -> bool:
    return t == ("punct", ")") or t == ("kw", "END")


def selects(t: Token) -> bool:
    return t in (("kw", "SELECT"), ("kw", "WITH"), ("kw", "VALUES"))


def token_text(toks: Sequence[Token]) -> str:
    """Tokens as text again (for messages)."""
    out, before = "", ""
    for k, v in toks:
        if out and not (v in (")", ",", ".") and k == "punct") and not out.endswith(("(", ".")) \
                and not ((k, v) == ("punct", "(") and before == "word"):
            out += " "
        out += v
        before = k
    return out


# ---- conditions --------------------------------------------------------------------------------

def split_and(toks: list[Token]) -> list[list[Token]]:
    """
    The tokens split at the ANDs outside parentheses and CASE … END (not the
    AND of a BETWEEN); all of them as one part when an OR is outside them
    too (AND before OR: `a OR b AND c` is `a OR (b AND c)`).
    """
    depth = 0
    for t in toks:
        depth += opens(t) - closes(t)
        if t == ("kw", "OR") and depth == 0:
            return [toks] if toks else []
    parts, now, depth, between = [], [], 0, set()
    for t in toks:
        if opens(t):
            depth += 1
        elif closes(t):
            depth -= 1
        elif t == ("kw", "BETWEEN"):
            between.add(depth)
        elif t == ("kw", "AND"):
            if depth in between:
                between.discard(depth)
            elif depth == 0:
                parts.append(now)
                now = []
                continue
        now.append(t)
    parts.append(now)
    return [p for p in parts if p]


class Parser:
    """
    A condition of comparisons, IN, BETWEEN, LIKE, IS [NOT] NULL, AND, OR,
    NOT and parentheses, as a tree; ValueError for anything else. Its values
    may be joined (`'%' || :word || '%'`) or worked out from values
    (`date('now', '-30 days')`), its date columns cut to the day, the month….
    sub(where the parenthesis opens in the tokens, whether for IN): a
    subquery in the condition as a tree (("late", …) or a value).
    """

    def __init__(self, toks: list[Token], sub: Optional[Callable[[int, bool], tuple]] = None):
        self.tokens = toks
        self.i = 0
        self._sub = sub

    def peek(self, offset: int = 0) -> Token:
        j = self.i + offset
        return self.tokens[j] if j < len(self.tokens) else ("", "")

    def take(self, kind: str, value: Optional[str] = None) -> str:
        k, v = self.peek()
        if k != kind or (value is not None and v != value):
            raise ValueError(f"{kind} {value or ''}")
        self.i += 1
        return v

    def is_(self, kind: str, value: Optional[str] = None) -> bool:
        k, v = self.peek()
        return k == kind and (value is None or v == value)

    def parse(self) -> tuple:
        tree = self.or_()
        if self.i != len(self.tokens):
            raise ValueError("left over")
        return tree

    def or_(self) -> tuple:
        items = [self.and_()]
        while self.is_("kw", "OR"):
            self.i += 1
            items.append(self.and_())
        return items[0] if len(items) == 1 else ("or", items)

    def and_(self) -> tuple:
        items = [self.not_()]
        while self.is_("kw", "AND"):
            self.i += 1
            items.append(self.not_())
        return items[0] if len(items) == 1 else ("and", items)

    def not_(self) -> tuple:
        if self.is_("kw", "NOT"):
            self.i += 1
            return ("not", self.not_())
        return self.predicate()

    def query(self, many: bool) -> tuple:
        """The subquery in parentheses that starts here."""
        start, depth = self.i, 0
        if self._sub is None:
            raise ValueError("subquery")
        while True:
            t = self.peek()
            if not t[0]:
                raise ValueError("subquery")
            depth += (t == ("punct", "(")) - (t == ("punct", ")"))
            self.i += 1
            if not depth:
                return self._sub(start, many)

    def predicate(self) -> tuple:
        if self.is_("punct", "(") and not selects(self.peek(1)):
            self.i += 1
            tree = self.or_()
            self.take("punct", ")")
            return tree
        left = self.operand()
        if self.is_("op"):
            op = self.take("op")
            if op not in ("=", "==", "!=", "<>", "<", "<=", ">", ">="):
                raise ValueError("operator")
            return ("cmp", {"==": "=", "!=": "<>"}.get(op, op), left, self.operand())
        if self.is_("kw", "IS"):
            self.i += 1
            negated = self.is_("kw", "NOT")
            if negated:
                self.i += 1
            self.take("kw", "NULL")
            return ("null", left, negated)
        negated = self.is_("kw", "NOT")
        if negated:
            self.i += 1
        if self.is_("kw", "IN"):
            self.i += 1
            if self.is_("punct", "(") and selects(self.peek(1)):
                return ("in", left, [self.query(True)], negated)
            self.take("punct", "(")
            items = [self.operand()]
            while self.is_("punct", ","):
                self.i += 1
                items.append(self.operand())
            self.take("punct", ")")
            return ("in", left, items, negated)
        if self.is_("kw", "BETWEEN"):
            self.i += 1
            low = self.operand()
            self.take("kw", "AND")
            return ("between", left, low, self.operand(), negated)
        if self.is_("kw", "LIKE"):
            self.i += 1
            pattern = self.operand()
            escape = None
            if self.is_("kw", "ESCAPE"):
                self.i += 1
                escape = self.operand()
            return ("like", left, pattern, escape, negated)
        raise ValueError("no operator")

    def operand(self) -> tuple:
        """A column or a value; values joined by || as one."""
        first = self.primary()
        if not self.is_("op", "||"):
            return first
        items = [first]
        while self.is_("op", "||"):
            self.i += 1
            items.append(self.primary())
        if any(o[0] not in ("str", "param") for o in items):
            raise ValueError("concat")
        return ("cat", items)

    def call(self) -> tuple:
        """
        The start of a date column (("head", …)), COALESCE(F, value) (("coal", …))
        or a function of values only (("fn", text)); ValueError for others.
        """
        start, depth = self.i, 0
        while True:
            t = self.peek()
            if not t[0]:
                raise ValueError("function")
            depth += (t == ("punct", "(")) - (t == ("punct", ")"))
            self.i += 1
            if not depth and self.i != start + 1:
                break
        toks = self.tokens[start:self.i]
        name, args = toks[0][1].lower(), toks[2:-1]
        if args and args[0][0] in ("word", "qid") and args[1:2] != [("punct", "(")]:
            dotted = args[1:2] == [("punct", ".")]
            last, rest = (args[2] if len(args) > 2 else ("", ""), args[3:]) if dotted else (args[0], args[1:])
            whole = name == "date" and not rest
            head = name in ("substr", "substring") and rest[:3] == [("punct", ","), ("num", "1"), ("punct", ",")] and len(rest) == 4 \
                and rest[3][0] == "num" and rest[3][1].isdigit() and int(rest[3][1]) >= 4
            if last[0] in ("word", "qid"):
                column = ("col", token_name(*args[0]) if dotted else None, token_name(*last))
                if whole or head:
                    return ("head", column, token_text(toks), f"{'date' if whole else 'substr'}({token_text(rest)})", 10 if whole else int(rest[3][1]))
                if name in ("coalesce", "ifnull") and rest[:1] == [("punct", ",")]:
                    inner = Parser(rest[1:])
                    value = inner.primary()
                    if inner.i == len(rest) - 1 and value[0] in ("str", "num", "param"):
                        return ("coal", column, value)
        if name == "strftime" and args and args[0][0] == "str" and args[1:2] == [("punct", ",")]:
            size, names = _FORMATS.get(args[0][1][1:-1]), args[2:]
            if len(names) == 3 and names[1] == ("punct", "."):
                names = [names[0], names[2]]
            if size and len(names) in (1, 2) and len(args) == len(names) * 2 + 1 and all(k in ("word", "qid") for k, _ in names):
                column = ("col", token_name(*names[0]) if len(names) == 2 else None, token_name(*names[-1]))
                return ("head", column, token_text(toks), f"strftime({args[0][1]})", size)
        for i, (k, v) in enumerate(toks):
            called = k == "word" and toks[i + 1:i + 2] == [("punct", "(")] and v.lower() in _CONSTANT_FUNCTIONS
            if not (called or k in ("str", "num", "param") or (k, v) == ("op", "||") or (k == "punct" and v in "(),") or (k == "other" and v in "+-*/")):
                raise ValueError("function")
        return ("fn", token_text(toks))

    def primary(self) -> tuple:
        kind, value = self.peek()
        if (kind, value) == ("punct", "(") and selects(self.peek(1)):
            return self.query(False)
        if kind == "num":
            self.i += 1
            return _number(value)
        if kind == "other" and value == "-" and self.peek(1)[0] == "num":
            self.i += 2
            n = _number(self.tokens[self.i - 1][1])
            return (n[0], "-" + n[1])
        if kind == "str":
            self.i += 1
            return ("str", value[1:-1].replace("''", "'"))
        if kind == "param" and value.startswith(":"):
            self.i += 1
            return ("param", value[1:])
        if kind in ("word", "qid"):
            if kind == "word" and self.peek(1) == ("punct", "("):
                return self.call()
            self.i += 1
            first = token_name(kind, value)
            if self.is_("punct", "."):
                self.i += 1
                k, v = self.peek()
                if k not in ("word", "qid"):
                    raise ValueError("column")
                self.i += 1
                return ("col", first, token_name(k, v))
            if self.is_("punct", "("):
                raise ValueError("function")
            return ("col", None, first)
        raise ValueError("operand")


def _number(text: str) -> tuple:
    """("num", text) for a plain decimal (a leading `.` made `0.`), ("numx", text) for 1e3, 0x1F …."""
    if NUMBER.fullmatch(text):
        return ("num", "0" + text if text.startswith(".") else text)
    return ("numx", text)


def columns_of(tree: tuple) -> list[tuple]:
    """The tree's columns. ("key", col, …): a join key (core/analysis_tree.py)."""
    kind = tree[0]
    if kind == "col":
        return [tree]
    if kind in ("head", "key", "coal"):
        return columns_of(tree[1])
    if kind in ("or", "and"):
        return [c for t in tree[1] for c in columns_of(t)]
    if kind == "not":
        return columns_of(tree[1])
    if kind == "cmp":
        return columns_of(tree[2]) + columns_of(tree[3])
    if kind == "null":
        return columns_of(tree[1])
    if kind == "in":
        return columns_of(tree[1]) + [c for t in tree[2] for c in columns_of(t)]
    if kind == "between":
        return columns_of(tree[1]) + columns_of(tree[2]) + columns_of(tree[3])
    if kind == "like":
        return columns_of(tree[1]) + columns_of(tree[2]) + (columns_of(tree[3]) if tree[3] else [])
    return []


def flat(tree: tuple) -> list[tuple]:
    """The ANDed parts of a tree (parentheses around ANDs too)."""
    return [p for t in tree[1] for p in flat(t)] if tree[0] == "and" else [tree]


def tree_sql(tree: tuple, operand: Callable[[tuple], Optional[str]]) -> Optional[str]:
    """The tree as SQL text, each operand written by `operand` (None when one cannot be)."""
    kind = tree[0]
    if kind in ("or", "and"):
        items = [tree_sql(t, operand) for t in tree[1]]
        return None if None in items else "(" + f" {kind.upper()} ".join(items) + ")"
    if kind == "not":
        inner = tree_sql(tree[1], operand)
        return None if inner is None else f"(NOT {inner})"
    if kind == "cmp":
        a, b = operand(tree[2]), operand(tree[3])
        return None if a is None or b is None else f"{a} {tree[1]} {b}"
    if kind == "null":
        a = operand(tree[1])
        return None if a is None else f"{a} IS {'NOT ' if tree[2] else ''}NULL"
    if kind == "in":
        a, items = operand(tree[1]), [operand(t) for t in tree[2]]
        return None if a is None or None in items else f"{a} {'NOT ' if tree[3] else ''}IN ({', '.join(items)})"
    if kind == "between":
        a, low, high = operand(tree[1]), operand(tree[2]), operand(tree[3])
        return None if None in (a, low, high) else f"{a} {'NOT ' if tree[4] else ''}BETWEEN {low} AND {high}"
    if kind == "like":
        a, p = operand(tree[1]), operand(tree[2])
        e = operand(tree[3]) if tree[3] else ""
        return None if None in (a, p, e) else f"{a} {'NOT ' if tree[4] else ''}LIKE {p}" + (f" ESCAPE {e}" if e else "")
    return operand(tree)


def sql_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def sqlite_operand(o: tuple) -> Optional[str]:
    kind = o[0]
    if kind == "col":
        return (f'"{o[1]}".' if o[1] is not None and not re.fullmatch(r"\w+", o[1]) else f"{o[1]}." if o[1] else "") \
            + '"' + o[2].replace('"', '""') + '"'
    if kind in ("num", "numx"):
        return o[1]
    if kind in ("str", "now"):
        return sql_quote(o[1])
    if kind == "param":
        return ":" + o[1]
    if kind == "head":
        return o[2]
    if kind == "coal":
        a, b = sqlite_operand(o[1]), sqlite_operand(o[2])
        return None if a is None or b is None else f"COALESCE({a}, {b})"
    return None


def has(tree: Any, kind: str) -> bool:
    """Whether the tree has a part of that kind."""
    return isinstance(tree, (tuple, list)) and bool(tree) and (tree[0] == kind or any(has(x, kind) for x in tree if isinstance(x, (tuple, list))))


def each(tree: tuple, f: Callable[[tuple, bool], Optional[tuple]], positive: bool = True) -> Optional[tuple]:
    """The tree with each comparing part as f(part, not under a NOT) gives it; None when f gives None."""
    if tree[0] in ("or", "and"):
        items = [each(t, f, positive) for t in tree[1]]
        return None if None in items else (tree[0], items)
    if tree[0] == "not":
        inner = each(tree[1], f, not positive)
        return None if inner is None else ("not", inner)
    return f(tree, positive)


def operands(p: tuple) -> list[tuple]:
    """What a comparing part compares: columns, values, functions."""
    return {"in": lambda: [p[1], *p[2]], "cmp": lambda: [p[2], p[3]], "between": lambda: [p[1], p[2], p[3]],
            "like": lambda: [p[1], p[2], *([p[3]] if p[3] else [])], "null": lambda: [p[1]]}.get(p[0], list)()


def map_operands(p: tuple, f: Callable[[tuple], tuple]) -> tuple:
    """A comparing part with other operands."""
    kind = p[0]
    if kind == "cmp":
        return ("cmp", p[1], f(p[2]), f(p[3]))
    if kind == "in":
        return ("in", f(p[1]), [f(o) for o in p[2]], p[3])
    if kind == "between":
        return ("between", f(p[1]), f(p[2]), f(p[3]), p[4])
    if kind == "like":
        return ("like", f(p[1]), f(p[2]), f(p[3]) if p[3] else p[3], p[4])
    return ("null", f(p[1]), p[2]) if kind == "null" else p


def opened(tree: tuple, values: dict[str, Any], kind: Callable[[tuple], str]) -> Optional[tuple]:
    """
    The tree with the conditions on `COALESCE(F, value)` as conditions on F:
    the rows where F is NULL stay when the value is let through; under a NOT
    they go when it is not. COALESCE has no column type, so only next to
    values of F's own kind; None when it cannot be written so.
    """
    def one(p: tuple, positive: bool) -> Optional[tuple]:
        every = operands(p)
        coal = [o for o in every if o[0] == "coal"]
        if not coal:
            return p
        c = coal[0]
        if len(coal) > 1 or c[1][0] != "col":
            return None
        k = kind(c[1])

        def same(o: tuple) -> bool:
            if o is c:
                return True
            if o[0] == "param":
                v = values.get(o[1])
                return isinstance(v, str) if k == "text" else isinstance(v, (int, float)) and not isinstance(v, bool)
            return o[0] == ("str" if k == "text" else "num")

        if not k or (p[0] != "null" and not all(same(o) for o in every)) or (p[0] == "like" and k != "text"):
            return None
        v = constant_of(map_operands(p, lambda o: c[2] if o is c else o), values)
        if v is UNKNOWN:
            return None
        plain = map_operands(p, lambda o: c[1] if o is c else o)
        gone, there = ("null", c[1], False), ("null", c[1], True)
        if p[0] == "null":
            # F is NULL: the value's answer; F is there: IS NULL is false, IS NOT NULL true
            return plain if (v == 1) != p[2] else ("or" if p[2] else "and", [gone, there])
        return ("or", [plain, gone]) if v == 1 else ("and", [plain, there]) if v == 0 and not positive else plain

    return each(tree, one)


# ---- values ------------------------------------------------------------------------------------

def _ask(sql: str, params: dict[str, Any]) -> Any:
    """The one value of a SELECT without tables (sqlite3.Error when it has none)."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.set_authorizer(_reading_only)
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


def settle(tree: Any, values: dict[str, Any]) -> Any:
    """The tree with its joined and worked-out values as values; ValueError when one cannot be had."""
    if isinstance(tree, list):
        return [settle(x, values) for x in tree]
    if not isinstance(tree, tuple):
        return tree
    if tree[0] == "cat":
        items = [o[1] if o[0] == "str" else values.get(o[1]) for o in tree[1]]
        if any(v is None for v in items):
            raise ValueError("no value")
        return ("str", "".join(str(v) for v in items))
    if tree[0] == "fn":
        names = {v[1:] for k, v in tokens(tree[1]) or [] if k == "param"}
        try:
            v = _ask(f"SELECT {tree[1]}", {n: values.get(n) for n in names})
        except (sqlite3.Error, ValueError, OverflowError):
            raise ValueError("function") from None
        if not isinstance(v, str):
            raise ValueError("function")
        return ("now", v)
    return tuple(settle(x, values) for x in tree)


#: What `constant_of` says when the answer is not known (a value not given, a time worked out).
UNKNOWN = object()


def constant_of(tree: tuple, values: dict[str, Any]) -> Any:
    """The answer of a part without columns: 1, 0 or None (NULL); UNKNOWN when it cannot be told before."""
    params: dict[str, Any] = {}

    def operand(o: tuple) -> Optional[str]:
        if o[0] == "now":
            return None
        if o[0] == "param":
            if values.get(o[1]) is None:
                return None
            params[o[1]] = values[o[1]]
        return sqlite_operand(o)

    text = tree_sql(tree, operand)
    if text is None:
        return UNKNOWN
    try:
        return _ask(f"SELECT CASE WHEN ({text}) THEN 1 WHEN NOT ({text}) THEN 0 END", params)
    except (sqlite3.Error, ValueError, OverflowError):
        return UNKNOWN


def simplify(tree: tuple, values: dict[str, Any]) -> Union[tuple, int, None]:
    """
    The tree without its parts of values only (`(:kind = '' OR KIND = :kind)`
    is `KIND = :kind`, or true), or its answer when nothing else is left: 1,
    0 or None (NULL). A NULL part may be left out of an AND and of an OR: the
    rows kept are the same or more (under a NOT too).
    """
    if tree[0] in ("or", "and"):
        stop = 1 if tree[0] == "or" else 0
        items = [simplify(t, values) for t in tree[1]]
        if any(t == stop for t in items if isinstance(t, int)):
            return stop
        left = [t for t in items if isinstance(t, tuple)]
        if not left:
            return None if None in items else 1 - stop
        return left[0] if len(left) == 1 else (tree[0], left)
    if tree[0] == "not":
        inner = simplify(tree[1], values)
        return ("not", inner) if isinstance(inner, tuple) else None if inner is None else 1 - inner
    if columns_of(tree):
        return tree
    v = constant_of(tree, values)
    return tree if v is UNKNOWN else v


def null_rejected(tree: tuple, values: dict[str, Any]) -> bool:
    """Whether the part is not true when the table's columns are all NULL (a row a left join adds for no match)."""
    params: dict[str, Any] = {}

    def operand(o: tuple) -> Optional[str]:
        if o[0] in ("col", "head"):
            return "NULL"
        if o[0] == "late":
            return "1" if o[2] == "value" else None  # NULL next to whatever the value is
        if o[0] == "param":
            if values.get(o[1]) is None:
                return None
            params[o[1]] = values[o[1]]
        return sqlite_operand(o)

    text = tree_sql(tree, operand)
    if text is None:
        return False
    try:
        return _ask(f"SELECT CASE WHEN ({text}) THEN 1 ELSE 0 END", params) == 0
    except (sqlite3.Error, ValueError, OverflowError):
        return False
