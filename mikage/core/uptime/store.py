"""
稼働の確認's files (no Esri table: they are to be read while ArcGIS is down):

- `status.json`: the state of every 対象 after the last run, which PC looked, when.
- `incidents.json`: the 出来事 of `keepDays`.
- `days/20261230.jsonl`: a line a run, with the states that changed (all of them in a day's first line).
- `runs/`: the scheduled tools' own (core/job_runs.py). `mute.json`: 「知らせを止める」, written by the page.

The watching PC keeps its own copy of the first three (`own`) and puts them in the shared folder after: the watching goes
on while the shared folder cannot be reached, and it is made whole when it can. Another PC that takes over reads the
shared one.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from typing import Any, Iterator, Mapping, Optional

from ..job_runs import read_json, write_json, write_whole
from ..time_display import JST
from .states import DAY, MINUTE

STATUS, INCIDENTS, DAYS, MUTE = "status.json", "incidents.json", "days", "mute.json"
FORMAT = 1
#: Another PC's results newer than this: it is the one watching.
OTHER = 15 * MINUTE
#: The longest a 「知らせを止める」 can hold (a clock wrong, a file left).
LONGEST_MUTE = 2 * DAY
_DAY_FILE = re.compile(r"^(\d{8})\.jsonl$")


@dataclass
class State:
    """What a run starts from and leaves."""
    at: int = 0
    pc: str = ""
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    incidents: list[dict[str, Any]] = field(default_factory=list)
    #: The rest of status.json: `dailyDay`, `summaryDay`, `minutes`, `notes`…
    more: dict[str, Any] = field(default_factory=dict)


def day_name(ms: float) -> str:
    return f"{datetime.fromtimestamp(ms / 1000, JST):%Y%m%d}"


def read_state(folder: str) -> Optional[State]:
    """The files of a folder; None when there is no status in it."""
    status = read_json(os.path.join(folder, STATUS))
    if status is None or not isinstance(status.get("items"), list):
        return None
    kept = read_json(os.path.join(folder, INCIDENTS)) or {}
    return State(int(status.get("at") or 0), str(status.get("pc") or ""), {i["id"]: i for i in status["items"] if isinstance(i, dict) and i.get("id")},
                 [i for i in kept.get("incidents") or [] if isinstance(i, dict) and i.get("id")],
                 {k: v for k, v in status.items() if k not in ("format", "at", "pc", "items")})


class Store:
    """The files of the watching PC (`own`: its folder) and of the shared folder (`shared`: "" while it cannot be reached)."""

    def __init__(self, own: str, shared: str, pc: str):
        self.own, self.shared, self.pc = own, shared, pc

    def load(self) -> tuple[State, str]:
        """The newest state there is, and the name of the other PC that made it ("" when this one did)."""
        mine, theirs = read_state(self.own), read_state(self.shared) if self.shared else None
        if theirs is not None and theirs.at > (mine.at if mine is not None else 0):
            return theirs, theirs.pc if theirs.pc != self.pc else ""
        return mine or State(), ""

    def take_over(self) -> None:
        """The days of the PC that watched before, not to be written over by this one's."""
        for name in day_files(self.shared):
            try:
                os.makedirs(os.path.join(self.own, DAYS), exist_ok=True)
                shutil.copyfile(os.path.join(self.shared, DAYS, name), os.path.join(self.own, DAYS, name))
            except OSError:
                continue

    def add_line(self, state: State, changed: Mapping[str, str]) -> None:
        """The day's line of a run (`changed`: 対象 → its state now, "" when it is no longer looked at)."""
        path = os.path.join(self.own, DAYS, f"{day_name(state.at)}.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        first = not os.path.exists(path)
        line = {"at": state.at, "all" if first else "to": {k: i["level"] for k, i in state.items.items()} if first else dict(changed)}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")

    def save(self, state: State) -> None:
        """The state in this PC's own folder."""
        write_json(os.path.join(self.own, STATUS), {**state.more, "format": FORMAT, "at": state.at, "pc": state.pc, "items": list(state.items.values())})
        write_json(os.path.join(self.own, INCIDENTS), {"format": FORMAT, "incidents": state.incidents})

    def share(self, now: int, keep_days: float) -> None:
        """This PC's files put in the shared folder (OSError when it cannot be written), the days older than `keep_days` forgotten in both."""
        self._forget(self.own, now, keep_days)
        for name in day_files(self.own):
            mine, theirs = os.path.join(self.own, DAYS, name), os.path.join(self.shared, DAYS, name)
            # (A day's file only grows.)
            if not os.path.exists(theirs) or os.path.getsize(theirs) != os.path.getsize(mine):
                write_whole(theirs, partial(shutil.copyfile, mine))
        for name in (INCIDENTS, STATUS):
            write_whole(os.path.join(self.shared, name), partial(shutil.copyfile, os.path.join(self.own, name)))
        self._forget(self.shared, now, keep_days)

    @staticmethod
    def _forget(folder: str, now: int, keep_days: float) -> None:
        oldest = day_name(now - keep_days * DAY)
        for name in day_files(folder):
            if name[:8] < oldest:
                try:
                    os.remove(os.path.join(folder, DAYS, name))
                except OSError:
                    pass


def day_files(folder: str) -> list[str]:
    try:
        return sorted(n for n in os.listdir(os.path.join(folder, DAYS)) if _DAY_FILE.match(n))
    except OSError:
        return []


def day_lines(folder: str, since: float, until: float) -> Iterator[dict[str, Any]]:
    """The runs' lines of the days from `since` to `until` (ms), oldest first."""
    day, last = datetime.fromtimestamp(since / 1000, JST).date(), datetime.fromtimestamp(until / 1000, JST).date()
    while day <= last:
        try:
            with open(os.path.join(folder, DAYS, f"{day:%Y%m%d}.jsonl"), encoding="utf-8") as f:
                for text in f:
                    try:
                        line = json.loads(text)
                    except ValueError:  # (cut short: the PC was turned off as it wrote)
                        continue
                    if isinstance(line, dict) and isinstance(line.get("at"), (int, float)):
                        yield line
        except OSError:
            pass
        day += timedelta(days=1)


def read_mute(folder: str, now: int) -> Optional[dict[str, Any]]:
    """「知らせを止める」 that holds now (`id`, `from`, `set`: when it was last pressed, `until`, `by`, `title`); None when none does."""
    mute = read_json(os.path.join(folder, MUTE))
    if mute is None or not isinstance(mute.get("from"), (int, float)) or not isinstance(mute.get("until"), (int, float)):
        return None
    pressed = mute["set"] if isinstance(mute.get("set"), (int, float)) else mute["from"]
    return mute if mute["from"] <= now + MINUTE and now < min(mute["until"], pressed + LONGEST_MUTE) else None


__all__ = ["DAYS", "INCIDENTS", "MUTE", "OTHER", "STATUS", "State", "Store", "day_files", "day_lines", "day_name", "read_mute", "read_state"]
