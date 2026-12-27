"""
チケット管理's ten tables read and written by role (core/dashboard_text.SideTable each), as the values the rest works
with: a ticket's labels a list, its own items a dict, its times ms. A row's own text goes out without HTML's letters
(ArcGIS's xssPreventionInfo), JSON as `layout_text` writes it.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .. import classification
from ..dashboard_text import SideTable, layout_text, object_of, plain_text, text_of, time_of, write_twice
from ..esri import EsriClient, quote
from .tables import NEEDED, SAID, TicketSettings
from .templates import DONE, STATE, color_of

#: The tickets listed at most (docs/features/tickets.md), and how long a finished one stays in the list (days).
MOST, KEPT_DAYS = 5000, 90
#: The rows of one ticket's comments, changes… read at most; and of one `IN (…)`.
ROWS, CHUNK = 5000, 100

_TIMES = frozenset({"reportedAt", "start", "due", "responseDue", "respondedAt", "resolveDue", "closedAt", "pausedAt", "activityAt", "at", "editedAt",
                    "readAt", "end", "ranAt"})
_NUMBERS = frozenset({"estimate", "spent", "rank", "pausedMinutes", "hours", "order"})
_WHOLE = frozenset({"revision", "sameCount", "limit"})
_FLAGS = frozenset({"createAll", "workAll", "archived", "pauses", "active", "watching", "same", "shared"})
#: Texts with commas between them ↔ lists.
_LISTS = frozenset({"labels", "createTeams", "workTeams", "managers", "mentions", "files"})
#: JSON kept as text.
_JSON = frozenset({"context", "custom", "changes", "body"})
#: What a role says when the column is empty.
_DEFAULTS = {"active": True}
#: A ticket's 機密区分: `level` here (core/classification.join: one text), two columns in the table ("" : the table's).
_LEVEL = ("securityLevel", "securityCategory")


_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def id_of(value: Any) -> str:
    """An id the page sent, or "" (any letters: the tables' own heads `TO-`・`TL-` have some new ids leave out)."""
    text = str(value or "").strip()
    return text if _ID.fullmatch(text) else ""


def list_of(value: Any) -> list[str]:
    return list(dict.fromkeys(t for t in (p.strip() for p in text_of(value).split(",")) if t))


def _json_list(value: Any) -> list:
    try:
        out = json.loads(text_of(value) or "[]")
    except ValueError:
        return []
    return out if isinstance(out, list) else []


def read_value(key: str, role: str, value: Any) -> Any:
    """A column's value as the rest works with it (`key`: the table's)."""
    if role in _TIMES:
        return time_of(value)
    if role in _FLAGS:
        return _DEFAULTS.get(role, False) if value is None else bool(value)
    if role in _WHOLE:
        n = time_of(value)
        return n if n is not None or role == "limit" else 0
    if role in _NUMBERS:
        n = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        return 0.0 if n is None and role in ("order", "pausedMinutes") else n
    if role in _LISTS:
        return list_of(value)
    if role == "changes":
        return _json_list(value)
    if role in _JSON and not (role == "body" and key in ("url", "comments")):
        return object_of(value) or ({} if role != "context" else None)
    return text_of(value)


def write_value(key: str, role: str, value: Any, strict: bool) -> Any:
    """And the other way: what the column takes."""
    if role in _FLAGS:
        return 1 if value else 0
    if role in _LISTS:
        return plain_text(",".join(str(v).strip() for v in value or []), strict) or None
    if role == "changes" or (role in _JSON and not (role == "body" and key in ("url", "comments"))):
        return layout_text(value, strict) if value else None
    if isinstance(value, str):
        return plain_text(value, strict) or None
    return value


def _joined(row: dict[str, Any]) -> dict[str, Any]:
    if any(r in row for r in _LEVEL):
        row["level"] = classification.join(*(row.pop(r, "") for r in _LEVEL))
    return row


def _parted(values: Mapping[str, Any]) -> Mapping[str, Any]:
    if "level" not in values:
        return values
    return {**{r: v for r, v in values.items() if r != "level"}, **dict(zip(_LEVEL, classification.split(values["level"])))}


class Tables:
    """The ten tables, each opened when first asked."""

    def __init__(self, client: EsriClient, settings: TicketSettings):
        self.client, self.settings = client, settings
        self._open: dict[str, SideTable] = {}

    def __getitem__(self, key: str) -> SideTable:
        if key not in self._open:
            self._open[key] = SideTable(self.client, self.settings.tables[key], NEEDED[key], SAID[key])
        return self._open[key]

    def url(self, key: str) -> str:
        return self.settings.tables[key].url

    def field(self, key: str, role: str) -> str:
        return self.settings.tables[key].fields[role]

    @property
    def attachments(self) -> bool:
        """Whether files can be attached to a ticket (the service's `hasAttachments`)."""
        return bool(self["url"].info.raw.get("hasAttachments"))

    def rows(self, key: str, where: str = "1=1", roles: Optional[Iterable[str]] = None, limit: int = ROWS) -> list[dict[str, Any]]:
        """The rows of `where` by role (`oid`: the object id), in the order they were added."""
        roles = list(roles) if roles is not None else None
        if roles is not None and "level" in roles:
            roles = [r for r in roles if r != "level"] + list(_LEVEL)
        return [_joined({"oid": oid, **{r: read_value(key, r, v) for r, v in row.items()}}) for oid, row in self[key].rows(where, roles, limit)]

    def is_in(self, key: str, role: str, values: Iterable[str]) -> list[str]:
        """`IN (…)` conditions of a role, CHUNK values each."""
        wanted = list(dict.fromkeys(v for v in values if v))
        return [f"{self.field(key, role)} IN ({', '.join(quote(v) for v in wanted[i:i + CHUNK])})" for i in range(0, len(wanted), CHUNK)]

    def found(self, key: str, role: str, values: Iterable[str], roles: Optional[Sequence[str]] = None, limit: int = ROWS) -> list[dict[str, Any]]:
        """The rows whose `role` is one of `values`."""
        return [r for where in self.is_in(key, role, values) for r in self.rows(key, where, roles, limit)]

    def equals(self, key: str, role: str, value: str) -> str:
        return f"{self.field(key, role)} = {quote(value)}"

    def write(self, key: str, adds: Sequence[Mapping[str, Any]] = (), updates: Sequence[tuple[int, Mapping[str, Any]]] = (),
              deletes: Sequence[int] = ()) -> None:
        """Rows added, changed ((object id, values)) and deleted, in one request; written again strictly when refused as HTML."""
        if not adds and not updates and not deletes:
            return
        table = self[key]

        def features(strict: bool) -> dict[str, list]:
            def value(values: Mapping[str, Any]) -> dict[str, Any]:
                return {r: write_value(key, r, v, strict) for r, v in _parted(values).items() if r != "oid"}

            return {"adds": [table.attributes(value(v)) for v in adds], "updates": [table.attributes(value(v), oid) for oid, v in updates]}

        write_twice(lambda strict: table.edit(**features(strict), deletes=list(deletes)))


# ---- as the page has them ------------------------------------------------------------------------


def option_value(r: Mapping[str, Any]) -> dict[str, Any]:
    out = {"id": r["id"], "project": r["project"], "type": r["type"], "name": r["name"], "color": color_of(r.get("color")), "order": r.get("order") or 0,
           "active": r.get("active", True)}
    if r["type"] == STATE:
        out |= {"stateClass": r.get("stateClass") or "TODO", "limit": r.get("limit"), "pauses": bool(r.get("pauses"))}
    return out


def plan_value(r: Mapping[str, Any]) -> dict[str, Any]:
    return {"id": r["id"], "project": r["project"], "type": r["type"], "name": r["name"], "goal": r.get("goal") or "", "start": r.get("start"),
            "end": r.get("end"), "status": r.get("status") or "PLANNED", "notes": r.get("notes") or "", "order": r.get("order") or 0}


def setting_value(r: Mapping[str, Any]) -> dict[str, Any]:
    return {"id": r["id"], "project": r["project"], "type": r["type"], "name": r.get("name") or "", "owner": r.get("owner") or "",
            "shared": bool(r.get("shared")), "active": bool(r.get("active", True)), "body": r.get("body") or {}, "ranAt": r.get("ranAt"),
            "order": r.get("order") or 0, "revision": r.get("revision") or 0}


def project_value(r: Mapping[str, Any]) -> dict[str, Any]:
    return {"id": r["id"], "name": r["name"], "description": r.get("description") or "", "color": r.get("color") or "", "template": r.get("template") or "",
            "owner": r.get("owner") or "", "managers": r.get("managers") or [], "createAll": bool(r.get("createAll")), "createTeams": r.get("createTeams") or [],
            "workAll": bool(r.get("workAll")), "workTeams": r.get("workTeams") or [], "viewMode": "MEMBERS" if r.get("viewMode") == "MEMBERS" else "ALL",
            "maxLevel": r.get("maxLevel") or "", "archived": bool(r.get("archived")), "order": r.get("order") or 0, "revision": r.get("revision") or 0}


#: A ticket's roles in a list (its long texts left out).
ROW_ROLES = ("id", "no", "project", "title", "kind", "state", "stateClass", "priority", "impact", "assignee", "reporter", "reportedAt", "part", "labels",
             "start", "due", "foundVersion", "fixedVersion", "parent", "sprint", "release", "estimate", "spent", "rank", "responseDue", "respondedAt",
             "resolveDue", "closedAt", "pausedAt", "pausedMinutes", "approval", "errorCode", "errorKey", "sameCount", "custom", "activityAt", "revision",
             "level")


def ticket_value(r: Mapping[str, Any]) -> dict[str, Any]:
    """A ticket's row as the page has it, without what is the person's own (unread, watching) and its links' (blocked)."""
    out = {k: r.get(k) for k in ROW_ROLES if k not in ("pausedMinutes", "errorKey")}
    for k in ("kind", "part", "impact", "assignee", "foundVersion", "fixedVersion", "parent", "sprint", "release", "approval", "errorCode", "level"):
        out[k] = out[k] or ""
    out["priority"] = out["priority"] or "MIDDLE"
    out["stateClass"] = out["stateClass"] or "TODO"
    out["labels"] = out["labels"] or []
    out["custom"] = out["custom"] or {}
    out["rank"] = out["rank"] if out["rank"] is not None else (out["reportedAt"] or 0) / 1000
    out["activityAt"] = out["activityAt"] or out["reportedAt"] or 0
    return out


def finished(r: Mapping[str, Any]) -> bool:
    return r.get("stateClass") == DONE


def unique(rows: Iterable[dict], key: Callable[[dict], Any] = lambda r: r["id"]) -> list[dict]:
    """The rows with an id, each id once (the oldest row's)."""
    out: dict[Any, dict] = {}
    for r in rows:
        if key(r):
            out.setdefault(key(r), r)
    return list(out.values())


__all__ = ["KEPT_DAYS", "MOST", "ROWS", "ROW_ROLES", "Tables", "finished", "id_of", "list_of", "option_value", "plan_value", "project_value", "read_value",
           "setting_value", "ticket_value", "unique", "write_value"]
