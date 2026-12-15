"""
ありえない移動 (tsudo 2026-12-15, 点検: 「カスタム属性にスピードがある種別は、それを
もとに計算してもいいかもね」「個別のみの判定でいいからね」): a known individual
(個体, its records' MEMBER_ID) recorded somewhere it could not have got to
since (or from) its record just before (after) it in image time.

- Only records of a known individual: one seen there (not 消失・不可), one
  thing (not 数量 2 or more), with its image's time. Records of other
  things (対象物) naming the same individual are compared too: the
  individual is one ship, whatever 対象物 it was recorded as.
- Its top speed: the specification 「最大速度」 or 「最大速力」 (SPEED_FIELDS,
  `assignments.checks.speedFields`), the individual's own, else its class's
  or the nearest above (as the 諸元 are inherited); its unit as the value
  says (「30 kn」), else as its field says, else km/h. The top, not the
  usual speed: one at its usual speed would be said to have gone too fast
  whenever it hurried.
- Too far: farther than top speed × (1 + margin) × the time between, plus
  the slack of where records are placed (an image a little off: `place_m`).
  Two places at the same time farther apart than that slack are too far
  without any top speed.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional, Sequence

from .geo import get_distance
from .model import Observation, quantity_of
from .size_match import spec_number
from .taxonomy import SpecField, Taxon, default_member_id, fields_at, find, known_fields, specs_of

#: The specification fields read as a top speed (the first said, nearest the individual, counts).
SPEED_FIELDS = ("最大速度", "最大速力")
#: How much faster than its top speed (percent) a thing is still taken to have gone (a top speed rounded down, a time a little off).
SPEED_MARGIN = 10.0
#: How far (m) two records of one thing may be apart with no time between (an image a little off, a click a little off).
PLACE_METRES = 300.0
#: How far before and after an image (days) the 点検 reads an individual's records (a shared store; past that, anything
#: could have got anywhere).
LOOK_DAYS = 30

#: Units a speed is said in (as written, width and case aside), km/h of one; the first found in the text counts.
_UNITS = [
    (re.compile(r"マッハ|mach"), 1225.0),
    (re.compile(r"km/h|kmh|km/時|kph|キロ毎時|時速"), 1.0),
    (re.compile(r"ノット|knots?|kts?|kn|節"), 1.852),
    (re.compile(r"m/s|m/秒|メートル毎秒|秒速"), 3.6),
    (re.compile(r"mph|マイル毎時"), 1.609344),
]


def _unit_kmh(text: str) -> Optional[float]:
    """km/h of one of the unit the text says first (None when it says none)."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    found = [(m.start(), per) for pattern, per in _UNITS for m in [pattern.search(text)] if m]
    return min(found)[1] if found else None


def speed_kmh(value: Optional[str], unit: Optional[str] = None) -> Optional[float]:
    """
    A speed as written (「30」「約 30 kn」「マッハ 2.2」「時速 900 km」) in km/h:
    its unit as the value says, else `unit` (its field's), else km/h. None
    when it says no number above 0.
    """
    n = spec_number(value)
    if n is None:
        return None
    per = _unit_kmh(value or "") or _unit_kmh(unit or "") or 1.0
    return n * per


@dataclass(frozen=True)
class TopSpeed:
    """A known individual's top speed."""
    kmh: float
    #: As its specification says (「最大速力 30 kn」).
    text: str


def _id_paths(taxa: Iterable[Taxon]) -> dict[str, tuple[list[str], str]]:
    """Known individuals by their ids (their own, and the one their class and name make): (class path, name)."""
    out: dict[str, tuple[list[str], str]] = {}
    for t in taxa:
        for name in t.members or []:
            m = t.member(name)
            for i in (m.id, default_member_id(t.path, name)):
                if i:
                    out.setdefault(i, (list(t.path), name))
    return out


def top_speeds(taxa: Sequence[Taxon], member_ids: Iterable[str], base: Sequence[SpecField] = (),
               names: Sequence[str] = SPEED_FIELDS) -> dict[str, TopSpeed]:
    """
    The top speeds of some known individuals (by id): the first of `names`
    said by the individual itself, else by its class or the nearest above
    it. Those with none (or not in the classification) are left out.
    """
    items = list(taxa)
    wanted = [i for i in dict.fromkeys(member_ids) if i]
    if not wanted or not names:
        return {}
    by_id = _id_paths(items)
    known = {f.name: f for f in known_fields(base, items)}
    out: dict[str, TopSpeed] = {}
    for member_id in wanted:
        if member_id not in by_id:
            continue
        path, name = by_id[member_id]
        units = {x.field.name: x.field.unit for x in fields_at(base, items, path, name)}
        said: Optional[tuple[str, str]] = None
        t = find(items, path)
        own = specs_of(t.member(name).specs) if t is not None else None
        for n in names:
            if own and own.get(n):
                said = (n, own[n])
                break
        for d in range(len(path), 0, -1):
            if said:
                break
            c = find(items, path[:d])
            specs = specs_of(c.specs) if c is not None else None
            said = next(((n, specs[n]) for n in names if specs and specs.get(n)), None)
        if not said:
            continue
        field_name, value = said
        unit = units.get(field_name) or (known[field_name].unit if field_name in known else None)
        kmh = speed_kmh(value, unit)
        if kmh is None:
            continue
        shown = value.strip() if _unit_kmh(value) or not unit else f"{value.strip()} {unit}"
        out[member_id] = TopSpeed(kmh, f"{field_name} {shown}")
    return out


def compared(o: Observation) -> bool:
    """Whether a record is one a move is judged by: a known individual seen there, one thing, its image's time known."""
    return bool(o.member_id) and o.deleted_at is None and o.image_time is not None and quantity_of(o) == 1


@dataclass(frozen=True)
class Move:
    """One record of an individual too far from another of it."""
    record: Observation
    other: Observation
    #: m between them.
    distance: float
    #: ms from the other to the record (below 0: the other is after it).
    gap: int
    #: km/h it would have had to go (None at the same time).
    needed: Optional[float]
    top: Optional[TopSpeed]

    @property
    def before(self) -> bool:
        return self.gap > 0


def too_far(record: Observation, other: Observation, top: Optional[TopSpeed], margin: float = SPEED_MARGIN,
            place_m: float = PLACE_METRES) -> Optional[Move]:
    """The move from `other` to `record` when it could not have been made (None when it could, or nothing says)."""
    if record.image_time is None or other.image_time is None:
        return None
    gap = record.image_time - other.image_time
    d = get_distance((other.lon, other.lat), (record.lon, record.lat))
    if d <= place_m:
        return None
    if gap == 0:
        return Move(record, other, d, 0, None, top)
    if top is None:
        return None
    hours = abs(gap) / 3_600_000
    if d <= top.kmh * 1000 * (1 + max(0.0, margin) / 100) * hours + place_m:
        return None
    return Move(record, other, d, gap, d / 1000 / hours, top)


def moves_of(record: Observation, records: Iterable[Observation], top: Optional[TopSpeed], margin: float = SPEED_MARGIN,
             place_m: float = PLACE_METRES, same_image: bool = True) -> list[Move]:
    """
    What is too far for `record` (one compared): its individual's records
    at the same time, and those just before and just after it (each the
    nearest in time; all of that time when several). `same_image` False
    leaves out those of its own image (said otherwise: 同じ対象物を 2 回).
    """
    if not compared(record):
        return []
    rows = [o for o in records if o.id != record.id and o.member_id == record.member_id and compared(o)
            and (same_image or o.image_id != record.image_id)]
    t = record.image_time
    earlier = [o.image_time for o in rows if o.image_time < t]
    later = [o.image_time for o in rows if o.image_time > t]
    times = {t, *([max(earlier)] if earlier else []), *([min(later)] if later else [])}
    out = []
    for o in sorted((o for o in rows if o.image_time in times), key=lambda o: (o.image_time, o.created_at)):
        move = too_far(record, o, top, margin, place_m)
        if move is not None:
            out.append(move)
    return out


def distance_text(m: float) -> str:
    """「850 m」「1.2 km」「120 km」."""
    if m < 1000:
        return f"{m:.0f} m"
    km = m / 1000
    return f"{km:.1f} km" if km < 10 else f"{km:,.0f} km"


def span_text(ms: int) -> str:
    """「45 分」「2 時間 10 分」「3 日 4 時間」."""
    minutes = max(1, round(abs(ms) / 60_000))
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} 日" + (f" {hours} 時間" if hours else "")
    if hours:
        return f"{hours} 時間" + (f" {mins} 分" if mins else "")
    return f"{mins} 分"


def _when(ms: Optional[int]) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%m/%d %H:%M") if ms is not None else ""


def move_text(move: Move) -> str:
    """What the 点検 says of a move (「かが が 2 時間で 150 km 移動（時速 75 km、最大速力 30 kn。前の記録: 12/14 09:30・鈴木 さん）」)."""
    o, x = move.record, move.other
    name = o.object_name or "（名前なし）"
    by = f"・{x.recorded_by} さん" if x.recorded_by else ""
    if move.needed is None:
        where = x.image_name or x.image_id
        return f"{name} が同じ時刻に {distance_text(move.distance)} 離れた 2 か所（もう一方: {where}{by}）"
    side = "前" if move.before else "後"
    top = f"、{move.top.text}" if move.top else ""
    return (f"{name} が {span_text(move.gap)}で {distance_text(move.distance)} 移動（時速 {move.needed:,.0f} km{top}。"
            f"{side}の記録: {_when(x.image_time)}{by}）")
