"""
組織台帳 (tsudo, 2026-11-30: 「組織を管理したい。モノがどこ所属とか、ネームド
エリアがどの組織と関係あるか、建物もそう」「列挙した以外にも紐付けられる情報が
あれば対象に」): the other side's organisations (units, agencies, companies),
kept in one ledger and linked to what MIKAGE knows of them.

Not 「共有の関心地域」 (the areas the office itself shares, core/named_areas.py,
called 組織の関心地域 until 2026-11-30), nor 依頼グループ or 担当 (the office's
own groups and roles): those are 自分たち, these are 相手方.

Both tables live in Esri (the settings file's `organizations` only says where):

- TBL_ORGANIZATION (no shape): one row per organisation — its id (ORG-1A2B3C4D,
  given by the plugin and never changed), name, English name, よみがな, other
  names (略称・旧名, by commas), the organisation above it (PARENT_ID: the tree,
  海軍 ▸ 艦隊 ▸ 護衛隊群), its kind (軍・政府機関・企業…), country
  (TBL_COUNTRY's code), 有効 (0: dissolved or reorganised), order and a note;
- TBL_ORG_LINK (no shape): one row per organisation and item — which item
  (ITEM_TYPE and ITEM_ID: a known individual, a thing, a record, a named area, a
  building, an event or a reference info), how they are related (LINK_KIND:
  所属・拠点・使用…), since and until when (START_AT, END_AT: empty until =
  still), where it was learnt and a note. Several rows per item may be (a base
  used by two units; a ship moved from one group to another, the old link kept
  with its END_AT).

Everyone adds and edits (tsudo 2026-11-30, as the named areas); an organisation
with links or organisations under it is not deleted (set 有効 off).

A record's organisation at its image's time (tsudo 2026-11-30: 「例外だけ記録に
付けられる」): its own links, else its thing's, else its known individual's —
the first of these that has a link covering that time (`resolve`).
"""
from __future__ import annotations

import re
import secrets
import time
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from . import edit_stamp
from .esri import EsriClient, EsriError, fit_value, quote
from .sources import EsriSource, esri_source_of
from .util import is_number, is_record, js_string, ms_of

#: The organisation table's attributes by role.
DEFAULT_ORG_FIELDS = {
    "id": "ORG_ID", "name": "ORG_NAME", "nameEn": "ORG_NAME_EN", "kana": "NAME_KANA", "alias": "NAME_ALIAS",
    "parent": "PARENT_ID", "kind": "ORG_KIND", "country": "COUNTRY_CODE", "active": "ACTIVE", "order": "SORT_ORDER",
    "note": "NOTE",
}
#: The link table's attributes by role.
DEFAULT_LINK_FIELDS = {
    "id": "LINK_ID", "org": "ORG_ID", "type": "ITEM_TYPE", "item": "ITEM_ID", "label": "ITEM_LABEL", "kind": "LINK_KIND",
    "start": "START_AT", "end": "END_AT", "source": "SOURCE", "note": "NOTE",
}
NEEDED_ORG = ("id", "name")
NEEDED_LINK = ("org", "type", "item")

#: What an organisation is linked to (ITEM_TYPE) and what the plugin calls them.
MEMBER, THING, OBSERVATION, NAMED_AREA, BUILDING, EVENT, REFERENCE = (
    "member", "thing", "observation", "namedArea", "building", "event", "referenceInfo")
ITEM_TYPES = (MEMBER, THING, OBSERVATION, NAMED_AREA, BUILDING, EVENT, REFERENCE)
ITEM_LABELS = {MEMBER: "既知の個体", THING: "モノ", OBSERVATION: "観測記録", NAMED_AREA: "地名", BUILDING: "建物",
               EVENT: "イベント", REFERENCE: "参考情報"}
#: How they are related: the words offered for each kind of item (the first is the default); any other may be typed.
KINDS_FOR = {
    MEMBER: ("所属", "関連"),
    THING: ("所属", "関連"),
    OBSERVATION: ("所属", "関与", "関連"),
    NAMED_AREA: ("拠点", "管理", "使用", "関連"),
    BUILDING: ("使用", "管理", "関連"),
    EVENT: ("関与", "関連"),
    REFERENCE: ("発表元", "対象", "関連"),
}
#: Kinds of organisations offered before any is typed (ORG_KIND; the ones in use are offered too).
ORG_KINDS = ("軍", "政府機関", "企業", "団体")
#: Rows read at most (more is an error, never a silent cut).
LIMIT = 200_000
CHUNK = 100
#: A day (an END_AT covers its whole day).
DAY_MS = 86_400_000
#: 別名 are written with commas (、 ; and new lines too).
_ALIAS_SPLIT = re.compile(r"[,、，;；\n]+")


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def _active(v: Any) -> bool:
    if v is None or v == "":
        return True
    if v is False or (is_number(v) and v == 0):
        return False
    return not re.fullmatch(r"(0|false|no|off|いいえ|無効|停止)", _text(v), re.IGNORECASE)


def same_text(text: str) -> str:
    """A name as compared: width, case and spaces aside (ＪＭＳＤＦ = jmsdf)."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip().casefold()


def aliases_of(value: Any) -> tuple[str, ...]:
    """別名 of a cell or a typed text: by commas (、 ; new lines too), each once."""
    out: list[str] = []
    for part in _ALIAS_SPLIT.split(_text(value)):
        part = part.strip()
        if part and same_text(part) not in {same_text(o) for o in out}:
            out.append(part)
    return tuple(out)


def alias_text(aliases: Iterable[str]) -> str:
    return ", ".join(a for a in aliases if a)


def new_org_id() -> str:
    """`ORG-1A2B3C4D`: short enough to type, random enough not to meet another PC's."""
    return "ORG-" + secrets.token_hex(4).upper()


def new_link_id() -> str:
    return str(uuid.uuid4())


# ---- settings -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class OrgSettings:
    """`organizations`: the organisation table and its link table (None: organisations without links)."""
    table: EsriSource
    links: Optional[EsriSource] = None


_KEYS = ("url", "fields", "where", "links")


def org_settings_of(value: Any, problems: list[str]) -> Optional[OrgSettings]:
    """`organizations`: the table's URL, or `{ "url", "fields", "where", "links" }`; None when it cannot be used."""
    at = "organizations"
    if isinstance(value, str):
        value = {"url": value}
    if not is_record(value):
        problems.append(f'{at} は組織台帳（TBL_ORGANIZATION）の URL か {{ "url", "links" }} で指定')
        return None
    for k in value:
        if k not in _KEYS and k != "token":  # (a token: said once for the whole file, config.token_problem)
            problems.append(f"{at}.{k} は使えないキー（{'・'.join(_KEYS)}）")
    table = esri_source_of({k: v for k, v in value.items() if k in ("url", "fields", "where")}, at, DEFAULT_ORG_FIELDS, problems,
                           editable=True)
    links = None
    if value.get("links") not in (None, False, ""):
        links = esri_source_of(value["links"], f"{at}.links", DEFAULT_LINK_FIELDS, problems, editable=True)
    if table is None:
        return None
    return OrgSettings(table=table, links=links)


# ---- organisations and links ----------------------------------------------------------------------


@dataclass
class Organization:
    """One row of TBL_ORGANIZATION."""
    id: str
    name: str
    name_en: str = ""
    kana: str = ""
    aliases: tuple[str, ...] = ()
    parent: str = ""
    kind: str = ""
    country: str = ""
    active: bool = True
    order: Optional[float] = None
    note: str = ""
    oid: Optional[int] = None
    created_by: str = ""
    created_at: Optional[int] = None
    updated_by: str = ""
    updated_at: Optional[int] = None

    def names(self) -> list[str]:
        """Its name, English name, よみがな and other names (each once)."""
        out: list[str] = []
        for n in (self.name, self.name_en, self.kana, *self.aliases):
            if n and n not in out:
                out.append(n)
        return out

    def matches(self, text: str) -> bool:
        """Whether a search text (several words: all of them) is in its names, its id, its kind or its note."""
        words = same_text(text).split()
        if not words:
            return True
        hay = same_text(" ".join([*self.names(), self.id, self.kind, self.country, self.note]))
        return all(w in hay for w in words)


def org_sort_key(o: Organization) -> tuple:
    return (o.order is None, o.order or 0.0, same_text(o.kana or o.name), o.id)


@dataclass
class OrgLink:
    """One row of TBL_ORG_LINK: an organisation and an item, how and when."""
    org: str
    type: str
    item: str
    label: str = ""
    kind: str = ""
    start: Optional[int] = None
    end: Optional[int] = None
    source: str = ""
    note: str = ""
    id: str = ""
    oid: Optional[int] = None
    created_by: str = ""
    created_at: Optional[int] = None

    def covers(self, at: Optional[float] = None) -> bool:
        """Whether the link holds at a time (ms; None: now). START_AT empty = always before, END_AT covers its whole day."""
        t = time.time() * 1000 if at is None else at
        if self.start is not None and t < self.start:
            return False
        return self.end is None or t < self.end + DAY_MS

    def is_past(self, now: Optional[float] = None) -> bool:
        """Ended (its END_AT before today): 「以前の」 links."""
        t = time.time() * 1000 if now is None else now
        return self.end is not None and t >= self.end + DAY_MS

    @property
    def key(self) -> tuple[str, str]:
        return self.type, self.item


def link_sort_key(x: OrgLink) -> tuple:
    """Current links first, then the latest start first."""
    return (x.end is not None, -(x.end or 0), -(x.start or 0), x.created_at or 0)


def org_of(a: dict, fields: dict[str, str], oid_field: str = "OBJECTID") -> Optional[Organization]:
    """A row as an organisation; None without its id."""
    def text(role: str) -> str:
        return _text(a.get(fields[role])) if role in fields else ""

    oid_ = text("id")
    if not oid_:
        return None
    order = a.get(fields.get("order", ""))
    oid = a.get(oid_field)
    tracking = edit_stamp.tracking().fields
    return Organization(
        id=oid_, name=text("name") or oid_, name_en=text("nameEn"), kana=text("kana"), aliases=aliases_of(a.get(fields.get("alias", ""))),
        parent=text("parent"), kind=text("kind"), country=text("country"),
        active=_active(a.get(fields["active"])) if fields.get("active") in a else True,
        order=float(order) if is_number(order) else None, note=text("note"), oid=int(oid) if is_number(oid) else None,
        created_by=_text(a.get(tracking.get("createdBy", ""))), created_at=ms_of(a.get(tracking.get("createdAt", ""))),
        updated_by=_text(a.get(tracking.get("updatedBy", ""))), updated_at=ms_of(a.get(tracking.get("updatedAt", ""))),
    )


def link_of(a: dict, fields: dict[str, str], oid_field: str = "OBJECTID") -> Optional[OrgLink]:
    """A row as a link; None without its organisation, item or a known kind of item."""
    def text(role: str) -> str:
        return _text(a.get(fields[role])) if role in fields else ""

    org, kind_of_item, item = text("org"), text("type"), text("item")
    if not org or not item or kind_of_item not in ITEM_TYPES:
        return None
    oid = a.get(oid_field)
    tracking = edit_stamp.tracking().fields
    return OrgLink(
        org=org, type=kind_of_item, item=item, label=text("label"), kind=text("kind"), start=ms_of(a.get(fields.get("start", ""))),
        end=ms_of(a.get(fields.get("end", ""))), source=text("source"), note=text("note"), id=text("id"),
        oid=int(oid) if is_number(oid) else None,
        created_by=_text(a.get(tracking.get("createdBy", ""))), created_at=ms_of(a.get(tracking.get("createdAt", ""))),
    )


# ---- the book -----------------------------------------------------------------------------------


@dataclass
class OrgBook:
    """The organisations and their links as read (links: None without the link table)."""
    orgs: list[Organization] = field(default_factory=list)
    links: Optional[list[OrgLink]] = None
    #: Whether the link table has its own id (LINK_ID) and dates: what the forms offer.
    link_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self.reindex()

    def reindex(self) -> None:
        self._by_id = {o.id.casefold(): o for o in self.orgs}
        self._kids: dict[str, list[Organization]] = {}
        for o in self.orgs:
            p = o.parent.casefold() if o.parent and o.parent.casefold() in self._by_id and o.parent.casefold() != o.id.casefold() else ""
            self._kids.setdefault(p, []).append(o)
        self._by_item: dict[tuple[str, str], list[OrgLink]] = {}
        self._by_org: dict[str, list[OrgLink]] = {}
        for x in self.links or []:
            self._by_item.setdefault((x.type, x.item), []).append(x)
            self._by_org.setdefault(x.org.casefold(), []).append(x)

    @property
    def has_links(self) -> bool:
        return self.links is not None

    def find(self, org_id: str) -> Optional[Organization]:
        return self._by_id.get((org_id or "").casefold())

    def children(self, org_id: str = "") -> list[Organization]:
        """The organisations right under one ("" the tops), in their order."""
        return sorted(self._kids.get((org_id or "").casefold(), []), key=org_sort_key)

    def chain(self, org_id: str) -> list[Organization]:
        """The organisation and those above it, nearest first (a loop stops it)."""
        out: list[Organization] = []
        seen: set[str] = set()
        o = self.find(org_id)
        while o is not None and o.id.casefold() not in seen:
            seen.add(o.id.casefold())
            out.append(o)
            o = self.find(o.parent) if o.parent else None
        return out

    def path_text(self, org_id: str) -> str:
        """Those above it, nearest first: 「第1護衛隊群 ▸ 自衛艦隊」 ("" for a top)."""
        return " ▸ ".join(o.name for o in self.chain(org_id)[1:])

    def label(self, org_id: str) -> str:
        """「第1護衛隊（第1護衛隊群 ▸ 自衛艦隊）」; the id itself when not in the book (deleted)."""
        o = self.find(org_id)
        if o is None:
            return org_id
        above = self.path_text(org_id)
        return f"{o.name}（{above}）" if above else o.name

    def tree(self, wanted: Optional[Callable[[Organization], bool]] = None) -> list[tuple[int, Organization]]:
        """
        The organisations in tree order with their depth (0 the tops); with
        `wanted`, those it takes and the ones above them. A parent not there
        (or a loop) puts one at the top.
        """
        keep: Optional[set[str]] = None
        if wanted is not None:
            keep = set()
            for o in self.orgs:
                if wanted(o):
                    keep.update(x.id.casefold() for x in self.chain(o.id))
        out: list[tuple[int, Organization]] = []
        seen: set[str] = set()

        def walk(key: str, depth: int) -> None:
            for o in self.children(key):
                k = o.id.casefold()
                if k in seen:
                    continue
                seen.add(k)
                if keep is None or k in keep:
                    out.append((depth, o))
                    walk(k, depth + 1)

        walk("", 0)
        for o in sorted(self.orgs, key=org_sort_key):  # in a loop: shown at the top
            k = o.id.casefold()
            if k not in seen:
                seen.add(k)
                if keep is None or k in keep:
                    out.append((0, o))
                    walk(k, 1)
        return out

    def descendants(self, org_id: str) -> list[Organization]:
        """The organisations under one (not itself), any depth."""
        out: list[Organization] = []
        seen = {(org_id or "").casefold()}
        todo = [(org_id or "").casefold()]
        while todo:
            for o in self._kids.get(todo.pop(), []):
                k = o.id.casefold()
                if k not in seen:
                    seen.add(k)
                    out.append(o)
                    todo.append(k)
        return out

    def links_of(self, item_type: str, item_id: str) -> list[OrgLink]:
        """An item's links (any time), current first."""
        return sorted(self._by_item.get((item_type, item_id), []), key=link_sort_key)

    def links_of_org(self, org_id: str, below: bool = False) -> list[OrgLink]:
        """An organisation's links (with `below`, those of the organisations under it too)."""
        ids = [org_id] + ([o.id for o in self.descendants(org_id)] if below else [])
        out: list[OrgLink] = []
        for i in ids:
            out.extend(self._by_org.get(i.casefold(), []))
        return out

    def link_count(self, org_id: str) -> int:
        return len(self._by_org.get((org_id or "").casefold(), []))

    def kinds_in_use(self) -> list[str]:
        """ORG_KIND: those offered first, then those written in the rows."""
        out = list(ORG_KINDS)
        for o in self.orgs:
            if o.kind and o.kind not in out:
                out.append(o.kind)
        return out

    def by_name(self, text: str, active_only: bool = False) -> list[Organization]:
        """The organisations a text names exactly (its name, English name or another name; width and case aside)."""
        q = same_text(text)
        if not q:
            return []
        return [o for o in self.orgs if (o.active or not active_only) and any(same_text(n) == q for n in (o.name, o.name_en, *o.aliases))]

    def search(self, text: str) -> list[Organization]:
        return [o for o in sorted(self.orgs, key=org_sort_key) if o.matches(text)]


def check_org(o: Organization, book: OrgBook, original: Optional[Organization] = None) -> list[str]:
    """Why an organisation cannot be saved (nothing: it can)."""
    problems = []
    if not o.name.strip():
        problems.append("名前が必要")
    if not o.id.strip():
        problems.append("組織ID が必要")
    others = [x for x in book.orgs if original is None or x.id.casefold() != original.id.casefold()]
    if any(x.id.casefold() == o.id.strip().casefold() for x in others):
        problems.append(f"組織ID「{o.id.strip()}」は使用中")
    if o.parent:
        if o.parent.casefold() == o.id.strip().casefold():
            problems.append("上位に自分自身は選べない")
        elif original is not None and o.parent.casefold() in {x.id.casefold() for x in book.descendants(original.id)}:
            problems.append("上位に自分の下の組織は選べない")
        elif book.find(o.parent) is None:
            problems.append(f"上位の組織「{o.parent}」がない")
    return problems


def delete_problems(o: Organization, book: OrgBook) -> list[str]:
    """Why an organisation cannot be deleted: links, or organisations under it (then 有効 is turned off instead)."""
    problems = []
    n = book.link_count(o.id)
    if n:
        problems.append(f"紐付けが {n} 件ある")
    kids = book.children(o.id)
    if kids:
        problems.append(f"下に {len(kids)} 組織ある")
    return problems


@dataclass
class Resolved:
    """An item's organisations at a time, where they come from (how that level is shown: "" its own links) and its item type."""
    links: list[OrgLink]
    source: str = ""
    level: str = ""


def resolve(book: OrgBook, levels: Sequence[tuple[str, str, str]], at: Optional[float] = None) -> Resolved:
    """
    The organisations of the first level that has links covering `at` (ms;
    None now): levels are (item type, item id, how it is shown), the item's
    own first — for a record ((observation, OBS_ID, ""), (thing, OBJECT_ID,
    "モノ"), (member, MEMBER_ID, "個体「かが」")). Nothing found: no links.
    """
    for kind_of_item, item_id, shown in levels:
        if not item_id:
            continue
        found = [x for x in book.links_of(kind_of_item, item_id) if x.covers(at)]
        if found:
            return Resolved(found, shown, kind_of_item)
    return Resolved([])


def link_text(book: OrgBook, x: OrgLink, with_dates: bool = True) -> str:
    """「第1護衛隊（第1護衛隊群 ▸ 自衛艦隊）・所属（2025-04-01〜）」."""
    out = book.label(x.org) + (f"・{x.kind}" if x.kind else "")
    if with_dates and (x.start is not None or x.end is not None):
        out += f"（{day_text(x.start)}〜{day_text(x.end)}）"
    return out


def day_text(ms: Optional[float]) -> str:
    """「2026-11-30」 of a time (this PC's day); "" for None."""
    if ms is None:
        return ""
    return time.strftime("%Y-%m-%d", time.localtime(ms / 1000))


# ---- 所属 of the known individuals, as text before 2026-11-30 -----------------------------------------


@dataclass
class TextMatch:
    """What 「所属の文字から紐付け…」 found: the individuals of each 所属 text, and the organisation it names."""
    text: str
    members: list[tuple[str, str]]  # (MEMBER_ID, label)
    orgs: list[Organization]

    @property
    def found(self) -> Optional[Organization]:
        return self.orgs[0] if len(self.orgs) == 1 else None


def match_texts(book: OrgBook, members: Iterable[tuple[str, str, str]]) -> list[TextMatch]:
    """
    The individuals' 所属 written as text ((MEMBER_ID, label, text)), one line
    per text: the organisation of that name (exactly, width and case aside;
    several: none chosen). Individuals linked already as 所属 to it are left out.
    """
    by_text: dict[str, TextMatch] = {}
    for member_id, label, text in members:
        text = (text or "").strip()
        if not member_id or not text:
            continue
        line = by_text.get(same_text(text))
        if line is None:
            line = by_text[same_text(text)] = TextMatch(text, [], book.by_name(text))
        line.members.append((member_id, label))
    out = []
    for line in by_text.values():
        o = line.found
        if o is not None:
            have = {x.item for x in book.links_of_org(o.id) if x.type == MEMBER and x.kind == "所属"}
            line.members = [m for m in line.members if m[0] not in have]
        if line.members:
            out.append(line)
    return sorted(out, key=lambda m: (m.found is None, -len(m.members), m.text))


# ---- Esri ---------------------------------------------------------------------------------------


def _need(types: dict[str, str], fields: dict[str, str], roles: Iterable[str], what: str) -> None:
    missing = [fields[r] for r in roles if fields[r] not in types]
    if missing:
        raise EsriError(f"{what}に必要な項目がない（管理者に連絡: {'・'.join(missing)}）", code="E704")


def _where(source: EsriSource, clause: str = "") -> str:
    parts = [c for c in (source.where, clause) if c]
    return " AND ".join(f"({c})" for c in parts) or "1=1"


def _values(values: dict[str, Any], fields: dict[str, str], types: dict[str, str], lengths: dict[str, int]) -> dict[str, Any]:
    out = {}
    for role, v in values.items():
        name = fields.get(role)
        if not name or name not in types:
            continue
        if isinstance(v, str) and lengths.get(name):
            v = v[:lengths[name]]
        out[name] = fit_value(v, types[name])
    return out


def load_book(client: EsriClient, settings: OrgSettings, token: Optional[str] = None, links_token: Optional[str] = None,
              cancelled: Optional[Callable[[], bool]] = None) -> OrgBook:
    """Every organisation and every link (none without the link table)."""
    s = settings.table
    info = client.layer(s.url, token, refresh=True)
    _need(info.field_types, s.fields, NEEDED_ORG, "組織台帳")
    rows = client.query_all(s.url, _where(s), token, geometry=False, limit=LIMIT, cancelled=cancelled)
    orgs = [o for o in (org_of(r.get("attributes") or {}, s.fields, info.object_id_field) for r in rows) if o is not None]
    links: Optional[list[OrgLink]] = None
    link_fields: tuple[str, ...] = ()
    if settings.links is not None:
        ls = settings.links
        li = client.layer(ls.url, links_token, refresh=True)
        _need(li.field_types, ls.fields, NEEDED_LINK, "組織の紐付けの表")
        link_fields = tuple(role for role, name in ls.fields.items() if name in li.field_types)
        rows = client.query_all(ls.url, _where(ls), links_token, geometry=False, limit=LIMIT, cancelled=cancelled)
        links = [x for x in (link_of(r.get("attributes") or {}, ls.fields, li.object_id_field) for r in rows) if x is not None]
    return OrgBook(sorted(orgs, key=org_sort_key), links, link_fields)


def save_org(client: EsriClient, settings: OrgSettings, o: Organization, token: Optional[str] = None) -> Organization:
    """Adds or updates an organisation (by its object id, else its id); the organisation as saved."""
    s = settings.table
    info = client.layer(s.url, token, refresh=True)
    _need(info.field_types, s.fields, NEEDED_ORG, "組織台帳")
    if not o.name.strip():
        raise ValueError("名前がない")
    values = {"id": o.id.strip(), "name": o.name.strip(), "nameEn": o.name_en.strip() or None, "kana": o.kana.strip() or None,
              "alias": alias_text(o.aliases) or None, "parent": o.parent.strip() or None, "kind": o.kind.strip() or None,
              "country": o.country.strip() or None, "active": 1 if o.active else 0, "order": o.order, "note": o.note.strip() or None}
    attributes = _values(values, s.fields, info.field_types, info.field_lengths)
    oid = o.oid
    if oid is None:
        # Saved already (an answer lost on the way, then 保存 again): updated, not added twice.
        there = client.find(s.url, s.fields["id"], [o.id.strip()], token, out_fields=f"{info.object_id_field},{s.fields['id']}")
        hit = there.get(o.id.strip())
        if hit is not None and is_number(hit.get(info.object_id_field)):
            oid = int(hit[info.object_id_field])
    if oid is None:
        result = client.apply_edits(s.url, adds=[{"attributes": attributes}], token=token)
        r = (result.add_results or [{}])[0]
        if not r.get("success"):
            raise EsriError(code="E305", detail="組織の追加: " + ((r.get("error") or {}).get("description") or ""))
        return replace(o, oid=int(r["objectId"]) if is_number(r.get("objectId")) else None)
    attributes[info.object_id_field] = oid
    result = client.apply_edits(s.url, updates=[{"attributes": attributes}], token=token)
    r = (result.update_results or [{}])[0]
    if not r.get("success"):
        raise EsriError(code="E305", detail="組織の更新: " + ((r.get("error") or {}).get("description") or "ほかの人が削除済みか"))
    return replace(o, oid=oid)


def delete_org(client: EsriClient, settings: OrgSettings, o: Organization, token: Optional[str] = None) -> None:
    """Deletes an organisation's row (the caller has checked it has no links and nothing under it)."""
    if o.oid is None:
        return
    results = client.delete_features(settings.table.url, [o.oid], token)
    if results and not all(r.get("success") for r in results):
        raise EsriError(code="E305", detail="組織の削除: " + ((results[0].get("error") or {}).get("description") or ""))


def _links_source(settings: OrgSettings) -> EsriSource:
    if settings.links is None:
        raise EsriError("組織の紐付けは使えない（管理者に連絡: organizations.links）", code="E703")
    return settings.links


def save_links(client: EsriClient, settings: OrgSettings, links: Sequence[OrgLink], token: Optional[str] = None) -> list[OrgLink]:
    """Adds the links without an object id and updates the others; the links as saved, in their order."""
    s = _links_source(settings)
    info = client.layer(s.url, token, refresh=True)
    _need(info.field_types, s.fields, NEEDED_LINK, "組織の紐付けの表")
    out = [replace(x, id=x.id or new_link_id()) for x in links]
    for x in out:
        if x.type not in ITEM_TYPES:
            raise ValueError(x.type)
    adds, updates, add_at, update_at = [], [], [], []
    for i, x in enumerate(out):
        values = {"id": x.id, "org": x.org, "type": x.type, "item": x.item, "label": x.label or None, "kind": x.kind or None,
                  "start": x.start, "end": x.end, "source": x.source or None, "note": x.note or None}
        attributes = _values(values, s.fields, info.field_types, info.field_lengths)
        if x.oid is None:
            adds.append({"attributes": attributes})
            add_at.append(i)
        else:
            attributes[info.object_id_field] = x.oid
            updates.append({"attributes": attributes})
            update_at.append(i)
    result = client.apply_edits(s.url, adds=adds, updates=updates, token=token)
    failures = []
    for i, r in zip(add_at, result.add_results):
        if r.get("success"):
            out[i] = replace(out[i], oid=int(r["objectId"]) if is_number(r.get("objectId")) else None,
                             created_by=out[i].created_by or edit_stamp.user_name(), created_at=out[i].created_at or edit_stamp.now_ms())
        else:
            failures.append((r.get("error") or {}).get("description") or "追加失敗")
    for _i, r in zip(update_at, result.update_results):
        if not r.get("success"):
            failures.append((r.get("error") or {}).get("description") or "ほかの人が削除済みか")
    if failures:
        raise EsriError(f"紐付け {len(failures)} 件をサーバーが受け付けない", code="E305", detail=failures[0])
    return out


def delete_links(client: EsriClient, settings: OrgSettings, links: Sequence[OrgLink], token: Optional[str] = None) -> int:
    """Takes links away (their rows deleted; the organisations and items stay); how many."""
    s = _links_source(settings)
    ids = list(dict.fromkeys(x.oid for x in links if x.oid is not None))
    removed = 0
    for start in range(0, len(ids), 500):
        results = client.delete_features(s.url, ids[start:start + 500], token)
        failed = [r for r in results if not r.get("success")]
        if failed:
            raise EsriError(f"紐付け {len(failed)} 件の解除をサーバーが受け付けない", code="E305",
                            detail=(failed[0].get("error") or {}).get("description") or "")
        removed += len(results) or len(ids[start:start + 500])
    return removed

