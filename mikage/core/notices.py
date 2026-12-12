"""
The 通知 dock's 撮像計画 reminders in the local GeoPackage (a planned shot coming
up, from the imaging plan's reminder): newest first, read or not.

They are kept in the table the watches of the image catalogs once kept their
notices in (`watch_notices`). The watches are gone (tsudo, 2026-12-12: 新着画像 is
searched on the spot in the browser instead, core/feed.py); their notices left
in the table are neither listed nor deleted.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from .gpkg import Column, GeoPackage, TableSpec
from .util import time_of

#: A notice of the imaging plan (`kind`).
PLAN = "plan"
#: The most notices kept; the oldest go first.
MAX_NOTICES = 50000

NOTICES = TableSpec("watch_notices", None, (
    Column("NOTICE_ID", "TEXT"), Column("WATCH_ID", "TEXT(40)"), Column("FOUND", "DOUBLE"), Column("IS_READ", "SMALLINT"), Column("DATA", "TEXT"),
    # What the list shows.
    Column("WATCH_NAME", "TEXT(255)"), Column("IMAGE_ID", "TEXT"), Column("ACQUIRED", "TEXT"), Column("TAKEN", "DOUBLE"),
    Column("SENSOR", "TEXT"), Column("CATALOG_LABEL", "TEXT(255)"), Column("KIND", "TEXT(20)"), Column("EARLIER", "SMALLINT"),
), key="NOTICE_ID", description="通知（撮像計画のリマインダー）")

#: Newest first (ties in the order they were added).
_ORDER = '"FOUND" DESC, "TAKEN" DESC, fid'
#: The most values in one `IN (…)` (SQLite's limit is 999 in older builds).
_CHUNK = 500


@dataclass
class Notice:
    """A reminder of a planned shot: its text (`text`), when the shot is (`acquired`), its target and area."""
    #: `plan|<reminder id>`.
    id: str
    found: float
    read: bool
    text: str
    acquired: Any
    target: str
    #: Its area as an Esri feature (WGS 84; geometry None without one).
    feature: dict[str, Any]
    kind: str = PLAN
    #: Its heading in the list (「撮像計画」).
    title: str = ""

    def to_json(self) -> dict[str, Any]:
        # (The keys the table's rows have had since the watches' notices.)
        return {"id": self.id, "watchId": self.kind, "watchName": self.title, "catalogLabel": "", "found": self.found, "read": self.read,
                "imageId": self.text, "acquired": self.acquired, "sensor": self.target, "feature": self.feature, "kind": self.kind}

    @staticmethod
    def from_json(d: dict[str, Any]) -> "Notice":
        return Notice(id=str(d["id"]), found=float(d.get("found") or 0), read=bool(d.get("read")), text=str(d.get("imageId") or ""),
                      acquired=d.get("acquired"), target=str(d.get("sensor") or ""), feature=d.get("feature") or {},
                      kind=str(d.get("kind") or ""), title=str(d.get("watchName") or ""))


def _taken(acquired: Any) -> Optional[float]:
    t = time_of(acquired)
    return None if math.isnan(t) else t


def _row(n: Notice) -> dict[str, Any]:
    return {"NOTICE_ID": n.id, "WATCH_ID": n.kind, "FOUND": n.found, "IS_READ": int(n.read), "DATA": json.dumps(n.to_json(), ensure_ascii=False),
            "WATCH_NAME": n.title, "IMAGE_ID": n.text, "ACQUIRED": json.dumps(n.acquired, ensure_ascii=False), "TAKEN": _taken(n.acquired),
            "SENSOR": n.target, "CATALOG_LABEL": "", "KIND": n.kind, "EARLIER": 0}


def _chunks(items: Sequence[Any]) -> list[Sequence[Any]]:
    return [items[i:i + _CHUNK] for i in range(0, len(items), _CHUNK)]


def _marks(items: Sequence[Any]) -> str:
    return ", ".join("?" for _ in items)


class NoticeStore:
    """The 撮像計画 reminders in the local GeoPackage (only those: see the module's text)."""

    def __init__(self, gpkg: GeoPackage):
        self.gpkg = gpkg
        gpkg.ensure(NOTICES)

    def notices(self) -> list[Notice]:
        """The reminders, newest first."""
        out = []
        for read, data in self.gpkg.select(NOTICES, ("IS_READ", "DATA"), '"KIND" = ?', (PLAN,), order=_ORDER):
            try:
                n = Notice.from_json(json.loads(data))
            except (ValueError, KeyError, TypeError):
                continue
            n.read = bool(read)
            out.append(n)
        return out

    def unread(self) -> int:
        return self.gpkg.select(NOTICES, ("COUNT(*)",), '"IS_READ" = 0 AND "KIND" = ?', (PLAN,), order="")[0][0]

    def add(self, notices: Sequence[Notice]) -> None:
        """Adds reminders (one there already with the same id replaced), keeping at most MAX_NOTICES."""
        if not notices:
            return
        self.gpkg.upsert(NOTICES, [_row(n) for n in notices])
        self.gpkg.delete(NOTICES, f'fid IN (SELECT fid FROM "{NOTICES.name}" WHERE "KIND" = ? ORDER BY {_ORDER} LIMIT -1 OFFSET ?)',
                         (PLAN, MAX_NOTICES))

    def mark_read(self, ids: Optional[Sequence[str]] = None) -> None:
        """Marks reminders read (all when `ids` is not given)."""
        if ids is None:
            self.gpkg.update(NOTICES, {"IS_READ": 1}, '"KIND" = ?', (PLAN,))
            return
        for chunk in _chunks(list(ids)):
            self.gpkg.update(NOTICES, {"IS_READ": 1}, f'"NOTICE_ID" IN ({_marks(chunk)})', chunk)

    def delete(self, ids: Optional[Sequence[str]] = None) -> None:
        """Deletes reminders (all when `ids` is not given)."""
        if ids is None:
            self.gpkg.delete(NOTICES, '"KIND" = ?', (PLAN,))
            return
        for chunk in _chunks(list(ids)):
            self.gpkg.delete(NOTICES, f'"NOTICE_ID" IN ({_marks(chunk)})', chunk)
