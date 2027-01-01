"""
撮像計画の最適化 (tsudo, 2027-01-01: 「全体として並び順関係なく最適化するとしたら」→「A で始める」): the day's plan
made better than what one pass in order of priority finds (daily.allocate).

「計算」 puts the requests in one after another and never moves one again. Here some shots of the plan are taken out,
the requests are put in again by the same rules (Allocation.put: the satellites' intervals and days, the systems'
limits, the quotas, the use time, the clouds), and the plan is kept when it is no worse (`score`), put back otherwise;
STEPS times. It stops by the steps, not the time, and throws its own dice (Dice), so the same day gives the same plan
on every machine.

What makes a plan better (`score`; each looked at only when those before it are equal):

1. more requests of the high priorities (by the hundreds of the priority before the weather, one after another; an
   area too big for one shot counts by the share of it taken),
2. more requests near their deadline or found 未撮像 before,
3. for a day written out before, more requests on the satellite and at the time they were written with,
4. more of the times past those a request needs,
5. less cloudy passes (by tenths),
6. fewer scenes, fewer shots.

A plan found is remembered as plain data (`Kept`: which satellite, when, which requests) and put back at each fitting
(`arranged`): so a change by hand after it keeps the plan and moves only what is in the way of the request changed
(the shots of the plan in order of priority as they still fit, then the requests left over; the shots in the way of a
request taken by hand make room for it). What the limits are for a system fitted by counting stays as 「計算」 found it.

Requests taken by hand are never left out, those left out by hand never put in, and those handed out already
(Candidate.fixed) never moved.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Callable, Optional, Sequence

from ..plan.api import Opportunity, R, SatelliteSpec, platform_key, satellite_label, track_rate
from .covered import GOAL
from .daily import BUSY, HELD, OVER, SAME_PASS, TAKEN, Allocation, Candidate, cloud_near, occurrence_key, room_fits, team_of, tenth
from .passes import Passes
from .quota import QUOTA, TEAM_QUOTA, QuotaBook
from .route import system_of_satellite
from .shots import Placement, Shot
from .systems import ExportSystem
from .use_time import USE_DAY, USE_PASS, UseBook

#: How many times shots are taken out and put in again.
STEPS = 1500
#: The dice's seed: any number, always the same.
SEED = 20270101
#: How far around a pass (ms) the shots in its way are looked for, past the satellite's interval.
AROUND = 20000.0
#: The shots that may share a pass's use time (ms).
SAME_USE = 25 * 60000.0
#: How far apart (ms) two times of a request are for it to have moved.
MOVED = 60000.0


class Dice:
    """Chance, the same on every machine and Python (splitmix32)."""

    def __init__(self, seed: int = SEED) -> None:
        self.state = seed & 0xFFFFFFFF

    def roll(self) -> float:
        """A number from 0 up to (not with) 1."""
        self.state = (self.state + 0x9E3779B9) & 0xFFFFFFFF
        z = self.state
        z = ((z ^ (z >> 16)) * 0x85EBCA6B) & 0xFFFFFFFF
        z = ((z ^ (z >> 13)) * 0xC2B2AE35) & 0xFFFFFFFF
        return (z ^ (z >> 16)) / 4294967296.0

    def below(self, n: int) -> int:
        return min(n - 1, int(self.roll() * n))

    def pick(self, items: Sequence) -> Any:
        return items[self.below(len(items))]

    def some(self, items: Sequence, n: int) -> list:
        """`n` of the items, each once (all when there are fewer)."""
        rest = list(items)
        return [rest.pop(self.below(len(rest))) for _ in range(min(n, len(rest)))]


# --- A plan remembered ----------------------------------------------------------------------------


@dataclass
class Kept:
    """
    A plan as plain data (it goes to the page and back: 日次の計算の Web ツール). `shots`: {"s": satellite, "t": its
    frame's moment, "m": the requests' keys, the first being the one whose row carries it}, with "q" (shift, squint,
    offNadir, incidence) looking forward or back, "w" and "l" (across, along) for a shot of an area too big for one,
    and without "t" for a request fitted by counting.
    """
    shots: list = field(default_factory=list)
    #: The plan it was when found (`outcome`): to tell whether the hand changed it since.
    outcome: str = ""
    #: Whether all the steps were done (false: stopped by hand).
    whole: bool = True
    #: How many requests the plan before had, and has now.
    before: int = 0
    after: int = 0
    #: The keys of the requests it put in, left out, and moved to another satellite or time.
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    moved: list = field(default_factory=list)

    def data(self) -> dict:
        return {"shots": self.shots, "outcome": self.outcome, "whole": self.whole, "before": self.before, "after": self.after,
                "added": self.added, "removed": self.removed, "moved": self.moved}

    @classmethod
    def of(cls, data: Any) -> Optional["Kept"]:
        """A plan from its data (from the page: what is not one is left out); None for none."""
        if not isinstance(data, dict) or not isinstance(data.get("shots"), list):
            return None

        def keys(name: str) -> list:
            found = data.get(name)
            return [k for k in found if isinstance(k, str)] if isinstance(found, list) else []

        def count(name: str) -> int:
            found = data.get(name)
            return found if isinstance(found, int) else 0

        return cls([r for r in (_row(x) for x in data["shots"]) if r is not None], str(data.get("outcome") or ""), data.get("whole") is not False,
                   count("before"), count("after"), keys("added"), keys("removed"), keys("moved"))


def _numbers(value: Any, n: int) -> Optional[list]:
    good = isinstance(value, (list, tuple)) and len(value) == n and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
    return [float(v) for v in value] if good else None


def _row(x: Any) -> Optional[dict]:
    """A shot of a plan from its data; None when it is not one."""
    if not isinstance(x, dict) or not isinstance(x.get("s"), str) or not isinstance(x.get("m"), list):
        return None
    out: dict = {"s": x["s"], "m": [k for k in x["m"] if isinstance(k, str)]}
    if "t" in x:
        at = _numbers([x["t"]], 1)
        if at is None:
            return None
        out["t"] = at[0]
    for name, n in (("q", 4), ("w", 2), ("l", 2)):
        if name in x:
            found = _numbers(x[name], n)
            if found is None:
                return None
            out[name] = found
    return out if out["m"] and ("w" in out) == ("l" in out) else None


def _sat_key(sat: SatelliteSpec) -> str:
    return "|".join((sat.name, sat.sensor or "", sat.mode or ""))


def _own_key(c: Candidate) -> str:
    """The key of the time a candidate is (or is a shot of): without the shot."""
    return occurrence_key(c.request.id, c.occurrence)


def main_of(c: Candidate) -> Candidate:
    return c.main if c.main is not None else c


def places(cands: Sequence[Candidate]) -> dict:
    """key → (satellite, moment) of the requests taken (the first shot's, for an area shared out)."""
    out: dict = {}
    for c in cands:
        if c.main is None and c.result == TAKEN:
            out[_own_key(c)] = (satellite_label(c.satellite) if c.satellite else "", c.planned)
    return out


def outcome_of(cands: Sequence[Candidate]) -> str:
    """A plan in a few letters: its requests with their priority, and where and when each is taken (not why)."""
    rows = [[c.key, c.base, c.result == TAKEN, satellite_label(c.satellite) if c.result == TAKEN and c.satellite else "",
             round(c.planned) if c.result == TAKEN and c.planned is not None else 0] for c in cands]
    text = json.dumps(sorted(rows), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# --- The day's plan, taken apart and put together again -----------------------------------------------


def _clash(s: Shot, o: Opportunity, sat: SatelliteSpec) -> bool:
    """Whether a shot leaves its satellite no time for a request on a pass."""
    gap = sat.minInterval * 60000 + o.frames * sat.length / R / track_rate(o.orbitRadius) * 500
    return s.start - gap < o.time < s.end + gap


def _shot_row(s: Shot, sat: SatelliteSpec) -> dict:
    row: dict = {"s": _sat_key(sat), "t": s.time, "m": [_own_key(main_of(m)) for m in s.members]}
    if s.squinted is not None:
        row["q"] = [s.shift, s.squint, s.squinted["offNadir"], s.squinted["incidence"]]
    if s.gain is not None:
        row["w"], row["l"] = list(s.window), list(s.along)
    return row


def rows_of(cands: Sequence[Candidate], sats: Sequence[SatelliteSpec]) -> list:
    """A plan as Kept.shots, from its candidates."""
    out: dict = {}
    for c in cands:
        if c.result == TAKEN and c.fixed is None and c.satellite is not None:
            for s in c.shots:
                out.setdefault(id(s), _shot_row(s, sats[s.sat]))
            if not c.shots:
                out[id(c)] = {"s": _sat_key(c.satellite), "m": [_own_key(c)]}
    return list(out.values())


class Arrangement(Allocation):
    """A day's fitting whose shots can be taken out and put back (`arrange` a plan kept, `improve` it)."""

    def __init__(self, cands: Sequence[Candidate], systems: Sequence[ExportSystem], sats: Sequence[SatelliteSpec], passes: Optional[Passes],
                 day: Optional[date], quotas: Optional[QuotaBook], uses: Optional[UseBook]) -> None:
        self._touched: Optional[dict] = None
        super().__init__(cands, systems, sats, passes, day, quotas, uses)
        self.by_key = {_own_key(c): c for c in self.out}
        self.place = {id(c): i for i, c in enumerate(self.out)}
        self.sat_of: dict = {}
        for i, sat in enumerate(self.sats):
            self.sat_of.setdefault(_sat_key(sat), i)
        self.system_at = [system_of_satellite(s, self.systems) for s in self.sats]

    def clear(self, c: Candidate) -> None:
        if self._touched is not None and id(c) not in self._touched:
            self._touched[id(c)] = (c, dict(c.__dict__))
        super().clear(c)

    # --- A plan kept, put back --------------------------------------------------------------------

    def keep(self) -> list:
        """The plan as it is, as Kept.shots."""
        return [_shot_row(s, self.sats[s.sat]) for s in (self.book.shots if self.book is not None else ())] + [
            {"s": _sat_key(c.satellite), "m": [_own_key(c)]} for c in self.out
            if c.result == TAKEN and not c.shots and c.satellite is not None and not self.fixed(c)]

    def arrange(self, shots: Sequence[dict]) -> None:
        """
        The day with a plan kept: those handed out already, the plan's shots with a request taken by hand, the plan's
        other shots in order of priority as they fit, then the requests left over. Shots in the way of a request
        taken by hand that finds no room this way make room for it (`_make_room`).
        """
        for c in self.out:
            if self.fixed(c):
                self.put(c)
        groups = self._groups(shots)
        for by_hand in (True, False):
            for members, rows in groups:
                if any(c.manual == TAKEN for c in members) == by_hand:
                    self._seat(members, rows)
        for c in self.out:
            if c.result == TAKEN and c.gain is not None and not c.parts and not self.fixed(c):
                self.share(c)
                self.explode(c)
        for c in self.out:
            if c.result != TAKEN and not self.fixed(c):
                self.put(c, False)
        for c in self.out:
            if c.manual == TAKEN and c.result != TAKEN and not self.fixed(c):
                self._make_room(c)

    def _make_room(self, c: Candidate) -> None:
        """
        Puts a request taken by hand in, taking out the shots in its way on one of its passes and putting their requests
        in again: the pass that leaves the best plan. Past the limits, with a warning as in 「計算」, when none does.
        """
        ways = self._ways(c)
        passes = len(ways)
        best = None
        for n, way in enumerate(ways):
            mark = self._mark()
            pool = self.remove(way)
            self.put(c, False)
            full = c.result != TAKEN and c.reason in (OVER, QUOTA, TEAM_QUOTA, USE_DAY, USE_PASS)
            if c.result == TAKEN:
                for other in sorted(pool, key=lambda x: self.place[id(x)]):
                    self.put(other, False)
                good = score(self, Wishes(), {})
                if best is None or good > best[0]:
                    best = good, way
            self._back(mark)
            if full and n < passes:
                # Its system's day (or a quota) is full: the last in order of priority goes too.
                ways += [[*way, s] for s in self._last_of(c, way)]
        self._touched = None
        pool = self.remove(best[1]) if best is not None else []
        self.put(c, False if best is not None else None)
        for other in sorted(pool, key=lambda x: self.place[id(x)]):
            self.put(other, False)

    def _movable(self, s: Shot) -> bool:
        """Whether a shot can make room: none of its requests taken by hand, or handed out already."""
        return not any(main_of(m).manual == TAKEN or self.fixed(main_of(m)) for m in s.members)

    def _ways(self, c: Candidate) -> list:
        """For each pass a candidate may go on, the shots in its way there (those that can all make room)."""
        out = []
        for i, system in enumerate(self.system_at):
            sat = self.sats[i]
            if system is None or not self.orbits(system, sat) or not any(s is sat for s in c.able.get(system.system, ())):
                continue
            mine = self.book.of_platform(i)
            for o in self.passes_of(c, sat):
                way = [s for s in mine if _clash(s, o, sat)]
                if not way and self.book.day_full(i):
                    way = sorted((s for s in mine if self._movable(s)), key=self._least)[-1:]
                if all(self._movable(s) for s in way):
                    out.append(way)
        return out

    def _least(self, s: Shot) -> int:
        """The place in the order of the first request of a shot."""
        return min(self.place.get(id(main_of(m)), 0) for m in s.members)

    def _last_of(self, c: Candidate, way: list) -> list:
        """The shot of each system a candidate may go to that is last in order of priority (but those in `way`)."""
        out = []
        for name in c.able:
            own = [s for s in self.book.shots if self.system_at[s.sat].system == name and self._movable(s) and not any(s is w for w in way)]
            out += sorted(own, key=self._least)[-1:]
        return out

    def _groups(self, shots: Sequence[dict]) -> list:
        """(requests, shots) of a plan kept that go in together: one shot, or those of an area; the first in order of priority first."""
        out: list = []
        areas: dict = {}
        for row in shots:
            members = [c for c in (self.by_key.get(k) for k in row["m"]) if c is not None and self._free(c)]
            if not members:
                continue
            if "w" in row:
                own = areas.get(id(members[0]))
                if own is not None:
                    own.append(row)
                    continue
                areas[id(members[0])] = rows = [row]
                out.append((members[:1], rows))
            else:
                out.append((members, [row]))
        return sorted(out, key=lambda g: min(self.place[id(c)] for c in g[0]))

    def _free(self, c: Candidate) -> bool:
        """Whether a candidate may be put in: not left out (by hand, or held back before the fitting), not handed out already."""
        return not self.fixed(c) and c.manual != HELD and (not c.held or c.manual == TAKEN)

    def _seat(self, members: list, rows: list) -> None:
        """Puts shots of a plan kept back, when they still fit."""
        members = [c for c in members if c.result != TAKEN]
        if not members:
            return
        if "w" in rows[0]:
            self._seat_area(members[0], rows)
            return
        row = rows[0]
        i = self.sat_of.get(row["s"])
        system = self.system_at[i] if i is not None else None
        if system is None:
            return
        sat = self.sats[i]
        for c in members:
            self.clear(c)
        members = [c for c in members if any(s is sat for s in c.able.get(system.system, ()))]
        if "t" not in row:
            if members and not self.orbits(system, sat):
                scenes = self.scenes_counted(members[0], system, sat)
                if not self.no_room_counted(members[0], system, sat, scenes):
                    self.counted(members[0], system, sat, scenes)
                    self.tell_taken(members[0], system, members[0].able[system.system])
                    self.tell_outage(members[0])
            return
        if not self.orbits(system, sat):
            return
        members = [c for c in members if self._on_pass(c, system, i, row["t"])]
        if not system.merge:
            members = members[:1]
        q = row.get("q")
        squinted = dict(shift=q[0], squint=q[1], offNadir=q[2], incidence=q[3]) if q else None
        shot = self.book.again(i, row["t"], members, system.merge_margin, squinted)
        if shot is not None and self._room_for(shot, system, sat):
            self._sit(shot, system, sat)

    def _on_pass(self, c: Candidate, system: ExportSystem, i: int, time: float) -> bool:
        ops = self.options_of(c, system, self.sats[i], set(), False)
        return any(self.book.near(i, o, time) for o in ops or ())

    def _room_for(self, shot: Shot, system: ExportSystem, sat: SatelliteSpec) -> bool:
        c = shot.members[0]
        return (not self.book.busy(shot.sat, shot.start, shot.end) and not self.book.pass_full(shot.sat, shot)
                and room_fits(system, self.rooms[system.system], c.request.category, 1, shot.frames)
                and self.book_quota.over(sat, shot.frames, team_of(c)) is None
                and self.use_book.check(system, sat, Placement(shots=[shot], scenes=shot.frames)) is None)

    def _sit(self, shot: Shot, system: ExportSystem, sat: SatelliteSpec) -> None:
        self.book.shots.append(shot)
        for c in shot.members:
            c.result, c.system, c.satellite, c.shots = TAKEN, system, sat, [shot]
            self.under(c, cloud_near(self.told(c, shot.sat), shot.time) if self.weighed(c, sat) else None)
            self.tell_taken(c, system, c.able[system.system])
            self.tell_outage(c)
        self.spend(shot.members[0], system, sat, Placement(shots=[shot], scenes=shot.frames))

    def _seat_area(self, c: Candidate, rows: list) -> None:
        """Puts the shots of an area too big for one back, satellite by satellite (the one it is its own with first)."""
        self.clear(c)
        by_sat: dict = {}
        for row in rows:
            i = self.sat_of.get(row["s"])
            if i is not None:
                by_sat.setdefault(i, []).append((row.get("t"), tuple(row["w"]), tuple(row["l"])))
        start = self.start_of(c)
        for i, kept in by_sat.items():
            system, sat = self.system_at[i], self.sats[i]
            if (system is None or c.result == TAKEN and system is not c.system or not self.orbits(system, sat)
                    or not any(s is sat for s in c.able.get(system.system, ()))):
                continue
            ops = self.options_of(c, system, sat, set(), False)
            p = self.book.parts_again(c, i, ops or (), [k for k in kept if k[0] is not None], start, self.fits_of(c, system, sat))
            if p is None:
                continue
            start = p.cells
            if c.result == TAKEN:
                c.shots.extend(self.book.take(c, p))
                c.cells, c.coverage = p.cells, p.coverage
                self.spend(c, system, sat, p)
                continue
            clouds = [v for v in (cloud_near(self.told(c, i), s.time) for s in p.shots) if v is not None] if self.weighed(c, sat) else []
            self.placed(c, system, sat, p, sum(clouds) / len(clouds) if clouds else None)
            self.tell_taken(c, system, c.able[system.system])
        self.tell_outage(c)

    # --- Shots taken out ---------------------------------------------------------------------------

    def _recount(self) -> None:
        """What the systems' day, the quotas and the use time have taken, from the shots and the rows counted."""
        for room in self.rooms.values():
            room.count, room.scenes, room.by_category = 0, 0, {}
        self.per_sat = {}
        self.use_book.counted = {}
        self.book_quota.reset()
        for s in self.book.shots if self.book is not None else ():
            sat = self.sats[s.sat]
            self._count(self.system_at[s.sat], sat, s.members[0], s.frames)
        for c in self.out:
            if c.result == TAKEN and not c.shots:
                self._count(c.system, c.satellite, c, c.scenes)
                self.use_book.take_counted(c.system, c.satellite, c.scenes)
                if c.satellite is not None:
                    key = platform_key(c.satellite)
                    self.per_sat[key] = self.per_sat.get(key, 0) + 1

    def _count(self, system: ExportSystem, sat: Optional[SatelliteSpec], c: Candidate, scenes: int) -> None:
        room = self.rooms[system.system]
        room.count += 1
        room.scenes += scenes
        room.by_category[c.request.category] = room.by_category.get(c.request.category, 0) + 1
        self.book_quota.take(sat, scenes, team_of(c))

    def remove(self, shots: Sequence[Shot]) -> list:
        """Takes shots out, each with all its requests, and with all the shots of an area shared out; the requests left without."""
        gone = {id(s): s for s in shots}
        left: dict = {}
        for s in shots:
            for m in s.members:
                c = main_of(m)
                left[id(c)] = c
                for part in (c, *self.parts_of.get(id(c), ())):
                    gone.update((id(x), x) for x in part.shots)
        self.book.shots = [s for s in self.book.shots if id(s) not in gone]
        for c in left.values():
            parts = self.parts_of.pop(id(c), ())
            if parts:
                self.times[c.request.id] = [x for x in self.times[c.request.id] if x.main is not c]
            self.clear(c)
        self._recount()
        return list(left.values())

    def _mark(self) -> tuple:
        """The plan as it is, to go back to (`_back`): the requests changed since are noted by `clear`."""
        self._touched = {}
        room = {k: (r.count, r.scenes, dict(r.by_category)) for k, r in self.rooms.items()}
        return ([(s, list(s.members), list(s.extents), s.window, s.along, s.frames) for s in self.book.shots], room,
                dict(self.book_quota.spent), dict(self.per_sat), {k: list(v) for k, v in self.use_book.counted.items()},
                dict(self.parts_of), {k: list(v) for k, v in self.times.items()}, set(self.strained))

    def _back(self, mark: tuple) -> None:
        shots, rooms, spent, per_sat, counted, self.parts_of, self.times, self.strained = mark
        for c, was in self._touched.values():
            c.__dict__.update(was)
        for s, members, extents, window, along, frames in shots:
            s.members, s.extents, s.window, s.along, s.frames = members, extents, window, along, frames
        self.book.shots = [row[0] for row in shots]
        for k, (count, scenes, by_category) in rooms.items():
            r = self.rooms[k]
            r.count, r.scenes, r.by_category = count, scenes, by_category
        self.book_quota.spent, self.per_sat, self.use_book.counted = spent, per_sat, counted


# --- How good a plan is -----------------------------------------------------------------------------


@dataclass
class Wishes:
    """What a plan is weighed by besides the requests themselves."""
    #: The ids of the requests found 未撮像 before.
    missed: frozenset = frozenset()
    #: key → (satellite, moment or None) of the requests written out before for the day.
    written: dict = field(default_factory=dict)


def _share(a: Arrangement, c: Candidate, before: dict) -> float:
    """What a request taken counts for: 1, or the share of an area too big for one shot taken (1 from GOAL), past what was before."""
    if c.coverage is None:
        return 1.0
    if id(c) not in before:
        start = a.start_of(c)
        before[id(c)] = sum(start) / len(start) if start else 0.0
    had = before[id(c)]
    return 1.0 if had >= GOAL else min(1.0, max(0.0, (c.coverage - had) / (GOAL - had)))


def score(a: Arrangement, wishes: Wishes, before: dict) -> tuple:
    """How good a plan is (the greater the better, looked at from the left; `before`: a cache of _share)."""
    bands = [0.0] * 10
    by_hand = near = extra = 0.0
    same = cloud = scenes = 0
    for c in a.out:
        if c.result != TAKEN:
            continue
        if c.manual == TAKEN:
            by_hand += 1
        value = _share(a, c, before)
        if c.extra:
            extra += value
            continue
        bands[max(0, min(9, (c.base - 1) // 100))] += value
        if c.near or c.carried or c.request.id in wishes.missed:
            near += value
        was = wishes.written.get(_own_key(c))
        if was is not None and c.satellite is not None and was[0] in (c.satellite.name, c.satellite.id):
            planned = c.planned
            same += was[1] is None or planned is None or abs(planned - was[1]) <= SAME_PASS
    for s in a.book.shots:
        scenes += s.frames
        sat = a.sats[s.sat]
        for m in s.members:
            if a.weighed(m, sat) and not sat.sar:
                cloud += tenth(cloud_near(a.told(m, s.sat), s.time))
    return (by_hand, *(round(b, 4) for b in bands), round(near, 4), same, round(extra, 4), -cloud, -scenes, -len(a.book.shots))


# --- Making it better ---------------------------------------------------------------------------------


class _Search:
    """One improvement of a day's plan: which shots to take out, and the requests that want their place."""

    def __init__(self, a: Arrangement, wishes: Wishes, dice: Dice) -> None:
        self.a, self.wishes, self.dice = a, wishes, dice
        self.before: dict = {}
        #: The requests the search may put in or take out, each with its passes (satellite, pass) it may go on.
        self.ops: dict = {}
        for c in a.out:
            if a._free(c):
                found = [o for i, system in enumerate(a.system_at) if system is not None and a.orbits(system, a.sats[i])
                         and any(s is a.sats[i] for s in c.able.get(system.system, ())) for o in self._clear_ops(c, i)]
                if found:
                    self.ops[id(c)] = found
        self.live = [c for c in a.out if id(c) in self.ops]
        self.touch = {k: {a.book.platforms[o.satellite] for o in found} for k, found in self.ops.items()}
        self.best = score(a, wishes, self.before)

    def _clear_ops(self, c: Candidate, i: int) -> list:
        a = self.a
        ops = a.passes_of(c, a.sats[i])
        if a.weighed(c, a.sats[i]) and c.no_go is not None and not c.near and c.manual != TAKEN:
            return [o for o in ops if o.cloud is None or o.cloud < c.no_go]
        return ops

    def _locked(self, s: Shot) -> bool:
        """Whether a shot stays: one handed out already, or put in by hand past a limit."""
        return any(self.a.fixed(main_of(m)) or id(main_of(m)) in self.a.strained for m in s.members)

    def _in_the_way(self, h: Candidate) -> list:
        """The shots that keep a request out of one of its passes (any of them): the satellite's, and the system's when its day is full."""
        a, dice = self.a, self.dice
        o = dice.pick(self.ops[id(h)])
        sat, system = a.sats[o.satellite], a.system_at[o.satellite]
        mine = [s for s in a.book.of_platform(o.satellite) if not self._locked(s)]
        gap = sat.minInterval * 60000 + AROUND
        out = [s for s in mine if s.start - gap < o.time < s.end + gap]
        rest = [s for s in mine if s not in out]
        if rest and a.book.day_full(o.satellite) and not out:
            out.append(dice.pick(rest))
        if rest and system.use_time.limited:
            close = [s for s in rest if abs(s.time - o.time) < SAME_USE and s not in out]
            if close and dice.roll() < 0.5:
                out.append(dice.pick(close))
            elif dice.roll() < 0.3:
                out.append(dice.pick(rest))
        room, limit = a.rooms[system.system], a.rooms[system.system].limit or {}
        most = system.quota.get(h.request.category)
        if (room.count >= limit.get("count", 10 ** 9) or room.scenes >= limit.get("scenes", 10 ** 9) - 2
                or most is not None and room.by_category.get(h.request.category, 0) >= most):
            same = [s for s in a.book.shots if a.system_at[s.sat] is system and s not in out and not self._locked(s)]
            out += dice.some(same, 1 + dice.below(2))
        return out

    def step(self) -> bool:
        """Takes some shots out, puts the requests in again; whether the plan is kept (else it is as before)."""
        a, dice = self.a, self.dice
        mark = a._mark()
        held = [c for c in self.live if c.result != TAKEN]
        wanted = None
        out: list = []
        if held and dice.roll() < 0.75:
            # One left out, the higher priorities more often.
            wanted = held[int(dice.roll() * dice.roll() * len(held))]
            out = self._in_the_way(wanted)
        free = [s for s in a.book.shots if not self._locked(s)]
        if free and (wanted is None and not out or dice.roll() < 0.25):
            # A shot and those around it.
            s = dice.pick(free)
            own = a.book.platforms[s.sat]
            rest = [x for x in free if x not in out]
            rest.sort(key=lambda x: (a.book.platforms[x.sat] != own, abs(x.time - s.time)))
            out += rest[:1 + dice.below(5)]
        keys = {a.book.platforms[s.sat] for s in out} | (self.touch[id(wanted)] if wanted is not None else set())
        pool = a.remove(out) if out else []
        noise = dice.pick((0, 0, 5, 30))
        order = {id(c): a.place[id(c)] + (dice.roll() * 2 - 1) * noise for c in pool}
        pool.sort(key=lambda c: (c.extra, order[id(c)]))
        if wanted is not None:
            pool = [wanted] + [c for c in pool if c is not wanted]
        for c in pool:
            a.put(c, False)
        again = {id(c) for c in pool}
        for c in self.live:
            if c.result != TAKEN and id(c) not in again and self.touch[id(c)] & keys:
                a.put(c, False)
        now = score(a, self.wishes, self.before)
        if now >= self.best:
            self.best = now
            return True
        a._back(mark)
        return False


@dataclass
class Day:
    """A day to make a plan for: what Allocation is given, each fitting with its own books."""
    cands: list
    systems: list
    sats: list
    passes: Optional[Passes]
    day: date
    quotas: Optional[QuotaBook]
    uses: UseBook
    wishes: Wishes = field(default_factory=Wishes)

    def copied(self) -> "Day":
        """The same day on candidates and books of its own (the improvement runs beside the screen)."""
        made = {id(c): replace(c, warnings=list(c.warnings), shots=list(c.shots), skip=set(c.skip)) for c in self.cands}
        for c in made.values():
            if c.main is not None:
                c.main = made.get(id(c.main), c.main)
        quotas = replace(self.quotas, spent=dict(self.quotas.spent)) if self.quotas is not None else None
        return replace(self, cands=list(made.values()), quotas=quotas, uses=UseBook(self.uses.others))

    def arrangement(self) -> Arrangement:
        return Arrangement(self.cands, self.systems, self.sats, self.passes, self.day, self.quotas, self.uses)

    def fitted(self) -> list[Candidate]:
        """The plan of 「計算」 (daily.allocate)."""
        return self.arrangement().run()

    def arranged(self, kept: Kept) -> Arrangement:
        """The day with a plan kept, and what the hand changed since."""
        a = self.arrangement()
        a.arrange(kept.shots)
        return a

    def refitted(self, kept: Kept) -> list[Candidate]:
        """The candidates of the day with a plan kept (`arranged`), each left out with the requests in its way."""
        a = self.arranged(kept)
        for c in a.out:
            c.rivals = rivals_of(a, c)
        return a.finish()


def rivals_of(a: Arrangement, c: Candidate) -> tuple:
    """The names of the requests whose shots are in the way of one left out (重なる依頼), the first in order of priority first."""
    if c.result == TAKEN or c.reason not in (BUSY, OVER, USE_PASS, USE_DAY) or a.book is None:
        return ()
    found: dict = {}
    for i, system in enumerate(a.system_at):
        sat = a.sats[i]
        if system is None or not a.orbits(system, sat) or not any(s is sat for s in c.able.get(system.system, ())):
            continue
        mine = a.book.of_platform(i)
        for o in a.passes_of(c, sat):
            for s in mine:
                if _clash(s, o, sat):
                    found.update((id(main_of(m)), main_of(m)) for m in s.members)
    others = sorted((m for m in found.values() if m.request.id != c.request.id), key=lambda m: a.place.get(id(m), 0))
    return tuple(dict.fromkeys(m.request.name or m.request.id for m in others))


def worth(day: date, passes: Optional[Passes], cands: Sequence[Candidate]) -> bool:
    """Whether there is anything to improve: requests with passes on the day (not for a day fitted by counting alone)."""
    return passes is not None and any(passes.of(c.request, day) for c in cands if c.main is None)


def improved(day: Day, steps: int = STEPS, progress: Optional[Callable[[int, int], None]] = None,
             stopped: Optional[Callable[[], bool]] = None) -> Kept:
    """
    The day's plan made better (see above), from the plan `day.cands` hold: worked out on copies, `day` stays as it
    is. `progress(step, steps)` is told now and then; `stopped()` ends it with the best plan so far (Kept.whole false).
    """
    a = day.copied().arranged(Kept(rows_of(day.cands, day.sats)))
    search = _Search(a, day.wishes, Dice())
    first, start = search.best, a.keep()
    done = 0
    while done < steps and search.live and not (stopped is not None and stopped()):
        search.step()
        done += 1
        if progress is not None and done % 10 == 0:
            progress(done, steps)
    kept = Kept(a.keep(), whole=done >= steps or not search.live)
    # Put back as it will be shown, and never worse than what it came from.
    b = day.copied().arranged(kept)
    if score(b, day.wishes, {}) < first:
        kept.shots = start
        b = day.copied().arranged(kept)
    now = b.finish()
    was, new = places(day.copied().fitted()), places(now)
    kept.outcome = outcome_of(now)
    kept.before, kept.after = len(was), len(new)
    kept.added = [k for k in new if k not in was]
    kept.removed = [k for k in was if k not in new]
    kept.moved = [k for k, (sat, at) in new.items() if k in was and (was[k][0] != sat or abs((was[k][1] or 0) - (at or 0)) > MOVED)]
    return kept


__all__ = ["Day", "Kept", "STEPS", "Wishes", "improved", "outcome_of", "rivals_of", "worth"]
