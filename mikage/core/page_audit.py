"""
What 「統合データ分析（ブラウザ）」 did and what went wrong there, in MIKAGE's audit log (core/audit.py). What it saved and copied
(2026-12-23, 機密区分の表示 3 段目), then its errors and main operations (2026-12-24, tsudo 「web側のログって残せてる？
無かったらミカゲ経由で収集しよう」, 「エラーと主な操作」): until then they were recorded nowhere. The page says it (`mikage/audit`):

    {"events": [{"kind": "export" | "copy", "action": "web-…", "name": the file's name, "bytes" (or "chars" of a copy),
                 "sha256", "count": rows, "level": 機密区分's name, "tables": [the tables it is made of], "late": seconds},
                {"kind": "error", "action": "web-read" | "web-shown" | "web-script", "name": the layer's URL, "message", "trace",
                 "screen": where in the page, "panels": [the panels it was shown in], "version": the page's, "ms": how long it took,
                 "repeated": how many more times it came since it was told, "late"},
                {"kind": "open", "action": "web-dashboard", "name": the dashboard's title, "id", "late"},
                {"kind": "edit", "action": "web-publish" | "web-daily", "name": the web tool's URL, "result": "ok" | "error", "message", "ms", "late"}]}

and MIKAGE writes the same line as for its own (the day, who and which PC are MIKAGE's, never the page's). `late`: how long ago it
was, for one kept by the page while MIKAGE was closed; an error's and an operation's to the millisecond (`detail.at`: 「ログ分析」 looks
for ArcGIS Server's lines of the same moment). The page never sends what a table holds, nor the SQL run (tsudo's choice). An older page
sends nothing; a page not opened from MIKAGE neither. What MIKAGE itself does for the page (its writes, its failures) is recorded
where it is done (audit.from_page).
"""
from __future__ import annotations

import re
import time
import traceback
from typing import Any, Optional

from . import audit

#: What the page saves and copies (mikage-analysis src/export/save.ts), as docs/admin/operations.md lists them.
_ACTION = re.compile(r"^web-[a-z0-9]+(?:-[a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
#: The most of one request, and of one line.
MAX_EVENTS = 200
MAX_TEXT = 260
MAX_TABLES = 200
#: The most of an error's message and traceback, and the panels named.
MAX_MESSAGE = 2000
MAX_TRACE = audit.MAX_TRACE
MAX_PANELS = 20
#: Told in the line when it was this long ago (s): the line's own time is when MIKAGE took it.
LATE = 60.0
LATE_ERROR = 0.1


def _number(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 2 ** 53 else None


def _text(value: Any, most: int = MAX_TEXT) -> str:
    return " ".join(value.split())[:most] if isinstance(value, str) else ""


def _texts(value: Any, most: int) -> list[str]:
    return [_text(t) for t in value[:most] if _text(t)] if isinstance(value, list) else []


def _at(event: dict, over: float) -> dict[str, str]:
    """When it was ({} when just now)."""
    late = event.get("late")
    if not isinstance(late, (int, float)) or isinstance(late, bool) or not over <= late < 2 ** 31:
        return {}
    return {"at": audit.local_time(time.time() - late)}


def _saved(kind: str, action: str, event: dict) -> None:
    detail: dict[str, Any] = {}
    size = "bytes" if kind == "export" else "chars"
    if _number(event.get(size)) is not None:
        detail[size] = _number(event[size])
    if isinstance(event.get("sha256"), str) and _SHA256.match(event["sha256"]):
        detail["sha256"] = event["sha256"]
    if _text(event.get("level")):
        detail["level"] = _text(event["level"])
    if isinstance(event.get("tables"), list):
        detail["tables"] = _texts(event["tables"], MAX_TABLES)
    audit.record(kind, action, _text(event.get("name")), count=_number(event.get("count")), detail={**detail, **_at(event, LATE)})


def _facts(event: dict) -> dict[str, Any]:
    """What an error's and an operation's line say besides (only what was told)."""
    said: dict[str, Any] = {"screen": _text(event.get("screen")), "panels": _texts(event.get("panels"), MAX_PANELS),
                            "id": _text(event.get("id")), "version": _text(event.get("version")), "ms": _number(event.get("ms"))}
    return {**{k: v for k, v in said.items() if v not in ("", [], None)}, **_at(event, LATE_ERROR)}


def _wrong(kind: str, action: str, event: dict) -> None:
    trace = event.get("trace")
    message = event.get("message")
    audit.error(action, _text(event.get("name"), 1000), message.strip()[:MAX_MESSAGE] if isinstance(message, str) else "", detail=_facts(event),
                trace=trace[:MAX_TRACE] if isinstance(trace, str) and trace.strip() else None, repeated=_number(event.get("repeated")) or 0)


def _did(kind: str, action: str, event: dict) -> None:
    audit.record(kind, action, _text(event.get("name"), 1000), result="error" if event.get("result") == "error" else "ok",
                 detail=_facts(event), error=_text(event.get("message"), MAX_MESSAGE))


_KINDS = {"export": _saved, "copy": _saved, "error": _wrong, "open": _did, "edit": _did}
#: The errors and operations told (a file saved or copied: any web-…).
_TOLD = {"error": ("web-read", "web-shown", "web-script"), "open": ("web-dashboard",), "edit": ("web-publish", "web-daily")}


def _take(event: Any) -> bool:
    if not isinstance(event, dict):
        return False
    kind, action = event.get("kind"), event.get("action")
    write = _KINDS.get(kind) if isinstance(kind, str) else None
    if write is None or not isinstance(action, str) or len(action) > 60 or not _ACTION.match(action):
        return False
    if kind in _TOLD and action not in _TOLD[kind]:
        return False
    write(kind, action, event)
    return True


def take(body: Any) -> dict:
    """Records what the page says it did: {taken: how many} (one that cannot be read is left out)."""
    events = body.get("events") if isinstance(body, dict) else None
    if not isinstance(events, list):
        raise ValueError("要求は読み込み不可（{events} の JSON で送る）")
    with audit.from_page():
        return {"taken": sum(_take(e) for e in events[:MAX_EVENTS])}


# ---- what MIKAGE could not do for the page (recorded here, where its reason is known) --------------------

#: Not recorded: a 新着画像 without a thumbnail leaves its place empty.
_QUIET = ("/mikage/feed/thumb",)


def broke(path: str, error: BaseException, seconds: Optional[float] = None) -> None:
    """A request of the page (`/mikage/input/…`) that failed: a server's refusal by its words, another failure with its traceback."""
    from .esri import EsriError

    if path in _QUIET:
        return
    said = str(error) or type(error).__name__
    more = str(getattr(error, "detail", "") or "")
    trace = None if isinstance(error, EsriError) else "".join(traceback.format_exception(type(error), error, error.__traceback__))
    audit.error("web-window", path, f"{said}（{more}）" if more and more not in said else said,
                detail=None if seconds is None else {"ms": round(seconds * 1000)}, trace=trace)


def refused(path: str, error: BaseException) -> None:
    """
    A request of the page that a part answered with a reason (InputError, ViewError…): recorded only when a server or a file
    failed behind it (`raise InputError(…) from error`, `from None` too), not when the person is told what to enter again.
    """
    from .esri import EsriError

    behind = error.__cause__ or error.__context__
    for _ in range(8):
        if behind is None:
            return
        if isinstance(behind, (OSError, EsriError)):
            audit.error("web-window", path, str(error))
            return
        behind = behind.__cause__ or behind.__context__
