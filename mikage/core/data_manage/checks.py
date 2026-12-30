"""
データの点検 (設計方針の段階 3; docs/features/data-management.md 「データの点検」): what does not agree in the tables of the settings file, and what
each line of it becomes when it is put right. Nothing is written here (fix.py does).

The tables are read as they are written (core/name_links.as_written): MIKAGE's own reading puts the name an ID has now in place of the one in
the table, which is what is looked for here. Rows that say the same are one line: 「船舶 > 旧分類」 of 120 records, an area gone that 3 requests
point at.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence

from ..dashboard_text import SideTable
from ..esri import EsriClient, EsriError
from ..name_links import ANY, Link, Rows, names_in, rows_of
from ..obs.api import (
    FIELDS_ROW, ClassIndex, ClassMark, FormerNames, MemberIds, Taxon, candidates_fix, class_fix, individuals_of, kind_of, member_fix, path_of,
    plain_kind, same_name,
)
from .lists import written_alike
from .records import Managed
from .registry import ALIGN, CLASSES, CLEAR, MEMBERS, NUMBER, PATH, POINT, RECORDS, ROOTS, THINGS, Kinds, Place, Pointer, Registry

#: The rows read of a table, of the records.
ROWS, RECORD_ROWS = 1_000_000, 5_000_000
#: The rows named beside a line.
SAMPLES = 3
_BETWEEN = re.compile(r"\s*[;；,、]\s*")

#: What does not agree, in the order the page lists it: the key, the title, what it means.
GROUPS = (
    ("gone", "登録のないものを指している", "消えた分類・個体・地域などを指したままの行"),
    ("apart", "名前と ID が合っていない", "名前か ID のどちらかが古い、または ID が空の行"),
    ("codes", "識別符号が空・重なっている", "1 行を指す ID がない行と、同じ ID の行"),
    ("split", "大分類が割れた対象物", "1 つの対象物の記録が、2 つ以上の大分類に分かれている"),
    ("same", "同じ名前の登録", "全角・半角、大文字・小文字、空白のちがいは同じと見る。別のものなら、そのままでよい"),
)

Said = Mapping[str, Any]
Values = dict[str, Any]


@dataclass(frozen=True)
class Target:
    """What rows are pointed at instead, chosen on the page: a row of what they point at, or a class (`name`: its path)."""
    id: str
    name: str = ""
    names: tuple[str, ...] = ()
    note: str = ""


@dataclass
class Found:
    """A line of a check: the rows that say the same."""
    id: str
    what: str
    note: str = ""
    #: What each row says now, of what would be written: {object id: {role: value}}.
    rows: dict[int, Values] = field(default_factory=dict)
    #: 「そろえる」: what each becomes.
    to: dict[int, Values] = field(default_factory=dict)
    #: The name or ID that is wrong (of several in a text).
    value: str = ""
    #: The IDs of the rows (同じ名前の個体: the page opens 個体の統合 with them), and what this line alone may be pointed at.
    ids: tuple[str, ...] = ()
    choices: tuple[Target, ...] = ()


Put = Callable[[Said, Found, Optional[Target]], Optional[Values]]


@dataclass(frozen=True)
class Check:
    """One thing looked over: its lines (`find`), and what can be done with them."""
    key: str
    group: str
    #: The table, by its key ("" the settings file), and as said on the page.
    place: str
    table: str
    label: str
    find: Callable[["Data"], list[Found]]
    fixes: tuple[str, ...] = ()
    #: What a row says when it is pointed at another (`Target`) or at nothing (None); None: it stays.
    put: Optional[Put] = None
    #: What its rows point at, where another is chosen from ("" : of the line's own, CLASSES: a class).
    to: str = ""
    note: str = ""


def text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def same(a: Any, b: Any) -> bool:
    """Whether a table says the same (an empty text is nothing: Oracle has it so)."""
    return (None if a == "" else a) == (None if b == "" else b)


def key_of(*said: Any) -> str:
    """The id of a line: what it says, in short (the same at the next check)."""
    return hashlib.sha256(json.dumps([text(s) for s in said], ensure_ascii=False).encode()).hexdigest()[:16]


# ---- what is read -------------------------------------------------------------------------------------


class Data:
    """The tables as they are now, each read once when first asked (in the thread of the check, `as_written`)."""

    def __init__(self, client: EsriClient, registry: Registry, managed: Managed, config: Any = None):
        self.client, self.registry, self.managed, self.config = client, registry, managed, config
        self._tables: dict[str, Any] = {}
        self._rows: dict[str, Any] = {}
        self._listed: dict[str, Any] = {}

    def _once(self, kept: dict[str, Any], key: str, read: Callable[[], Any]) -> Any:
        """(A table that cannot be read is asked once: each of its checks says why.)"""
        if key not in kept:
            try:
                kept[key] = read()
            except EsriError as error:
                kept[key] = error
        if isinstance(kept[key], EsriError):
            raise kept[key]
        return kept[key]

    def place(self, key: str) -> Place:
        return self.registry.places[key]

    def table(self, key: str) -> SideTable:
        place = self.place(key)
        return self._once(self._tables, key, lambda: SideTable(self.client, place.source, (), place.label))

    def _all(self, key: str) -> dict[int, Values]:
        def read() -> dict[int, Values]:
            place = self.place(key)
            return dict(self.table(key).rows("" if place.source.where else "1=1", place.reads, RECORD_ROWS if key in self.registry.records else ROWS))

        return self._once(self._rows, key, read)

    def rows(self, key: str) -> dict[int, Values]:
        """{object id: what it says by role} of a table (of the records, those deleted left out)."""
        if key not in self.registry.records:
            return self._all(key)
        return self._once(self._rows, f"kept:{key}", lambda: {oid: said for oid, said in self._all(key).items() if said.get("deleted") in (None, "")})

    def every(self, key: str) -> Iterable[Values]:
        """The rows of a table pointed at, those left out by its `where` too (a 衛星 not in use is there all the same)."""
        place = self.place(key)
        if not place.source.where or key in self.registry.records:
            return self._all(key).values()

        def read() -> list[Values]:
            table = SideTable(self.client, replace(place.source, where=None), (), place.label)
            return [said for _oid, said in table.rows("1=1", {place.id, *place.names} & set(place.source.fields), ROWS)]

        return self._once(self._rows, f"every:{key}", read)

    def directory(self, link: Link) -> Rows:
        """The rows of a table whose names are kept beside their IDs (core/name_links.py)."""
        def read() -> Rows:
            rows = rows_of(self.client, link.to, within=0)
            if rows is None:
                raise EsriError("紐付け先の表の取得に失敗", code="E101", detail=link.to.url)
            return rows

        return self._once(self._listed, f"link:{link.to}", read)

    # ---- the classification ----

    @cached_property
    def taxa(self) -> list[Taxon]:
        return self.managed.taxonomy.load() or []

    @cached_property
    def former(self) -> FormerNames:
        return self.managed.changes.former()

    @cached_property
    def index(self) -> ClassIndex:
        return ClassIndex(self.taxa, self.former)

    @cached_property
    def _above(self) -> set[str]:
        """The classes and what is above them (a 大分類 may have no row of its own)."""
        return {kind_of(t.path[:n]) for t in self.taxa for n in range(1, len(t.path) + 1)}

    def is_class(self, kind: str) -> bool:
        return plain_kind(kind) in self._above

    def class_now(self, kind: str, class_id: str = "") -> str:
        """The class a name (or its 分類 ID) stands for now; "" none."""
        if self.is_class(kind):
            return plain_kind(kind)
        now = self.index.kind(kind, class_id)
        return now if now in self.index.by_kind else ""

    @cached_property
    def members(self) -> MemberIds:
        kept = {text(s.get("id")) for s in self.rows("individuals").values()} if "individuals" in self.registry.places else None
        return MemberIds(self.taxa, self.managed.taxonomy.load_fields(), kept, self.former)

    @cached_property
    def thing_names(self) -> dict[str, str]:
        """What the 対象物 are called."""
        return {text(said.get("objectId")): text(said.get("objectName")) for key in self.registry.records for said in self.rows(key).values()}

    # ---- what is pointed at ----

    def listed(self, to: str) -> dict[str, Target]:
        """The rows of what is pointed at, by their IDs (case aside)."""
        def read() -> dict[str, Target]:
            if to == CLASSES:
                return {i.upper(): Target(i, k) for k, i in self.index.by_kind.items()}
            if to in (RECORDS, THINGS):
                return self._recorded("id" if to == RECORDS else "objectId")
            out: dict[str, Target] = {}
            for key in ("individuals",) if to == MEMBERS else self.registry.directories.get(to, ()):
                place = self.place(key)
                for said in self.every(key):
                    if i := text(said.get(place.id)):
                        note = text(said.get("path")) if to == MEMBERS else ""
                        out.setdefault(i.upper(), Target(i, next((n for r in place.names if (n := text(said.get(r)))), i), note=note))
            return out

        return self._once(self._listed, to, read)

    def _recorded(self, role: str) -> dict[str, Target]:
        """Every record (or 対象物) there is, those deleted and those of the 保存先 of another classification too."""
        found = [said for key in self.registry.records for said in self.every(key)]
        for source in self.registry.others:
            found += [said for _oid, said in SideTable(self.client, source, ("id",), "観測記録").rows("1=1", ("id", "objectId"), RECORD_ROWS)]
        return {i.upper(): Target(i) for said in found if (i := text(said.get(role)))}

    def title(self, key: str, said: Said) -> str:
        """What a row is called, for the person: a link after what it is of."""
        place = self.place(key)
        if place.of and (i := text(said.get(place.of[0]))):
            try:
                of = self.listed(place.of[1]).get(i.upper())
            except EsriError:
                of = None
            return of.name if of is not None and of.name else i
        return next((n for r in place.names if (n := text(said.get(r)))), "") or text(said.get(place.id)) or "名前なし"

    def titles(self, key: str, rows: Iterable[Said]) -> str:
        """The rows of a line, some of them by name."""
        names = list(dict.fromkeys(self.title(key, said) for said in rows))
        return "、".join(names[:SAMPLES]) + (f" ほか {len(names) - SAMPLES}" if len(names) > SAMPLES else "")


def _lines(data: Data, key: str, groups: Mapping[tuple, dict[int, Values]], what: Callable[[tuple], str], value: Callable[[tuple], str] = lambda g: "") -> list[Found]:
    """A line for each group of rows, the largest first."""
    whole = data.rows(key)
    out = [Found(key_of(*group), what(group), data.titles(key, (whole[oid] for oid in rows)), rows, value=value(group)) for group, rows in groups.items()]
    return sorted(out, key=lambda f: (-len(f.rows), f.what))


# ---- pointing at what is not there -------------------------------------------------------------------------


def _pointing(data: Data, p: Pointer) -> Iterator[tuple[int, Said, str]]:
    if not data.table(p.place).has(p.role):
        return
    for oid, said in data.rows(p.place).items():
        i = text(said.get(p.role))
        if i and (p.when is None or text(said.get(p.when[0])) in p.when[1]):
            yield oid, said, i


def _now(p: Pointer, data: Data, i: str) -> Optional[Target]:
    """What was merged into another since, as what it is now; None: it was not, or that is gone too."""
    if p.to == CLASSES:
        kind = data.index.of_id(i)
        return Target(data.index.by_kind[kind], kind) if kind in data.index.by_kind else None
    if p.to == MEMBERS:
        now = data.members.now(i)
        return Target(now, data.members.ids[now][0]) if now != i else None
    now = data.former.thing_now(i) if p.to == THINGS else i
    return Target(now, data.thing_names.get(now, "")) if now != i else None


def _gone(p: Pointer, data: Data) -> list[Found]:
    listed, groups, named = data.listed(p.to), {}, {}
    for oid, said, i in _pointing(data, p):
        if i.upper() in listed or _now(p, data, i) is not None:
            continue
        groups.setdefault((i,), {})[oid] = {r: said.get(r) for r in (p.role, p.name) if r}
        named.setdefault(i, text(said.get(p.name)) if p.name else "")
    return _lines(data, p.place, groups, lambda g: named[g[0]] or g[0], lambda g: g[0])


def _pointed(p: Pointer, _said: Said, _found: Found, target: Optional[Target]) -> Values:
    return {p.role: target.id if target else None, **({p.name: (target.name if target else None)} if p.name else {})}


def _moved(p: Pointer, data: Data) -> list[Found]:
    """The ID of a class, individual or 対象物 merged into another (written after it), and a class's former name beside its ID."""
    groups: dict[tuple, dict[int, Values]] = {}
    to: dict[tuple, Values] = {}
    for oid, said, i in _pointing(data, p):
        now = _now(p, data, i)
        if now is not None and (i != now.id or (p.to == CLASSES and p.place == "knowledgeLinks" and text(said.get(p.name)) != now.name)):
            group = (i, text(said.get(p.name)), now.id, now.name)
            new = {p.role: now.id, **({p.name: now.name} if p.name and now.name else {})}
            groups.setdefault(group, {})[oid] = {r: said.get(r) for r in new}
            to[group] = new
    lines = _lines(data, p.place, groups, lambda g: f"{g[1] or g[0]} → {g[3] or g[2]}", lambda g: key_of(*g))
    return _aligned(lines, {key_of(*g): v for g, v in to.items()})


#: What is merged into another, and how a row pointing at the former one is told.
_MERGED = {CLASSES: "分類の名前と分類 ID", MEMBERS: "統合する前の個体", THINGS: "統合する前の対象物"}


def _aligned(lines: list[Found], to: Mapping[str, Values]) -> list[Found]:
    for f in lines:
        f.to = {oid: dict(to[f.id]) for oid in f.rows}
    return lines


# ---- a class by its name -------------------------------------------------------------------------------------


def _said_kinds(said: str, form: str) -> list[str]:
    if form == PATH:
        return [said] if said else []
    if said.startswith("["):
        try:
            return [str(k) for k in json.loads(said)]
        except ValueError:
            return []
    return [k for k in _BETWEEN.split(said) if k]


def _with_kind(said: str, form: str, was: str, now: str) -> Optional[str]:
    """A text of classes with one of them another, or without it (now ""), each once."""
    if form == PATH:
        return now or None
    kinds = [now if k == was else k for k in _said_kinds(said, form)]
    kinds = list(dict.fromkeys(path_of(k)[0] if form == ROOTS else k for k in kinds if path_of(k)))
    if not kinds:
        return None
    return json.dumps(kinds, ensure_ascii=False) if said.startswith("[") else ("," if form == ROOTS else "; ").join(kinds)


def _kinds_said(data: Data, k: Kinds) -> Iterator[tuple[int, str, str]]:
    """(row, its text, each class of it that is none now.)"""
    if data.table(k.place).has(k.role):
        for oid, said in data.rows(k.place).items():
            for kind in _said_kinds(text(said.get(k.role)), k.form):
                if not data.is_class(kind) and not (k.place == "taxonomy" and kind == FIELDS_ROW):
                    yield oid, text(said.get(k.role)), kind


def _no_class(k: Kinds, data: Data) -> list[Found]:
    groups: dict[tuple, dict[int, Values]] = {}
    for oid, said, kind in _kinds_said(data, k):
        if not data.class_now(kind):
            groups.setdefault((kind,), {})[oid] = {k.role: data.rows(k.place)[oid].get(k.role)}
    return _lines(data, k.place, groups, lambda g: g[0], lambda g: g[0])


def _former_kind(k: Kinds, data: Data) -> list[Found]:
    """A class's former name: MIKAGE reads it as the class, the others who read the table do not."""
    groups: dict[tuple, dict[int, Values]] = {}
    for oid, said, kind in _kinds_said(data, k):
        if now := data.class_now(kind):
            groups.setdefault((kind, now), {})[oid] = {k.role: data.rows(k.place)[oid].get(k.role)}
    lines = _lines(data, k.place, groups, " → ".join)
    ways = {key_of(*g): g for g in groups}
    for f in lines:
        was, now = ways[f.id]
        f.to = {oid: {k.role: _with_kind(text(v[k.role]), k.form, was, now)} for oid, v in f.rows.items()}
    return lines


def _kind_put(k: Kinds, said: Said, found: Found, target: Optional[Target]) -> Values:
    return {k.role: _with_kind(text(said[k.role]), k.form, found.value, target.name if target else "")}


# ---- the records --------------------------------------------------------------------------------------------


_KIND = ("kind", "classId", "readKind")


def _mark(oid: int, said: Said) -> ClassMark:
    return ClassMark(str(oid), text(said.get("kind")), text(said.get("classId")), text(said.get("objectName")), text(said.get("memberId")),
                     text(said.get("readKind")), text(said.get("candidates")), text(said.get("objectId")), activity=text(said.get("activity")))


def _has(data: Data, place: str, roles: Iterable[str]) -> list[str]:
    return [r for r in roles if data.table(place).has(r)]


def _records_no_class(place: str, data: Data) -> list[Found]:
    groups: dict[tuple, dict[int, Values]] = {}
    roles = _has(data, place, _KIND)
    for oid, said in data.rows(place).items():
        kind = text(said.get("kind"))
        if kind and not data.class_now(kind, text(said.get("classId"))):
            groups.setdefault((kind,), {})[oid] = {r: said.get(r) for r in roles}
    return _lines(data, place, groups, lambda g: g[0], lambda g: g[0])


def _record_put(said: Said, _found: Found, target: Optional[Target]) -> Optional[Values]:
    """A record of another class: its 判読の種別 goes with it when it was the same (the class is another, not the reading)."""
    if target is None:
        return None
    new = {"kind": target.name, "classId": target.id or None}
    if text(said.get("readKind")) and plain_kind(text(said["readKind"])) == plain_kind(text(said.get("kind"))):
        new["readKind"] = target.name
    return {r: v for r, v in new.items() if r in said}


#: 「記録の種別をそろえる」 in parts: the attributes each writes, the first the one it is about.
_APART = {"class": ("classId", "kind", "readKind"), "member": ("memberId", "objectName", "objectId", "kind", "classId", "readKind"), "candidates": ("candidates",),
          "activity": ("activity",)}
_ROLES = {"kind": "kind", "class_id": "classId", "read_kind": "readKind", "member_id": "memberId", "object_name": "objectName", "object_id": "objectId",
          "candidates": "candidates", "activity": "activity"}


def _apart(what: str, mark: ClassMark, data: Data) -> dict[str, str]:
    if what == "class":
        return class_fix(mark, data.index)
    if what == "activity":
        now = data.index.activity(mark.activity, mark.kind)
        return {"activity": now} if now != mark.activity else {}
    return (member_fix if what == "member" else candidates_fix)(mark, data.index, data.members)


def _records_apart(place: str, what: str, data: Data) -> list[Found]:
    """
    「記録の種別をそろえる」, of the records there are, by `what`: the class's name and ID, the individual's ID (with its name, class and 対象物, of
    one merged into another since), 候補の種別; and a 活動 put together with another since.
    """
    roles = _has(data, place, _APART[what])
    if _APART[what][0] not in roles:
        return []
    groups: dict[tuple, dict[int, Values]] = {}
    to: dict[int, Values] = {}
    for oid, said in data.rows(place).items():
        mark = _mark(oid, said)
        fix = _apart(what, mark, data)
        new = {_ROLES[k]: v for k, v in fix.items() if _ROLES[k] in roles and not same(said.get(_ROLES[k]), v)}
        if new:
            to[oid] = new
            group = (_apart_words(what, mark, fix), *(fix.get(k) for k in ("kind", "member_id", "activity")), mark.candidates if what == "candidates" else "")
            groups.setdefault(group, {})[oid] = {r: said.get(r) for r in new}
    lines = _lines(data, place, groups, lambda g: g[0])
    for f in lines:
        f.to = {oid: to[oid] for oid in f.rows}
    return lines


def _apart_words(what: str, mark: ClassMark, fix: Mapping[str, str]) -> str:
    if what == "class":
        if not mark.kind:
            return "種別のない記録（分類 ID だけ残っている）"
        return f"{mark.kind} → {fix['kind']}" if "kind" in fix else f"{mark.kind}（分類 ID {'が違う' if mark.class_id else 'なし'}）"
    if what == "member":
        name = mark.object_name
        if "object_name" in fix:
            return f"{name} → {fix['object_name']}（{mark.kind}、統合した個体）"
        return f"{name}（{mark.kind}、{'統合する前の対象物' if 'member_id' not in fix else '個体 ID が違う' if mark.member_id else '個体 ID なし'}）"
    return f"{mark.activity} → {fix['activity']}" if what == "activity" else mark.object_name or mark.kind


def _split(place: str, data: Data) -> list[Found]:
    """The 対象物 whose records are of two 大分類: made one with the most of them, or with the class chosen."""
    things: dict[str, list[int]] = {}
    rows = data.rows(place)
    for oid, said in rows.items():
        if text(said.get("objectId")) and path_of(text(said.get("kind"))):
            things.setdefault(text(said["objectId"]), []).append(oid)
    roles, out = _has(data, place, ("kind", "classId", "candidates")), []
    for thing, oids in things.items():
        roots = Counter(path_of(text(rows[o]["kind"]))[0] for o in oids)
        if len(roots) < 2:
            continue
        oids.sort(key=lambda o: (rows[o].get("imageTime") or 0, o))
        kinds = Counter(plain_kind(text(rows[o]["kind"])) for o in oids)
        last = {path_of(text(rows[o]["kind"]))[0]: plain_kind(text(rows[o]["kind"])) for o in oids}
        latest = {path_of(text(rows[o]["kind"]))[0]: n for n, o in enumerate(oids)}
        most = max(roots, key=lambda r: (roots[r], latest[r]))
        f = Found(key_of(thing), text(rows[oids[-1]].get("objectName")) or thing, "・".join(f"{k} {n} 件" for k, n in kinds.most_common()),
                  {o: {r: rows[o].get(r) for r in roles} for o in oids}, value=thing,
                  choices=tuple(Target(data.index.by_kind.get(k, ""), k, note=f"{n} 件") for k, n in kinds.most_common()))
        to = Target(data.index.by_kind.get(last[most], ""), last[most])
        f.to = {o: new for o, said in f.rows.items() if (new := _split_put(said, f, to))}
        out.append(f)
    return sorted(out, key=lambda f: (-len(f.rows), f.what))


def _split_put(said: Said, _found: Found, target: Optional[Target]) -> Optional[Values]:
    """(判読の種別 stays: what was read of the image that day.)"""
    if target is None or path_of(text(said.get("kind")))[:1] == path_of(target.name)[:1]:
        return None
    new = {"kind": target.name, "classId": target.id or None, "candidates": None}
    return {r: v for r, v in new.items() if r in said and not same(said.get(r), v)}


# ---- a name beside an ID ----------------------------------------------------------------------------------


def _as_named(link: Link, said: Said, rows: Rows) -> tuple[Optional[Values], str]:
    """(What a row becomes for its names and its ID to agree, None when they do; what of it no row has any more.)"""
    if link.many:
        return _as_listed(link, said, rows)
    names, i = tuple(text(said.get(n)) for n in link.names), text(said.get(link.id)).upper()
    # (A name alone may be of something else on purpose: a 衛星 by its series, any ジオフェンス.)
    if link.typed and (not any(names) or names == (ANY,)):
        return ({link.id: None} if i else None), ""
    by_name = rows.id_of(names) if any(names) else None
    if i in rows.names:
        if link.typed and by_name:
            return ({link.id: by_name} if by_name != i else None), ""
        now = rows.named(i, names)
        return ({n: v or None for n, v in zip(link.names, now)} if now is not None and now != names else None), ""
    if by_name:
        return {link.id: by_name}, ""
    if i:
        return None, "・".join(n for n in names if n) or i
    return None, "・".join(n for n in names if n) if not link.to.id.upper().startswith("SAT") else ""


def _as_listed(link: Link, said: Said, rows: Rows) -> tuple[Optional[Values], str]:
    names, ids = names_in(said.get(link.names[0])), [i.strip().upper() for i in text(said.get(link.id)).split(",")]
    ids = ids if len(ids) == len(names) else [""] * len(names)
    new = [(i, rows.names[i][0]) if i in rows.names else (rows.id_of((n,)) or "", n) for n, i in zip(names, ids)]
    gone = next((n for i, n in new if not i), "")
    to = {link.names[0]: ", ".join(n for _i, n in new) or None, link.id: ", ".join(i for i, _n in new) if any(i for i, _n in new) else None}
    apart = [n for _i, n in new] != names or (any(i for i, _n in new) and [i for i, _n in new] != ids)
    return (to if apart else None), gone


def _unsure(link: Link, said: Said, rows: Rows, twice: set[str]) -> bool:
    """Whether a name without an ID of a row is that of two: which is meant is for a person to say (tools/arcgis/assign_ids.py leaves it too)."""
    names = [(n,) for n in names_in(said.get(link.names[0]))] if link.many else [tuple(text(said.get(n)) for n in link.names)]
    ids = text(said.get(link.id)).upper().split(",") if link.many else [text(said.get(link.id)).upper()]
    ids = ids if len(ids) == len(names) else [""] * len(names)
    return any(i.strip() not in rows.names and " > ".join(n).casefold() in twice for n, i in zip(names, ids))


def _link_apart(place: str, link: Link, data: Data) -> list[Found]:
    groups: dict[tuple, dict[int, Values]] = {}
    to: dict[tuple, Values] = {}
    if not data.table(place).has(link.id):
        return []
    rows, unsure = data.directory(link), {}
    times = Counter(" > ".join(names).casefold() for names in rows.names.values())
    twice = {name for name, n in times.items() if n > 1}
    for oid, said in data.rows(place).items():
        new, _gone = _as_named(link, said, rows)
        if new and _unsure(link, said, rows, twice):
            unsure.setdefault(tuple(text(said.get(c)) for c in link.names), {})[oid] = {c: said.get(c) for c in (*link.names, link.id)}
        elif new:
            group = (*(text(said.get(c)) for c in (*link.names, link.id)), *(f"{c}={v}" for c, v in new.items()))
            groups.setdefault(group, {})[oid] = {c: said.get(c) for c in (*link.names, link.id)}
            to[group] = new

    def words(group: tuple) -> str:
        names, i, new = "・".join(n for n in group[:len(link.names)] if n), group[len(link.names)], to[group]
        now = "・".join(text(new[n]) for n in link.names if text(new.get(n)))
        if now and now != names:
            return f"{names or '名前なし'} → {now}"
        return f"{names or i}（ID {'が違う' if i else 'なし'}）"

    lines = _aligned(_lines(data, place, groups, words), {key_of(*g): v for g, v in to.items()})
    return lines + _lines(data, place, unsure, lambda g: f"{'・'.join(n for n in g if n)}（同じ名前の登録が 2 つ以上。ArcGIS Pro で ID を入れる）")


def _link_gone(place: str, link: Link, data: Data) -> list[Found]:
    groups: dict[tuple, dict[int, Values]] = {}
    rows = data.directory(link)
    for oid, said in data.rows(place).items():
        _new, gone = _as_named(link, said, rows)
        if gone:
            groups.setdefault((gone,), {})[oid] = {c: said.get(c) for c in (*link.names, link.id) if c in said}
    return _lines(data, place, groups, lambda g: g[0], lambda g: g[0])


def _link_put(link: Link, said: Said, found: Found, target: Optional[Target]) -> Values:
    if not link.many:
        names = target.names if target else (None,) * len(link.names)
        new = {**dict(zip(link.names, names)), link.id: target.id if target else None}
    else:
        names = names_in(said.get(link.names[0]))
        ids = [i.strip() for i in text(said.get(link.id)).split(",")]
        pairs = [(n, i) for n, i in zip(names, ids if len(ids) == len(names) else [""] * len(names))]
        pairs = [(target.name, target.id) if n == found.value and target else (n, i) for n, i in pairs if n != found.value or target]
        pairs = list({n: (n, i) for n, i in pairs}.values())
        new = {link.names[0]: ", ".join(n for n, _i in pairs) or None, link.id: ", ".join(i for _n, i in pairs) if any(i for _n, i in pairs) else None}
    return {c: v for c, v in new.items() if c in said}


# ---- the 識別符号, the same name --------------------------------------------------------------------------------


def _is_row(place: Place, said: Said) -> bool:
    return not (place.key == "taxonomy" and text(said.get("path")) == FIELDS_ROW)


def _no_code(key: str, data: Data) -> list[Found]:
    place = data.place(key)
    if not data.table(key).has(place.id):
        return []
    rows = data.rows(key)
    used = {text(said.get(place.id)).upper() for said in rows.values()}
    out = []
    for oid, said in rows.items():
        if text(said.get(place.id)) or not _is_row(place, said):
            continue
        f = Found(str(oid), data.title(key, said), "", {oid: {place.id: said.get(place.id)}})
        if callable(place.given):
            i = place.given(said)
            f.to = {oid: {place.id: i if i.upper() not in used else place.given({})}}
            used.add(i.upper())
        elif place.given and (i := _shared(place, said, rows.values())):
            f.to = {oid: {place.id: i}}
        out.append(f)
    return out


def _shared(place: Place, said: Said, rows: Iterable[Said]) -> str:
    """The ID of another row of the same thing (a 衛星 with a row a mode)."""
    key = thing_of(place, said)
    return next((text(r[place.id]) for r in rows if text(r.get(place.id)) and thing_of(place, r) == key), "") if key else ""


def thing_of(place: Place, said: Said) -> str:
    return next((f"{r}:{v.casefold()}" for r in place.same if (v := text(said.get(r)))), "")


def _code_twice(key: str, data: Data) -> list[Found]:
    place, groups = data.place(key), {}
    if not data.table(key).has(place.id):
        return []
    for oid, said in data.rows(key).items():
        if i := text(said.get(place.id)):
            groups.setdefault((i.upper(),), {})[oid] = {place.id: said.get(place.id)}
    whole = data.rows(key)
    # (One ID for the rows of one 衛星 is as it should be.)
    twice = {g: rows for g, rows in groups.items() if len(rows) > 1 and (not place.same or len({thing_of(place, whole[o]) for o in rows}) > 1)}
    return _lines(data, key, twice, lambda g: g[0])


def _same_names(key: str, data: Data) -> list[Found]:
    place, groups = data.place(key), {}
    rows = data.rows(key)
    for oid, said in rows.items():
        if name := same_name(text(said.get(place.names[0]))):
            groups.setdefault((name,), {})[oid] = {}
    out = []
    for group, oids in groups.items():
        if len(oids) > 1:
            said = [rows[o] for o in oids]
            beside = ["・".join(b for r in place.beside if (b := _beside(data, key, r, s))) or text(s.get(place.id)) for s in said]
            out.append(Found(key_of(*group), text(said[0].get(place.names[0])), "、".join(beside[:SAMPLES]) + (" ほか" if len(beside) > SAMPLES else ""),
                             oids, ids=tuple(text(s.get(place.id)) for s in said)))
    return sorted(out, key=lambda f: (-len(f.rows), f.what))


def _same_members(data: Data) -> list[Found]:
    """The 個体 written alike, as 「個体の統合」 lists them (of one 大分類; a name and another's 別名 too)."""
    known = {x.id: x for x in individuals_of(data.taxa, set(data.managed.taxonomy.member_oids))}
    oids = {text(said.get("id")): oid for oid, said in data.rows("individuals").items()}
    return [Found(key_of(*ids), "・".join(dict.fromkeys(known[i].name for i in ids)), "、".join(known[i].kind for i in ids), {oids[i]: {} for i in ids if i in oids}, ids=ids)
            for ids in written_alike(known.values())]


def _beside(data: Data, key: str, role: str, said: Said) -> str:
    value = text(said.get(role))
    if role == "parent" and value and key in data.registry.directories:
        above = data.listed(key).get(value.upper())
        return above.name if above is not None else value
    return value


# ---- the settings file ---------------------------------------------------------------------------------------


def _settings(data: Data) -> list[Found]:
    """The classes the settings file names (a former name is read as the class: only those that are none are told)."""
    said: list[tuple[str, str]] = []
    for name in ("ai_models", "ai_result_sources"):
        for x in getattr(data.config, name, None) or []:
            where = f"{'aiModels' if name == 'ai_models' else 'aiResultSources'}（{getattr(x, 'label', '') or getattr(x, 'name', '')}）の kinds"
            said += [(where, k) for k in (getattr(x, "kinds", None) or {}).values()]
    for s in getattr(data.config, "observation_stores", None) or []:
        said += [(f"observationStores（{s.label}）の skipKinds", k) for k in getattr(getattr(s, "reviews", None), "skip_kinds", None) or ()]
    return [Found(key_of(where, k), k, where, {}) for where, k in dict.fromkeys((w, text(k)) for w, k in said) if k and not data.class_now(k)]


# ---- all of them -------------------------------------------------------------------------------------------------


def checks_of(r: Registry) -> list[Check]:
    """Every check of the tables there are, in the order of GROUPS."""
    out: list[Check] = []

    def add(key: str, place: str, label: str, find: Callable[[Data], list[Found]], fixes: Sequence[str] = (), **more: Any) -> None:
        out.append(Check(key, key.split(":", 1)[0], place, r.places[place].label if place else "設定ファイル", label, find, tuple(fixes), **more))

    for place in r.records:
        add(f"gone:{place}:kind", place, "分類体系にない種別", partial(_records_no_class, place), (POINT,), put=_record_put, to=CLASSES)
        add(f"apart:{place}:class", place, "種別と分類 ID", partial(_records_apart, place, "class"), (ALIGN,))
        add(f"apart:{place}:member", place, "対象物の名前と個体 ID", partial(_records_apart, place, "member"), (ALIGN,))
        add(f"apart:{place}:candidates", place, "候補の種別と分類 ID", partial(_records_apart, place, "candidates"), (ALIGN,))
        add(f"apart:{place}:activity", place, "活動の前の名前", partial(_records_apart, place, "activity"), (ALIGN,), note="MIKAGE は今の活動として読む")
        add(f"split:{place}", place, "大分類が 2 つ以上の対象物", partial(_split, place), (ALIGN, POINT), put=_split_put)
    for k in r.kinds:
        if k.place not in r.records:
            add(f"gone:{k.place}:{k.role}", k.place, "分類体系にない分類", partial(_no_class, k), k.fixes, put=partial(_kind_put, k), to=CLASSES)
            add(f"apart:{k.place}:{k.role}", k.place, "分類の前の名前", partial(_former_kind, k), (ALIGN,), note="MIKAGE は今の分類として読む")
    for p in r.pointers:
        note = "この PC だけの観測記録（共有していないもの）を指す行も出る" if p.to in (RECORDS, THINGS) else ""
        add(p.key, p.place, f"登録のない{p.label}", partial(_gone, p), p.fixes, put=partial(_pointed, p), to=p.to, note=note)
        if p.to in _MERGED and p.place not in r.records:
            add(p.key.replace("gone:", "apart:", 1), p.place, _MERGED[p.to], partial(_moved, p), (ALIGN,), to=p.to)
    for place, link in r.links:
        label = _link_label(link)
        # (A row without a チーム is one: a 上限 or a 衛星 left out would say nothing, and a condition without its ジオフェンス would hold anywhere.)
        clear = len(link.names) == 1 and not link.typed and not link.to.id.upper().startswith("SAT")
        add(f"gone:{place}:{link.id}", place, f"登録のない{label}", partial(_link_gone, place, link), (POINT, CLEAR) if clear else (POINT,), put=partial(_link_put, link),
            to=f"link:{link.to.url}")
        add(f"apart:{place}:{link.id}", place, f"{label}の名前と ID", partial(_link_apart, place, link), (ALIGN,), to=f"link:{link.to.url}")
    for key, place in r.places.items():
        if place.id:
            add(f"codes:{key}:empty", key, "ID が空の行", partial(_no_code, key), (NUMBER,) if place.given else ())
            add(f"codes:{key}:twice", key, "同じ ID の行", partial(_code_twice, key), note="どの行を残すか、ArcGIS Pro で確かめて直す")
        if place.called:
            add(f"same:{key}", key, f"同じ名前の{place.called}", _same_members if key == "individuals" else partial(_same_names, key))
    add("gone:settings", "", "分類体系にない分類", _settings, note="設定ファイルを直す")
    groups, places = [g[0] for g in GROUPS], [*r.places, ""]
    return sorted(out, key=lambda c: (groups.index(c.group), places.index(c.place)))


_LINKED = {"JOIN_RULE": "結合ルール", "GEOFENCE": "ジオフェンス", "SAT": "衛星", "QUOTA": "年間撮像上限", "TEAM": "チーム"}


def _link_label(link: Link) -> str:
    return next((v for k, v in _LINKED.items() if link.to.id.upper().startswith(k)), link.to.id)


def chosen_from(data: Data, check: Check, link: Optional[Link]) -> dict[str, Target]:
    """What the rows of a check may be pointed at instead, by ID (upper case)."""
    if link is None:
        return data.listed(check.to) if check.to else {}
    rows = data.directory(link)
    return {i: Target(i, "・".join(n for n in names if n), names) for i, names in rows.names.items()}


__all__ = ["Check", "Data", "Found", "GROUPS", "Said", "Target", "Values", "checks_of", "chosen_from", "key_of", "same", "text", "thing_of"]
