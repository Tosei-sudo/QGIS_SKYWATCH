"""
ArcGIS REST (feature services): layer information, queries that read every
feature (paging past `maxRecordCount`), `applyEdits` and `deleteFeatures`.

The network is injected (`Transport`), so the tests drive this with a fake
server and the plugin with QgsNetworkAccessManager (qgis_io/network.py),
which follows QGIS's proxy and authentication settings. Every request is a
form POST with `f=json`, so a token stays out of URLs; error messages never
hold the token.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional, Protocol
from urllib.parse import urlencode

from . import analysis_cache, audit, edit_stamp, errors, json_pieces, name_links, request_stats, time_zone
from .added_rows import AddedRows, Key
from .errors import Coded
from .util import iso_text, is_number


class EsriError(Coded):
    """
    The service could not be asked, or answered with an error. Its code
    (core/errors.py) says why: given by the raise, or by the subclass; none
    for 「取消」 and guidance.
    """


class TooManyError(EsriError):
    """A query matched more features than the caller's limit (read nothing rather than a part)."""

    code = "E304"


class ConflictError(EsriError):
    """Someone else changed (or deleted) the feature since it was read: it is not overwritten (#74)."""

    code = "E301"


class UnreachableError(EsriError):
    """
    The server could not be reached (no connection, no answer in time, or a
    5xx error): the plugin then works offline (core/offline.py) until it answers again.
    """

    code = "E101"


class BusyError(UnreachableError):
    """
    The server answered too late (a timeout) or with a 5xx: it may only be
    busy (200 people starting their day at once), not down. A read that
    meets one is not enough to work offline (core/offline.py).
    """

    code = "E102"


class InvalidTokenError(EsriError):
    """The server called the token invalid or expired (498, 499)."""

    code = "E201"


class Transport(Protocol):
    def __call__(self, url: str, form: dict[str, str]) -> bytes:
        """POSTs `form` (x-www-form-urlencoded) to `url` and returns the body; raises EsriError when it cannot."""
        ...


#: Adds and updates per applyEdits request, and object ids per deleteFeatures (or applyEdits deletes)
#: request: more are sent as several requests (a large bulk change stays within what servers take in one).
EDIT_BATCH = 200
DELETE_BATCH = 500

#: The parts of an edit's answer the audit log reads.
_RESULTS = ("addResults", "updateResults", "deleteResults", "success")

#: Asks for a fresh token after the server refused one (OAuth2 renewal); None when none can be had.
Renew = Callable[[str], Optional[str]]


def form_body(form: dict[str, str]) -> bytes:
    """The body of a form POST."""
    return urlencode(form).encode("utf-8")


def _address(url: str) -> str:
    """The address without its query (a token may be in it): for the log, never the screen."""
    return url.split("?", 1)[0]


def _redact(text: str, token: Optional[str]) -> str:
    return text.replace(token, "…") if token else text


class LayerInfos:
    """
    Layers' information kept across clients (the plugin's) for `seconds`:
    a read asks for its layer's information once in that time, not before
    each read (2026-11-18: a client is made for each task, and so each read,
    each poll was two requests; on a slow server the first one alone could
    take seconds). Asked again with `refresh` where fields may have been
    added (the stores' reads: an administrator may add one), and all
    dropped when the settings change.

    `refresh` takes one asked within `fresh` seconds (2026-11-27: each store
    asked its layer again before each read, so at start the same layers were
    asked two to four times within seconds: 53 of 93 requests, each a round
    trip before its read). A layer whose request the server refused (a
    field gone, say) is asked again (`forget`).
    """

    def __init__(self, seconds: float = 600, clock: Callable[[], float] = time.monotonic, fresh: float = 60):
        self.seconds = seconds
        self.clock = clock
        self.fresh = fresh
        self._kept: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()
        #: The rows added by the clients that share this (core/added_rows.py).
        self.added = AddedRows()

    def get(self, url: str, default: Any = None, within: Optional[float] = None) -> Any:
        """The layer's information when kept (and asked within `within` seconds, when given), else `default`."""
        with self._lock:
            kept = self._kept.get(url)
            if kept is None:
                return default
            age = self.clock() - kept[0]
            if age > self.seconds:
                del self._kept[url]
                return default
            if within is not None and age > within:
                return default
            return kept[1]

    def forget(self, url: str) -> None:
        """Drops a layer's information (asked again next time)."""
        with self._lock:
            self._kept.pop(url, None)

    def __contains__(self, url: str) -> bool:
        return self.get(url) is not None

    def __getitem__(self, url: str) -> dict[str, Any]:
        value = self.get(url)
        if value is None:
            raise KeyError(url)
        return value

    def __setitem__(self, url: str, value: dict[str, Any]) -> None:
        with self._lock:
            self._kept[url] = (self.clock(), value)

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()


class EsriClient:
    """Asks Esri feature layers for JSON."""

    def __init__(self, transport: Transport, renew: Optional[Renew] = None, layers: Optional[LayerInfos] = None):
        self.transport = transport
        self.renew = renew
        #: The layers' information asked so far (`layers`: kept across clients, LayerInfos).
        self._layers: "dict[str, dict[str, Any]] | LayerInfos" = layers if layers is not None else {}
        #: The rows just added, so that one added twice is seen when read (`apply_edits`' `key`).
        self.added = layers.added if isinstance(layers, LayerInfos) else AddedRows()

    def ask(self, url: str, params: Optional[dict[str, str]] = None, token: Optional[str] = None) -> dict[str, Any]:
        """
        The JSON answer of a request; raises EsriError with the reason when
        there is none. A layer whose dates are in another zone than the service
        says (the settings file's timeZone) has them converted both ways, and a
        row that points at another table's by its ID is read with the name that
        has now (core/name_links.py).
        """
        params = params or {}
        op = time_zone.esri_operation(url)
        links = name_links.links_at(op[0]) if op and op[1] == "query" else ()
        if links:
            params, links = name_links.asked(params, links, self._columns(op[0], token))
        rule = time_zone.rule_for(op[0]) if op else None
        times = self.layer_times(op[0], rule, token) if rule else None
        if times:
            params = time_zone.to_service(params, op[1], times)
        if audit.is_edit(url):
            return self._ask_edit(url, params, token, times)
        value = self._ask_renewing(url, params, token)
        if times:
            time_zone.from_service(value, times)
        if links:
            name_links.put_names(self, value, links, token)
        return value

    def _columns(self, url: str, token: Optional[str]) -> dict[str, str]:
        """A layer's attributes and their types ({} when its information cannot be read)."""
        try:
            return self.layer(url, token).field_types
        except EsriError:
            return {}

    def _ask_edit(self, url: str, params: dict[str, str], token: Optional[str], times) -> dict[str, Any]:
        """An edit request, recorded in the audit log with its answer (core/audit.py: only queued here)."""
        base = url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[0]
        layer = (self._layers.get(base) or {}).get("name") or ""
        # 「データ分析」 reads the layer again (core/analysis_cache.py).
        analysis_cache.forget(base)
        started = time.perf_counter()
        try:
            value = self._ask_renewing(url, params, token)
        except EsriError as error:
            name_links.forget(base)
            shown, said = errors.describe(error)
            audit.esri_request(url, dict(params), None, f"{shown}（{said}）" if shown and said else shown or type(error).__name__, layer,
                               time.perf_counter() - started, refused=not isinstance(error, UnreachableError))
            raise
        name_links.forget(base)
        audit.esri_request(url, dict(params), {k: value[k] for k in _RESULTS if k in value}, "", layer, time.perf_counter() - started)
        if times:
            time_zone.from_service(value, times)
        return value

    def layer_times(self, url: str, rule: "time_zone.TimeZoneRule", token: Optional[str] = None) -> "time_zone.LayerTimes":
        """How a layer's dates are converted, from its information (the shift alone when it cannot be read)."""
        try:
            info = self.layer(url, token).raw
        except EsriError:
            info = {}
        return time_zone.layer_times(info, rule)

    def _ask_renewing(self, url: str, params: dict[str, str], token: Optional[str]) -> dict[str, Any]:
        try:
            return self._ask(url, params, token)
        except InvalidTokenError as error:
            fresh = self.renew(url) if self.renew else None
            if not fresh:
                if token:
                    raise
                # (The token the sign-in put in the request's headers, core/sign_in.py, could not be asked again.)
                raise EsriError(code="E203", detail=error.detail) from None
            return self._ask(url, params, fresh)

    def _ask(self, url: str, params: dict[str, str], token: Optional[str]) -> dict[str, Any]:
        form = {**params, "f": "json"}
        if token:
            form["token"] = token
        started = time.perf_counter()
        try:
            body = self.transport(url, form)
        except EsriError as error:
            self._noted(url, form, started, 0, False)
            # (A token never stays in the text: QGIS's messages repeat the address with its query.)
            kind = type(error) if isinstance(error, UnreachableError) else EsriError
            raise kind(_redact(error.message, token), code=error.code, detail=_redact(error.detail, token)) from None
        self._noted(url, form, started, len(body or b""), True)
        try:
            # In pieces: a page of features read off the main thread does not hold QGIS's screen (core/json_pieces.py).
            value = json_pieces.loads(body.decode("utf-8-sig") if isinstance(body, (bytes, bytearray)) else body)
        except (ValueError, UnicodeDecodeError):
            raise EsriError(code="E105", detail=f"{_address(url)}：JSON 以外の応答") from None
        if not isinstance(value, dict):
            raise EsriError(code="E105", detail=f"{_address(url)}：JSON のオブジェクト以外の応答")
        error = value.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            message = _redact(str(error.get("message") or ""), token)
            details = [_redact(str(d), token) for d in error.get("details") or [] if d]
            said = f"{_address(url)}：{code} " + " ".join([message, *details]).strip()
            if code in (498, 499) and (token or self.renew is not None):
                # A token the client sent, or one its transport sent (the sign-in's headers): asked again (`renew`).
                raise InvalidTokenError(detail=said)
            if code in (498, 499, 403):
                raise EsriError(code="E202" if token else "E203", detail=said)
            self._forget_layer(url)
            raise EsriError(code="E104", detail=said)
        return value

    def _noted(self, url: str, form: dict[str, str], started: float, size: int, ok: bool) -> None:
        """The request in 通信の記録 (core/request_stats.py), by its layer's name when its information was read."""
        layer = request_stats.layer_of(url)
        info = self._layers.get(layer)
        name = info.get("name") if isinstance(info, dict) else None
        request_stats.STATS.note(url, form, time.perf_counter() - started, size, ok, name if isinstance(name, str) and name else None)

    def layer(self, url: str, token: Optional[str] = None, refresh: bool = False, now: bool = False) -> "LayerInfo":
        """
        The layer's information (asked once per URL; with LayerInfos, once in
        its time). `refresh`: asked again, unless a LayerInfos has it from
        its last `fresh` seconds; `now`: asked again whatever is kept.
        """
        kept = self._layers
        if now:
            info = None
        elif refresh:
            info = kept.get(url, within=kept.fresh) if isinstance(kept, LayerInfos) else None
        else:
            info = kept.get(url)
        if info is None:
            info = self._ask_renewing(url, {}, token)
            kept[url] = info
        return LayerInfo(info)

    def layer_with(self, url: str, token: Optional[str], needed: Iterable[str]) -> "LayerInfo":
        """The layer's information (as `refresh`), asked again now when it lacks a field of `needed` (one just added)."""
        info = self.layer(url, token, refresh=True)
        if any(n not in info.field_types for n in needed):
            info = self.layer(url, token, now=True)
        return info

    def _forget_layer(self, url: str) -> None:
        """A layer's request the server refused: its information asked again next time (a field gone or renamed)."""
        layer = request_stats.layer_of(url)
        if layer == url.split("?", 1)[0].rstrip("/"):
            return
        if isinstance(self._layers, LayerInfos):
            self._layers.forget(layer)
        else:
            self._layers.pop(layer, None)

    def query_all(
        self,
        url: str,
        where: str = "1=1",
        token: Optional[str] = None,
        out_fields: str = "*",
        geometry: bool = True,
        extra: Optional[dict[str, str]] = None,
        page: int = 2000,
        limit: int = 1_000_000,
        cancelled: Optional[Callable[[], bool]] = None,
        cut: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Every feature matching `where` (in WGS 84 when `geometry`): pages of
        `resultOffset` (in object id order, so that pages neither skip nor
        repeat rows) while the layer pages, else the object ids first and
        the features by ids, `maxRecordCount` at a time.

        More than `limit` features is an error (TooManyError: never a silent
        cut, which would drop the newest rows), unless `cut` (the first
        `limit` are wanted, e.g. a user-set maximum).

        A row added here that the server has twice (its add sent again by
        Qt, core/added_rows.py) is one, and the other is deleted.
        """
        rows = self._query_all(url, where, token, out_fields, geometry, extra, page, limit, cancelled, cut)
        if url not in self.added:
            return rows
        rows, twice = self.added.split(url, rows, self.layer(url, token).object_id_field)
        if twice:
            try:
                self.delete_features(url, twice, token)
            except EsriError:
                pass  # Best done: the next read finds it again.
        return rows

    def _query_all(self, url: str, where: str, token: Optional[str], out_fields: str, geometry: bool, extra: Optional[dict[str, str]],
                   page: int, limit: int, cancelled: Optional[Callable[[], bool]], cut: bool) -> list[dict[str, Any]]:
        info = self.layer(url, token)
        params = {"where": where or "1=1", "outFields": out_fields, "returnGeometry": "true" if geometry else "false", **(extra or {})}
        if geometry:
            params["outSR"] = "4326"
        size = max(1, min(page, info.max_record_count or page))
        out: list[dict[str, Any]] = []

        def too_many() -> "TooManyError":
            return TooManyError(f"件数が上限（{limit:,} 件）を超えた。条件で絞って取得")

        if info.supports_pagination:
            oid = info.object_id_field
            wanted = {n.strip().upper() for n in out_fields.split(",")}
            if "orderByFields" not in params and ("*" in wanted or oid.upper() in wanted):
                return self._pages_after(url, params, oid, size, limit, cut, token, cancelled, too_many)
            if "orderByFields" not in params:
                params["orderByFields"] = oid
            offset = 0
            while True:
                if cancelled and cancelled():
                    raise EsriError("取消")
                count = size if cut is False else max(1, min(size, limit - offset))
                json_ = self.ask(f"{url}/query", {**params, "resultOffset": str(offset), "resultRecordCount": str(count)}, token)
                features = json_.get("features") or []
                out.extend(features)
                # Servers that page say so; some leave the flag out on a full page.
                more = bool(json_.get("exceededTransferLimit")) or len(features) >= count
                if not features or not more:
                    break
                offset += len(features)
                if offset >= limit:
                    if cut:
                        break
                    # Exactly `limit` is fine: only a row past it is too many.
                    probe = self.ask(f"{url}/query", {**params, "resultOffset": str(offset), "resultRecordCount": "1"}, token)
                    if probe.get("features"):
                        raise too_many()
                    break
            if len(out) > limit and not cut:
                # The last page went past the limit (a page larger than what was left).
                raise too_many()
            return out[:limit]
        return self._pages_by_ids(url, params, extra, size, limit, cut, token, cancelled, too_many)

    def _pages_by_ids(self, url: str, params: dict[str, str], extra: Optional[dict[str, str]], size: int, limit: int, cut: bool,
                      token: Optional[str], cancelled: Optional[Callable[[], bool]], too_many) -> list[dict[str, Any]]:
        """A layer that does not page: the object ids first, then the features by them."""
        out: list[dict[str, Any]] = []
        ids_json = self.ask(f"{url}/query", {"where": params["where"], "returnIdsOnly": "true", **(extra or {})}, token)
        ids = sorted(i for i in ids_json.get("objectIds") or [] if is_number(i))
        if len(ids) > limit:
            if not cut:
                raise too_many()
            ids = ids[:limit]
        for start in range(0, len(ids), size):
            if cancelled and cancelled():
                raise EsriError("取消")
            chunk = ids[start:start + size]
            json_ = self.ask(f"{url}/query", {**params, "objectIds": ",".join(str(int(i)) for i in chunk)}, token)
            out.extend(json_.get("features") or [])
        return out

    def _pages_after(self, url: str, params: dict[str, str], oid: str, size: int, limit: int, cut: bool,
                     token: Optional[str], cancelled: Optional[Callable[[], bool]], too_many) -> list[dict[str, Any]]:
        """
        Pages in object id order, each asked for the ids after the last one
        read (`OBJECTID > n`) rather than by its offset (2026-11-19): the
        database finds a page's first row through the object id's index,
        where a page far down (`resultOffset` 180,000) had it count the rows
        before it again, every page, so reading a large table cost about the
        square of its rows.
        """
        where = params["where"]
        params = {**params, "orderByFields": oid}
        out: list[dict[str, Any]] = []
        last: Optional[int] = None

        def after(n: Optional[int]) -> str:
            if n is None:
                return where
            return f"{oid} > {n}" if where.strip() in ("", "1=1") else f"({where}) AND {oid} > {n}"

        while True:
            if cancelled and cancelled():
                raise EsriError("取消")
            count = size if cut is False else max(1, min(size, limit - len(out)))
            json_ = self.ask(f"{url}/query", {**params, "where": after(last), "resultRecordCount": str(count)}, token)
            features = json_.get("features") or []
            out.extend(features)
            more = bool(json_.get("exceededTransferLimit")) or len(features) >= count
            ids = [i for i in (_attribute(f, oid) for f in features) if is_number(i)]
            if not features or not more:
                break
            if not ids or (last is not None and max(ids) <= last):
                # No object ids to go on from (or not in order): what is left is read by its offset.
                out.extend(self._pages_from(url, {**params, "where": where}, len(out), size, limit, cut, token, cancelled))
                break
            last = int(max(ids))
            if len(out) >= limit:
                if cut:
                    break
                probe = self.ask(f"{url}/query", {**params, "where": after(last), "resultRecordCount": "1"}, token)
                if probe.get("features"):
                    raise too_many()
                break
        if len(out) > limit and not cut:
            raise too_many()
        return out[:limit]

    def _pages_from(self, url: str, params: dict[str, str], offset: int, size: int, limit: int, cut: bool,
                    token: Optional[str], cancelled: Optional[Callable[[], bool]]) -> list[dict[str, Any]]:
        """The rows from `offset` on, page by page (`resultOffset`), at most `limit` in all with those before."""
        out: list[dict[str, Any]] = []
        while offset < limit or not cut:
            if cancelled and cancelled():
                raise EsriError("取消")
            count = size if cut is False else max(1, min(size, limit - offset))
            json_ = self.ask(f"{url}/query", {**params, "resultOffset": str(offset), "resultRecordCount": str(count)}, token)
            features = json_.get("features") or []
            out.extend(features)
            if not features or not (bool(json_.get("exceededTransferLimit")) or len(features) >= count):
                break
            offset += len(features)
            if offset > limit:
                break
        return out

    def find(self, url: str, field: str, values: Iterable[Any], token: Optional[str] = None,
             out_fields: str = "*") -> dict[str, dict[str, Any]]:
        """
        The features whose `field` is one of `values` (text), by that value
        (the attributes of the last one met for a value): whether records of
        those ids are already there before adding them (#73).
        """
        wanted = list(dict.fromkeys(str(v) for v in values if v not in (None, "")))
        out: dict[str, dict[str, Any]] = {}
        for i in range(0, len(wanted), 100):
            chunk = wanted[i:i + 100]
            where = f"{field} IN ({','.join(quote(v) for v in chunk)})"
            for f in self.query_all(url, where, token, out_fields=out_fields, geometry=False, limit=100_000):
                a = f.get("attributes") or {}
                if a.get(field) is not None:
                    out[str(a[field]).strip()] = a
        return out

    def count(self, url: str, where: str, token: Optional[str] = None, extra: Optional[dict[str, str]] = None) -> int:
        """How many features match now (`returnCountOnly`; `extra`: as query_all's, a geometry); EsriError when the answer has no count."""
        n = self.ask(f"{url}/query", {"where": where, "returnCountOnly": "true", **(extra or {})}, token).get("count")
        if not is_number(n):
            raise EsriError(code="E104", detail="returnCountOnly: count なし")
        return int(n)

    def apply_edits(
        self,
        url: str,
        adds: Iterable[dict[str, Any]] = (),
        updates: Iterable[dict[str, Any]] = (),
        deletes: Iterable[int] = (),
        token: Optional[str] = None,
        stamp: bool = True,
        key: Optional[Key] = None,
    ) -> "EditResults":
        """
        Adds, updates and deletes features (`rollbackOnFailure=false`, so
        each one goes through or not on its own), EDIT_BATCH adds and updates
        and DELETE_BATCH deletes to a request: a large change is several
        requests, its results one list in the order given. Adds and updates
        get the layer's tracking fields (who and when, core/edit_stamp.py)
        unless `stamp` is false (an update that is nobody's edit: the
        attribute rules of records run again, core/area_rules.py), and the ID
        of each name that points at another table's row (core/name_links.py).
        `key`: the attribute of the adds' own ID, one MIKAGE made (never a
        typed one), or the attributes that say together which row it is: a row the server added twice is then one again at the
        next read (core/added_rows.py).
        """
        adds, updates, deletes = list(adds), list(updates), list(deletes)
        if (adds or updates) and name_links.links_at(url):
            columns = self._columns(url, token)
            adds, updates = (name_links.with_ids(self, url, features, columns, token) for features in (adds, updates))
        if stamp and (adds or updates) and edit_stamp.tracking().enabled:
            types = self._columns(url, token)
            when, user = edit_stamp.now_ms(), edit_stamp.user_name()
            adds = edit_stamp.stamp(adds, types, True, when, user=user)
            updates = edit_stamp.stamp(updates, types, False, when, user=user)
        rounds = max(1, -(-len(adds) // EDIT_BATCH), -(-len(updates) // EDIT_BATCH), -(-len(deletes) // DELETE_BATCH))
        merged: dict[str, list] = {"addResults": [], "updateResults": [], "deleteResults": []}
        for k in range(rounds):
            params = {"rollbackOnFailure": "false"}
            part_adds, part_updates = adds[k * EDIT_BATCH:(k + 1) * EDIT_BATCH], updates[k * EDIT_BATCH:(k + 1) * EDIT_BATCH]
            part_deletes = deletes[k * DELETE_BATCH:(k + 1) * DELETE_BATCH]
            if part_adds:
                params["adds"] = json.dumps(part_adds, ensure_ascii=False)
            if part_updates:
                params["updates"] = json.dumps(part_updates, ensure_ascii=False)
            if part_deletes:
                params["deletes"] = ",".join(str(int(d)) for d in part_deletes)
            try:
                value = self.ask(f"{url}/applyEdits", params, token)
            except EsriError:
                if key and part_adds:
                    self.added.note(url, key, part_adds, None)
                raise
            if key and part_adds:
                self.added.note(url, key, part_adds, value.get("addResults") or [])
            if part_deletes:
                self.added.forget(url, part_deletes)
            if rounds == 1:
                return EditResults(value)
            for name in merged:
                merged[name] += value.get(name) or []
        return EditResults(merged)

    def delete_features(self, url: str, object_ids: Iterable[int], token: Optional[str] = None) -> list[dict[str, Any]]:
        """Deletes features by object id, DELETE_BATCH to a request; the results one by one."""
        ids = [str(int(i)) for i in object_ids]
        out: list[dict[str, Any]] = []
        for start in range(0, max(1, len(ids)), DELETE_BATCH):
            value = self.ask(f"{url}/deleteFeatures", {"objectIds": ",".join(ids[start:start + DELETE_BATCH])}, token)
            self.added.forget(url, ids[start:start + DELETE_BATCH])
            out += value.get("deleteResults") or []
        return out


def _attribute(feature: dict[str, Any], name: str) -> Any:
    """An attribute of a feature by its name, whatever its case in the answer."""
    a = feature.get("attributes") or {}
    if name in a:
        return a[name]
    upper = name.upper()
    return next((v for k, v in a.items() if k.upper() == upper), None)


def deleted_count(value: dict[str, Any], what: str = "削除") -> int:
    """
    How many features a deleteFeatures answer says were deleted; raises
    EsriError with the reason when any was not (#81).
    """
    results = value.get("deleteResults")
    if results is None:
        if value.get("success") is False:
            raise EsriError(code="E104", detail=f"{what}: success false")
        return 0
    failed = [r for r in results if not r.get("success")]
    if failed:
        reason = (failed[0].get("error") or {}).get("description") or ""
        raise EsriError(f"{len(failed)} 件をサーバーが受け付けない", code="E305", detail=reason)
    return len(results)


@dataclass
class LayerInfo:
    """What a layer says of itself."""
    raw: dict[str, Any]

    @property
    def field_types(self) -> dict[str, str]:
        return {f["name"]: f.get("type", "") for f in self.raw.get("fields") or [] if isinstance(f, dict) and "name" in f}

    @property
    def field_lengths(self) -> dict[str, int]:
        """The length text fields take (those that say it)."""
        return {f["name"]: int(f["length"]) for f in self.raw.get("fields") or []
                if isinstance(f, dict) and "name" in f and isinstance(f.get("length"), int) and f["length"] > 0}

    @property
    def object_id_field(self) -> str:
        oid = self.raw.get("objectIdField")
        if isinstance(oid, str) and oid:
            return oid
        for f in self.raw.get("fields") or []:
            if isinstance(f, dict) and f.get("type") == "esriFieldTypeOID":
                return f["name"]
        return "OBJECTID"

    @property
    def max_record_count(self) -> int:
        n = self.raw.get("maxRecordCount")
        return int(n) if is_number(n) and n > 0 else 1000

    @property
    def supports_pagination(self) -> bool:
        caps = self.raw.get("advancedQueryCapabilities")
        if isinstance(caps, dict) and "supportsPagination" in caps:
            return bool(caps["supportsPagination"])
        # Layers that do not say: ArcGIS 10.3 and later page.
        return is_number(self.raw.get("currentVersion")) and self.raw["currentVersion"] >= 10.3

    @property
    def geometry_type(self) -> str:
        return str(self.raw.get("geometryType") or "")

    def has(self, name: str) -> bool:
        return name in self.field_types


@dataclass
class EditResults:
    """The answer of `applyEdits`."""
    raw: dict[str, Any]

    @property
    def add_results(self) -> list[dict[str, Any]]:
        return self.raw.get("addResults") or []

    @property
    def update_results(self) -> list[dict[str, Any]]:
        return self.raw.get("updateResults") or []

    @property
    def delete_results(self) -> list[dict[str, Any]]:
        return self.raw.get("deleteResults") or []

    def failures(self) -> list[str]:
        """Why each failed edit failed."""
        out = []
        for name, results in (("追加失敗", self.add_results), ("更新失敗", self.update_results), ("削除失敗", self.delete_results)):
            for r in results:
                if not r.get("success"):
                    error = r.get("error") or {}
                    out.append(error.get("description") or name)
        return out


def fit_value(value: Any, field_type: Optional[str]) -> Any:
    """
    A value as a field of `field_type` takes it (as the viewer writes):
    booleans as 1 / 0 for integers or あり / なし for text, times (ms) as
    ISO 8601 for text.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        if field_type and "Integer" in field_type:
            return 1 if value else 0
        if field_type == "esriFieldTypeString":
            return "あり" if value else "なし"
        return value
    if field_type == "esriFieldTypeString" and is_number(value) and value > 1e11:
        return iso_text(value)
    return value


def changed_only(feature: dict[str, Any], was: dict[str, Any], oid_field: str) -> dict[str, Any]:
    """
    A feature to update with only what differs from `was` (the same thing as it was read into the form, written the
    same way): what someone else changed of it since stays. {} when nothing differs.
    """
    before = was.get("attributes") or {}
    kept = {k: v for k, v in (feature.get("attributes") or {}).items() if k != oid_field and (k not in before or before[k] != v)}
    out: dict[str, Any] = {"attributes": kept}
    if "geometry" in feature and feature["geometry"] != was.get("geometry"):
        out["geometry"] = feature["geometry"]
    if not kept and "geometry" not in out:
        return {}
    kept[oid_field] = feature["attributes"][oid_field]
    return out


def too_long(values: dict[str, tuple[str, Any]], lengths: dict[str, int]) -> str:
    """
    What to say of the texts typed longer than their columns ((label, value) by attribute name), "" when all fit:
    said before saving, never cut without a word (a name of 300 letters was kept as its first 255, the screen
    still showing all of it).
    """
    return "・".join(f"{label}は {lengths[name]} 文字以内で入力（今は {len(v)} 文字）" for name, (label, v) in values.items()
                    if isinstance(v, str) and lengths.get(name) and len(v) > lengths[name])


_NUMBER_TYPES = {"esriFieldTypeDouble", "esriFieldTypeSingle", "esriFieldTypeInteger", "esriFieldTypeSmallInteger", "esriFieldTypeBigInteger"}


def numbers_sent(feature: dict[str, Any], types: dict[str, str]) -> str:
    """
    The numbers of a row the server refused, with their columns, the largest first (「送った数値: PIXEL_Y 157587.99・…」;
    "" when it has none), for an error's `values`: a database's 「この列に許容される指定精度より大きな値」 (ORA-01438) names no
    column, and a column made narrow (NUMBER(6,2)) looks as any other Double from here (tsudo 2026-12-24: 「どのカラムかもわからん」).
    """
    numbers = [(n, v) for n, v in (feature.get("attributes") or {}).items() if types.get(n) in _NUMBER_TYPES and is_number(v)]
    numbers.sort(key=lambda x: -abs(x[1]))
    return f"送った数値: {'・'.join(f'{n} {v}' for n, v in numbers)}" if numbers else ""


def quote(text: str) -> str:
    """An SQL string literal."""
    return "'" + str(text).replace("'", "''") + "'"


def like_text(text: str) -> str:
    """Escapes a text for a SQL LIKE pattern in single quotes (`ESCAPE '\\'`): quotes doubled, `\\ % _` escaped."""
    # The escape character itself first, so that a trailing \ does not escape the closing %.
    return re.sub(r"[\\%_]", lambda m: "\\" + m[0], str(text).replace("'", "''"))


def contains(field: str, text: str, any_case: bool = False) -> str:
    """
    `field` holds `text` anywhere (`LIKE '%…%'`), the text taken as it is (its
    `%`, `_` and quotes are not SQL); `any_case`: compared in capitals
    (`UPPER`), so that ASCII letters match either way. `field` is a settings
    file's attribute name (trusted), not something typed.
    """
    name = f"UPPER({field})" if any_case else field
    value = text.upper() if any_case else text
    return f"{name} LIKE '%{like_text(value)}%' ESCAPE '\\'"


_CONDITION_TOKEN = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--|/\*|;|[()]|['\"]")


def condition_problem(text: str) -> Optional[str]:
    """
    Why a condition typed by a person (or kept in a project or a watch)
    cannot be ANDed in parentheses with the settings file's own `where`, or
    None: a `)` that closes the parentheses around it (`1=1) OR (1=1` would
    leave the settings file's condition out), a `(` or a quote left open, a
    `;` or a comment (security audit 2026-11-08). Text inside quotes is not
    looked at.
    """
    depth = 0
    for m in _CONDITION_TOKEN.finditer(text or ""):
        t = m.group(0)
        if t in ("'", '"'):
            return "引用符（' または \"）の閉じ忘れ"
        if t == "(":
            depth += 1
        elif t == ")":
            depth -= 1
            if depth < 0:
                return "閉じ括弧 ) が開き括弧より多い"
        elif t in ("--", "/*"):
            return "コメント（-- や /*）は書き込み不可"
        elif t == ";":
            return "; は書き込み不可（条件は 1 つの式）"
    return "括弧 ( の閉じ忘れ" if depth else None


def own_condition(text: str) -> str:
    """A person's condition in parentheses, to AND with the rest; EsriError when `condition_problem` finds one."""
    problem = condition_problem(text)
    if problem:
        raise EsriError(f"条件は使用不可: {problem}（{text.strip()}）")
    return f"({text.strip()})"


def ring_geometry(rings: list[list[list[float]]]) -> dict[str, Any]:
    """An Esri polygon of longitude / latitude rings."""
    return {"rings": rings, "spatialReference": {"wkid": 4326}}


def point_geometry(lon: float, lat: float) -> dict[str, Any]:
    """An Esri point of a longitude / latitude."""
    return {"x": lon, "y": lat, "spatialReference": {"wkid": 4326}}
