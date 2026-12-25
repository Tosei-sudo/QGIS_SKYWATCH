"""
入手時間の試算 (tsudo, 2026-12-25: 「どの衛星が、どの地上局を使えて、どの処理をされて登録まで行くのかをシミュレーション
できればおけ」): when a picture taken now would be registered in the image catalog.

From the tables of core/plan/stations.py: after its imaging the satellite comes over a station it can use (above the
station's lowest elevation for as long as the reception takes, within a day), and its pictures go through each step in
turn; a step reached outside its working hours waits for the next opening, one begun within them runs to its end. Of
several stations, the one whose pictures are registered first by the usual minutes. 「長め」: the same way, each step
taking its longer minutes.

A satellite without a TLE has no passes to calculate: its reception is WAIT_MIN minutes after the imaging (長め:
WAIT_LONG_MIN); without those, the time is told from the reception on (`Delivery.waited` False).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional, Sequence

from .orbit import RAD, Orbit, dot, ecef_of, norm, sub, up_of
from .output import local_text
from .stations import DownlinkNetwork, GroundStation, ProcessStep, StationLink

JST = timezone(timedelta(hours=9))
MINUTE = 60_000
#: How long after the imaging a reception is looked for.
WINDOW = 86_400_000
#: The step of that search (ms): a pass shorter than this may be missed.
STEP = 20_000
#: Satellites this eccentric are looked at each STEP (how fast they come nearer is not bounded simply).
ROUND = 0.05


# --- Passes over the stations ------------------------------------------------------------------


class _Track:
    """One satellite's passes over one station, found as they are asked for (in time order)."""

    def __init__(self, orbit: Orbit, station: GroundStation, rate: float):
        place = (station.lon, station.lat)
        self.orbit = orbit
        self.site, self.up = ecef_of(place), up_of(place)
        self.low = station.min_elevation * RAD
        #: The fastest (radians a ms) the satellite moves over the ground seen from the Earth's centre; 0: not bounded.
        self.rate = rate
        self.passes: list[tuple[float, float]] = []
        self.first_ms = self.last_ms = math.nan

    def _look(self, ms: float) -> tuple[bool, float]:
        """Whether the satellite is high enough at a moment, and how long (ms) it stays so (or not so) at least."""
        state = self.orbit.state(ms)
        if not state:
            return False, STEP
        d = sub(state.r, self.site)
        inside = dot(d, self.up) / norm(d) >= math.sin(self.low)
        if not self.rate:
            return inside, STEP
        r, site = norm(state.r), norm(self.site)
        apart = math.acos(max(-1.0, min(1.0, dot(state.r, self.site) / (r * site))))
        reach = math.acos(min(1.0, site * math.cos(self.low) / r)) - self.low
        # (0.5°: the vertical is not towards the Earth's centre, and the orbit not quite round.)
        return inside, max(STEP, (abs(apart - reach) - 0.5 * RAD) / self.rate)

    def _edge(self, a: float, b: float, inside: bool) -> float:
        """Between `a` (not `inside`) and `b` (`inside`), when it becomes so, to within a second."""
        while b - a > 1000:
            m = (a + b) / 2
            if self._look(m)[0] == inside:
                b = m
            else:
                a = m
        return b

    def _next(self, limit: float) -> bool:
        """Looks on for one more pass beginning by `limit`; False when there is none."""
        t = before = self.last_ms
        inside, dt = self._look(t)
        while not inside:
            if t > limit:
                self.last_ms = t
                return False
            before, t = t, t + dt
            inside, dt = self._look(t)
        start = t if t == self.last_ms else self._edge(before, t, True)
        # (A satellite that stays above the station: its pass is cut after a day.)
        while inside and t < start + WINDOW:
            before, t = t, t + dt
            inside, dt = self._look(t)
        self.last_ms = t if inside else self._edge(before, t, False)
        self.passes.append((start, self.last_ms))
        return True

    def first(self, after: float, need: float) -> Optional[float]:
        """When the first reception of `need` ms can begin, from `after` on and within WINDOW of it."""
        if not self.first_ms <= after <= self.last_ms:
            self.passes, self.first_ms, self.last_ms = [], after, after
        limit, k = after + WINDOW, 0
        while True:
            for start, end in self.passes[k:]:
                begin = max(start, after)
                if begin > limit:
                    return None
                if end - begin >= max(need, 1):
                    return begin
            k = len(self.passes)
            if self.last_ms > limit or not self._next(limit):
                return None


class Contacts:
    """A satellite's passes over the stations it is asked about."""

    def __init__(self, tle1: str, tle2: str):
        self.orbit = Orbit(tle1, tle2)
        satrec = self.orbit.satrec
        e = satrec.ecco
        # The angle's rate at the perigee, with the Earth's turning, and a tenth for the perturbations.
        fastest = satrec.no_kozai * (1 + e) ** 2 / (1 - e * e) ** 1.5 + 2 * math.pi / 1436 if e < ROUND else 0.0
        self.rate = fastest * 1.1 / MINUTE
        self._tracks: dict[GroundStation, _Track] = {}

    def first(self, station: GroundStation, after: float, minutes: float) -> Optional[float]:
        """When the first reception of `minutes` at a station can begin from `after` on; None within a day."""
        track = self._tracks.get(station)
        if track is None:
            track = self._tracks[station] = _Track(self.orbit, station, self.rate)
        return track.first(after, minutes * MINUTE)


# --- The steps -----------------------------------------------------------------------------------


def next_open(ms: float, step: ProcessStep) -> float:
    """The first moment from `ms` on within a step's working hours (`ms` itself when it is, or the step has none)."""
    if step.hours is None and not step.weekdays:
        return ms
    first, last = step.hours or (0, 1440)
    day = datetime.fromtimestamp(ms / 1000, JST).replace(hour=0, minute=0, second=0, microsecond=0)
    # (From the day before: hours past midnight belong to the day they begin on.)
    for k in range(-1, 9):
        d = day + timedelta(days=k)
        if step.weekdays and d.weekday() >= 5:
            continue
        start = d.timestamp() * 1000 + first * MINUTE
        end = d.timestamp() * 1000 + (last if last > first else last + 1440) * MINUTE
        if ms < end:
            return max(ms, start)
    return ms


@dataclass(frozen=True)
class Leg:
    """One step of a picture's way: reached (`ready`), begun (later when it waited for the working hours) and done."""
    step: ProcessStep
    ready: float
    start: float
    end: float

    @property
    def waited(self) -> float:
        """The ms it waited for the working hours."""
        return self.start - self.ready


def run_steps(ready: float, steps: Sequence[ProcessStep], long: bool = False) -> tuple[Leg, ...]:
    """The steps one after another from `ready` on, each taking its usual (or longer) minutes."""
    legs = []
    for step in steps:
        start = next_open(ready, step)
        end = start + (step.long if long else step.typical) * MINUTE
        legs.append(Leg(step, ready, start, end))
        ready = end
    return tuple(legs)


# --- The whole way ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Way:
    """The imaging to the registration, by the usual or the longer minutes."""
    #: The reception's start and end.
    contact: float
    received: float
    legs: tuple[Leg, ...] = ()

    @property
    def registered(self) -> float:
        return self.legs[-1].end if self.legs else self.received


@dataclass(frozen=True)
class Delivery:
    """When a picture taken at a moment would be registered, and how it gets there."""
    imaged: float
    station: GroundStation
    usual: Way
    long: Way
    #: Whether the time to the reception is known; False: it is told from the reception on (`imaged` stands for it).
    waited: bool = True

    @property
    def registered(self) -> float:
        return self.usual.registered

    @property
    def registered_long(self) -> float:
        return self.long.registered


@dataclass(frozen=True)
class Route:
    """A station a satellite can use, and the steps its pictures go through from there."""
    station: GroundStation
    link: StationLink
    steps: tuple[ProcessStep, ...]


def routes_of(network: DownlinkNetwork, sat: Any, system: str, without: Iterable[tuple] = ()) -> list[Route]:
    """
    A satellite's (SatelliteSpec's) stations with their steps; empty: 下ろせる地上局なし. `without`: the (SAT_ID, STATION_ID)
    pairs left out (the ones unticked in 「入手時間の試算」).
    """
    left_out = set(without)
    return [Route(station, link, tuple(network.steps_of(sat.satId, system, station.id, sat.kind_name)))
            for station, link in network.links_of(sat.satId, system) if (sat.satId, station.id) not in left_out]


def _way(contact: float, route: Route, long: bool) -> Way:
    received = contact + route.link.receive * MINUTE
    return Way(contact, received, run_steps(received, route.steps, long))


def deliver(imaged: float, routes: Sequence[Route], contacts: Optional[Contacts]) -> Optional[Delivery]:
    """
    The way of a picture taken at `imaged`, by the station that has it registered first; None when none can receive it
    within a day. `contacts`: the satellite's passes; None for a satellite without a TLE.
    """
    found: list[Delivery] = []
    known = contacts is not None or any(r.link.wait is not None for r in routes)
    for route in routes:
        if contacts is not None:
            begin = contacts.first(route.station, imaged, route.link.receive)
            if begin is None:
                continue
            late = begin
        elif known:
            if route.link.wait is None:
                continue
            begin, late = imaged + route.link.wait * MINUTE, imaged + (route.link.wait_long or route.link.wait) * MINUTE
        else:
            begin = late = imaged
        found.append(Delivery(imaged, route.station, _way(begin, route, False), _way(late, route, True), known))
    return min(found, key=lambda d: (d.registered, d.usual.contact, d.station.id), default=None)


def add_deliveries(ops: Sequence[Any], sats: Sequence[Any], network: DownlinkNetwork, system_of: Callable[[Any], str],
                   without: Iterable[tuple] = (), progress: Optional[Callable[[float], None]] = None) -> set[int]:
    """
    Tells each opportunity (Opportunity.delivery) when its picture would be registered; the satellites (their places in
    `sats`) that have a station to use. `system_of`: the system a satellite is ordered through (core/request's
    route.system_names).
    """
    contacts: dict[tuple, Contacts] = {}
    without = set(without)
    routes = {s: routes_of(network, sat, system_of(sat) or "", without) for s, sat in enumerate(sats)}
    ordered = sorted(ops, key=lambda o: o.time)
    for n, op in enumerate(ordered):
        if progress and n % 50 == 0:
            progress(n / len(ordered))
        sat = sats[op.satellite]
        op.delivery = None
        if not routes[op.satellite]:
            continue
        # (A satellite's modes share its passes.)
        key = (sat.tle1, sat.tle2)
        if key not in contacts:
            contacts[key] = Contacts(*key)
        op.delivery = deliver(op.time, routes[op.satellite], contacts[key])
    return {s for s, own in routes.items() if own}


# --- In words ---------------------------------------------------------------------------------------


def span_text(ms: float) -> str:
    """「45 分」, 「3 時間 20 分」, 「1 日 2 時間」 (whole minutes)."""
    minutes = math.floor(ms / MINUTE + 0.5)
    days, rest = divmod(minutes, 1440)
    hours, rest = divmod(rest, 60)
    if days:
        return f"{days} 日 {hours} 時間" if hours else f"{days} 日"
    if hours:
        return f"{hours} 時間 {rest} 分" if rest else f"{hours} 時間"
    return f"{rest} 分"


def way_lines(d: Delivery, long: bool = False) -> list[str]:
    """
    A picture's way, a line a step: 「受信: 北海道局 2026-12-26 10:23（6 分）」, 「検疫: 2026-12-27 08:00（40 分、稼働時間まで
    9 時間 待ち）」 … 「登録: 2026-12-27 08:40（撮像から 22 時間 17 分）」. `long`: by the longer minutes.
    """
    way = d.long if long else d.usual
    out = [f"受信: {d.station.name} {local_text(way.contact)}（{span_text(way.received - way.contact)}）" if d.waited
           else f"受信: {d.station.name}（{span_text(way.received - way.contact)}）"]
    for leg in way.legs:
        waited = f"、稼働時間まで {span_text(leg.waited)}待ち" if leg.waited >= MINUTE else ""
        when = f" {local_text(leg.start)}" if d.waited else ""
        out.append(f"{leg.step.name}:{when}（{span_text(leg.end - leg.start)}{waited}）")
    total = span_text(way.registered - (d.imaged if d.waited else way.contact))
    out.append(f"登録: {local_text(way.registered)}（撮像から {total}）" if d.waited else f"登録: 受信から {total}")
    return out
