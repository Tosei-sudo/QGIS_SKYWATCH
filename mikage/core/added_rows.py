"""
A row added twice by one save (2026-12-28): when the connection ends after
the server took an edit and before its answer came, Qt sends the same
request again by itself (QNetworkAccessManager, up to three times; a POST
too), and the server adds the same row once more. The answer that arrives
tells the last one only. The others were known to nobody: the row counted
twice in the dashboards, and a record deleted here came back at the next
read (only the row known here was marked).

`AddedRows` keeps the rows just added by their ID (`EsriClient.apply_edits`
with `key`), and the client's reads of that layer (`EsriClient.query_all`)
look for a second row of the same ID: it is left out of what is read and
deleted. No request more than before, unless there is one to delete. Only
IDs MIKAGE makes itself (never typed ones, which an older row of someone
else may have) are given as `key`, and only the rows added since QGIS
started are looked at: nobody else's row is ever touched.

A table whose rows have no ID of their own (出力履歴) gives several columns
that say together which row it is, the first one an ID made for the save (its
RUN_ID): rows of one save that agree on all of them are left alone.
"""
from __future__ import annotations

import threading
from typing import Any, Iterable, Optional, Sequence, Union

from .util import is_number

#: The attribute of the rows' own ID, or the attributes that say together which row it is (the first an ID made here).
Key = Union[str, tuple[str, ...]]
#: How many of a layer's rows just added are kept (the oldest dropped first).
KEPT = 5000
#: The object id of a row whose add got no answer (it may be there, once or more).
UNSURE = 0


def _attribute(feature: dict[str, Any], name: str) -> Any:
    """An attribute by its name, whatever its case in the answer."""
    a = feature.get("attributes") or {}
    if name in a:
        return a[name]
    upper = name.upper()
    return next((v for k, v in a.items() if k.upper() == upper), None)


def _row_id(feature: dict[str, Any], key: Key) -> str:
    """The ID of a row (its values of `key` in one text); "" without one."""
    values = [_attribute(feature, name) for name in ((key,) if isinstance(key, str) else key)]
    if not values or not isinstance(values[0], str) or not values[0].strip():
        return ""
    return "\n".join(v.strip() if isinstance(v, str) else f"{v:.0f}" if is_number(v) else "" for v in values)


class AddedRows:
    """The rows added since the start, by layer: the ID's attribute, and each ID with the object id the server answered."""

    def __init__(self):
        self._layers: dict[str, tuple[Key, dict[str, int]]] = {}
        self._lock = threading.Lock()

    def __contains__(self, url: str) -> bool:
        """Whether rows were added to the layer here."""
        with self._lock:
            return url in self._layers

    def note(self, url: str, key: Key, adds: Sequence[dict[str, Any]], results: Optional[Sequence[dict[str, Any]]]) -> None:
        """
        Keeps what an `applyEdits` added (`results`: its addResults, in the order of `adds`; None: no answer came, so
        the rows may be there, once or more).
        """
        with self._lock:
            name, rows = self._layers.get(url, ("", {}))
            if name != key:
                rows = {}
            ids = [_row_id(feature, key) for feature in adds]
            for row_id, r in zip(ids, results if results is not None else [None] * len(adds)):
                if not row_id or ids.count(row_id) > 1:
                    continue  # (rows added together that agree are rows of their own)
                if r is None:
                    rows[row_id] = UNSURE
                elif r.get("success") and is_number(r.get("objectId")):
                    rows[row_id] = int(r["objectId"])
            for old in list(rows)[:-KEPT]:
                del rows[old]
            if rows:
                self._layers[url] = (key, rows)

    def split(self, url: str, features: list[dict[str, Any]], oid_field: str) -> tuple[list[dict[str, Any]], list[int]]:
        """What was read of a layer (its object ids too) without the second rows of those added here, and the object ids of those."""
        with self._lock:
            key, rows = self._layers.get(url, ("", {}))
            if not rows:
                return features, []
            found: list[tuple[str, int]] = []
            first, heads = key if isinstance(key, str) else key[0], {row_id.split("\n", 1)[0] for row_id in rows}
            for feature in features:
                # (Most rows of a large table were not added here: their first value says so.)
                head = _attribute(feature, first)
                row_id = _row_id(feature, key) if isinstance(head, str) and head.strip() in heads else ""
                oid = _attribute(feature, oid_field) if row_id in rows else None
                found.append((row_id, int(oid)) if is_number(oid) else ("", 0))
            # No answer came for some: the last row there is the one kept, as an answer would have said.
            last: dict[str, int] = {}
            for row_id, oid in found:
                if row_id and rows[row_id] == UNSURE:
                    last[row_id] = max(oid, last.get(row_id, oid))
            rows.update(last)
            twice = [oid for row_id, oid in found if row_id and rows[row_id] != oid]
        if not twice:
            return features, []
        out = [f for f, (row_id, oid) in zip(features, found) if not row_id or oid not in twice]
        return out, list(dict.fromkeys(twice))

    def forget(self, url: str, ids: Iterable[int]) -> None:
        """Rows deleted here: a row added again under the same ID (元に戻す) is not taken for a second one."""
        gone = {int(i) for i in ids}
        with self._lock:
            _key, rows = self._layers.get(url, ("", {}))
            for row_id in [i for i, oid in rows.items() if oid in gone]:
                del rows[row_id]
