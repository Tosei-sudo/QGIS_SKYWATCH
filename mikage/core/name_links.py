"""
Rows that point at another table's row by its ID (tsudo 2026-12-25「ミカゲで
管理するデータは全て識別符号があるべき」「名前ではなく ID で」): a request's
チーム is TBL_REQUEST_GROUP's TEAM_ID (`TEAM-000001`), kept beside its name.

* The ID says which row; the name beside it is for whoever reads the table
  without MIKAGE (ArcGIS Pro, SQL). A row without the ID (one written before
  there was one) is judged by the name, as is every row of a table without
  the column.
* The rest of MIKAGE goes on by names: a row read gets the name its ID has
  now (EsriClient.ask), and a row written gets the ID of the name given
  (EsriClient.apply_edits). A name no row has leaves the ID empty.
* A name changed on another PC while a form is open here is still found
  (`Rows.former`): the form saves under the row it was opened with.
* `rename` writes a new name beside the ID too, and to the rows judged by the
  name; the logs (`Link.written`) keep the name they were written with.

Which tables point at which is module state (as time_zone's rules): set from
the settings file (core/config_links.py), used by core/esri.py and by the
layers QGIS edits itself (qgis_io/edit_stamp_layers.py).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence
from urllib.parse import urlsplit

from .errors import Coded
from .util import is_number

#: How long a table pointed at is used without asking for it again (seconds), and how long after it could not be read.
KEEP, WAIT = 60.0, 30.0
#: A name not in a table read longer ago than this is looked for in the table as it is now.
NEWEST = 2.0
#: The most rows of a table pointed at (a few hundred in practice).
LIMIT = 100_000
#: What a query asks for besides rows of attributes: nothing to put a name in, or values put together by the server.
_NO_ROWS = ("returnCountOnly", "returnIdsOnly", "returnExtentOnly", "returnDistinctValues")
_NO_ROW_TEXT = ("outStatistics", "groupByFieldsForStatistics")


@dataclass(frozen=True)
class Directory:
    """A table pointed at: its layer, its ID and the attributes its rows are named by."""
    url: str
    id: str
    names: tuple[str, ...]


@dataclass(frozen=True)
class Link:
    """Attributes of a table that point at a row of a Directory: the ID, and the names beside it (in the directory's order)."""
    url: str
    id: str
    names: tuple[str, ...]
    to: Directory
    #: What the rows are called when a new name is written to them.
    label: str = ""
    #: A log: its rows keep the name they were written with.
    written: bool = False
    #: Names and IDs are inside one attribute's text: whoever writes that reads and writes them (core/dashboard_sharing.py).
    inside: bool = False


@dataclass
class Rows:
    """A Directory's rows as read."""
    #: ID → names, as the table writes them.
    names: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Names (without case and outer spaces) → ID, the first row's for a name given twice.
    ids: dict[tuple[str, ...], str] = field(default_factory=dict)
    #: The names rows had when read before, while no other row has taken them.
    former: dict[tuple[str, ...], str] = field(default_factory=dict)
    read: float = 0.0

    def id_of(self, names: Sequence[Any]) -> Optional[str]:
        key = _key(names)
        return self.ids.get(key) or self.former.get(key)


_links: dict[str, tuple[Link, ...]] = {}
_kept: dict[Directory, Rows] = {}
#: The directories that could not be read, and when.
_failed: dict[Directory, float] = {}
_lock = threading.Lock()


def use(links: Iterable[Link]) -> None:
    """Sets the links in use (none: every table is judged by names)."""
    global _links
    by_url: dict[str, list[Link]] = {}
    for link in links:
        by_url.setdefault(_layer(link.url), []).append(link)
    now = {url: tuple(found) for url, found in by_url.items()}
    with _lock:
        if now == _links:
            return
        _links = now
        _kept.clear()
        _failed.clear()


def links_at(url: str) -> tuple[Link, ...]:
    """The links of a layer's own rows."""
    return _links.get(_layer(url), ()) if _links else ()


def links_to(url: str) -> list[Link]:
    """The links that point at a table's rows."""
    return [link for found in _links.values() for link in found if _layer(link.to.url) == _layer(url)]


def forget(url: str) -> None:
    """A table was written to: what was read of it is asked again (its rows' former names are kept)."""
    layer = _layer(url)
    with _lock:
        for to, rows in _kept.items():
            if _layer(to.url) == layer:
                rows.read = float("-inf")
        for to in [d for d in _failed if _layer(d.url) == layer]:
            del _failed[to]


def _layer(url: str) -> str:
    return url.split("?", 1)[0].rstrip("/").lower()


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _key(names: Sequence[Any]) -> tuple[str, ...]:
    return tuple(_text(n).casefold() for n in names)


def _id(value: Any) -> str:
    return _text(value).upper()


# ---- the table pointed at ----------------------------------------------------------------------------------


def rows_of(client: Any, to: Directory, token: Optional[str] = None, within: Optional[float] = None) -> Optional[Rows]:
    """
    A directory's rows, read at most `within` (KEEP) seconds ago; None when they
    were never read (no such column yet, or no answer): judged by names.
    """
    now = time.monotonic()
    with _lock:
        kept = _kept.get(to)
        if kept is not None and now - kept.read < (KEEP if within is None else within):
            return kept
        if now - _failed.get(to, float("-inf")) < WAIT:
            return kept
    try:
        info = client.layer(to.url, token)
        if any(n not in info.field_types for n in (to.id, *to.names)):
            return None
        found = client.query_all(to.url, "1=1", token, out_fields=",".join((info.object_id_field, to.id, *to.names)),
                                 geometry=False, limit=LIMIT)
    except Coded:
        with _lock:
            _failed[to] = now
        return kept
    rows = Rows(read=now)
    for feature in found:
        a = feature.get("attributes") or {}
        row_id = _id(a.get(to.id))
        if row_id:
            rows.names[row_id] = tuple(_text(a.get(n)) for n in to.names)
            rows.ids.setdefault(_key(rows.names[row_id]), row_id)
    if kept is not None:
        before = {**kept.former, **{_key(names): row_id for row_id, names in kept.names.items()}}
        rows.former = {key: row_id for key, row_id in before.items() if key not in rows.ids and row_id in rows.names}
    with _lock:
        _kept[to] = rows
        _failed.pop(to, None)
    return rows


def id_of(client: Any, to: Directory, names: Sequence[Any], token: Optional[str] = None) -> Optional[str]:
    """The ID of the row of these names, looked for again in the table as it is now when it is not there; None without one."""
    if not any(_text(n) for n in names):
        return None
    rows = rows_of(client, to, token)
    found = rows.id_of(names) if rows is not None else None
    if found is None and rows is not None and time.monotonic() - rows.read > NEWEST:
        rows = rows_of(client, to, token, within=NEWEST)
        found = rows.id_of(names) if rows is not None else None
    return found


def ids_of(client: Any, link: Link, names: Iterable[str], token: Optional[str] = None) -> list[str]:
    """The IDs of rows by their (single) names, for a condition: those that have one."""
    out = (id_of(client, link.to, (n,), token) for n in names)
    return list(dict.fromkeys(i for i in out if i))


def _token_for(to: Directory, url: str, token: Optional[str]) -> Optional[str]:
    """A layer's token for the table it points at: only on the same server."""
    return token if urlsplit(to.url).netloc.lower() == urlsplit(url).netloc.lower() else None


# ---- reading ------------------------------------------------------------------------------------------------


def asked(params: dict[str, str], links: Sequence[Link], columns: Iterable[str]) -> tuple[dict[str, str], list[Link]]:
    """A query's parameters with the ID beside each name it asks for, and the links whose names its rows will have."""
    if any(str(params.get(k) or "").lower() == "true" for k in _NO_ROWS) or any(params.get(k) for k in _NO_ROW_TEXT):
        return params, []
    wanted = [n.strip() for n in str(params.get("outFields") or "").split(",") if n.strip()]
    upper = {n.upper() for n in wanted}
    columns = set(columns)
    named = [link for link in links if not link.inside and link.id in columns and ("*" in upper or any(n.upper() in upper for n in link.names))]
    more = [] if "*" in upper else [link.id for link in named if link.id.upper() not in upper]
    return ({**params, "outFields": ",".join([*wanted, *more])} if more else params), named


def put_names(client: Any, value: dict[str, Any], named: Sequence[Link], token: Optional[str] = None) -> None:
    """Puts the name each row's ID has now in the rows of a query's answer."""
    features = [a for a in (f.get("attributes") for f in value.get("features") or [] if isinstance(f, dict)) if isinstance(a, dict)]
    for link in named:
        pointing = [a for a in features if _id(a.get(link.id))]
        rows = rows_of(client, link.to, _token_for(link.to, link.url, token)) if pointing else None
        if rows is None:
            continue
        for a in pointing:
            now = rows.names.get(_id(a[link.id]))
            if now is not None:
                a.update({column: name or None for column, name in zip(link.names, now) if column in a})


# ---- writing ------------------------------------------------------------------------------------------------


def id_values(attributes: dict[str, Any], link: Link, rows: Optional[Rows]) -> dict[str, Any]:
    """The ID (and the name as it is now) of a row written with this link's names; {} when it does not write them."""
    if any(n not in attributes for n in link.names):
        return {}
    names = [attributes[n] for n in link.names]
    if rows is None or not any(_text(n) for n in names):
        return {link.id: None}
    # An ID given with them (a row copied whole) is the row's unless the name is another one's.
    given = _id(attributes.get(link.id))
    same = given in rows.names and _key(rows.names[given]) == _key(names)
    found = given if same else rows.id_of(names) or (given if given in rows.names else None)
    if found is None:
        return {link.id: None}
    return {link.id: found, **{n: name or None for n, name in zip(link.names, rows.names[found])}}


def with_ids(client: Any, url: str, features: list[dict[str, Any]], columns: Iterable[str],
             token: Optional[str] = None) -> list[dict[str, Any]]:
    """The features of applyEdits (adds / updates) with the ID beside each name they write."""
    columns = set(columns)
    for link in links_at(url):
        if link.inside or link.id not in columns:
            continue
        given = {_key([a[n] for n in link.names]) for a in (f.get("attributes") or {} for f in features) if all(n in a for n in link.names)}
        if not given:
            continue
        for key in given:
            # (The first name not known has the table read again: every name there is, is then known.)
            if any(key):
                id_of(client, link.to, key, _token_for(link.to, url, token))
        with _lock:
            rows = _kept.get(link.to)
        features = [{**f, "attributes": {**f["attributes"], **id_values(f["attributes"], link, rows)}} if f.get("attributes") else f
                    for f in features]
    return features


def known_ids(url: str, attributes: dict[str, Any]) -> dict[str, Any]:
    """`id_values` of a layer's row from the tables read so far (nothing is asked: a save QGIS makes itself)."""
    out: dict[str, Any] = {}
    for link in links_at(url):
        if link.inside:
            continue
        with _lock:
            rows = _kept.get(link.to)
        out.update(id_values(attributes, link, rows))
    return out


# ---- a new name -------------------------------------------------------------------------------------------------


def _quoted(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def rename(client: Any, url: str, old: Sequence[str], new: Sequence[str], token: Optional[str] = None) -> tuple[dict[str, int], list[str]]:
    """
    A row of the table `url` was given a new name: written to the rows that
    point at it, by its ID, or by the old name where they have none. Who and
    when they were last changed stay (nobody edited them). How many rows of
    each table (by `Link.label`), and why others were not.
    """
    done: dict[str, int] = {}
    problems: list[str] = []
    old, new = [_text(n) for n in old], [_text(n) for n in new]
    if _key(old) == _key(new) and old == new:
        return done, problems
    for link in links_to(url):
        if link.written or link.inside:
            continue
        try:
            n = _rename_at(client, link, old, new, _token_for(link.to, link.url, token))
        except Coded as error:
            problems.append(f"{link.label}: {error}")
            continue
        if n:
            done[link.label] = done.get(link.label, 0) + n
    return done, problems


def _rename_at(client: Any, link: Link, old: Sequence[str], new: Sequence[str], token: Optional[str]) -> int:
    info = client.layer(link.url, token)
    if any(n not in info.field_types for n in link.names):
        return 0
    oid = info.object_id_field
    has_id = link.id in info.field_types
    row_id = id_of(client, link.to, new, token) if has_id else None
    values = {**dict(zip(link.names, (n or None for n in new))), **({link.id: row_id} if row_id else {})}
    todo: list[Any] = []
    if row_id:
        other = " OR ".join(f"{n} IS NULL OR {n} <> {_quoted(name)}" if name else f"{n} IS NOT NULL" for n, name in zip(link.names, new))
        rows = client.query_all(link.url, f"{link.id} = {_quoted(row_id)} AND ({other})", token, out_fields=oid, geometry=False, limit=LIMIT)
        todo += [(r.get("attributes") or {}).get(oid) for r in rows]
    # Compared here, not by the server: names typed in ArcGIS Pro may differ in case and outer spaces (and a row whose ID
    # is another row's is read with that one's name; one whose ID is nobody's any more, with its own).
    where = " OR ".join(f"{n} IS NOT NULL" for n in link.names)
    if row_id:
        where = f"({where}) AND ({link.id} IS NULL OR {link.id} <> {_quoted(row_id)})"
    for r in client.query_all(link.url, where, token, out_fields=",".join((oid, *link.names)), geometry=False, limit=1_000_000):
        a = r.get("attributes") or {}
        if _key([a.get(n) for n in link.names]) == _key(old):
            todo.append(a.get(oid))
    updates = [{"attributes": {oid: i, **values}} for i in todo if is_number(i)]
    if not updates:
        return 0
    return sum(1 for r in client.apply_edits(link.url, updates=updates, token=token, stamp=False).update_results if r.get("success"))


__all__ = ["Directory", "Link", "Rows", "asked", "forget", "id_of", "ids_of", "known_ids", "links_at", "links_to", "put_names", "rename",
           "rows_of", "use", "with_ids"]
