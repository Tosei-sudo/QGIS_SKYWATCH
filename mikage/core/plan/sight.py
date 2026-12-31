"""
見通し (tsudo, 2026-11-29: 「片方にしか穴がない建物のモデリングをしたうえで、中が
見えるような撮像計画」「屋根の下を隣接する建物の隙間から SAR で当てる」): from a
point behind an opening (a door, a window, the gap under the eaves), the
directions a satellite can see it from, and the passes of the imaging plan that
come from them.

The opening is a box in a wall: it faces one way (the azimuth out of it), is so
wide and goes from a bottom to a top height. The point is so deep behind it and
so high. In front of it may stand something (a wall as wide as the world, as
the next building) so far from the opening and so high. A line of sight from
the point (azimuth, elevation) sees it when it leaves through the opening and
passes over what stands in front: with D the depth, Δ the azimuth off the
opening's facing, e the elevation, h the point's height, G and H the distance
and height of what stands in front,

    |D·tanΔ| ≤ width / 2,   bottom ≤ h + D / cosΔ · tan e ≤ top,   h + (D + G) / cosΔ · tan e ≥ H

For one azimuth that is a range of elevations (the window, 窓); over the
azimuths the window is the sky chart (天空図). A pass is in it when its line of
sight at the closest approach (Opportunity.azimuth / .elevation, from the
target to the satellite) is. Its sunlight (光学) is the sun's direction in the
same window. Plain Python: the dock (ui/sight_dock.py) draws and asks.

A satellite that can look forward or back (前後の傾き, `maxSquint`) may see
through the window a little before or after its closest approach: `sight_search`
plans its passes again with the window as the plan's `look`, and the moment of
least squint in it is the pass (its time, azimuth, elevation and incidence are
those of that moment). A request for such passes asks for their clock (時間帯
「時刻」) instead of the incidence, since the closest approach is outside the
window and the daily plan file would leave it out.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from .access import PlanOptions, PlanTarget, plan_access
from .orbit import sun_angles
from .. import time_display

RAD = math.pi / 180
DEG = 180 / math.pi
#: A pass whose line of sight is this close (degrees) to the window's edge is marked: a few days ahead the TLE moves it about so much.
EDGE = 1.0
#: How many passes the note of a request lists.
NOTE_PASSES = 5
#: The sunlight of an optical pass (光学): into the point, on the opening only, or none.
SUN_IN, SUN_OPENING, SUN_NONE = "中まで", "開口部のみ", "日陰"
#: The 16 points of the compass (北 first, clockwise).
COMPASS = ("北", "北北東", "北東", "東北東", "東", "東南東", "南東", "南南東", "南", "南南西", "南西", "西南西", "西", "西北西", "北西", "北北西")
JST = timezone(timedelta(hours=9))
#: Minutes either side of the clock of passes looking forward or back that their request asks for (時間帯 「時刻」).
CLOCK_MARGIN = 5
#: How close (ms) the closest approach of a pass found looking forward or back is to that of the same pass across the track.
SAME_PASS = 60000
#: The request's 時間帯 by the clock (core/request/model.BY_CLOCK; the plan does not read the requests).
BY_CLOCK = "時刻"


@dataclass(frozen=True)
class SightBox:
    """An opening, a point behind it and what stands in front of it (metres, degrees)."""
    #: The way the opening faces (azimuth out of it, degrees clockwise from north).
    facing: float
    #: Its width, and its bottom and top heights above the ground at the point.
    width: float
    bottom: float
    top: float
    #: How deep behind the opening the point is (0: in it), and how high.
    depth: float
    height: float = 0.0
    #: What stands in front of the opening: its distance from the opening and its height; None for nothing.
    block_distance: Optional[float] = None
    block_height: Optional[float] = None
    #: How far right of the opening's middle (looking out) the point is (m; an opening drawn on the map).
    offset: float = 0.0

    @property
    def blocked(self) -> bool:
        return self.block_distance is not None and self.block_height is not None


def is_box(window) -> bool:
    """
    Whether a window is the box typed in (SightBox), not one made from the
    buildings around (sight_sky.SkyWindow, which answers the same questions as methods).
    """
    return isinstance(window, SightBox)


#: The examples offered (ひな形): (name, the box, what it is for).
SIGHT_TEMPLATES = (
    ("壁の開口部（光学）", SightBox(270, 6, 0, 4, 2, 0), "片側の壁のみにある扉・窓から、奥 2 m の床を見る"),
    ("軒下とすき間（SAR）", SightBox(90, 30, 0, 5, 3, 0, 8, 10), "軒下の奥 3 m の地面を、隣の建物とのすき間から照らす"),
)


def off_facing(box: SightBox, azimuth: float) -> float:
    """The azimuth off the opening's facing, −180 to 180 degrees."""
    return (azimuth - box.facing + 540) % 360 - 180


def elevation_range(box: SightBox, azimuth: float) -> Optional[tuple[float, float]]:
    """The elevations (degrees, lowest and highest) in the window along an azimuth; None when none is."""
    if not is_box(box):
        return box.range_at(azimuth)
    d = off_facing(box, azimuth) * RAD
    c = math.cos(d)
    if c <= 1e-9 or box.width <= 0 or box.top <= box.bottom:
        return None
    depth = max(0.0, box.depth)
    if abs(box.offset + depth * math.tan(d)) > box.width / 2 + 1e-9:
        return None
    low, high = 0.0, math.inf
    if depth > 0:
        s = depth / c
        low = max(low, (box.bottom - box.height) / s)
        high = min(high, (box.top - box.height) / s)
    elif not (box.bottom <= box.height <= box.top and abs(box.offset) <= box.width / 2 + 1e-9):
        return None
    if box.blocked:
        run = (depth + max(0.0, box.block_distance)) / c
        if run > 0:
            low = max(low, (box.block_height - box.height) / run)
        elif box.block_height > box.height:
            # The point right in the opening with the obstacle against it, higher than the point: nothing is seen.
            return None
    if high <= 0 or high < low:
        return None
    return math.atan(low) * DEG, 90.0 if math.isinf(high) else math.atan(high) * DEG


def sees(box: SightBox, azimuth: float, elevation: float) -> bool:
    """Whether the point is seen from this direction (azimuth and elevation of the line of sight, degrees)."""
    if elevation <= 0:
        return False
    if not is_box(box):
        return box.sees(azimuth, elevation)
    span = elevation_range(box, azimuth)
    return span is not None and span[0] - 1e-9 <= elevation <= span[1] + 1e-9


def near_edge(box: SightBox, azimuth: float, elevation: float, margin: float = EDGE) -> bool:
    """Whether a direction in the window is within `margin` degrees of its edge."""
    if not is_box(box):
        return box.near_edge(azimuth, elevation, margin)
    span = elevation_range(box, azimuth)
    if span is None or not span[0] + margin <= elevation <= span[1] - margin:
        return True
    return not (sees(box, azimuth - margin, elevation) and sees(box, azimuth + margin, elevation))


def window_profile(box: SightBox, step: float = 1.0) -> list[tuple[float, float, float]]:
    """
    The window over the sky: (azimuth, lowest, highest elevation) every
    `step` degrees where there is one (天空図); a window made from buildings
    may have several runs along an azimuth.
    """
    if not is_box(box):
        return box.rows()
    out = []
    for i in range(int(round(360 / step))):
        az = i * step
        span = elevation_range(box, az)
        if span is not None:
            out.append((az, span[0], span[1]))
    return out


def azimuth_runs(azimuths: Sequence[float], step: float = 1.0) -> list[tuple[float, float]]:
    """The runs (from, to) of azimuths `step` apart, joined across north."""
    if not azimuths:
        return []
    if len(azimuths) * step >= 360 - 1e-9:
        return [(0.0, 360.0)]
    values = sorted(a % 360 for a in azimuths)
    runs: list[list[float]] = []
    for a in values:
        if runs and a - runs[-1][1] <= step + 1e-9:
            runs[-1][1] = a
        else:
            runs.append([a, a])
    if len(runs) > 1 and runs[0][0] <= 1e-9 and runs[-1][1] >= 360 - step - 1e-9:
        last = runs.pop()
        runs[0][0] = last[0]
    return [(a, b) for a, b in runs]


def _deg(x: float) -> str:
    return str(int(math.floor(x + 0.5)))


def window_text(box: SightBox) -> str:
    """「方位 11〜169°・入射角 31〜48°」; 「なし」 when nothing is seen."""
    rows = window_profile(box)
    if not rows:
        return "なし"
    runs = azimuth_runs(sorted({r[0] for r in rows}))
    if runs == [(0.0, 360.0)]:
        azimuths = "全方位"
    else:
        azimuths = "方位 " + "・".join(f"{_deg(a)}〜{_deg(b)}°" for a, b in runs)
    low = min(r[1] for r in rows)
    high = max(r[2] for r in rows)
    return f"{azimuths}・入射角 {_deg(90 - high)}〜{_deg(90 - low)}°"


def compass(azimuth: float) -> str:
    """The point of the compass nearest an azimuth (16 points)."""
    return COMPASS[int(math.floor((azimuth % 360) / 22.5 + 0.5)) % 16]


def _m(x: float) -> str:
    return f"{x:g}"


def box_text(box: SightBox) -> str:
    """「東向きの口（幅 30 m・高さ 0〜5 m）、口から奥 3 m・高さ 0 m の点、口から 8 m 先に高さ 10 m の遮蔽物」."""
    if not is_box(box):
        return box.text()
    side = ""
    if abs(box.offset) >= 0.05:
        side = f"（開口部の中央から{'右' if box.offset > 0 else '左'}へ {abs(box.offset):.1f} m）"
    text = (f"{compass(box.facing)}向き（{_deg(box.facing)}°）の開口部（幅 {_m(round(box.width, 2))} m・高さ {_m(box.bottom)}〜{_m(box.top)} m）、"
            f"開口部から奥 {_m(round(box.depth, 2))} m{side}・高さ {_m(box.height)} m の点")
    if box.blocked:
        text += f"、開口部から {_m(box.block_distance)} m 先に高さ {_m(box.block_height)} m の遮蔽物"
    return text


def reach(box: SightBox, azimuth: float, elevation: float) -> Optional[tuple[float, float]]:
    """
    How deep behind the opening (m, from and to) a line of sight in this
    direction reaches at the point's height (届く奥行き); None when it does not.
    """
    if elevation <= 0:
        return None
    if not is_box(box):
        return box.reach(azimuth, elevation)
    d = off_facing(box, azimuth) * RAD
    c = math.cos(d)
    if c <= 1e-9:
        return None
    t = math.tan(elevation * RAD)
    near, far = 0.0, math.inf
    near = max(near, (box.bottom - box.height) * c / t)
    far = min(far, (box.top - box.height) * c / t)
    # Deeper in, the line crosses the opening further to the side it comes from (right of the middle: positive).
    tan_d = math.tan(d)
    if tan_d > 1e-9:
        far = min(far, (box.width / 2 - box.offset) / tan_d)
    elif tan_d < -1e-9:
        far = min(far, (box.width / 2 + box.offset) / -tan_d)
    if box.blocked:
        near = max(near, (box.block_height - box.height) * c / t - box.block_distance)
    return (near, far) if far >= near else None


def sunlight(box: SightBox, lon_lat: Sequence[float], ms: float) -> str:
    """Where the sun shines at a moment: into the point (中まで), on the opening only (口だけ), or neither (日陰)."""
    if not is_box(box):
        return box.sunlight(lon_lat, ms)
    elevation, azimuth = sun_angles(lon_lat, ms)
    if sees(box, azimuth, elevation):
        return SUN_IN
    if elevation <= 0:
        return SUN_NONE
    c = math.cos(off_facing(box, azimuth) * RAD)
    if c <= 1e-9:
        return SUN_NONE
    if box.blocked and box.top + box.block_distance / c * math.tan(elevation * RAD) < box.block_height:
        return SUN_NONE
    return SUN_OPENING


@dataclass
class SightPass:
    """One pass of the imaging plan, as the window sees it."""
    #: The pass (core/plan/access.Opportunity) and its satellite (SatelliteSpec).
    op: object
    sat: object
    inside: bool
    #: Within a degree of the window's edge.
    edge: bool = False
    #: 届く奥行き (m, from and to); None outside the window.
    depth: Optional[tuple] = None
    #: The sunlight (光学 only; None for SAR and the satellites that image in any light).
    sun: Optional[str] = None
    #: 重なり (SAR through a window made from buildings): the kinds of faces at the point's range (「屋根」「壁」, [] none);
    #: None when not known (an optical pass, or the box typed in).
    overlap: Optional[list] = None


def overlap_text(overlap: Optional[list]) -> str:
    """「重なり: 屋根・壁」, 「なし」, 「—」 (not known)."""
    if overlap is None:
        return "—"
    return "なし" if not overlap else "・".join(overlap)


def sight_pass(box: SightBox, op, sat, lon_lat: Sequence[float]) -> SightPass:
    """
    A pass seen through the window: whether its line of sight is in it, how
    deep it reaches, its sunlight (光学) and, through a window made from
    buildings, what overlaps the point (SAR).
    """
    inside = sees(box, op.azimuth, op.elevation)
    if not inside:
        return SightPass(op, sat, False)
    sun = sunlight(box, lon_lat, op.time) if getattr(sat, "daylight", False) else None
    layover = None
    if getattr(sat, "sar", False) and not is_box(box):
        layover = box.overlap(op.azimuth, op.elevation, getattr(sat, "resolution", None))
    return SightPass(op, sat, True, near_edge(box, op.azimuth, op.elevation), reach(box, op.azimuth, op.elevation), sun, layover)


def depth_text(depth: Optional[tuple]) -> str:
    """「0〜2.4 m」 (届く奥行き); 「—」 for none."""
    if depth is None:
        return "—"
    far = "" if math.isinf(depth[1]) else f"{depth[1]:.1f}"
    return f"{depth[0]:.1f}〜{far} m"


def swung(op) -> bool:
    """Whether a pass is taken looking forward or back (前後の傾き), off its closest approach."""
    return bool(getattr(op, "shift", 0.0))


def squint_word(op) -> str:
    """「前 8.2°」「後 12.0°」 for a pass looking forward or back (as the imaging plan's note), "" for one across the track."""
    if not swung(op):
        return ""
    return f"{'前' if op.squint > 0 else '後'} {abs(op.squint):.1f}°"


def clock_span(times: Sequence[float], margin: float = CLOCK_MARGIN) -> tuple[str, str]:
    """
    「HH:MM」 from and to (JST) round the clocks of the moments (ms), `margin`
    minutes either side; past midnight (22:00 〜 02:00) when that is the shorter way round.
    """
    def minutes(ms):
        t = datetime.fromtimestamp(ms / 1000, tz=JST)
        return t.hour * 60 + t.minute + t.second / 60

    clocks = sorted({minutes(t) for t in times})
    if not clocks:
        return "", ""
    # The day's longest gap between them is left out.
    gaps = [((clocks[(i + 1) % len(clocks)] - c) % 1440, i) for i, c in enumerate(clocks)]
    _gap, i = max(gaps) if len(clocks) > 1 else (1440, 0)
    first, last = clocks[(i + 1) % len(clocks)], clocks[i]
    if ((last - first) % 1440) + 2 * margin >= 1439:
        return "00:00", "23:59"

    def text(m):
        m = int(m) % 1440
        return f"{m // 60:02d}:{m % 60:02d}"

    return text(math.floor(first - margin)), text(math.ceil(last + margin))


def sight_search(sats: Sequence, target: PlanTarget, options: PlanOptions, box: "SightBox", progress=None, after=None) -> tuple[list, list]:
    """
    The passes (Opportunity) of the satellites over the target, and the
    problems: the plan across the track, and for the satellites that can look
    forward or back (`maxSquint`) the plan again with the window as its
    `look`; a pass found so takes the place of the same pass across the track.
    `after(result, sats)`: what is done to each plan's result before (the
    satellites' outages, outages.leave_out).
    """
    swingers = [i for i, s in enumerate(sats) if getattr(s, "maxSquint", 0) > 0]
    share = 0.5 if swingers else 1.0
    first = plan_access(list(sats), [target], options, progress and (lambda d: progress(d * share)))
    if after is not None:
        after(first, sats)
    if not swingers:
        return list(first.opportunities), list(first.problems)
    sub = [sats[i] for i in swingers]
    through = replace(options, look=lambda _ti, _ms, azimuth, elevation: sees(box, azimuth, elevation))
    second = plan_access(sub, [target], through, progress and (lambda d: progress(share + d * share)))
    if after is not None:
        after(second, sub)
    ops = [replace(op, satellite=swingers[op.satellite]) for op in second.opportunities]
    problems = list(first.problems) + [p for p in second.problems if p not in first.problems]
    return with_swung(first.opportunities, ops, set(swingers)), problems


def with_swung(straight: Sequence, swung_ops: Sequence, swingers: set) -> list:
    """
    The passes across the track, those of the satellites that look forward or
    back (`swingers`, their numbers) left out where the plan through the window
    found the same pass (its closest approach within SAME_PASS), with those found so; by time.
    """
    def found(op) -> bool:
        return any(o.satellite == op.satellite and abs(o.time - o.shift - op.time) < SAME_PASS for o in swung_ops)

    kept = [op for op in straight if not (op.satellite in swingers and found(op))]
    return sorted([*kept, *swung_ops], key=lambda o: o.time)


def pass_time(ms: float) -> str:
    """「12/03 11:43」 (日本時間, or UTC: core/time_display.py)."""
    return time_display.text(ms, "%m/%d %H:%M")


def _name(sat) -> str:
    return f"{sat.name}（{sat.mode}）" if getattr(sat, "mode", "") else sat.name


def note_of(box: SightBox, label: str, picks: Sequence[SightPass], target_id: str = "") -> str:
    """
    The note of a request made from passes in the window: the box and its
    window, then the passes (2 lines); first the target's id when it is saved
    (TBL_SIGHT_TARGET, tsudo 2026-11-29: the request table unchanged, the id in the note).
    """
    head = f"見通し（{label}）: {box_text(box)}。窓は{window_text(box)}。" if label else f"見通し: {box_text(box)}。窓は{window_text(box)}。"
    if target_id:
        head = f"見通しの対象: {target_id}\n" + head
    ordered = sorted(picks, key=lambda p: p.op.time)
    parts = [f"{pass_time(p.op.time)} {_name(p.sat)}（入射角 {p.op.incidence:.1f}°{'、' + squint_word(p.op) if swung(p.op) else ''}"
             f"{'、重なり ' + overlap_text(p.overlap) if p.overlap else ''}）" for p in ordered[:NOTE_PASSES]]
    more = f" ほか {len(ordered) - NOTE_PASSES} 回" if len(ordered) > NOTE_PASSES else ""
    return head + ("\n見通しから: " + "、".join(parts) + more if parts else "")


@dataclass
class SightAsk:
    """What a request made from passes in the window asks for, in the request's own words (撮像依頼の条件)."""
    #: 「昇交」「降交」, or 「任意」 when the passes chosen go both ways.
    orbit_dir: str = "任意"
    #: 「右」「左」, or 「任意」.
    look_side: str = "任意"
    #: The incidence (whole degrees) in the window along the passes' lines of sight, each pass chosen inside.
    incidence_min: Optional[float] = None
    incidence_max: Optional[float] = None
    note: str = ""
    #: What the person is told before the form opens (the conditions are looser than the window).
    warnings: tuple = ()
    #: For passes looking forward or back: 「時刻」 and their clock (JST 「HH:MM」), CLOCK_MARGIN minutes either side.
    time_of_day: str = "任意"
    time_from: str = ""
    time_to: str = ""

    @property
    def swung(self) -> bool:
        """Whether it is the request of passes looking forward or back (by the clock, no angles)."""
        return self.time_of_day == BY_CLOCK

    def fill(self) -> dict:
        """The request's fields it sets (ImagingRequest's names)."""
        fields = {"orbit_dir": self.orbit_dir, "look_side": self.look_side, "incidence_min": self.incidence_min,
                  "incidence_max": self.incidence_max, "note": self.note}
        if self.swung:
            fields.update(time_of_day=self.time_of_day, time_from=self.time_from, time_to=self.time_to)
        return fields


def ask_of(box: SightBox, label: str, picks: Sequence[SightPass], target_id: str = "") -> SightAsk:
    """
    The conditions of a request for the passes chosen (all in the window):
    their orbit direction and look side when they share one, and the
    incidence the window allows along their lines of sight, rounded inwards
    to whole degrees but never past a pass chosen. The daily plan file then
    keeps the passes that come in the same way. Passes looking forward or back
    ask for their clock instead of the incidence (their closest approach is
    outside the window); `asks_of` makes them a request of their own.
    """
    picks = [p for p in picks if p.inside]
    ask = SightAsk(note=note_of(box, label, picks, target_id))
    if not picks:
        return ask
    ways = {p.op.ascending for p in picks}
    sides = {p.op.side for p in picks}
    warnings = []
    if len(ways) == 1:
        ask.orbit_dir = "昇交" if next(iter(ways)) else "降交"
    if len(sides) == 1 and next(iter(sides)) in ("left", "right"):
        ask.look_side = "右" if next(iter(sides)) == "right" else "左"
    alike = len(ways) == 1 and len(sides) == 1
    if not alike:
        warnings.append("選んだ撮像機会の軌道方向か観測方向が一致していないため、その条件は「任意」に変更。窓の外を通るパスも候補になる可能性あり"
                        "")
    if any(swung(p.op) for p in picks):
        ask.time_of_day = BY_CLOCK
        ask.time_from, ask.time_to = clock_span([p.op.time for p in picks])
        ask.warnings = tuple(warnings)
        return ask
    spans = [elevation_range(box, p.op.azimuth) for p in picks]
    spans = [(90 - s[1], 90 - s[0]) for s in spans if s is not None]
    if alike:
        low, high = max(s[0] for s in spans), min(s[1] for s in spans)
        if low > high:
            low, high = min(s[0] for s in spans), max(s[1] for s in spans)
    else:
        low, high = min(s[0] for s in spans), max(s[1] for s in spans)
    chosen = [p.op.incidence for p in picks]
    ask.incidence_min = float(min(math.ceil(low - 1e-9), math.floor(min(chosen))))
    ask.incidence_max = float(max(math.floor(high + 1e-9), math.ceil(max(chosen))))
    ask.warnings = tuple(warnings)
    return ask


def asks_of(box: SightBox, label: str, picks: Sequence[SightPass], target_id: str = "") -> list[SightAsk]:
    """
    The requests for the passes chosen: one for those across the track, one
    for those looking forward or back (two when both are chosen; the angles of
    the one would leave the other out).
    """
    picks = [p for p in picks if p.inside]
    groups = [[p for p in picks if not swung(p.op)], [p for p in picks if swung(p.op)]]
    return [ask_of(box, label, g, target_id) for g in groups if g]
