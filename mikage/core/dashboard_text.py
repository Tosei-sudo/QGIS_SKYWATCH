"""
What the tables of 統合データ分析's dashboards (core/dashboards.py, their コメント
core/dashboard_comments.py and 変更履歴 core/dashboard_revisions.py) share: the
error the page is told, ids, texts written so that ArcGIS does not take them
for HTML (「信頼できない HTML コンテンツ」, the service's xssPreventionInfo; tsudo
2026-12-23), and a table kept beside TBL_DASHBOARD, read and written by role.
"""
from __future__ import annotations

import json
import re
import secrets
from typing import Any, Callable, Iterable, Mapping, Optional

from .esri import EsriError, fit_value
from .sources import EsriSource

#: Letters of a new id (Crockford's base 32: no I, L, O, U).
ID_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
#: An id as the page and the link carry it.
ID_CHARS = set(ID_LETTERS + "abcdefghjkmnpqrstvwxyz-_")

#: The letters of HTML in a plain text → full width; and those written so only once the server refused.
_WIDE = {ord(c): chr(ord(c) + 0xFEE0) for c in "<>"}
_WIDER = {ord(c): chr(ord(c) + 0xFEE0) for c in "<>&\"'"}
#: In a JSON text: a string; and in a string, what is escaped already, or a mark of ASCII.
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_JSON_MARK = re.compile(r"\\.|[!#-/:-@\[\]^`{|}~]")


class DashboardError(ValueError):
    """What the page is told when a request cannot be done (guidance, not a failure: no code)."""


def new_id(head: str = "DB-") -> str:
    """A new id: `head` (a dashboard's `DB-`) and 8 letters (about 10^12 of them: no counter on the server needed)."""
    return head + "".join(secrets.choice(ID_LETTERS) for _ in range(8))


def asked_id(value: Any, head: str = "DB-") -> str:
    """The id the page gives a new row (`newId`: new_id()'s form), or "" (an older page sends none)."""
    text = str(value or "")
    return text if len(text) == len(head) + 8 and text.startswith(head) and set(text[len(head):]) <= set(ID_LETTERS) else ""


def clean_id(value: Any) -> str:
    """An id the page sent, or ""."""
    text = str(value or "").strip()
    return text if 0 < len(text) <= 64 and set(text) <= ID_CHARS else ""


def plain_text(text: str, strict: bool = False) -> str:
    """A plain text without the letters of HTML (full width instead); `strict`: nor any other mark HTML uses."""
    return text.translate(_WIDER if strict else _WIDE)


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


def of_html(reason: str) -> bool:
    """Whether the server refused a text as HTML (its words are in its own language; `HTML` is in all of them)."""
    return "html" in reason.lower()


def write_twice(write: Callable[[bool], None]) -> None:
    """`write(False)`; refused as HTML even so (nothing was written): `write(True)`, its texts written strictly."""
    try:
        write(False)
    except EsriError as error:
        if not of_html(error.detail):
            raise
        write(True)


def text_of(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def time_of(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def number_of(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def object_of(value: Any) -> Optional[dict]:
    """A JSON object kept as text (None: none, or not one)."""
    try:
        out = json.loads(text_of(value) or "null")
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def same_user(a: str, b: str) -> bool:
    return bool(a.strip()) and a.strip().upper() == b.strip().upper()


class SideTable:
    """A table beside TBL_DASHBOARD (`what`: its name in messages), its rows read and written by role."""

    def __init__(self, client: Any, source: EsriSource, needed: Iterable[str], what: str, refresh: bool = False):
        self.client, self.source, self.what = client, source, what
        self.info = client.layer(source.url, refresh=refresh)
        missing = [source.fields[r] for r in needed if not self.has(r)]
        if missing:
            raise EsriError(f"{what}の表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")

    def has(self, role: str) -> bool:
        return self.source.fields.get(role) in self.info.field_types

    def room(self, role: str, most: int) -> int:
        """The most letters a role's attribute takes, `most` at most."""
        return min(most, self.info.field_lengths.get(self.source.fields[role]) or most)

    def rows(self, where: str, roles: Optional[Iterable[str]] = None, limit: int = 5000) -> list[tuple[int, dict[str, Any]]]:
        """(object id, role → value) of the rows of `where`, in the order they were added."""
        f = self.source.fields
        roles = [r for r in (roles or f) if self.has(r)]
        whole = " AND ".join(f"({p})" for p in (self.source.where, where) if p)
        found = self.client.query_all(self.source.url, whole, out_fields=",".join([self.info.object_id_field, *(f[r] for r in roles)]),
                                      geometry=False, limit=limit, cut=True)
        out = []
        for feature in found:
            upper = {str(k).upper(): v for k, v in (feature.get("attributes") or {}).items()}
            oid = time_of(upper.get(self.info.object_id_field.upper()))
            if oid is not None:
                out.append((oid, {r: upper.get(f[r].upper()) for r in roles}))
        return sorted(out, key=lambda r: r[0])

    def attributes(self, values: Mapping[str, Any], oid: Optional[int] = None) -> dict[str, Any]:
        """A feature of applyEdits: the roles' values as the table takes them (`oid`: the row to change)."""
        f, types, lengths = self.source.fields, self.info.field_types, self.info.field_lengths
        out: dict[str, Any] = {} if oid is None else {self.info.object_id_field: oid}
        for role, value in values.items():
            if self.has(role):
                name = f[role]
                if isinstance(value, str) and lengths.get(name):
                    value = value[:lengths[name]]
                out[name] = fit_value(value, types.get(name))
        return {"attributes": out}

    def edit(self, **edits: Any) -> None:
        """applyEdits (`adds`, `updates`, `deletes`); E305 when the server does not take one."""
        failures = self.client.apply_edits(self.source.url, **edits).failures()
        if failures:
            raise EsriError(code="E305", detail=f"{self.what}の表: " + "、".join(failures[:3]))


__all__ = ["DashboardError", "ID_CHARS", "ID_LETTERS", "SideTable", "asked_id", "clean_id", "layout_text", "new_id", "number_of", "object_of",
           "of_html", "plain_text", "same_user", "text_of", "time_of", "write_twice"]
