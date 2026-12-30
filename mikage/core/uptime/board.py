"""
「稼働状況」 of ログ分析 (統合データ分析): the watching PC's files (store.py) as the page shows them (`board`), and
「知らせを止める」 (`mute`・`unmute`: `mute.json` in the same folder, which the next run of the watching PC reads). The page
looks at nothing itself: it shows what the last run found.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Mapping, Optional

from ..job_runs import write_json
from ..time_display import JST
from ..util import clock_text
from .keys import UptimeSettings
from .states import DAY, GROUPS, HOUR, MINUTE, new_id
from .store import MUTE, State, day_lines, read_mute, read_state
from .things import MISSED, in_time

#: The band of a 対象, and 最近の出来事.
BAND, RECENT = DAY, 7 * DAY
#: The last run is old after this at least (then after MISSED of its intervals): the watching PC, or its task, has stopped.
OLD = 15 * MINUTE
#: How long the shared folder is waited for (s).
WAIT = 15
#: 「知らせを止める」 for how long: the page's choices.
SPANS = {"1h": HOUR, "4h": 4 * HOUR, "today": 0}
MOST_TITLE = 60

Band = list[tuple[int, int, str]]


class BoardError(ValueError):
    """What cannot be shown or done now, as the page says it."""


def bands(lines: Iterable[Mapping[str, Any]], since: int, now: int, every: float) -> dict[str, Band]:
    """
    対象 → its states from `since` to `now`, of the runs' lines: [(from, to, level)]. A run stands for `every` (ms) at the
    most after it when no other follows: what is missing between is time nobody looked.
    """
    out: dict[str, Band] = {}
    held: dict[str, str] = {}
    room = max(OLD, MISSED * every)

    def add(start: float, end: float) -> None:
        start, end = max(start, since), min(end, now)
        if end <= start:
            return
        for key, level in held.items():
            band = out.setdefault(key, [])
            if band and band[-1][1] == start and band[-1][2] == level:
                band[-1] = (band[-1][0], int(end), level)
            else:
                band.append((int(start), int(end), level))

    before: Optional[float] = None
    for line in lines:
        at = line["at"]
        if at > now or (before is not None and at < before):
            continue
        if before is not None:
            add(before, at if at - before <= room else before + every)
        if isinstance(line.get("all"), dict):
            held = {k: str(v) for k, v in line["all"].items()}
        for key, level in (line.get("to") or {}).items():
            if level:
                held[key] = str(level)
            else:
                held.pop(key, None)
        before = at
    if before is not None:
        add(before, now if now - before <= room else before + every)
    return out


def _in_folder(settings: UptimeSettings, work: Callable[[str], Any], doing: str = "接続不可", hint: str = "") -> Any:
    """What is done in the shared folder; a BoardError with why it cannot be."""
    def whole() -> Any:
        os.listdir(settings.folder)  # (says why when it cannot be reached; it is never made here)
        return work(settings.folder)

    try:
        return in_time(whole, WAIT)
    except (OSError, TimeoutError) as error:
        why = getattr(error, "strerror", None) or str(error) or type(error).__name__
        raise BoardError(f"結果の共有フォルダに{doing}（{settings.folder}: {why}）{hint}") from None


def _read(folder: str, now: int) -> tuple[Optional[State], list[dict[str, Any]], Optional[dict[str, Any]]]:
    return read_state(folder), list(day_lines(folder, now - BAND, now)), read_mute(folder, now)


def board(settings: UptimeSettings, now: int) -> dict[str, Any]:
    """What the page shows: the states with their bands, the 出来事 of RECENT (the newest first), 「知らせを止める」."""
    state, lines, muted = _in_folder(settings, lambda folder: _read(folder, now))
    out: dict[str, Any] = {"now": now, "folder": settings.folder, "summaryAt": clock_text(settings.summary_at), "mute": _shown_mute(muted),
                           "at": None, "pc": "", "minutes": None, "old": False, "mail": False, "groups": [], "incidents": []}
    if state is None:
        return out
    every = float(state.more.get("minutes") or 5) * MINUTE
    drawn = bands(lines, now - BAND, now, every)
    items = [{**{k: i.get(k) for k in ("id", "name", "place", "level", "since", "value", "waiting", "title", "why", "affects", "hints", "log")},
              "group": i["group"], "band": drawn.get(i["id"], [])} for i in state.items.values()]
    return {**out, "at": state.at, "pc": state.pc, "minutes": state.more.get("minutes"), "old": now - state.at > max(OLD, MISSED * every),
            "mail": bool(state.more.get("mail")),
            "groups": [{"key": k, "label": label, "items": [i for i in items if i["group"] == k]} for k, label in GROUPS.items()],
            "incidents": _recent(state.incidents, now)}


def _recent(incidents: Iterable[Mapping[str, Any]], now: int) -> list[dict[str, Any]]:
    shown = [i for i in incidents if i.get("to") is None or i["to"] >= now - RECENT]
    keys = ("id", "level", "from", "to", "until", "title", "why", "affects", "hints", "targets", "mail", "ticket", "quiet", "gone", "by")
    return sorted(({k: i.get(k) for k in keys} for i in shown), key=lambda i: (i["to"] is not None, -i["from"]))


def _shown_mute(muted: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    return {k: muted.get(k) for k in ("id", "from", "until", "by", "title")} if muted else None


def _end_of_day(now: int) -> int:
    day = datetime.fromtimestamp(now / 1000, JST).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((day + timedelta(days=1)).timestamp() * 1000)


def _write(settings: UptimeSettings, value: Mapping[str, Any]) -> None:
    _in_folder(settings, lambda folder: write_json(os.path.join(folder, MUTE), value), "書き込み不可", "。開発者グループに書き込みの権限が必要")


def mute(settings: UptimeSettings, user: str, span: str, title: str, now: int) -> None:
    """「知らせを止める」 for a while (`span`: SPANS): nobody is told of what stops; the looks and their record go on."""
    if span not in SPANS:
        raise BoardError("知らせを止める長さを選択")
    # (Held on: the same 作業, with a new end.)
    held = _in_folder(settings, lambda folder: read_mute(folder, now)) or {"id": new_id(now), "from": now}
    _write(settings, {"id": held["id"], "from": held["from"], "set": now, "until": now + SPANS[span] if SPANS[span] else _end_of_day(now),
                      "by": user, "title": title.strip()[:MOST_TITLE] or str(held.get("title") or "")})


def unmute(settings: UptimeSettings, now: int) -> None:
    """「知らせを再開」: the 作業 ends now."""
    held = _in_folder(settings, lambda folder: read_mute(folder, now))
    if held:
        _write(settings, {**held, "until": now})


__all__ = ["BoardError", "MOST_TITLE", "SPANS", "bands", "board", "mute", "unmute"]
