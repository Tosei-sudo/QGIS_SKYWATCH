"""
What the records say over time, as the viewer (observations.ts): a thing's
flow (流れ) in image-time order, the things of other images that may still
be in this one (継続), the things that may be the one at a place (同一候補),
and a thing measured by its front and rear (2 点).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Collection, Iterable, Optional, Sequence

from .candidates import open_candidates
from .geo import bearing, get_distance, js_round, offset, to_fixed
from .model import GONE, MATCH_METRES, AWAY, Observation, new_observation_id, quantity_of
from .taxonomy import kind_of, path_of, within

#: Farther than this (m) between two records counts as having moved.
MOVE_METRES = 30.0


def time_key(o: Observation) -> int:
    """When a record sits in a flow: its image's time, else when it was made."""
    return o.image_time if o.image_time is not None else o.created_at


def _by_time(o: Observation) -> tuple[int, int]:
    return (time_key(o), o.created_at)


def living(records: Iterable[Observation]) -> list[Observation]:
    """The records that count (not deleted)."""
    return [o for o in records if o.deleted_at is None]


def away_ids(records: Iterable[Observation]) -> set[str]:
    """
    The ids of the 不在 records (model.AWAY): living records saying a thing
    was not there (not 不可) other than the first one after it was seen (its
    消失, when it went). Before it was first seen (not come yet) and after its
    消失 until it is seen again (still away): 不在. A 不可 record says nothing
    either way. In image-time order: an image registered late changes which
    one is the 消失, the records stay as they are (tsudo 2026-12-18: 「画像
    登録の前後により同じものが2回消失になる」).
    """
    things: dict[str, list[Observation]] = {}
    for o in living(records):
        if not o.unseen:
            things.setdefault(o.object_id, []).append(o)
    out: set[str] = set()
    for rows in things.values():
        rows.sort(key=_by_time)
        seen = False
        for o in rows:
            if not o.present and not seen:
                out.add(o.id)
            seen = o.present
    return out


def _distance(a: Observation, b: Observation) -> float:
    return get_distance((a.lon, a.lat), (b.lon, b.lat))


@dataclass
class FlowStep:
    """A stretch of a flow: one activity (or absence, or 不可) over consecutive images."""
    activity: str
    present: bool
    start: int
    end: int
    count: int
    #: How far (m) the thing had moved since the step before, at the step's first record.
    moved: Optional[float]
    observations: list[Observation] = field(default_factory=list)
    #: 不可: why it could not be seen in these images ('' when it was looked at).
    unseen: str = ""
    #: 数量 in these images (a change starts a new step; 1 for one thing, 0 for 消失 and 不可).
    quantity: int = 1
    #: 不在 (not come yet, or still away), not 消失 (its going: away_ids); only when `present` is False and not 不可.
    away: bool = False


@dataclass
class ObjectFlow:
    """A thing's flow: its records in image-time order, and what they say."""
    object_id: str
    name: str
    kind: str
    observations: list[Observation]
    first: int
    last: int
    #: The images it was seen in.
    seen: int
    #: The activity of the latest record that looked at it (not 不可), and whether it was there then.
    activity: str
    present: bool
    #: The path length (m) between the places it was seen.
    distance: float
    steps: list[FlowStep]
    #: Why it could not be seen in the latest image, when its latest record is 不可 ('' otherwise).
    unseen: str = ""
    #: 数量 of its latest record that looked (1 for one thing, 0 when it was gone then).
    quantity: int = 1
    #: Its latest record that looked says 不在 (away_ids: not come yet, or still away after its 消失), not 消失.
    away: bool = False

    def quantities(self) -> list[int]:
        """数量 as it went, image by image where it was seen (a change at a time: 30, 22, 31); [] when always one thing."""
        out: list[int] = []
        for o in self.observations:
            n = quantity_of(o)
            if n and (not out or out[-1] != n):
                out.append(n)
        return out if any(n >= 2 for n in out) else []


def flow_of(records: Iterable[Observation], away: Optional[Collection[str]] = None) -> ObjectFlow:
    """
    The flow of one thing (its living records, any order). `away`: the ids of the 不在 records when worked out from
    more of its records than these (a period's, 報告書); None: from these (away_ids).
    """
    rows = sorted(records, key=_by_time)
    last = rows[-1]
    early = away_ids(rows) if away is None else set(away)
    steps: list[FlowStep] = []
    path = 0.0
    previous: Optional[Observation] = None
    for o in rows:
        moved = _distance(previous, o) if previous is not None and o.present and previous.present else None
        if moved is not None:
            path += moved
        step = steps[-1] if steps else None
        # A 不在 after its 消失 is a step of its own (2026-12-18): the going once, then still away.
        same = (step is not None and step.present == o.present and step.unseen == o.unseen and (not o.present or step.activity == o.activity)
                and step.away == (o.id in early) and step.quantity == quantity_of(o) and not (moved is not None and moved > MOVE_METRES))
        if same:
            step.end = time_key(o)
            step.count += 1
            step.observations.append(o)
        else:
            steps.append(FlowStep(o.activity if o.present else "", o.present, time_key(o), time_key(o), 1, moved if steps else None, [o],
                                  o.unseen, quantity_of(o), o.id in early))
        if o.present:
            previous = o
    # The name and kind as last written; the kind as deep as any record knows it below that (one image may tell only 「船舶」).
    named = next((o for o in reversed(rows) if o.object_name), last)
    written = next((o for o in reversed(rows) if o.kind), named)
    kind = written.kind
    for o in rows:
        if o.kind != kind and within(o.kind, path_of(kind)) and len(path_of(o.kind)) > len(path_of(kind)):
            kind = o.kind
    # What is known of it now: its latest record that looked (a 不可 one says nothing of it).
    known = next((o for o in reversed(rows) if not o.unseen), None)
    return ObjectFlow(
        object_id=last.object_id,
        name=named.object_name or last.object_id,
        kind=kind_of(path_of(kind)),
        observations=rows,
        first=time_key(rows[0]),
        last=time_key(last),
        seen=sum(1 for o in rows if o.present),
        activity=known.activity if known else "",
        present=known.present if known else True,
        distance=path,
        steps=steps,
        unseen=last.unseen,
        quantity=quantity_of(known) if known else 1,
        away=known is not None and known.id in early,
    )


def _groups(records: Iterable[Observation]) -> dict[str, list[Observation]]:
    groups: dict[str, list[Observation]] = {}
    for o in records:
        groups.setdefault(o.object_id, []).append(o)
    return groups


def flows(records: Iterable[Observation], away: Optional[Collection[str]] = None) -> list[ObjectFlow]:
    """Every thing's flow (from living records), the most recently seen first (`away`: as flow_of)."""
    out = [flow_of(g, away) for g in _groups(living(records)).values()]
    return sorted(out, key=lambda f: (-f.last, f.name))


@dataclass
class CarryOver:
    """A thing recorded in another image that may be in this one too."""
    #: Its nearest record in time.
    source: Observation
    #: 'before' (an earlier image) or 'after'.
    side: str


@dataclass
class ImageRef:
    """An image as the records see it."""
    id: str
    name: str = ""
    time: Optional[int] = None
    #: 衛星名, '' when not known.
    satellite: str = ""
    #: 機密区分 (a level's name), '' when not known.
    level: str = ""


def carry_overs(records: Iterable[Observation], image: ImageRef, inside: Optional[Callable[[float, float], bool]] = None) -> list[CarryOver]:
    """
    What may still be there in an image: each thing not yet recorded in it,
    by its nearest record in time — an earlier one first, else a later one —
    unless that record says it had gone. `inside` limits them to a place
    (the image's footprint). A 不可 record says nothing of the thing: the
    nearest record that looked at it is the one. Nor does an earlier 不在
    (away_ids): on an image between a 不在 before the thing was first seen and
    that first sighting, the thing is carried from the later one (tsudo
    2026-12-18); a later 不在 says it was not there yet at this time either.
    A 不在 after its 消失 stops it as the 消失 does.
    """
    here: set[str] = set()
    others: dict[str, list[Observation]] = {}
    for o in living(records):
        if o.image_id == image.id:
            here.add(o.object_id)
        elif not o.unseen:
            others.setdefault(o.object_id, []).append(o)
    out: list[CarryOver] = []
    for object_id, rows in others.items():
        if object_id in here:
            continue
        rows.sort(key=_by_time)
        early = away_ids(rows)
        before = rows if image.time is None else [o for o in rows if time_key(o) <= image.time]
        later = rows[len(before):]
        seen_before = [o for o in before if o.id not in early]
        pick = CarryOver(seen_before[-1], "before") if seen_before else CarryOver(later[0], "after") if later else None
        if pick is None or not pick.source.present:
            continue
        if inside is not None and not inside(pick.source.lon, pick.source.lat):
            continue
        out.append(pick)
    return sorted(out, key=lambda c: c.source.object_name)


def absent_word_of(carried: Iterable[CarryOver]) -> str:
    """
    What recording things carried over as not there is called: 「不在」 when
    all are of images after (not come yet), 「消失」 when all were seen before,
    「消失・不在」 when both (tsudo 2026-12-18).
    """
    sides = {c.side for c in carried}
    if sides == {"after"}:
        return AWAY
    return f"{GONE}・{AWAY}" if "after" in sides else GONE


def carried_into(source: Observation, image: ImageRef, now: Optional[int] = None, **changes: Any) -> Observation:
    """
    A copy of `source` for another image (the same thing: its place, kind, activity, 確度, size, 数量, building, note
    and 可動部), stamped now. Gone or 不可 there (`present` False, `unseen`): without its activity, note and parts,
    which were of the thing seen (`changes` say otherwise when given).
    """
    now = now_ms() if now is None else now
    seen = changes.get("present", source.present) and not changes.get("unseen")
    # Its note and parts (可動部) too (tsudo 2026-12-17: 「継続のとき、備考とか活動とかそのへんも引き継いて欲しい」, and on
    # the card 「可動部も行の継続で引き継ぐ」: before, only the form's 継続 had them, 2026-12-01).
    # Its pixels are the other image's: found again in this one when saved (book._placed); its 衛星名 this image's.
    # Its 候補の種別 while not settled (a thing found out since is that thing: its candidates stay on the records read so).
    # Not its AI result (a person carried it: the result was on the other image) nor its 確認の状態 (a new record of
    # this image, 作業中 until reviewed: book._reviewed).
    return replace(source, **{"unseen": "", "pixel_x": None, "pixel_y": None, "image_file": "",
                              "candidates": open_candidates(source), "ai": None, "review_state": "",
                              **({} if seen else {"activity": "", "note": "", "parts": ()}), **changes},
                   id=new_observation_id(),
                   image_id=image.id, image_name=image.name, satellite=image.satellite, level=image.level,
                   image_time=image.time, created_at=now, updated_at=now, deleted_at=None)


#: How near (degrees, about 1 cm) a record is to an earlier one of its thing to stand at its place (継続 copies it).
SAME_PLACE = 1e-7


def carried_places(records: Iterable[Observation]) -> set[str]:
    """
    The ids of the records (not deleted) whose place was carried from another
    image: the place of an earlier record of the same thing on another image
    (「継続」「すべて継続」 copy it, carried_into), not found on this one. Their
    pixel is where that place lies on their image as the person has lined it
    up (位置ずらし・クイック幾何補正), found again when it is lined up anew
    (tsudo 2026-12-04: 「継続のはこと実の画像がずれてたら、間違ったところに着く」).
    A record placed on its image (clicked, moved, measured, an AI result) is
    elsewhere: its pixel is where it was put on the picture.
    """
    return set(carried_from(records))


def carried_from(records: Iterable[Observation]) -> dict[str, str]:
    """{the id of a record whose place was carried (carried_places): the image it was carried from (the earliest record there)}."""
    by_thing: dict[str, list[Observation]] = {}
    for o in records:
        by_thing.setdefault(o.object_id, []).append(o)
    out: dict[str, str] = {}
    for rows in by_thing.values():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda o: (o.created_at or 0, o.id))
        for i, o in enumerate(rows):
            if o.deleted_at is not None:
                continue
            e = next((e for e in rows[:i] if e.image_id != o.image_id and abs(e.lon - o.lon) <= SAME_PLACE
                      and abs(e.lat - o.lat) <= SAME_PLACE), None)
            if e is not None:
                out[o.id] = e.image_id
    return out


@dataclass
class MatchCandidate:
    """A thing recorded in other images that may be the one at a place (同一候補)."""
    object_id: str
    name: str
    kind: str
    #: The record it is judged by: its nearest in time where it was seen.
    source: Observation
    #: How far (m) that record is from the place.
    distance: float
    #: Lower is likelier.
    score: float
    #: Why it is offered: 「120 m」「同じ分類」「長さ ±4%」…
    reasons: list[str]


def _heading_gap(a: float, b: float) -> float:
    d = abs(math.fmod(math.fmod(a - b, 360) + 360, 360))
    return min(d, 360 - d)


def match_candidates(records: Iterable[Observation], image: ImageRef, lon: float, lat: float, kind: str = "",
                     length: Optional[float] = None, heading: Optional[float] = None,
                     radius: float = MATCH_METRES, limit: int = 5) -> list[MatchCandidate]:
    """
    The things recorded in other images (not yet in this one) that may be the
    one at a place, likeliest first: near (within `radius` m) where they were
    last seen (the nearest record in time, an earlier one first), of the same
    class, of a like length and heading, and seen not long before.
    """
    here: set[str] = set()
    others: dict[str, list[Observation]] = {}
    for o in living(records):
        if o.image_id == image.id:
            here.add(o.object_id)
        elif o.present:
            others.setdefault(o.object_id, []).append(o)
    mine = path_of(kind or "")
    out: list[MatchCandidate] = []
    for object_id, rows in others.items():
        if object_id in here:
            continue
        rows.sort(key=_by_time)
        before = rows if image.time is None else [o for o in rows if time_key(o) <= image.time]
        source = before[-1] if before else rows[0]
        d = get_distance((source.lon, source.lat), (lon, lat))
        if d > radius:
            continue
        flow = flow_of(rows)
        reasons = [f"{to_fixed(d / 1000, 1)} km" if d >= 1000 else f"{js_round(d)} m"]
        score = d / radius
        # The class: the same one (or one above or below it) counts for it, a sibling of the same top class a little against it, another top class against it, an unknown one a little.
        theirs = path_of(flow.kind)
        if mine and theirs:
            if within(flow.kind, mine) or within(kind_of(mine), theirs):
                reasons.append("同じ分類" if kind_of(mine) == flow.kind else "同系の分類")
                score -= 0.1
            else:
                score += 0.4 if mine[0] == theirs[0] else 1
        else:
            score += 0.2
        if length is not None and length > 0 and source.length is not None and source.length > 0:
            gap = abs(length - source.length) / max(length, source.length)
            score += min(1, gap * 2)
            reasons.append(f"長さ {'同じ' if gap < 0.005 else f'±{js_round(gap * 100)}%'}")
        if heading is not None and source.heading is not None:
            gap = _heading_gap(heading, source.heading)
            score += gap / 180 * 0.3
            if gap <= 20:
                reasons.append(f"向き差 {js_round(gap)}°")
        # Seen long before (or after): a little less likely.
        if image.time is not None and source.image_time is not None:
            score += min(1, abs(image.time - source.image_time) / (30 * 86_400_000)) * 0.2
        out.append(MatchCandidate(object_id, flow.name, flow.kind, source, d, score, reasons))
    out.sort(key=lambda c: (c.score, c.distance))
    return out[:limit]


@dataclass
class Measure:
    """A thing measured by points: its centre, length (m) and heading (rear to front), and its width (m) from three or four."""
    lon: float
    lat: float
    length: float
    heading: float
    width: Optional[float] = None


def two_point(front: Sequence[float], rear: Sequence[float]) -> Measure:
    """A thing measured by two points, its front then its rear."""
    length = get_distance(rear, front)
    heading = bearing(rear, front)
    # The point halfway along.
    lon, lat = offset(rear, length / 2, math.radians(heading))
    return Measure(lon, lat, length, heading)


def across(rear: Sequence[float], heading: float, place: Sequence[float]) -> float:
    """How far (m) a place is from the line through the rear along the heading: + to the right (starboard), - to the left."""
    d = get_distance(rear, place)
    if d == 0:
        return 0.0
    return d * math.sin(math.radians(bearing(rear, place) - heading))


def side_points(front: Sequence[float], rear: Sequence[float], sides: Sequence[Sequence[float]]) -> Measure:
    """
    A thing measured by its rear and front, then one side (three points: as
    wide again on the other side) or both sides (four points: the centre
    moves halfway between them). Two points when no side is given.
    """
    m = two_point(front, rear)
    if not sides or m.length <= 0:
        return m
    gaps = [across(rear, m.heading, p) for p in sides[:2]]
    if len(gaps) == 1:
        width = 2 * abs(gaps[0])
        return replace(m, width=width if width > 0 else None)
    width = abs(gaps[0] - gaps[1])
    shift = (gaps[0] + gaps[1]) / 2
    lon, lat = offset((m.lon, m.lat), shift, math.radians(m.heading + 90)) if shift else (m.lon, m.lat)
    return Measure(lon, lat, m.length, m.heading, width if width > 0 else None)


def ends_of(lon: float, lat: float, length: Optional[float], heading: Optional[float]) -> Optional[tuple[list[float], list[float]]]:
    """The front and rear (lon, lat) of a measured record; None when it is a point."""
    if length is None or heading is None or not length > 0:
        return None
    centre = (lon, lat)
    return offset(centre, length / 2, math.radians(heading)), offset(centre, length / 2, math.radians(heading + 180))


def outline_of(lon: float, lat: float, length: Optional[float], width: Optional[float],
               heading: Optional[float]) -> Optional[list[list[float]]]:
    """
    The corners (lon, lat) of a record measured with its width: rear left,
    front left, front right, rear right; None without length, width and heading.
    """
    if length is None or width is None or heading is None or not length > 0 or not width > 0:
        return None
    centre = (lon, lat)
    out = []
    for along, side in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        end = offset(centre, length / 2, math.radians(heading if along > 0 else heading + 180))
        out.append(offset(end, width / 2, math.radians(heading + 90 * side)))
    return out


def heading_text(deg: Optional[float]) -> str:
    """`045°`"""
    return "" if deg is None else f"{js_round(deg) % 360:03d}°"


def next_name(kind: str, taken: Iterable[str]) -> str:
    """The next free name of a kind (its deepest class): 船舶-1, 〇〇級-2…"""
    path = path_of(kind)
    base = path[-1] if path else "対象物"
    prefix = base + "-"
    top = 0
    for name in taken:
        if name.startswith(prefix) and name[len(prefix):].isdigit() and name[len(prefix):].isascii():
            top = max(top, int(name[len(prefix):]))
    return f"{base}-{top + 1}"


def now_ms() -> int:
    return int(time.time() * 1000)
