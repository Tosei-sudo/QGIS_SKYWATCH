"""
「可動部の状態」 (tsudo 2026-12-01; the movable parts of a class's plan, core/obs/parts.py), of the records of a class
over a period:

- いまの一覧: each thing's latest record, its parts' states (and angles) a row, those changed from the thing's record
  before marked;
- 状態の推移: of one part, how many things were in each state per day or week, and how far each state's count of the
  latest day (week) is from 平常 (the 8 before it, core/dashboard.trends);
- 変わった記録: when a thing's part changed (its state, its position by 10% of its rail or more, its angle by
  30° or more, its number).

A thing counts once a step: its latest record in it (a record without a thing counts as itself). A record not saying
the part's state is 記録なし; one of a thing whose own plan has no such part (`own`: an individual's, 2026-12-23) is
neither, unless it says it. 消失・不可 records and those of several things (数量 2 or more) have no parts: not counted.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional, Sequence

from ..dashboard import BASELINE, Trend, add_time, floor_time, trends
from .model import Observation, quantity_of
from .parts import TURN, PartDef, PartValue, change_text, changed, match, plan_at

#: A record not saying the part's state.
UNSAID = "記録なし"
#: The steps a board counts in.
UNITS = {"day": "日", "week": "週"}
#: The most steps drawn (a year of days).
MAX_STEPS = 400


def time_of(o: Observation) -> Optional[float]:
    return o.image_time if o.image_time is not None else o.created_at


def counted(o: Observation) -> bool:
    """Whether a record can say anything of its parts (living, seen there, one thing)."""
    return o.deleted_at is None and o.present and not o.unseen and (quantity_of(o) or 1) < 2 and time_of(o) is not None


def _order(o: Observation) -> tuple:
    return (time_of(o) or 0, o.created_at or 0)


def lacking(o: Observation, defs: Sequence[PartDef], own: Optional[Callable[[Observation], Sequence[PartDef]]]) -> set[str]:
    """The ids of the parts of `defs` a record's thing does not have (`own`: the parts of its plan), by id or name as `match`."""
    if own is None:
        return set()
    has = own(o)
    ids, names = {d.id for d in has}, {d.name for d in has}
    return {d.id for d in defs if d.id not in ids and d.name not in names}


def own_parts(o: Observation, defs: Sequence[PartDef], own: Optional[Callable[[Observation], Sequence[PartDef]]]) -> dict[str, PartDef]:
    """The parts of `defs` as a record's thing has them (its rail's length, its 定位置), by the id in `defs`; as they are there without one."""
    has = own(o) if own is not None else []
    ids, names = {d.id: d for d in has}, {d.name: d for d in has}
    return {d.id: ids.get(d.id) or names.get(d.name) or d for d in defs}


def _thing(o: Observation) -> str:
    return o.object_id or "#" + o.id


@dataclass
class PartChange:
    """A record whose part is not what the thing's record before it said."""
    record: Observation
    part: str
    before: PartValue
    after: PartValue
    #: 「伏せ→起立」, 「角度 前→右 30°」, both 「伏せ→起立・角度 前→右 30°」.
    what: str
    #: The part as the thing has it (own_parts).
    defined: Optional[PartDef] = None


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
    #: 平常との差 by state (記録なし aside): the latest step against the BASELINE before it.
    trends: list = field(default_factory=list)
    #: The changes of the part, the latest first.
    changes: list = field(default_factory=list)
    #: The things (and records without one) counted, and the records read.
    things: int = 0
    records: int = 0

    def color_of(self, state: str) -> Optional[str]:
        """A state's colour; None 記録なし."""
        return None if state == UNSAID else self.part.color_of(state)

    def total(self, i: int) -> int:
        return sum(c[i] for c in self.counts.values())


def _inside(o: Observation, start: Optional[float], end: Optional[float]) -> bool:
    t = time_of(o)
    return (start is None or t >= start) and (end is None or t <= end)


def part_board(records: Iterable[Observation], part: PartDef, unit: str = "day", start: Optional[float] = None,
               end: Optional[float] = None, turn: float = TURN,
               own: Optional[Callable[[Observation], Sequence[PartDef]]] = None) -> PartBoard:
    """
    A part's board over the records of its class (any order); `start`, `end` the period (ms; None: the records'); `own`
    the parts a record's thing has (one without the part is not counted).
    Records before `start` only say what a part was before the first change in the period.
    """
    unit = unit if unit in UNITS else "day"
    board = PartBoard(part, unit)
    seen = sorted((o for o in records if counted(o)), key=_order)
    said: list[tuple[Observation, Optional[PartValue]]] = [(o, match(o.parts, [part]).get(part.id)) for o in seen]
    inside = [(o, v) for o, v in said if _inside(o, start, end) and (v is not None or not lacking(o, [part], own))]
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
        latest[(_thing(o), floor_time(time_of(o), unit))] = (o, v)
    board.things = len({k[0] for k in latest})
    offered = list(part.states)
    met = [v.state for _o, v in latest.values() if v is not None and v.state and v.state not in offered]
    states = offered + list(dict.fromkeys(met))
    unsaid = any(v is None or not v.state for _o, v in latest.values())
    board.states = states + ([UNSAID] if unsaid else [])
    board.counts = {s: [0] * len(starts) for s in board.states}
    index = {t: i for i, t in enumerate(starts)}
    for (_thing_id, step), (_o, v) in latest.items():
        i = index.get(step)
        if i is not None:
            board.counts[v.state if v is not None and v.state else UNSAID][i] += 1
    if part.states:
        rows = [(v.state, time_of(o)) for o, v in latest.values() if v is not None and v.state]
        found = {t.key: t for t in trends(rows, unit, BASELINE, end if end is not None else time_of(inside[-1][0]))[1]}
        board.trends = [found.get(s) or Trend(s, [0] * (BASELINE + 1), 0.0, 1.0, 0.0, False) for s in states]
    board.changes = part_changes(seen, [part], start, turn, own)
    return board


def part_changes(records: Iterable[Observation], defs: Sequence[PartDef], start: Optional[float] = None,
                 turn: float = TURN, own: Optional[Callable[[Observation], Sequence[PartDef]]] = None) -> list[PartChange]:
    """
    Where a thing's part changed from what its record before said (the latest one saying it), in records (any order)
    from `start` on, of the parts `defs`; the latest first. `own`: the parts a record's thing has (what it is said by).
    """
    out = []
    was: dict[tuple[str, str], PartValue] = {}
    for o in sorted((o for o in records if counted(o)), key=_order):
        if not o.object_id:
            continue
        values = match(o.parts, defs)
        for d in defs:
            v = values.get(d.id)
            if v is None:
                continue
            before = was.get((o.object_id, d.id))
            if before is not None and changed(v, before, turn) and (start is None or time_of(o) >= start):
                mine = own_parts(o, [d], own)[d.id]
                out.append(PartChange(o, d.name, before, v, change_text(before, v, turn, mine), mine))
            # What the thing's next record is compared with: what this one says, and what it does not say kept.
            was[(o.object_id, d.id)] = PartValue(v.part_id, v.name, v.state or (before.state if before else ""),
                                                 v.angle if v.angle is not None else (before.angle if before else None),
                                                 v.value if v.value is not None else (before.value if before else None),
                                                 v.pos if v.pos is not None else (before.pos if before else None))
    out.reverse()
    return out


@dataclass
class NowRow:
    """A thing in 「いまの一覧」: its latest record and its parts."""
    thing: str
    name: str
    record: Observation
    #: Its parts as the record says them, by part id.
    values: dict = field(default_factory=dict)
    #: How the parts changed from the thing's record before (「閉→開」), by part id.
    changes: dict = field(default_factory=dict)
    #: The ids of the parts it does not have (its individual's own plan is without them): not 記録なし.
    lacks: set = field(default_factory=set)
    #: The parts as it has them (own_parts), by part id.
    parts: dict = field(default_factory=dict)


def now_table(records: Iterable[Observation], defs: Sequence[PartDef], start: Optional[float] = None,
              end: Optional[float] = None, turn: float = TURN,
              own: Optional[Callable[[Observation], Sequence[PartDef]]] = None) -> list[NowRow]:
    """
    「いまの一覧」: each thing's latest record in the period (`start`, `end`; None: any) and its parts, changed from what
    the thing's records before it said (records before `start` too); by name. `own`: the parts a record's thing has.
    """
    seen = sorted((o for o in records if counted(o) and (end is None or time_of(o) <= end)), key=_order)
    latest: dict[str, Observation] = {}
    for o in seen:
        if start is None or time_of(o) >= start:
            latest[_thing(o)] = o
    changes = {(c.record.id, c.part): c.what for c in part_changes(seen, defs, None, turn, own)}
    out = []
    for thing, o in latest.items():
        values = match(o.parts, defs)
        out.append(NowRow(thing, o.object_name or o.object_id or "（名前なし）", o, values,
                          {d.id: changes[(o.id, d.name)] for d in defs if (o.id, d.name) in changes},
                          lacking(o, defs, own) - set(values), own_parts(o, defs, own)))
    return sorted(out, key=lambda r: (r.name, r.thing))


def classes_with_parts(taxa: Sequence) -> list[list[str]]:
    """
    The classes whose own plan (分類体系) has parts recorded, in its order; one without a plan (nor one above it) when an
    individual of its has.
    """
    out = []
    for t in taxa:
        plan = getattr(t, "plan", None)
        if plan is None and plan_at(taxa, t.path)[0] is None:
            plan = next((m.plan for m in (t.member_info or {}).values() if m.plan is not None and m.plan.recorded()), None)
        if plan is not None and plan.recorded():
            out.append(list(t.path))
    return out
