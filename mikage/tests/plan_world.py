"""
A made-up day for the plan's tests (test_request_optimize.py): requests around a few places, satellites on orbits of
their own, clouds that move, two systems with limits; the same for the same seed. And `broken`, which counts a plan's
shots again from scratch, without the code that fitted them.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from mikage.core.plan.orbit import track_angles
from mikage.core.plan.satellites import SatelliteSpec, platform_key
from mikage.core.plan.weather import CloudSeries, key_of
from mikage.core.request.chances import chances_of, wanted
from mikage.core.request.daily import day_limit
from mikage.core.request.model import ImagingRequest, day_bounds, square_rings
from mikage.core.request.passes import find_passes
from mikage.core.request.quota import Quota, QuotaBook, Usage, window_of
from mikage.core.request.systems import ExportSystem, UseTime
from mikage.core.request.use_time import passes_of, seconds
from mikage.core.request.weather import places_of
from mikage.core.request.workflow import clouds_of, orbiting, plan_day, radar_of
from mikage.core.training.sample import tle

DAY = date(2027, 1, 12)
HOUR = 3600000
RADIUS = 6371.0


@dataclass
class World:
    requests: list
    sats: list
    systems: list
    passes: object
    clouds: object
    chances: dict
    left: int

    def quotas(self) -> QuotaBook:
        quota = Quota(sensor="SAR-1", mode="", limit=1000)
        return QuotaBook([Usage(quota, window_of(DAY), initial=1000 - self.left)], [0], day=None)

    def plan(self, **more):
        return plan_day(more.pop("requests", self.requests), DAY, self.systems, self.sats, self.clouds, passes=self.passes, quotas=self.quotas(),
                        chances=self.chances, **more)


def _sky(rng):
    waves = [(rng.uniform(.15, .9), rng.uniform(.15, .9), rng.uniform(.02, .12), rng.uniform(0, 6.28), rng.uniform(.6, 1.2)) for _ in range(8)]
    first = day_bounds(DAY)[0] - 24 * HOUR
    times = [first + 3 * HOUR * i for i in range(8 * 11)]

    def series(place):
        return CloudSeries(times, [min(100.0, max(0.0, 45 + 30 * sum(a * math.sin(x * place[0] + y * place[1] + t * (ms / HOUR) + p)
                                                                     for x, y, t, p, a in waves))) for ms in times])
    return series


def _satellites(rng, n, squint):
    epoch = int(datetime(DAY.year, DAY.month, DAY.day, tzinfo=timezone.utc).timestamp() * 1000) - 24 * HOUR
    out = []
    for i in range(n):
        sar = i % 2 == 1
        name = f"{'SAR' if sar else 'OPT'}-{i // 2 + 1}"
        raan = rng.uniform(0, 360) if sar else 306 + rng.uniform(-12, 12)
        l1, l2 = tle(90000 + i, epoch, rng.uniform(97.2, 97.9), raan, rng.uniform(0, 360), rng.uniform(14.9, 15.25))
        out.append(SatelliteSpec(
            name=name, id=name, tle1=l1, tle2=l2, maxOffNadir=42 if sar else 35, minOffNadir=15 if sar else 0, swath=25 if sar else 15,
            length=25 if sar else 14, scenesPerPass=3, minInterval=1.5, maxPerDay=10, leadTime=0, series="SAR" if sar else "OPT", lookSide="both",
            sar=sar, source="架空", resolution=rng.choice((1.0, 3.0)) if sar else rng.choice((0.3, 0.5)), maxSquint=squint if sar else 0.0,
            kind_given="SAR" if sar else "光学"))
    return out


def _request(rng, i, spots):
    lon, lat = rng.choice(spots)
    first = day_bounds(DAY)[0]
    kind = rng.choices(("光学", "SAR", "任意"), (45, 30, 25))[0]
    wide = rng.random() < 0.1
    more = dict(category="臨時", achieve="期間内1回", start=first - 3 * 24 * HOUR, end=first + rng.randint(1, 11) * 24 * HOUR - 1)
    if rng.random() < 0.45:
        more = dict(category="定点", achieve="毎回", start=first - 20 * 24 * HOUR, end=first + 40 * 24 * HOUR, repeat="毎日")
        if not wide and rng.random() < 0.15:
            more.update(times_min=2, times_max=3, times_gap=3)
    if rng.random() < 0.25:
        more["off_nadir_max"] = rng.choice((20, 25, 30))
    return ImagingRequest(
        id=f"R{i:03d}", name=f"依頼{i:03d}", priority=rng.choices((100, 300, 500, 700, 900), (8, 24, 38, 20, 10))[0] - rng.randint(0, 60), kind=kind,
        cloud_no_go=rng.choice((40.0, 60.0)) if kind != "SAR" else None, shape_kind="範囲",
        rings=square_rings(lon + rng.gauss(0, .09), lat + rng.gauss(0, .07), rng.uniform(35, 70) if wide else rng.choice((1, 3, 6))),
        created=first - rng.randint(1, 500) * HOUR, **more)


def world(seed: int, n: int = 60, sats: int = 6, squint: float = 0.0, counted: bool = False) -> World:
    """`n` requests and `sats` satellites; `counted`: a third system, its satellites fitted by counting."""
    rng = random.Random(seed)
    spots = [(rng.uniform(125, 145), rng.uniform(28, 45)) for _ in range(max(6, n // 7))]
    fleet = _satellites(rng, sats, squint)
    requests = [_request(rng, i, spots) for i in range(n)]
    systems = [
        ExportSystem(system="光学A", label="光学A", series=["OPT"], kinds=("光学",), order=0, limit={"count": n // 5, "scenes": n // 3}),
        ExportSystem(system="SAR-B", label="SAR-B", series=["SAR"], kinds=("SAR",), order=1, limit={"count": n // 6, "scenes": n // 4},
                     quota={"定点": n // 9}, use_time=UseTime(setup=30, per_pass=240, per_day=900))]
    if counted:
        fleet.append(SatelliteSpec(name="件数-1", id="件数-1", tle1="", tle2="", maxOffNadir=35, minOffNadir=0, swath=15, length=14, scenesPerPass=3,
                                   minInterval=1, maxPerDay=4, leadTime=0, series="件数", lookSide="both", sar=False, source="架空", resolution=2.0,
                                   kind_given="光学"))
        systems.append(ExportSystem(system="件数C", label="件数C", series=["件数"], kinds=("光学",), order=2, limit={"count": 5}, orbit=False))
    first, last = day_bounds(DAY)[0], day_bounds(DAY + timedelta(days=5))[1]
    passes = find_passes(requests, first, last, fleet, now=first)
    sky = _sky(rng)
    forecasts = {key_of(p): sky(p) for r in requests for p in places_of(r)}
    used = orbiting(systems, fleet)
    clouds = clouds_of(requests, DAY, forecasts, passes=passes, sats=used, radar=radar_of(fleet))
    chances = chances_of(wanted(requests, DAY, set()), DAY, passes, passes, fleet, forecasts, used, clouds, 5)
    return World(requests, fleet, systems, passes, clouds, chances, max(4, n // 8))


def shots_of(plan) -> list:
    """The shots of a plan, each once."""
    return list({id(s): s for c in plan.candidates if c.result == "採用" for s in c.shots}.values())


def _main(c):
    return c.main if c.main is not None else c


def broken(w: World, plan) -> list:
    """What a plan oversteps, counted from its shots alone (none: [])."""
    shots, out = shots_of(plan), []
    own = {id(s): next(x for x in w.systems if s.series in x.series) for s in w.sats}
    by: dict = {}
    for s in shots:
        by.setdefault(platform_key(w.sats[s.sat]), []).append(s)
    for key, mine in by.items():
        mine.sort(key=lambda s: s.start)
        sat = w.sats[mine[0].sat]
        out += [f"撮像間隔 {key}" for a, b in zip(mine, mine[1:]) if b.start < a.end + sat.minInterval * 60000 - 1e-6]
        out += [f"1 日の回数 {key}"] * (len(mine) > sat.maxPerDay)
    for system in w.systems:
        mine = [s for s in shots if own[id(w.sats[s.sat])] is system]
        rows = [c for c in plan.candidates if c.result == "採用" and not c.shots and c.system is system]
        limit = day_limit(system, w.sats, DAY, w.passes.now)
        out += [f"件数 {system.system}"] * (len(mine) + len(rows) > limit.get("count", 10 ** 9))
        out += [f"枚数 {system.system}"] * (sum(s.frames for s in mine) + sum(c.scenes for c in rows) > limit.get("scenes", 10 ** 9))
        out += [f"区分 {system.system}" for name, most in system.quota.items() if sum(s.members[0].request.category == name for s in mine) > most]
        for i in {s.sat for s in mine} if system.use_time.limited else ():
            groups = passes_of(plan.uses.uses(i), plan.uses.half(i))
            out += ["使用時間 1 パス"] * any(seconds(g) > system.use_time.per_pass + 1e-6 for g in groups)
            out += ["使用時間 1 日"] * (sum(seconds(g) for g in groups) > system.use_time.per_day + 1e-6)
    out += ["年間上限"] * (sum(s.frames for s in shots if w.sats[s.sat].name == "SAR-1") > w.left)
    where: dict = {}
    for s in shots:
        sat = w.sats[s.sat]
        (x0, x1), (y0, y1) = s.window, s.along
        out += ["撮像の範囲"] * (x1 - x0 > sat.swath / RADIUS + 1e-9 or y1 - y0 > sat.scenesPerPass * sat.length / RADIUS + 1e-9)
        for c in {id(_main(m)): _main(m) for m in s.members}.values():
            where.setdefault(c.key, []).append((c, s))
            ops = [o for o in w.passes.of(c.request, DAY, s.sat) if abs(o.time - o.shift - s.time) < 120000]
            out += [f"パスなし {c.key}"] * (not ops)
            out += [f"見送りのはず {c.key}"] * bool(c.held and c.manual != "採用")
            cloudy = c.no_go is not None and not sat.sar and ops and all(o.cloud is not None and o.cloud >= c.no_go for o in ops)
            out += [f"雲量 {c.key}"] * bool(cloudy and not c.near and c.manual != "採用")
            out += [f"オフナディア角 {c.key}"] * (c.request.off_nadir_max is not None and s.look["offNadir"] > c.request.off_nadir_max + 1e-5)
            if s.gain is None:
                at = [track_angles(p, s.frame) for p in w.passes.points[c.request.id]]
                out += [f"範囲の外 {c.key}"] * any(not (x0 - 1e-9 <= x <= x1 + 1e-9 and y0 - 1e-9 <= y <= y1 + 1e-9) for x, y in at)
    for key, got in where.items():
        out += [f"二重 {key}"] * (len(got) > 1 and any(s.gain is None for _, s in got))
    for c in plan.candidates:
        if c.main is None and c.result == "採用" and c.system.orbit:
            out += [f"撮像がない {c.key}"] * (c.key not in where)
        for other in plan.candidates:
            if other.request.id == c.request.id and other.occurrence > c.occurrence and c.shots and other.shots and c.result == other.result == "採用":
                out += [f"回の間隔 {c.key}"] * (abs(c.planned - other.planned) < c.request.gap_ms - 60000)
    return out
