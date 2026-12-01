"""
「可動部の状態」 (tsudo 2026-12-01 「第二段階と最後まで進んで」; the dashboard of movable parts, core/obs/parts.py):
of one part of a class over a period, how many things were in each state per day or week, how far each state's
count of the latest day (week) is from 平常 (the 8 before it, core/dashboard.trends), which way the parts pointed
(a rose of 16 directions), and when a thing's part changed (its state, or its direction by 30° or more).

A thing counts once a step: its latest record in it (a record without a thing counts as itself). A record not saying
the part's state is 記録なし. 消失・不可 records and those of several things (数量 2 or more) have no parts: not counted.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from ..dashboard import BASELINE, Trend, add_time, floor_time, trends
from .model import Observation, quantity_of
from .parts import PartDef, PartValue, angle_text, match, turned

#: A record not saying the part's state.
UNSAID = "記録なし"
#: The rose's directions (北 first, clockwise).
SECTORS = 16
SECTOR_NAMES = ("北", "北北東", "北東", "東北東", "東", "東南東", "南東", "南南東",
                "南", "南南西", "南西", "西南西", "西", "西北西", "北西", "北北西")
#: The steps a board counts in.
UNITS = {"day": "日", "week": "週"}
#: The most steps drawn (a year of days).
MAX_STEPS = 400
#: How far a part turns (degrees) to be a change.
TURN = 30.0


def time_of(o: Observation) -> Optional[float]:
    return o.image_time if o.image_time is not None else o.created_at


def counted(o: Observation) -> bool:
    """Whether a record can say anything of its parts (living, seen there, one thing)."""
    return o.deleted_at is None and o.present and not o.unseen and (quantity_of(o) or 1) < 2 and time_of(o) is not None


def sector_of(direction: float) -> int:
    """The rose's direction (0 北 … 15 北北西) a direction is in."""
    return int(((direction % 360) + 360 / SECTORS / 2) // (360 / SECTORS)) % SECTORS


@dataclass
class PartChange:
    """A record whose part is not what the thing's record before it said."""
    record: Observation
    before: PartValue
    after: PartValue
    #: 「伏せ→起立」, 「向き 0°→90°」, both 「伏せ→起立・向き 0°→90°」.
    what: str


@dataclass
class PartBoard:
    part: PartDef
    unit: str
    #: Each step's start (ms), the oldest first.
    starts: list = field(default_factory=list)
    #: The states counted: the part's own in order, those met not offered, then 記録なし (when met).
    states: list = field(default_factory=list)
    #: Things a step, by state (as `starts`).
    counts: dict = field(default_factory=dict)
    #: Directions by state: as SECTORS (北 first).
    rose: dict = field(default_factory=dict)
    #: 平常との差 by state (記録なし aside): the latest step against the BASELINE before it.
    trends: list = field(default_factory=list)
    #: The changes, the latest first.
    changes: list = field(default_factory=list)
    #: The things (and records without one) counted, and the records read.
    things: int = 0
    records: int = 0

    def color_of(self, state: str) -> Optional[str]:
        """A state's colour; None 記録なし."""
        return None if state == UNSAID else self.part.color_of(state)

    def total(self, i: int) -> int:
        return sum(c[i] for c in self.counts.values())

    def directions(self) -> int:
        return sum(sum(r) for r in self.rose.values())


def part_board(records: Iterable[Observation], part: PartDef, unit: str = "day", start: Optional[float] = None,
               end: Optional[float] = None, turn: float = TURN) -> PartBoard:
    """
    A part's board over the records of its class (any order); `start`, `end` the period (ms; None: the records').
    Records before `start` only say what a part was before the first change in the period.
    """
    unit = unit if unit in UNITS else "day"
    board = PartBoard(part, unit)
    seen = sorted((o for o in records if counted(o)), key=lambda o: (time_of(o), o.created_at or 0))
    said: list[tuple[Observation, Optional[PartValue]]] = [(o, match(o.parts, [part]).get(part.id)) for o in seen]
    inside = [(o, v) for o, v in said if (start is None or time_of(o) >= start) and (end is None or time_of(o) <= end)]
    board.records = len(inside)
    if not inside:
        return board
    first = floor_time(start if start is not None else time_of(inside[0][0]), unit)
    last = floor_time(end if end is not None else time_of(inside[-1][0]), unit)
    starts = [first]
    while len(starts) < MAX_STEPS and add_time(starts[-1], unit, 1) <= last:
        starts.append(add_time(starts[-1], unit, 1))
    board.starts = starts
    # A thing once a step: its latest record there.
    latest: dict[tuple, tuple[Observation, Optional[PartValue]]] = {}
    for o, v in inside:
        latest[(o.object_id or "#" + o.id, floor_time(time_of(o), unit))] = (o, v)
    board.things = len({k[0] for k in latest})
    offered = list(part.states)
    met = [v.state for _o, v in latest.values() if v is not None and v.state and v.state not in offered]
    states = offered + list(dict.fromkeys(met))
    unsaid = any(v is None or not v.state for _o, v in latest.values())
    board.states = states + ([UNSAID] if unsaid else [])
    board.counts = {s: [0] * len(starts) for s in board.states}
    board.rose = {s: [0] * SECTORS for s in board.states}
    index = {t: i for i, t in enumerate(starts)}
    for (_thing, step), (o, v) in latest.items():
        i = index.get(step)
        if i is None:
            continue
        state = v.state if v is not None and v.state else UNSAID
        board.counts[state][i] += 1
        if v is not None and v.direction is not None:
            board.rose[state][sector_of(v.direction)] += 1
    if part.states:
        rows = [(v.state, time_of(o)) for o, v in latest.values() if v is not None and v.state]
        found = {t.key: t for t in trends(rows, unit, BASELINE, end if end is not None else time_of(inside[-1][0]))[1]}
        board.trends = [found.get(s) or Trend(s, [0] * (BASELINE + 1), 0.0, 1.0, 0.0, False) for s in states]
    board.changes = part_changes(said, start, turn)
    return board


def part_changes(said: Sequence[tuple[Observation, Optional[PartValue]]], start: Optional[float] = None,
                 turn: float = TURN) -> list[PartChange]:
    """
    Where a thing's part changed (its state, or its direction by `turn` or more) from what its record before said
    (the latest one saying it), in records from `start` on; the latest first.
    """
    out = []
    state_was: dict[str, PartValue] = {}
    direction_was: dict[str, PartValue] = {}
    for o, v in sorted(said, key=lambda x: (time_of(x[0]), x[0].created_at or 0)):
        if v is None or not o.object_id:
            continue
        bits, before = [], None
        was = state_was.get(o.object_id)
        if v.state:
            if was is not None and was.state != v.state:
                bits.append(f"{was.state}→{v.state}")
                before = was
            state_was[o.object_id] = v
        was = direction_was.get(o.object_id)
        if v.direction is not None:
            if was is not None and turned(was.direction, v.direction) >= turn:
                bits.append(f"向き {angle_text(was.direction)}→{angle_text(v.direction)}")
                before = before or was
            direction_was[o.object_id] = v
        if bits and (start is None or time_of(o) >= start):
            out.append(PartChange(o, before, v, "・".join(bits)))
    out.reverse()
    return out


def classes_with_parts(taxa: Sequence) -> list[list[str]]:
    """The classes naming movable parts of their own (分類体系), in its order."""
    return [list(t.path) for t in taxa if getattr(t, "parts", None)]
