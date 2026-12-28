"""
管理番号リスト (tsudo 2026-12-04: 「画像カタログなんだけど、検索時、ネームドエリアから事前に作った管理番号のリストを
条件に検索する範囲モードがほしいな。管理番号のリストはそれ用の画面を作ったほうがいいかも」): lists of named
areas (TBL_NAMED_AREA's 管理番号) made beforehand, kept in two Esri tables:

- TBL_NAMED_AREA_LIST (`namedAreas.lists`): one row per list, its name, who sees it and a note;
- TBL_NAMED_AREA_LIST_ITEM (`namedAreas.listItems`): one row per 管理番号 of a list, in its order.

Who sees a list (公開範囲, tsudo 21:20 JST: 「共有レベルは、利用者すべて、チーム(自分が所属するやつだけ選べる)、
個人にしてもいいかも」): 全員 (everyone), a チーム (a 依頼グループ of TBL_REQUEST_GROUP: those whose MEMBERS
have the user; only one's own groups are offered) or 個人 (its maker alone). Whoever sees a list may use it and
change its name, note and areas; who sees it (and deleting it) is its maker's to change.

The image catalog searches over the listed areas' shapes (範囲「管理番号リスト」, ui/catalog_parts/area_lists.py)
and lists the images under each area with that image's rating of it (画像の評価, core/image_reviews.py: tsudo
「一覧に地域列は追加しないで。画像のツリーみたいにして、ネームドエリアを列挙しつつ、その画像のその地域の評価が
ある場合はそれを出す」). The window that makes the lists is ui/area_list_dialog.py.
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from . import edit_stamp, name_links
from .esri import EsriClient, EsriError, fit_value, quote, too_long
from .image_reviews import ImageReview
from .sources import EsriSource, esri_source_of
from .util import is_number, js_string, ms_of

__all__ = [
    "AreaIdList", "DEFAULT_ITEM_FIELDS", "DEFAULT_LIST_FIELDS", "EVERYONE", "ListedArea", "PERSONAL", "SHARES", "TEAM",
    "area_rating", "check_list", "copy_name", "delete_list", "list_sources_of", "load_lists", "new_list", "parse_ids",
    "UNRATED", "problems_text", "resolve", "save_ids", "save_list", "visible_where",
]

#: The list table's attributes by role.
DEFAULT_LIST_FIELDS = {
    "id": "LIST_ID", "name": "LIST_NAME", "share": "SHARE_LEVEL", "team": "TEAM_NAME", "owner": "OWNER_USER", "note": "NOTE",
    "teamId": "TEAM_ID",
}
#: The item table's attributes by role.
DEFAULT_ITEM_FIELDS = {"list": "LIST_ID", "areaId": "NAMED_AREA_ID", "order": "SORT_ORDER"}
#: The attributes without which the tables cannot be used.
NEEDED_LIST = ("id", "name", "share", "owner")
NEEDED_ITEM = ("list", "areaId")
#: 公開範囲: everyone, a team (a 依頼グループ), its maker alone.
EVERYONE, TEAM, PERSONAL = "全員", "チーム", "個人"
SHARES = (EVERYONE, TEAM, PERSONAL)
#: The longest name and note (the tables' lengths).
NAME_MAX, NOTE_MAX = 255, 1000
#: The most areas a list holds (a search over more is slow on the server, and the tree long).
MOST_ITEMS = 2000
#: The most lists read.
LIMIT = 10_000
#: Lists asked for their items at a time.
CHUNK = 100
#: 管理番号 are written apart by new lines, commas, tabs, spaces and semicolons (a column pasted from Excel too).
_ID_SPLIT = re.compile(r"[\s,、，;；]+")


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def share_of(value: Any) -> str:
    """公開範囲 as written (全員・チーム・個人; ALL/TEAM/USER too); empty is 全員 (a row made in ArcGIS Pro without it)."""
    t = _text(value)
    if t in SHARES:
        return t
    return {"all": EVERYONE, "everyone": EVERYONE, "public": EVERYONE, "共有": EVERYONE, "team": TEAM, "group": TEAM,
            "user": PERSONAL, "personal": PERSONAL, "private": PERSONAL, "": EVERYONE}.get(t.casefold(), PERSONAL)


def same(a: str, b: str) -> bool:
    """Whether two user, team or 管理番号 texts are the same, case and surrounding spaces aside."""
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def parse_ids(text: str) -> list[str]:
    """
    管理番号 typed or pasted (one a line, by commas, tabs or spaces; full-width letters and digits as half-width),
    each once (case aside) in the order written.
    """
    out: list[str] = []
    seen: set[str] = set()
    for part in _ID_SPLIT.split(unicodedata.normalize("NFKC", text or "")):
        part = part.strip().strip("'\"")
        if part and part.casefold() not in seen:
            seen.add(part.casefold())
            out.append(part)
    return out


@dataclass(frozen=True)
class ListSources:
    """Where the lists are: `namedAreas.lists` and `namedAreas.listItems`."""
    lists: EsriSource
    items: EsriSource


def list_sources_of(value: dict, at: str, problems: list[str]) -> Optional[ListSources]:
    """`lists` and `listItems` of `namedAreas` (both or neither: a list without its areas cannot be used); None without them."""
    lists, items = value.get("lists"), value.get("listItems")
    if lists in (None, False, "") and items in (None, False, ""):
        return None
    if lists in (None, False, "") or items in (None, False, ""):
        problems.append(f"{at}.lists と {at}.listItems は両方で指定（管理番号リストの表と、その中身の表）")
        return None
    a = esri_source_of(lists, f"{at}.lists", DEFAULT_LIST_FIELDS, problems, editable=True)
    b = esri_source_of(items, f"{at}.listItems", DEFAULT_ITEM_FIELDS, problems, editable=True)
    return ListSources(a, b) if a is not None and b is not None else None


# ---- the lists ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AreaIdList:
    """One list: its 管理番号 in order and who sees it."""
    id: str
    name: str
    share: str = PERSONAL
    #: The 依頼グループ that sees it (share チーム).
    team: str = ""
    #: Who made it (the user name, as editTracking writes it).
    owner: str = ""
    note: str = ""
    ids: tuple[str, ...] = ()
    #: Its row in the list table (None before it is saved).
    oid: Optional[int] = None
    updated_at: Optional[int] = None
    updated_by: str = ""

    def share_text(self) -> str:
        """公開範囲 as listed: 全員, チーム（第1班）, 個人."""
        return f"{TEAM}（{self.team}）" if self.share == TEAM and self.team else self.share

    def owned_by(self, user: str) -> bool:
        """Whether `user` made it (a list nobody is the maker of: everyone who sees it)."""
        return not self.owner.strip() or same(self.owner, user)

    def seen_by(self, user: str, teams: Iterable[str]) -> bool:
        """Whether `user` (in the 依頼グループ `teams`) sees it, and so may use and change it."""
        if self.share == EVERYONE or self.owned_by(user):
            return True
        return self.share == TEAM and any(same(self.team, t) for t in teams)

    def holds(self, area_id: str) -> bool:
        return any(same(i, area_id) for i in self.ids)


def new_list(name: str, user: str, share: str = PERSONAL, team: str = "", note: str = "", ids: Sequence[str] = ()) -> AreaIdList:
    return AreaIdList(id=str(uuid.uuid4()), name=name.strip(), share=share, team=team.strip() if share == TEAM else "",
                      owner=user.strip(), note=note.strip(), ids=tuple(ids))


def check_list(lst: AreaIdList, lists: Sequence[AreaIdList], teams: Sequence[str] = ()) -> list[str]:
    """Why a list cannot be saved as it is ([] when it can)."""
    out = []
    if not lst.name.strip():
        out.append("名前が必要")
    elif len(lst.name.strip()) > NAME_MAX:
        out.append(f"名前は {NAME_MAX} 文字まで")
    elif any(o.id != lst.id and same(o.name, lst.name) for o in lists):
        out.append(f"「{lst.name.strip()}」は同じ名前のリストがある")
    if lst.share not in SHARES:
        out.append("公開範囲は全員・チーム・個人から選択")
    elif lst.share == TEAM:
        if not lst.team.strip():
            out.append("チームを選択")
        elif teams is not None and not any(same(lst.team, t) for t in teams):
            out.append(f"「{lst.team}」は自分のチーム以外（自分が入っているチームだけ選択可能）")
    if len(lst.note) > NOTE_MAX:
        out.append(f"メモは {NOTE_MAX} 文字まで")
    if len(lst.ids) > MOST_ITEMS:
        out.append(f"管理番号は 1 つのリストに {MOST_ITEMS} 件まで")
    return out


def copy_name(name: str, lists: Sequence[AreaIdList]) -> str:
    """「〇〇 のコピー」 (「〇〇 のコピー 2」 … when taken)."""
    base = f"{name.strip()} のコピー"
    taken = {lst.name.strip().casefold() for lst in lists}
    if base.casefold() not in taken:
        return base
    n = 2
    while f"{base} {n}".casefold() in taken:
        n += 1
    return f"{base} {n}"


def visible_where(source: EsriSource, user: str, teams: Sequence[str], team_ids: Sequence[str] = ()) -> str:
    """
    The lists `user` sees: everyone's, theirs, and their teams' (by name or ID; the table's own `where` too). Who sees what is the
    plugin's courtesy, not a guard: anyone with the service can read the table.
    """
    f = source.fields
    parts = [f"{f['share']} = {quote(EVERYONE)}", f"{f['share']} IS NULL", f"UPPER({f['owner']}) = {quote(user.strip().upper())}"]
    names = [t.strip().upper() for t in teams if t.strip()]
    if names and "team" in f:
        named = f"UPPER({f['team']}) IN ({', '.join(quote(n) for n in names)})"
        if team_ids:
            named = f"({named} OR {f['teamId']} IN ({', '.join(quote(i) for i in team_ids)}))"
        parts.append(f"({f['share']} = {quote(TEAM)} AND {named})")
    mine = "(" + " OR ".join(parts) + ")"
    return f"({source.where}) AND {mine}" if source.where else mine


def _need(types: dict[str, str], source: EsriSource, roles: Sequence[str], what: str) -> None:
    missing = [source.fields[r] for r in roles if source.fields[r] not in types]
    if missing:
        raise EsriError(f"{what}に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")


def _oid(attributes: dict, oid_field: str) -> Optional[int]:
    v = attributes.get(oid_field)
    if not is_number(v):
        v = next((x for k, x in attributes.items() if str(k).upper() in ("OBJECTID", "FID", "OID") and is_number(x)), None)
    return int(v) if is_number(v) else None


def list_of(attributes: dict, fields: dict[str, str], oid_field: str = "OBJECTID") -> Optional[AreaIdList]:
    """A row of the list table (None without its id)."""
    a = attributes
    list_id = _text(a.get(fields["id"]))
    if not list_id:
        return None
    tracking = edit_stamp.tracking().fields
    return AreaIdList(
        id=list_id, name=_text(a.get(fields["name"])) or list_id, share=share_of(a.get(fields["share"])),
        team=_text(a.get(fields.get("team", ""))), owner=_text(a.get(fields["owner"])), note=_text(a.get(fields.get("note", ""))),
        oid=_oid(a, oid_field),
        updated_at=ms_of(a.get(tracking.get("updatedAt", ""))) or ms_of(a.get(tracking.get("createdAt", ""))),
        updated_by=_text(a.get(tracking.get("updatedBy", ""))) or _text(a.get(tracking.get("createdBy", ""))),
    )


@dataclass
class _Item:
    list_id: str
    area_id: str
    order: Optional[float]
    oid: Optional[int]


def _items(client: EsriClient, sources: ListSources, list_ids: Sequence[str], token: Optional[str],
           cancelled: Optional[Callable[[], bool]] = None) -> list[_Item]:
    """The item rows of the lists `list_ids`."""
    source = sources.items
    info = client.layer(source.url, token, refresh=True)
    _need(info.field_types, source, NEEDED_ITEM, "管理番号リストの中身の表")
    f = source.fields
    out: list[_Item] = []
    wanted = list(dict.fromkeys(i for i in list_ids if i))
    for start in range(0, len(wanted), CHUNK):
        if cancelled and cancelled():
            break
        chunk = wanted[start:start + CHUNK]
        where = f"{f['list']} IN ({', '.join(quote(i) for i in chunk)})"
        if source.where:
            where = f"({source.where}) AND {where}"
        for row in client.query_all(source.url, where, token, geometry=False, limit=MOST_ITEMS * CHUNK * 2, cancelled=cancelled):
            a = row.get("attributes") or {}
            area_id = _text(a.get(f["areaId"]))
            if not area_id:
                continue
            order = a.get(f.get("order", ""))
            out.append(_Item(_text(a.get(f["list"])), area_id, float(order) if is_number(order) else None, _oid(a, info.object_id_field)))
    return out


def _in_order(items: Iterable[_Item]) -> list[_Item]:
    return sorted(items, key=lambda i: (i.order is None, i.order or 0, i.oid if i.oid is not None else 1 << 62))


def _ids_of(items: Iterable[_Item]) -> tuple[str, ...]:
    """The 管理番号 of a list's rows in order, each once (a row twice: the first)."""
    out: list[str] = []
    for i in _in_order(items):
        if not any(same(i.area_id, o) for o in out):
            out.append(i.area_id)
    return tuple(out)


def load_lists(client: EsriClient, sources: ListSources, user: str, teams: Sequence[str] = (), token: Optional[str] = None,
               cancelled: Optional[Callable[[], bool]] = None) -> list[AreaIdList]:
    """The lists `user` (in the 依頼グループ `teams`) sees, with their 管理番号, by name."""
    if not user.strip():
        raise EsriError("利用者名が不明（管理者に連絡: editTracking.user）", code="E205")
    source = sources.lists
    info = client.layer(source.url, token, refresh=True)
    _need(info.field_types, source, NEEDED_LIST, "管理番号リストの表")
    link = next((x for x in name_links.links_at(source.url) if x.id in info.field_types), None)
    where = visible_where(source, user, teams, name_links.ids_of(client, link, teams, token) if link is not None else ())
    rows = client.query_all(source.url, where, token, geometry=False, limit=LIMIT, cancelled=cancelled)
    lists = [x for x in (list_of(r.get("attributes") or {}, source.fields, info.object_id_field) for r in rows) if x is not None]
    lists = [x for x in lists if x.seen_by(user, teams)]
    by_list: dict[str, list[_Item]] = {}
    for item in _items(client, sources, [x.id for x in lists], token, cancelled):
        by_list.setdefault(item.list_id.casefold(), []).append(item)
    out = [replace(x, ids=_ids_of(by_list.get(x.id.casefold(), []))) for x in lists]
    return sorted(out, key=lambda x: (x.name.casefold(), x.id))


def _attributes(lst: AreaIdList, source: EsriSource, types: dict[str, str], lengths: dict[str, int]) -> dict[str, Any]:
    f = source.fields
    values = {f["id"]: lst.id, f["name"]: lst.name.strip(), f["share"]: lst.share, f["owner"]: lst.owner.strip() or None}
    if "team" in f:
        values[f["team"]] = lst.team.strip() if lst.share == TEAM and lst.team.strip() else None
    if "note" in f:
        values[f["note"]] = lst.note.strip() or None
    problem = too_long({f["name"]: ("名前", values[f["name"]]), f.get("note", ""): ("メモ", lst.note.strip())}, lengths)
    if problem:
        raise ValueError(problem)
    out = {}
    for k, v in values.items():
        if k not in types:
            continue
        if isinstance(v, str) and lengths.get(k):
            v = v[:lengths[k]]
        out[k] = fit_value(v, types[k])
    return out


def _result(results: list, what: str) -> dict:
    r = (results or [{}])[0]
    if not r.get("success"):
        raise EsriError(code="E305", detail=f"{what}: " + ((r.get("error") or {}).get("description") or ""))
    return r


def _row_now(client: EsriClient, source: EsriSource, lst: AreaIdList, token: Optional[str]) -> dict[str, Any]:
    """The list's row as it is now; EsriError when another PC deleted it."""
    row = client.find(source.url, source.fields["id"], [lst.id], token).get(lst.id)
    if row is None:
        raise EsriError(f"リスト「{lst.name}」は別の PC で削除済み", code="E305")
    return row


def save_list(client: EsriClient, sources: ListSources, lst: AreaIdList, token: Optional[str] = None,
              original: Optional[AreaIdList] = None) -> AreaIdList:
    """
    The list's row added (no oid yet: its 管理番号 too) or changed (name, 公開範囲, note; its 管理番号 with
    `save_ids`); the list as saved. With `original` (as it was read into the form) only what differs from it is
    written: what someone else changed of it since stays (its 公開範囲 went back when another person changed its メモ).
    """
    source = sources.lists
    info = client.layer(source.url, token, refresh=True)
    _need(info.field_types, source, NEEDED_LIST, "管理番号リストの表")
    attributes = _attributes(lst, source, info.field_types, info.field_lengths)
    if lst.oid is None:
        # Saved already (an answer lost on the way, then saved again): changed, not added twice.
        there = client.find(source.url, source.fields["id"], [lst.id], token, out_fields=info.object_id_field + "," + source.fields["id"])
        if lst.id in there and is_number(there[lst.id].get(info.object_id_field)):
            return save_list(client, sources, replace(lst, oid=int(there[lst.id][info.object_id_field])), token)
        r = _result(client.apply_edits(source.url, adds=[{"attributes": attributes}], token=token, key=source.fields["id"]).add_results, "追加")
        saved = replace(lst, oid=int(r["objectId"]) if is_number(r.get("objectId")) else None, updated_at=edit_stamp.now_ms(),
                        updated_by=edit_stamp.user_name())
        if lst.ids:
            saved = save_ids(client, sources, saved, lst.ids, token)
        return saved
    if original is not None:
        # (As they would be written, whatever their lengths: `original`'s are the table's own.)
        was = _attributes(original, source, info.field_types, {})
        attributes = {k: v for k, v in attributes.items() if was.get(k) != v}
        now = list_of({**_row_now(client, source, lst, token), **attributes}, source.fields, info.object_id_field)
        lst = replace(now, oid=lst.oid, ids=lst.ids) if now is not None else lst
        if not attributes:
            return lst
    attributes[info.object_id_field] = lst.oid
    _result(client.apply_edits(source.url, updates=[{"attributes": attributes}], token=token).update_results,
            "更新（別の PC で削除済みか）")
    return replace(lst, updated_at=edit_stamp.now_ms(), updated_by=edit_stamp.user_name())


def merged_ids(was: Sequence[str], wanted: Sequence[str], now: Sequence[str]) -> list[str]:
    """
    A list's 管理番号 `was` (as read here) made `wanted`, on what they are `now` (another PC may have changed them
    since): only what was added, taken out or moved here is done to them. An order changed on both sides: this one's.
    """
    def keys(ids: Iterable[str]) -> list[str]:
        return [i.casefold() for i in ids]

    if keys(now) == keys(was):
        return list(wanted)
    old, new, there = set(keys(was)), set(keys(wanted)), set(keys(now))
    moved = [k for k in keys(wanted) if k in old] != [k for k in keys(was) if k in new]
    first = [i for i in wanted if i.casefold() in old] if moved else list(now)
    out = [i for i in first if i.casefold() in there and not (i.casefold() in old and i.casefold() not in new)]
    for i in [i for i in now if i.casefold() not in old] + [i for i in wanted if i.casefold() not in old]:
        if i.casefold() not in keys(out):
            out.append(i)
    return out


def save_ids(client: EsriClient, sources: ListSources, lst: AreaIdList, ids: Sequence[str], token: Optional[str] = None,
             was: Optional[Sequence[str]] = None) -> AreaIdList:
    """
    The list's 管理番号 made `ids` (in that order): the rows read again first (another PC may have changed them),
    those no longer listed deleted, the new ones added, the order written where it moved. The list as saved. With
    `was` (its 管理番号 as `ids` were made from) what another PC added or took out since stays so (merged_ids).
    """
    wanted = parse_ids("\n".join(ids))
    source = sources.items
    if was is not None:
        _row_now(client, sources.lists, lst, token)
    info = client.layer(source.url, token, refresh=True)
    _need(info.field_types, source, NEEDED_ITEM, "管理番号リストの中身の表")
    f, types, lengths = source.fields, info.field_types, info.field_lengths
    rows = _in_order(_items(client, sources, [lst.id], token))
    if was is not None:
        wanted = merged_ids(was, wanted, _ids_of(rows))
    if len(wanted) > MOST_ITEMS:
        raise EsriError(f"管理番号は 1 つのリストに {MOST_ITEMS} 件まで", code="E301")
    position = {w.casefold(): n for n, w in enumerate(wanted, start=1)}
    kept: dict[str, _Item] = {}
    deletes: list[int] = []
    for row in rows:
        key = row.area_id.casefold()
        if key in position and key not in kept:
            kept[key] = row
        elif row.oid is not None:
            deletes.append(row.oid)
    has_order = "order" in f and f["order"] in types

    def values(area_id: str, n: int) -> dict:
        out = {f["list"]: lst.id, f["areaId"]: area_id[:lengths.get(f["areaId"]) or None]}
        if has_order:
            out[f["order"]] = fit_value(n, types[f["order"]])
        return out

    adds, updates = [], []
    for n, area_id in enumerate(wanted, start=1):
        row = kept.get(area_id.casefold())
        if row is None:
            adds.append({"attributes": values(area_id, n)})
        elif has_order and row.order != n and row.oid is not None:
            updates.append({"attributes": {info.object_id_field: row.oid, f["order"]: fit_value(n, types[f["order"]])}})
    if adds or updates or deletes:
        result = client.apply_edits(source.url, adds=adds, updates=updates, deletes=deletes, token=token, key=(f["list"], f["areaId"]))
        failures = result.failures()
        if failures:
            raise EsriError(code="E305", detail="管理番号の保存: " + "／".join(failures[:3]))
    return replace(lst, ids=tuple(wanted), updated_at=edit_stamp.now_ms(), updated_by=edit_stamp.user_name())


def delete_list(client: EsriClient, sources: ListSources, lst: AreaIdList, token: Optional[str] = None) -> None:
    """The list deleted: its 管理番号's rows, then its own row."""
    rows = [r.oid for r in _items(client, sources, [lst.id], token) if r.oid is not None]
    if rows:
        results = client.delete_features(sources.items.url, rows, token)
        failed = [r for r in results if isinstance(r, dict) and not r.get("success")]
        if failed:
            raise EsriError(code="E305", detail="管理番号の削除: " + ((failed[0].get("error") or {}).get("description") or ""))
    if lst.oid is not None:
        results = client.delete_features(sources.lists.url, [lst.oid], token)
        if results and not all(isinstance(r, dict) and r.get("success") for r in results):
            raise EsriError(code="E305", detail="リストの削除: " + ((results[0].get("error") or {}).get("description") or ""))


# ---- the areas of a list --------------------------------------------------------------------------------


@dataclass
class ListedArea:
    """A 管理番号 of a list with its named area (None when there is none to search over: `problem` says why)."""
    id: str
    area: Any = None
    problem: str = ""

    @property
    def usable(self) -> bool:
        return self.area is not None and not self.problem

    @property
    def name(self) -> str:
        return getattr(self.area, "name", "") or ""

    @property
    def label(self) -> str:
        """「横須賀港（NA-000101）」, the 管理番号 alone without an area."""
        return f"{self.name}（{self.id}）" if self.name else self.id


#: Why a 管理番号 is not searched over.
NOT_FOUND, STOPPED, NO_SHAPE = "見つからない", "停止中", "形なし"


def resolve(ids: Sequence[str], found: dict[str, list]) -> list[ListedArea]:
    """
    Each 管理番号 of a list with its named area (core/named_areas.areas_by_id's answer: upper case → the rows):
    the active one with a shape; else why there is none (見つからない・停止中・形なし).
    """
    out = []
    for area_id in ids:
        rows = found.get(area_id.strip().upper()) or []
        if not rows:
            out.append(ListedArea(area_id, None, NOT_FOUND))
            continue
        good = next((a for a in rows if a.active and a.has_shape), None)
        if good is not None:
            out.append(ListedArea(area_id, good))
        elif any(a.active for a in rows):
            out.append(ListedArea(area_id, next(a for a in rows if a.active), NO_SHAPE))
        else:
            out.append(ListedArea(area_id, rows[0], STOPPED))
    return out


def problems_text(areas: Sequence[ListedArea], most: int = 5) -> str:
    """「見つからない: NA-000009・形なし: NA-000010」 for the 管理番号 not searched over ("" when every one is)."""
    by: dict[str, list[str]] = {}
    for a in areas:
        if a.problem:
            by.setdefault(a.problem, []).append(a.id)
    parts = []
    for problem, ids in by.items():
        shown = "・".join(ids[:most]) + (f" ほか {len(ids) - most} 件" if len(ids) > most else "")
        parts.append(f"{problem}: {shown}")
    return "、".join(parts)


# ---- 画像の評価 by area -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class AreaRating:
    """An image's rating of an area: its own row's, else the whole image's (`whole`); '' for none."""
    rating: str = ""
    whole: bool = False
    review: Optional[ImageReview] = field(default=None, compare=False)

    @property
    def text(self) -> str:
        if not self.rating:
            return ""
        return f"{self.rating}（画像全体）" if self.whole else self.rating


def area_rating(rows: Optional[Sequence[ImageReview]], area_id: str, area_name: str = "") -> AreaRating:
    """The rating of an image (its rows of 画像の評価) for one named area: that area's row, else the whole image's."""
    rows = rows or []
    own = next((r for r in rows if not r.whole and r.area_id and same(r.area_id, area_id)), None)
    if own is None and area_name:
        own = next((r for r in rows if not r.whole and not r.area_id and same(r.area_name, area_name)), None)
    if own is not None:
        return AreaRating(own.rating, False, own)
    whole = next((r for r in rows if r.whole), None)
    return AreaRating(whole.rating, True, whole) if whole is not None else AreaRating()


#: An image with no rating of an area (nor of the whole image).
UNRATED = "未評価"
