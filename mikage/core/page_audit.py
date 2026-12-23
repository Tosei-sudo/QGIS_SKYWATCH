"""
What 「統合データ分析（ブラウザ）」 saved and copied, in MIKAGE's audit log (core/audit.py; 2026-12-23, 機密区分の表示 3 段目:
until then a file the page saved was recorded nowhere). The page says it after each one (`mikage/audit`):

    {"events": [{"kind": "export" | "copy", "action": "web-…", "name": the file's name, "bytes" (or "chars" of a copy),
                 "sha256", "count": rows, "level": 機密区分's name, "tables": [the tables it is made of], "late": seconds}]}

and MIKAGE writes the same line as for its own files (the day, who and which PC are MIKAGE's, never the page's). `late`: how long
ago it was, for one kept by the page while MIKAGE was closed. An older page sends nothing; a page not opened from MIKAGE neither.
"""
from __future__ import annotations

import re
import time
from typing import Any, Optional

from . import audit

#: What the page saves and copies (mikage-analysis src/export/save.ts), as docs/admin/operations.md lists them.
_ACTION = re.compile(r"^web-[a-z0-9]+(?:-[a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
#: The most of one request, and of one line.
MAX_EVENTS = 200
MAX_TEXT = 260
MAX_TABLES = 200
#: Told in the line when it was this long ago (s): the line's own time is when MIKAGE took it.
LATE = 60.0


def _number(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 2 ** 53 else None


def _text(value: Any) -> str:
    return " ".join(value.split())[:MAX_TEXT] if isinstance(value, str) else ""


def _take(event: Any) -> bool:
    if not isinstance(event, dict):
        return False
    kind, action = event.get("kind"), event.get("action")
    if kind not in ("export", "copy") or not isinstance(action, str) or len(action) > 60 or not _ACTION.match(action):
        return False
    detail: dict[str, Any] = {"page": "統合データ分析"}
    size = "bytes" if kind == "export" else "chars"
    if _number(event.get(size)) is not None:
        detail[size] = _number(event[size])
    if isinstance(event.get("sha256"), str) and _SHA256.match(event["sha256"]):
        detail["sha256"] = event["sha256"]
    if _text(event.get("level")):
        detail["level"] = _text(event["level"])
    tables = event.get("tables")
    if isinstance(tables, list):
        detail["tables"] = [_text(t) for t in tables[:MAX_TABLES] if _text(t)]
    late = _number(event.get("late")) or 0
    if late >= LATE:
        detail["at"] = audit.local_time(time.time() - late)
    audit.record(kind, action, _text(event.get("name")), count=_number(event.get("count")), detail=detail)
    return True


def take(body: Any) -> dict:
    """Records what the page says it saved and copied: {taken: how many} (one that cannot be read is left out)."""
    events = body.get("events") if isinstance(body, dict) else None
    if not isinstance(events, list):
        raise ValueError("要求は読み込み不可（{events} の JSON で送る）")
    return {"taken": sum(_take(e) for e in events[:MAX_EVENTS])}
