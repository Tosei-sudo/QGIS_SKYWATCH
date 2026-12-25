"""
「入手時間の試算」 (ui/delivery_trial_dialog.py; tsudo, 2026-12-25: 「どの衛星が、どの地上局を使えて、どの処理をされて登録まで
行くのかをシミュレーションできればおけ」), without its screen: each satellite's way (its stations, the reception, the steps, the
registration), and each picture's times over the days looked at, with stations left out to try.

The times themselves are core/plan/delivery.py's. Nothing here is written to the tables.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence

from .. import time_display
from ..util import formula_safe
from .delivery import MINUTE, Contacts, Delivery, Route, deliver, routes_of, span_text
from .output import js_round, local_text
from .satellites import platform_key
from .stations import DownlinkNetwork, ProcessStep

#: Opportunities of one satellite over one target nearer than this (ms) are one pass (each of its modes finds it).
SAME_PASS = 10 * MINUTE

#: The kinds of a picture's stretches (`stretches`).
WAIT, RECEIVE, STEP, OFF_HOURS = "wait", "receive", "step", "off_hours"


@dataclass(frozen=True)
class Flow:
    """A satellite's way: the stations it can use, and from each the steps to the registration."""
    #: What tells it from the others (its 衛星 ID when it has one) and its kind: 光学 and IR of one satellite may go other ways.
    key: tuple
    name: str
    kind: str
    #: The system it is ordered through (its code in the settings; "": none).
    system: str
    #: Its two lines; ("", "") for a satellite without a TLE.
    tle: tuple
    routes: tuple[Route, ...] = ()
    #: The satellite's 機密区分.
    level: Any = None

    @property
    def orbitless(self) -> bool:
        return not self.tle[0]

    def used(self, without: Iterable[tuple] = ()) -> list[Route]:
        """Its stations without those left out (`without`: (Flow.key, station ID) pairs)."""
        left_out = set(without)
        return [r for r in self.routes if (self.key, r.station.id) not in left_out]

    def lines(self) -> list[tuple[tuple[ProcessStep, ...], list[Route]]]:
        """Its stations by the steps their pictures go through: one line when all go the same way."""
        out: dict[tuple, list[Route]] = {}
        for route in self.routes:
            out.setdefault(route.steps, []).append(route)
        return list(out.items())


def flows_of(sats: Sequence[Any], network: DownlinkNetwork, system_of: Callable[[Any], str]) -> tuple[list[Flow], list[int]]:
    """The satellites' ways (a satellite's modes of one kind together), and for each of `sats` the place of its way."""
    flows: list[Flow] = []
    places: dict[tuple, int] = {}
    of = []
    kinds: dict[str, set] = {}
    for sat in sats:
        kinds.setdefault(sat.satId or platform_key(sat), set()).add(sat.kind_name)
    for sat in sats:
        own = sat.satId or platform_key(sat)
        key = (own, sat.kind_name)
        if key not in places:
            places[key] = len(flows)
            system = system_of(sat) or ""
            name = f"{sat.name}（{sat.kind_name}）" if len(kinds[own]) > 1 else sat.name
            flows.append(Flow(key, name, sat.kind_name, system, (sat.tle1, sat.tle2), tuple(routes_of(network, sat, system)),
                              sat.level))
        of.append(places[key])
    return flows, of


@dataclass
class Shot:
    """A picture taken (or taken to be), and its way to the registration."""
    #: The place of its satellite's way in the flows.
    flow: int
    imaged: float
    #: The target it is of; "" for a satellite without a TLE.
    target: str = ""
    #: Whether its time is the one given in the screen (a satellite without a TLE).
    assumed: bool = False
    #: None: no station receives it within a day.
    delivery: Optional[Delivery] = None


def shots_of(ops: Iterable[Any], targets: Sequence[Any], of: Sequence[int]) -> list[Shot]:
    """The passes of the plan's opportunities (`of`: flows_of's), each once however many modes can take it, in time order."""
    out: list[Shot] = []
    last: dict[tuple, float] = {}
    for op in sorted(ops, key=lambda o: o.time):
        key = (of[op.satellite], op.target)
        if op.time - last.get(key, float("-inf")) >= SAME_PASS:
            last[key] = op.time
            out.append(Shot(key[0], op.time, targets[op.target].label))
    return out


def assumed_shots(flows: Sequence[Flow], imaged: float) -> list[Shot]:
    """A picture at `imaged` of each satellite without a TLE that has a station."""
    return [Shot(i, imaged, assumed=True) for i, flow in enumerate(flows) if flow.orbitless and flow.routes]


def deliver_shots(shots: Sequence[Shot], flows: Sequence[Flow], without: Iterable[tuple] = (),
                  contacts: Optional[dict] = None, progress: Optional[Callable[[float], None]] = None) -> None:
    """
    Each picture's `delivery`, without the stations left out (Flow.used). `contacts`: the passes found so far by TLE,
    kept by the caller between one trial and the next.
    """
    contacts = {} if contacts is None else contacts
    routes = [flow.used(without) for flow in flows]
    for n, shot in enumerate(shots):
        if progress and n % 50 == 0:
            progress(n / len(shots))
        flow = flows[shot.flow]
        shot.delivery = None
        if not routes[shot.flow]:
            continue
        if not flow.orbitless and flow.tle not in contacts:
            contacts[flow.tle] = Contacts(*flow.tle)
        shot.delivery = deliver(shot.imaged, routes[shot.flow], None if flow.orbitless else contacts[flow.tle])


@dataclass(frozen=True)
class Typical:
    """What a satellite's pictures of the days looked at take."""
    #: How many there are, and how many are registered.
    shots: int
    registered: int
    #: The ms from the imaging to the registration in the middle of them (None: none registered).
    middle: Optional[float]
    #: Whether that is from the imaging (else from the reception: a satellite without a TLE whose wait is not given).
    imaged: bool = True

    def text(self) -> tuple[str, str]:
        """「撮像から登録まで（中央値）」 and 「2 時間 36 分」."""
        if self.middle is None:
            return ("", "撮像機会なし") if not self.shots else ("", "24 時間以内に受信できる回なし")
        head = "撮像から登録まで" if self.imaged else "受信から登録まで"
        return (f"{head}（中央値）" if self.registered > 1 else head), span_text(self.middle)


def typical(shots: Iterable[Shot], flow: int) -> Typical:
    own = [s for s in shots if s.flow == flow]
    taken = sorted(taken_ms(s.delivery) for s in own if s.delivery is not None)
    middle = None
    if taken:
        k = len(taken) // 2
        middle = taken[k] if len(taken) % 2 else (taken[k - 1] + taken[k]) / 2
    return Typical(len(own), len(taken), middle, all(s.delivery.waited for s in own if s.delivery is not None))


def taken_ms(d: Delivery, long: bool = False) -> float:
    """The ms from the imaging (the reception's start when that is all that is known) to the registration."""
    return (d.registered_long if long else d.registered) - d.imaged


def stretches(d: Delivery) -> Iterator[tuple[str, str, float, float]]:
    """What a picture goes through one after another by the usual minutes: (kind, step, start, end), without empty ones."""
    way = d.usual
    out = [(WAIT, "", d.imaged, way.contact), (RECEIVE, "", way.contact, way.received)]
    for leg in way.legs:
        out += [(OFF_HOURS, leg.step.name, leg.ready, leg.start), (STEP, leg.step.name, leg.start, leg.end)]
    return (s for s in out if s[3] > s[2])


def step_names(flows: Iterable[Flow]) -> list[str]:
    """The steps the satellites' pictures go through, each once, in their order."""
    found: dict[str, float] = {}
    for flow in flows:
        for route in flow.routes:
            for step in route.steps:
                found[step.name] = min(step.order, found.get(step.name, step.order))
    return sorted(found, key=lambda n: found[n])


# --- In words ---------------------------------------------------------------------------------------


def minutes_text(step: ProcessStep) -> str:
    """「40 分（長め 90 分）」."""
    return f"{js_round(step.typical)} 分" + (f"（長め {js_round(step.long)} 分）" if step.long != step.typical else "")


def receive_text(routes: Sequence[Route]) -> str:
    """「5 分」, 「5〜6 分」 when the stations differ."""
    low, high = min(r.link.receive for r in routes), max(r.link.receive for r in routes)
    return f"{js_round(low)} 分" if low == high else f"{js_round(low)}〜{js_round(high)} 分"


def wait_text(route: Route) -> str:
    """What a satellite without a TLE waits for a station: 「撮像から 180 分（長め 240 分）」, or that it is not given."""
    link = route.link
    if link.wait is None:
        return "撮像から受信までの時間は未登録"
    more = f"（長め {js_round(link.wait_long)} 分）" if link.wait_long not in (None, link.wait) else ""
    return f"撮像から {js_round(link.wait)} 分{more}"


def day_clock(ms: float, base: float) -> str:
    """A time against another's day: 「17:21」 on it, 「翌 08:40」 the day after, 「12/31 08:40」 later."""
    a, b = time_display.at(ms), time_display.at(base)
    days = (a.date() - b.date()).days
    clock = time_display.text(ms, "%H:%M")
    return clock if days == 0 else f"翌 {clock}" if days == 1 else time_display.text(ms, "%m/%d %H:%M")


def path_parts(shot: Shot, name: str) -> list[str]:
    """
    A picture's way in a line, a part a stop: 「12/29 20:18 SAR-Y1 撮像」 「北海道局の上空 翌 05:03」 「受信 05:10」 …
    「検疫は 08:00 の稼働開始まで待つ」 「登録 翌 08:40」.
    """
    d = shot.delivery
    first = f"{time_display.text(shot.imaged, '%m/%d %H:%M')} {name}"
    if d is None:
        return [f"{first} 撮像", "24 時間以内に受信できる地上局なし"]
    if d.waited:
        out = [f"{first} 撮像", f"{d.station.name}の上空 {day_clock(d.usual.contact, d.imaged)}" if not shot.assumed
               else f"{d.station.name} {day_clock(d.usual.contact, d.imaged)}"]
    else:
        out = [f"{first} {d.station.name}で受信開始"]
    out.append(f"受信の終わり {day_clock(d.usual.received, d.imaged)}")
    for leg in d.usual.legs:
        if leg.waited >= MINUTE:
            out.append(f"{leg.step.name}は稼働時間の {day_clock(leg.start, d.imaged)} まで待つ")
        out.append(f"{leg.step.name} {day_clock(leg.end, d.imaged)}")
    out.append(f"登録 {day_clock(d.registered, d.imaged)}")
    return out


def trial_csv(shots: Sequence[Shot], flows: Sequence[Flow], label_of: Callable[[str], str] = str) -> str:
    """The trial as a CSV file (UTF-8 with a BOM and CRLF, as the plan's); `label_of`: a system's name by its code."""
    steps = step_names(flows)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["撮像（ローカル）", "撮像の時刻", "衛星", "種別", "システム", "対象", "地上局", "受信開始（ローカル）", "受信終了（ローカル）",
                *(f"{n}の終わり（ローカル）" for n in steps), "登録・標準（ローカル）", "登録・長め（ローカル）", "撮像から登録まで（分）",
                "撮像から登録まで・長め（分）"])
    for shot in shots:
        flow, d = flows[shot.flow], shot.delivery
        given = "計算" if not shot.assumed else "仮定" if d is None or d.waited else "仮定（受信開始）"
        row = [local_text(shot.imaged, True), given, flow.name, flow.kind, label_of(flow.system) if flow.system else "", shot.target]
        if d is None:
            row += [""] * (len(steps) + 7)
        else:
            ends = {leg.step.name: leg.end for leg in d.usual.legs}
            row += [d.station.name, local_text(d.usual.contact, True), local_text(d.usual.received, True),
                    *(local_text(ends[n], True) if n in ends else "" for n in steps),
                    local_text(d.registered, True), local_text(d.registered_long, True),
                    js_round(taken_ms(d) / MINUTE), js_round(taken_ms(d, True) / MINUTE)]
        w.writerow([formula_safe(v) if isinstance(v, str) else v for v in row])
    return "﻿" + out.getvalue()


__all__ = ["assumed_shots", "OFF_HOURS", "day_clock", "deliver_shots", "Flow", "flows_of", "minutes_text", "path_parts", "RECEIVE",
           "receive_text", "Shot", "shots_of", "STEP", "step_names", "stretches", "taken_ms", "trial_csv", "typical", "Typical",
           "WAIT", "wait_text"]
