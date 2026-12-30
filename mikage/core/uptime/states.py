"""
稼働の確認's states: what was looked at once (`Seen`) made into the state of each 対象 (`settle`), and the changes into 出来事
(`follow`). Plain values in and out (they are kept as JSON, core/uptime/store.py), no clock and no server here.

- 停止 is taken only after `needs` looks in a row that failed, and let go of after as many that did not: one request lost on
  the way tells nobody anything.
- 出来事 of 停止 are made by place (a server's host, a PC): what stops together is one, and what stops there within JOIN of it
  joins it. A server's own stop has its services' in it.
- 注意 is an 出来事 of its own 対象. Neither its mail nor its ticket is made (the morning's summary has it).
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional, Sequence

from ..time_display import JST

STOP, NOTE, OK, NONE = "stop", "note", "ok", "none"
#: An 出来事 of planned work (「知らせを止める」), beside STOP and NOTE.
WORK = "work"
WORDS = {STOP: "停止", NOTE: "注意", OK: "正常", NONE: "判定なし", WORK: "作業"}
GROUPS = {"arcgis": "ArcGIS", "images": "画像の取り込み", "jobs": "定期処理", "orbit": "軌道・予報"}
MINUTE = 60_000
HOUR = 60 * MINUTE
DAY = 24 * HOUR
#: What stops at the same place within this of an 出来事 is the same one (its mail has gone: no second).
JOIN = 15 * MINUTE

Item = dict[str, Any]
Incident = dict[str, Any]


@dataclass(frozen=True)
class Seen:
    """One 対象 looked at once."""
    id: str
    group: str
    name: str
    level: str
    #: 今の値, as the list shows it.
    value: str
    #: The host or PC it is on: what stops there together is one 出来事.
    place: str = ""
    #: An 出来事's text (「定期照合が動いていない」), and what the pane says: 分かったこと・影響・確かめること.
    title: str = ""
    why: str = ""
    affects: str = ""
    hints: str = ""
    #: The looks in a row 停止 or 注意 is taken after.
    needs: int = 1
    #: Looked at once a day: kept as it was by the other runs.
    daily: bool = False
    #: The others at its place stop with it (a server): its title is the 出来事's.
    head: bool = False
    #: The last line of its log (定期処理).
    log: str = ""
    #: Numbers kept from one run to the next.
    extra: Mapping[str, Any] = field(default_factory=dict)


def settle(before: Optional[Item], seen: Seen, now: int) -> Item:
    """The state of a 対象 after one more look."""
    was = before or {}
    held = was.get("level") or NONE
    bad, poor = seen.level == STOP, seen.level in (STOP, NOTE)
    counts = {"bad": was.get("bad", 0) + 1 if bad else 0, "poor": was.get("poor", 0) + 1 if poor else 0,
              "good": 0 if bad else was.get("good", 0) + 1}
    first_bad = (was.get("firstBad") or now) if bad else None
    first_poor = (was.get("firstPoor") or now) if poor else None
    back = was.get("back") or 1
    level, waiting = held, ""
    if bad:
        if counts["bad"] >= seen.needs:
            level = STOP
        elif held != STOP:
            waiting = f"{counts['bad']} 回目の失敗。{seen.needs} 回続くと停止"
    elif held == STOP and counts["good"] < back:
        waiting = f"戻って {counts['good']} 回目の確認。{back} 回続くと正常"
    elif seen.level == NOTE:
        level = NOTE if counts["poor"] >= seen.needs or held == NOTE else OK
    else:
        level = seen.level
    if level == held:
        since = was.get("since") or now
    else:
        since = first_bad if level == STOP else first_poor if level == NOTE else now
    # What the pane says of a 停止 is the stop's until it is over, not the look that found it back.
    said = {k: getattr(seen, k) for k in ("title", "why", "affects", "hints")}
    if level == STOP and not bad:
        said = {k: was.get(k, "") for k in said}
    return {"id": seen.id, "group": seen.group, "name": seen.name, "place": seen.place, "level": level, "since": since, "value": seen.value,
            "waiting": waiting, **said, "head": seen.head, "log": seen.log, "daily": seen.daily, "at": now, "back": seen.needs if bad else back,
            **counts, "firstBad": first_bad, "firstPoor": first_poor, "extra": dict(seen.extra)}


def new_id(now: int) -> str:
    """`INC-20261230-085500-1a2b` (the moment in JST and a few random letters)."""
    return f"INC-{datetime.fromtimestamp(now / 1000, JST):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def _incident(level: str, items: Sequence[Item], now: int) -> Incident:
    return {"id": new_id(now), "level": level, "from": min(i["since"] for i in items), "to": None, "place": items[0]["place"],
            "mail": {"stop": None, "back": None}, "ticket": "", "quiet": False, **_said(items)}


def _said(items: Sequence[Item]) -> dict[str, Any]:
    """An 出来事's words from its 対象: the server's own, when it is one of them."""
    first = next((i for i in items if i.get("head")), items[0])
    more = f"（ほか {len(items) - 1} 件）" if len(items) > 1 else ""
    affects = list(dict.fromkeys(i["affects"] for i in [first, *items] if i.get("affects")))
    return {"title": f"{first['title'] or first['name']}{more}", "why": first["why"], "affects": "\n".join(affects), "hints": first["hints"],
            "targets": [{"id": i["id"], "name": i["name"]} for i in items]}


def ongoing(incidents: Iterable[Incident], level: str) -> list[Incident]:
    return [i for i in incidents if i["level"] == level and i["to"] is None]


def follow(incidents: Sequence[Incident], items: Mapping[str, Item], now: int, muted: bool = False) -> list[Incident]:
    """
    The 出来事 after a run, the newest last: those whose 対象 are all back ended, the new ones added. `muted`
    （「知らせを止める」）: one that ends now is told to nobody (`quiet`), nor is one whose 対象 is no longer looked at.
    """
    out = [dict(i) for i in incidents]
    told: set[str] = set()
    for i in out:
        if i["to"] is not None or i["level"] == WORK:
            continue
        ids = [t["id"] for t in i["targets"]]
        there = [items[t] for t in ids if t in items]
        if any(t["level"] == i["level"] for t in there):
            told.update(ids)
            continue
        i.update(to=now, gone=not there, quiet=bool(i["quiet"] or muted or not there))
    for item in items.values():
        if item["level"] == NOTE and item["id"] not in told:
            out.append(_incident(NOTE, [item], now))
    by_place: dict[str, list[Item]] = {}
    for item in items.values():
        if item["level"] == STOP and item["id"] not in told:
            by_place.setdefault(item["place"] or item["id"], []).append(item)
    for place, stopped in by_place.items():
        same = next((i for i in ongoing(out, STOP) if i["place"] == place and now - i["from"] <= JOIN), None)
        if same is None:
            out.append(_incident(STOP, stopped, now))
        else:
            known = [items[t["id"]] for t in same["targets"] if t["id"] in items]
            same.update(_said([*known, *stopped]))
    return out


def work(incidents: Sequence[Incident], mute: Optional[Mapping[str, Any]], now: int) -> list[Incident]:
    """The 出来事 with that of 「知らせを止める」 (`mute`: the one that holds now): added when it starts, ended when it is over."""
    out = [dict(i) for i in incidents]
    held = str(mute.get("id") or "") if mute else ""
    for i in ongoing(out, WORK):
        if mute and i["id"] == held:
            i.update(until=int(mute["until"]), title=str(mute.get("title") or i["title"]))
        else:
            i["to"] = min(now, int(i.get("until") or now))
    if mute and held and all(i["id"] != held for i in out):
        out.append({"id": held, "level": WORK, "from": int(mute["from"]), "to": None, "until": int(mute["until"]), "place": "", "targets": [],
                    "title": str(mute.get("title") or "知らせを止めて作業"), "why": "", "affects": "", "hints": "", "by": str(mute.get("by") or ""),
                    "mail": {"stop": None, "back": None}, "ticket": "", "quiet": True})
    return out


def forget(incidents: Sequence[Incident], now: int, keep_days: float) -> list[Incident]:
    """Those that go on, and those over within `keep_days`."""
    return [i for i in incidents if i["to"] is None or now - i["to"] <= keep_days * DAY]


def of(name: str) -> str:
    """「ArcGIS Server の」「観測記録の」: a space after a name that ends in Latin letters."""
    return f"{name} の" if name[-1:].isascii() and name[-1:].isalnum() else f"{name}の"


def lasted(ms: float) -> str:
    """「1 時間 30 分」."""
    minutes = max(0, round(ms / MINUTE))
    days, rest = divmod(minutes, 24 * 60)
    hours, rest = divmod(rest, 60)
    if days:
        return f"{days} 日" + (f" {hours} 時間" if hours else "")
    if hours:
        return f"{hours} 時間" + (f" {rest} 分" if rest else "")
    return f"{rest} 分"


def ago(ms: float) -> str:
    return f"{lasted(ms)}前" if ms >= MINUTE else "たった今"


__all__ = ["DAY", "GROUPS", "HOUR", "Incident", "Item", "JOIN", "MINUTE", "NONE", "NOTE", "OK", "STOP", "Seen", "WORDS", "WORK", "ago", "follow",
           "forget", "lasted", "new_id", "of", "ongoing", "settle", "work"]
