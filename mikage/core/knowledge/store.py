"""
ナレッジ's four tables read and written by role (core/dashboard_text.SideTable each), as the values the rest works with: times
ms, a revision's links a list, the two columns of the 機密区分 one text (`level`). A row's own text goes out without HTML's
letters (ArcGIS's xssPreventionInfo): `<` and `>` full width, which the text of an article never needs (markdown.py).
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Optional, Sequence

from .. import classification
from ..dashboard_text import SideTable, layout_text, plain_text, text_of, time_of, write_twice
from ..esri import EsriClient, quote
from .tables import NEEDED, SAID, KnowledgeSettings

#: The rows of a table read at most, and the values of one `IN (…)`.
ROWS, CHUNK = 100_000, 100

_TIMES = frozenset({"firstAt", "at", "reviewAt", "checkedAt", "decidedAt", "imageTime"})
_WHOLE = frozenset({"revision", "base", "reviewMonths", "order"})
_LEVEL = ("securityLevel", "securityCategory")
#: The names of classes, written as every table has them (`船舶 > 貨物船`).
_NAMES = frozenset({("links", "name"), ("figures", "kind")})


def links_of(value: Any) -> list[dict[str, str]]:
    """What an article is about, as a revision keeps it (LINKS): [{kind: CLASS | MEMBER, id, name}]."""
    try:
        out = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return []
    found: dict[tuple[str, str], dict[str, str]] = {}
    for v in out if isinstance(out, list) else []:
        kind, i = (text_of(v.get("kind")), text_of(v.get("id"))) if isinstance(v, dict) else ("", "")
        if kind in ("CLASS", "MEMBER") and i and len(i) <= 64:
            found.setdefault((kind, i), {"kind": kind, "id": i, "name": text_of(v.get("name"))[:500]})
    return list(found.values())


def _read(role: str, value: Any) -> Any:
    if role in _TIMES:
        return time_of(value)
    if role in _WHOLE:
        return time_of(value) or 0
    if role == "archived":
        return bool(value)
    if role == "links":
        return links_of(value)
    return text_of(value)


def _written(key: str, role: str, value: Any, strict: bool) -> Any:
    if role == "archived":
        return 1 if value else 0
    if role == "links":
        return layout_text(value, strict) if value else None
    if isinstance(value, str):
        return (value if (key, role) in _NAMES and not strict else plain_text(value, strict)) or None
    return value


class Tables:
    """The four tables, each opened when first asked."""

    def __init__(self, client: EsriClient, settings: KnowledgeSettings):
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
        """Whether the pictures can be kept (the service's `hasAttachments`)."""
        return bool(self["figures"].info.raw.get("hasAttachments"))

    def rows(self, key: str, where: str = "1=1", but: Iterable[str] = ()) -> list[dict[str, Any]]:
        """The rows of `where` by role (`oid`: the object id), in the order they were added; `but`: the roles left out."""
        roles = [r for r in self.settings.tables[key].fields if r not in tuple(but)]
        out = []
        for oid, row in self[key].rows(where, roles, ROWS):
            value = {"oid": oid, **{r: _read(r, row.get(r)) for r in roles}}
            if _LEVEL[0] in value:
                value["level"] = classification.join(*(value.pop(r, "") for r in _LEVEL))
            out.append(value)
        return out

    def equals(self, key: str, role: str, value: str) -> str:
        return f"{self.field(key, role)} = {quote(value)}"

    def by(self, key: str, role: str, user: str) -> str:
        """A person's (user names are compared in any case)."""
        return f"UPPER({self.field(key, role)}) = {quote(user.strip().upper())}"

    def found(self, key: str, role: str, values: Iterable[str], but: Iterable[str] = ()) -> list[dict[str, Any]]:
        """The rows whose `role` is one of `values`."""
        wanted = list(dict.fromkeys(v for v in values if v))
        return [r for i in range(0, len(wanted), CHUNK)
                for r in self.rows(key, f"{self.field(key, role)} IN ({', '.join(quote(v) for v in wanted[i:i + CHUNK])})", but)]

    def write(self, key: str, adds: Sequence[Mapping[str, Any]] = (), updates: Sequence[tuple[int, Mapping[str, Any]]] = (),
              deletes: Sequence[int] = ()) -> None:
        """Rows added, changed ((object id, values)) and deleted, in one request; written again strictly when refused as HTML."""
        if not adds and not updates and not deletes:
            return
        table = self[key]

        def features(strict: bool) -> dict[str, list]:
            def of(values: Mapping[str, Any], oid: Optional[int] = None) -> dict[str, Any]:
                given = {r: v for r, v in values.items() if r not in ("oid", "level")}
                if "level" in values:
                    given |= dict(zip(_LEVEL, classification.split(values["level"])))
                return table.attributes({r: _written(key, r, v, strict) for r, v in given.items()}, oid)

            return {"adds": [of(v) for v in adds], "updates": [of(v, oid) for oid, v in updates]}

        write_twice(lambda strict: table.edit(**features(strict), deletes=list(deletes)))


__all__ = ["Tables", "links_of"]
