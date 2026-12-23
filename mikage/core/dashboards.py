"""
ダッシュボード (tsudo 2026-12-17, card 「この設計で作る」): the 統合データ分析 page
(Tosei-sudo/mikage-analysis) lays charts, maps, tables, numbers and texts out
on one screen; MIKAGE keeps each dashboard as one row of the settings file's
`dashboards` (TBL_DASHBOARD) and opens it by a link everyone can use
(`http://127.0.0.1:<analysisPort>/dashboard/<ID>`, core/analysis_server.py).

* The row holds the layout only (LAYOUT: JSON the page writes and reads: the
  panels' places, queries and looks). No business rows: whoever opens it
  reads them again with their own sign-in.
* Only the person who made it (OWNER_USER, compared in capitals as Windows
  user names are) changes or deletes it; the others copy it (the page saves
  the copy as a new one of theirs).
* SHARED 1: in everyone's list; 0: in its owner's only (anyone with the link
  still opens it).
* REVISION counts the saves: a save of a dashboard someone saved since it was
  read is refused (E301), so nobody overwrites another window's work.
* The page asks MIKAGE (`mikage/dashboards/…`); MIKAGE writes with its own
  client. The page itself still sends the servers nothing but `query`.
* 「MIKAGE の地図で見る」 (第 3 弾, 2026-12-19): POST `/show` {title, shapes: [WKT…]}
  hands a panel's records' shapes to QGIS's map (the plugin's environment
  only: ui/dashboard_map.py, as layers of 「受け取った図形」).
* ArcGIS refuses a text it takes for HTML (「信頼できない HTML コンテンツ」,
  the service's xssPreventionInfo), and a layout is full of `<` (SQL, 式, the
  colours' rules): it is written without one (layout_text, tsudo 2026-12-23).

Plain Python (the plugin and `python3 -m mikage.core.analysis_server` give the
environment: the table, a client, the user name).
"""
from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol

from .esri import ConflictError, EsriError, fit_value, quote
from .link_shapes import MAX_SHAPES
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_DASHBOARD by role.
DEFAULT_DASHBOARD_FIELDS = {
    "id": "DASHBOARD_ID", "title": "TITLE", "description": "DESCRIPTION", "layout": "LAYOUT",
    "owner": "OWNER_USER", "shared": "SHARED", "revision": "REVISION",
}
#: The roles a table must have (the others are left out when it lacks them).
NEEDED = ("id", "title", "layout", "owner")
#: What the page writes in LAYOUT (mikage-analysis src/dash/model.ts).
LAYOUT_FORMAT = "mikage-dashboard"
#: The most dashboards listed.
LIMIT = 5000
#: Letters of a new id (Crockford's base 32: no I, L, O, U).
ID_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
#: An id as the page and the link carry it.
ID_CHARS = set(ID_LETTERS + "abcdefghjkmnpqrstvwxyz-_")
#: The most of a title and a description (the table's own length when shorter).
TITLE_MAX, DESCRIPTION_MAX = 255, 1000
#: The most shapes 「MIKAGE の地図で見る」 takes at once (as many as 「受け取った図形」 shows: the page sends the first ones).
SHOW_MAX = MAX_SHAPES
#: Where QGIS's map is not at hand (`python3 -m mikage.core.analysis_server`).
NO_MAP = "MIKAGE の地図で見るのは、MIKAGE（QGIS）から開いたときのみ可能"


#: The letters of HTML in a title or a description → full width; and those written so only once the server refused.
_WIDE = {ord(c): chr(ord(c) + 0xFEE0) for c in "<>"}
_WIDER = {ord(c): chr(ord(c) + 0xFEE0) for c in "<>&\"'"}
#: In a JSON text: a string; and in a string, what is escaped already, or a mark of ASCII.
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_JSON_MARK = re.compile(r"\\.|[!#-/:-@\[\]^`{|}~]")


class DashboardError(ValueError):
    """What the page is told when a request cannot be done (guidance, not a failure: no code)."""


def dashboards_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`dashboards`: the table of the dashboards (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "dashboards", DEFAULT_DASHBOARD_FIELDS, problems, editable=True)


def new_id() -> str:
    """A new dashboard's id: `DB-` and 8 letters (about 10^12 of them: no counter on the server needed)."""
    return "DB-" + "".join(secrets.choice(ID_LETTERS) for _ in range(8))


def asked_id(value: Any) -> str:
    """The id the page gives a new dashboard (`newId`: new_id()'s form), or "" (an older page sends none)."""
    text = str(value or "")
    return text if len(text) == 11 and text.startswith("DB-") and set(text[3:]) <= set(ID_LETTERS) else ""


def clean_id(value: Any) -> str:
    """An id the page sent, or ""."""
    text = str(value or "").strip()
    return text if 0 < len(text) <= 64 and set(text) <= ID_CHARS else ""


def layout_text(layout: dict, strict: bool = False) -> str:
    """
    A layout as LAYOUT keeps it: JSON whose `<`, `>` and `&` are written
    `\\u003c`…, so that ArcGIS finds no HTML in it. Any reader of JSON (the
    page asks the table itself too) reads the same layout, and so do the older
    versions. `strict`: every mark in its strings (`javascript:`, `onload=`…),
    for a server that refuses even that.
    """
    text = json.dumps(layout, ensure_ascii=False, separators=(",", ":"))
    if strict:
        def mark(m: "re.Match[str]") -> str:
            c = m[0] if len(m[0]) == 1 else '"' if m[0] == '\\"' else ""
            return f"\\u{ord(c):04x}" if c else m[0]

        return _JSON_STRING.sub(lambda m: '"' + _JSON_MARK.sub(mark, m[0][1:-1]) + '"', text)
    return re.sub("[<>&]", lambda m: f"\\u{ord(m[0]):04x}", text)


def _of_html(reason: str) -> bool:
    """Whether the server refused a text as HTML (its words are in its own language; `HTML` is in all of them)."""
    return "html" in reason.lower()


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _oid(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _number(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def same_user(a: str, b: str) -> bool:
    return bool(a.strip()) and a.strip().upper() == b.strip().upper()


@dataclass(frozen=True)
class Dashboard:
    """A row of the table (`layout` only when read whole)."""
    id: str
    title: str
    description: str = ""
    owner: str = ""
    shared: bool = True
    revision: int = 0
    updated: Optional[int] = None
    layout: Optional[dict] = None

    def value(self, user: str) -> dict[str, Any]:
        """As the page reads it."""
        out = {"id": self.id, "title": self.title, "description": self.description, "owner": self.owner,
               "shared": self.shared, "revision": self.revision, "updated": self.updated, "mine": same_user(self.owner, user)}
        if self.layout is not None:
            out["layout"] = self.layout
        return out


class DashboardEnv(Protocol):
    def source(self) -> tuple[Optional[EsriSource], str]: ...  # the table, or None and why
    def client(self) -> Any: ...  # an EsriClient (MIKAGE's sign-in)
    def user(self) -> str: ...  # the person's user name (editTracking's)
    # Optional: `show_on_map(title, wkts)` → {message, shown} (the plugin's: ui/dashboard_map.py; raises DashboardError).


class Dashboards:
    """
    The page's `mikage/dashboards/…` (core/analysis_server.py): GET `/list`,
    GET `/one?id=`, POST `/save` {id? or newId?, title, description, shared,
    layout, revision}, POST `/delete` {id, revision}, POST `/show` {title, shapes}.
    Answers (status, JSON value).
    """

    def __init__(self, env: DashboardEnv):
        self.env = env

    # ---- the requests -------------------------------------------------------------------------------

    def handle(self, method: str, path: str, query: dict[str, list[str]], body: Any) -> tuple[int, Any]:
        routes: dict[tuple[str, str], Callable[[], Any]] = {
            ("GET", "/list"): self.listed,
            ("GET", "/one"): lambda: self.one((query.get("id") or [""])[0]),
            ("POST", "/save"): lambda: self.save(body),
            ("POST", "/delete"): lambda: self.delete(body),
            ("POST", "/show"): lambda: self.show(body),
        }
        work = routes.get((method, path))
        if work is None:
            return 404, {"error": {"code": 404, "message": "ない"}}
        try:
            return 200, work()
        except DashboardError as error:
            return 400, {"error": {"code": 400, "message": str(error)}}

    def show(self, body: Any) -> dict[str, Any]:
        """「MIKAGE の地図で見る」: a panel's records' shapes (WKT in WGS 84) on QGIS's map."""
        show = getattr(self.env, "show_on_map", None)
        if not callable(show):
            raise DashboardError(NO_MAP)
        if not isinstance(body, dict):
            raise DashboardError("送り方の誤り（JSON のオブジェクトで）")
        shapes = body.get("shapes")
        if not isinstance(shapes, list) or not all(isinstance(s, str) for s in shapes):
            raise DashboardError("送り方の誤り（shapes は WKT の文字列の配列で）")
        shapes = [s for s in shapes if s.strip()]
        if not shapes:
            raise DashboardError("位置のある記録なし")
        if len(shapes) > SHOW_MAX:
            raise DashboardError(f"図形が多すぎ（一度に {SHOW_MAX:,} 個まで）")
        title = " ".join(_text(body.get("title")).split())[:100] or "ダッシュボード"
        return show(title, shapes)

    # ---- the table ----------------------------------------------------------------------------------

    def _source(self) -> EsriSource:
        source, why = self.env.source()
        if source is None:
            raise DashboardError(why or "設定ファイルに dashboards（ダッシュボードの表）なし。管理者に連絡")
        return source

    def _info(self, client, source: EsriSource, refresh: bool = False):
        info = client.layer(source.url, refresh=refresh)
        missing = [source.fields[k] for k in NEEDED if source.fields.get(k) not in info.field_types]
        if missing:
            raise EsriError(f"ダッシュボードの表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
        return info

    @staticmethod
    def _has(source: EsriSource, info, role: str) -> bool:
        return source.fields.get(role) in info.field_types

    def _where(self, source: EsriSource, more: str = "") -> str:
        parts = [p for p in (source.where, more) if p]
        return " AND ".join(f"({p})" for p in parts) if parts else "1=1"

    def _row(self, a: dict, source: EsriSource, info, whole: bool) -> Dashboard:
        f = source.fields
        upper = {str(k).upper(): v for k, v in a.items()}

        def get(role: str) -> Any:
            return upper.get(f[role].upper()) if self._has(source, info, role) else None

        layout = None
        if whole:
            try:
                value = json.loads(_text(get("layout")) or "{}")
            except ValueError:
                value = None
            layout = value if isinstance(value, dict) else {}
        updated = None
        from .edit_stamp import tracked_fields

        stamps = tracked_fields(info.field_types)
        if "updatedAt" in stamps:
            when = upper.get(stamps["updatedAt"][0].upper())
            updated = int(when) if isinstance(when, (int, float)) and not isinstance(when, bool) else None
        shared = get("shared")
        return Dashboard(id=_text(get("id")), title=_text(get("title")) or "（無題）", description=_text(get("description")),
                         owner=_text(get("owner")), shared=shared is None or _number(shared) != 0,
                         revision=_number(get("revision")), updated=updated, layout=layout)

    def _read(self, client, source: EsriSource, info, where: str, whole: bool, limit: int = LIMIT) -> list[tuple[Optional[int], Dashboard]]:
        roles = [r for r in DEFAULT_DASHBOARD_FIELDS if self._has(source, info, r) and (whole or r != "layout")]
        from .edit_stamp import tracked_fields

        stamps = tracked_fields(info.field_types)
        names = [info.object_id_field, *(source.fields[r] for r in roles), *([stamps["updatedAt"][0]] if "updatedAt" in stamps else [])]
        features = client.query_all(source.url, self._where(source, where), out_fields=",".join(names), geometry=False,
                                    limit=limit, cut=True)
        rows = []
        for feature in features:
            a = feature.get("attributes") or {}
            oid = _oid(next((v for k, v in a.items() if str(k).upper() == info.object_id_field.upper()), None))
            rows.append((oid, self._row(a, source, info, whole)))
        rows.sort(key=lambda r: (r[0] is None, r[0] or 0))
        return rows

    def _by_id(self, client, source: EsriSource, info, dashboard_id: str, whole: bool) -> tuple[Optional[int], Optional[Dashboard]]:
        rows = self._read(client, source, info, f"{source.fields['id']} = {quote(dashboard_id)}", whole, limit=100)
        # Two rows of one id (added twice by hand): the oldest is the dashboard.
        return rows[0] if rows else (None, None)

    # ---- what the page asks -------------------------------------------------------------------------

    def listed(self) -> dict[str, Any]:
        """Everyone's shared dashboards and the person's own, newest first (no layouts)."""
        source, why = self.env.source()
        user = self.env.user()
        if source is None:
            return {"ready": False, "why": why or "設定ファイルに dashboards（ダッシュボードの表）なし", "user": user, "items": []}
        client = self.env.client()
        info = self._info(client, source, refresh=True)
        mine = f"UPPER({source.fields['owner']}) = {quote(user.strip().upper())}" if user.strip() else ""
        shared = f"{source.fields['shared']} <> 0" if self._has(source, info, "shared") else ""
        where = f"({shared}) OR ({mine})" if shared and mine else ("" if not shared else shared)
        rows = self._read(client, source, info, where, whole=False)
        seen: set[str] = set()
        items = []
        for _oid_, d in rows:
            if d.id and d.id not in seen:
                seen.add(d.id)
                items.append(d)
        items.sort(key=lambda d: -(d.updated or 0))
        return {"ready": True, "why": "", "user": user, "items": [d.value(user) for d in items]}

    def one(self, dashboard_id: str) -> dict[str, Any]:
        """A dashboard with its layout (anyone may open one by its id)."""
        dashboard_id = clean_id(dashboard_id)
        if not dashboard_id:
            raise DashboardError("ダッシュボードの ID が不正")
        source = self._source()
        client = self.env.client()
        info = self._info(client, source)
        _oid_, found = self._by_id(client, source, info, dashboard_id, whole=True)
        if found is None:
            raise DashboardError(f"ダッシュボード {dashboard_id} なし（削除済みか、ID の誤り）")
        return {"item": found.value(self.env.user())}

    def save(self, body: Any) -> dict[str, Any]:
        """
        Adds a dashboard (no `id`) or changes one of the person's own; the saved
        row as the page reads it. A dashboard saved by another window since
        `revision` was read is not overwritten (E301).

        The page names a new one itself (`newId`) and keeps the name until it is
        told of the save: when the answer was lost (a slow server, E102) and the
        person presses 「保存」 again, the row the first press added is changed,
        not added a second time (tsudo 2026-12-22 「重複して新規作成」).
        """
        if not isinstance(body, dict):
            raise DashboardError("要求は読み込み不可")
        title = _text(body.get("title"))
        if not title:
            raise DashboardError("題名を入力")
        layout = body.get("layout")
        if not isinstance(layout, dict) or layout.get("format") != LAYOUT_FORMAT:
            raise DashboardError("構成の形式が不正（format が mikage-dashboard 以外）")
        user = self.env.user().strip()
        if not user:
            raise EsriError(code="E205")
        source = self._source()
        client = self.env.client()
        info = self._info(client, source, refresh=True)
        f, types, lengths = source.fields, info.field_types, info.field_lengths
        text = layout_text(layout)
        room = lengths.get(f["layout"])
        if room and len(text) > room:
            raise DashboardError(f"構成が過大（{len(text):,} 文字。表の上限は {room:,} 文字）。パネルか式を減らす")

        def fit(role: str, value: Any) -> Any:
            name = f[role]
            if isinstance(value, str) and lengths.get(name):
                value = value[:lengths[name]]
            return fit_value(value, types.get(name))

        values = {"title": title.translate(_WIDE)[:TITLE_MAX], "layout": text}
        if self._has(source, info, "description"):
            values["description"] = _text(body.get("description")).translate(_WIDE)[:DESCRIPTION_MAX] or None
        if self._has(source, info, "shared"):
            values["shared"] = 0 if body.get("shared") is False else 1
        dashboard_id = clean_id(body.get("id"))
        revision = _number(body.get("revision"))
        adding = not dashboard_id
        if adding:
            named = asked_id(body.get("newId"))
            for dashboard_id in (named or new_id(), *(new_id() for _ in range(4))):
                taken = self._by_id(client, source, info, dashboard_id, whole=False)[1]
                if taken is None:
                    break
                if dashboard_id == named and same_user(taken.owner, user):
                    # An earlier press got through (its answer did not): that row, however often it was pressed.
                    adding, revision = False, taken.revision
                    break
            else:
                raise EsriError(code="E305", detail="ダッシュボードの ID が 5 回重複")
        if adding:
            head = {f["id"]: fit("id", dashboard_id), f["owner"]: fit("owner", user)}
            if self._has(source, info, "revision"):
                head[f["revision"]] = 1
        else:
            oid, found = self._by_id(client, source, info, dashboard_id, whole=False)
            if found is None or oid is None:
                raise EsriError(code="E302", detail=f"ダッシュボード {dashboard_id}")
            if not same_user(found.owner, user):
                raise DashboardError(f"作成者（{found.owner}）以外は変更不可。「複製」で自分のダッシュボードとして保存")
            if self._has(source, info, "revision") and revision != found.revision:
                raise ConflictError()
            head = {info.object_id_field: oid}
            if self._has(source, info, "revision"):
                head[f["revision"]] = found.revision + 1

        def write() -> None:
            row = {"attributes": {**head, **{f[k]: fit(k, v) for k, v in values.items()}}}
            result = client.apply_edits(source.url, **{"adds" if adding else "updates": [row]})
            failures = result.failures()
            if failures:
                raise EsriError(code="E305", detail="ダッシュボードの表: " + "、".join(failures[:3]))

        try:
            write()
        except EsriError as error:
            # Refused as HTML even so (nothing was written): once more with every mark escaped.
            strict = layout_text(layout, strict=True)
            if not _of_html(error.detail) or (room and len(strict) > room):
                raise
            values["layout"] = strict
            values.update({k: v.translate(_WIDER) for k, v in values.items() if k in ("title", "description") and v})
            write()
        _oid_, saved = self._by_id(client, source, info, dashboard_id, whole=True)
        if saved is None:
            raise EsriError(code="E305", detail=f"ダッシュボード {dashboard_id} が保存後に見つからない")
        return {"item": saved.value(user)}

    def delete(self, body: Any) -> dict[str, Any]:
        """Deletes one of the person's own dashboards (every row of its id)."""
        dashboard_id = clean_id(body.get("id") if isinstance(body, dict) else None)
        if not dashboard_id:
            raise DashboardError("ダッシュボードの ID が不正")
        user = self.env.user().strip()
        source = self._source()
        client = self.env.client()
        info = self._info(client, source, refresh=True)
        rows = self._read(client, source, info, f"{source.fields['id']} = {quote(dashboard_id)}", whole=False, limit=100)
        if not rows:
            return {"deleted": dashboard_id}
        found = rows[0][1]
        if not same_user(found.owner, user):
            raise DashboardError(f"作成者（{found.owner}）以外は削除不可")
        if self._has(source, info, "revision") and "revision" in body and _number(body.get("revision")) != found.revision:
            raise ConflictError()
        result = client.apply_edits(source.url, deletes=[oid for oid, _d in rows if oid is not None])
        failures = result.failures()
        if failures:
            raise EsriError(code="E305", detail="ダッシュボードの表: " + "、".join(failures[:3]))
        return {"deleted": dashboard_id}


# ---- without QGIS (the page's browser tests) -------------------------------------------------------------


class PlainDashboardEnv:
    """
    `python3 -m mikage.core.analysis_server`'s (no QGIS: the tool's browser
    tests against mock_esri): the settings file's `dashboards` asked plainly,
    the user as editTracking names it.
    """

    def __init__(self, settings: Callable[[], dict], ask: Callable[[str, dict], dict]):
        self.settings, self._ask = settings, ask
        self._client = None

    def _config(self):
        from .config import parse_config

        value = (self.settings() or {}).get("config")
        if value is None:
            return None
        config, _problems = parse_config(value)
        return config

    def source(self) -> tuple[Optional[EsriSource], str]:
        config = self._config()
        if config is None:
            return None, "設定ファイルなし"
        if config.dashboards is None:
            return None, "設定ファイルに dashboards（ダッシュボードの表）なし。管理者に連絡"
        return config.dashboards, ""

    def client(self):
        from .esri import EsriClient

        if self._client is None:
            def transport(url: str, form: dict) -> bytes:
                return json.dumps(self._ask(url, {k: v for k, v in form.items() if k != "f"})).encode("utf-8")

            self._client = EsriClient(transport)
        return self._client

    def user(self) -> str:
        from .edit_stamp import user_name

        config = self._config()
        return user_name(getattr(config, "edit_tracking", None))
