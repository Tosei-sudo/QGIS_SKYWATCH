"""
可動部 (作り直し 2026-12-01: tsudo 「対象の分類の平面図があって、可動部が選べて、そこがどういう状態かを記録できる」
「地図上に表示できる必要はない」「角度の記録だけじゃなく、例えばドアの開閉とか」; 平面図は 「プラグインで描く」).

A class of the classification can have a plan (平面図): its thing seen from above, its front to the right, drawn in the
plugin. An outline (from a template: 船・航空機・車両・建物, then changed by hand) and its parts' shapes:

- 四角 (rect) and 丸 (circle): a door, a hatch, a ramp: their states (開・閉・半開), each with a colour;
- 回る部品 (turn): a boom, a turret, an antenna: its angle from the thing's front (clockwise seen from above:
  右 90° is the thing's right), and its states too (起立・伏せ);
- 移動部品 (rail, 2026-12-23, tsudo 「移動部品って感じで、レール上の位置みたいな記録をしたい」): a gantry crane, a sliding roof: how
  far along its rail it is (0–100% from the rail's first end, so that rails of different lengths compare; in metres too
  when the rail's length is given), its states, and the angle of its arm when it has one. Places on the rail can be named
  (定位置: 格納位置), as can its ends (陸側・海側, or 閉・開 for a sliding door). Two parts on one rail each have the rail;
- one number a part may have (仰角 °);
- a part with none of these is a 目印 (居住区): drawn, not recorded.

A class without a plan of its own has the one of the nearest class above it; one of its own starts as a copy of
that one (its parts keep their ids, so the records of both are counted together).

A known individual (既知の個体) can have a plan of its own too (tsudo 2026-12-23: 「個体ごとに平面図が少し異なるときに対応したい」;
「分類の写しを丸ごと持つ」): a whole one, started as a copy of its class's, in place of it (`plan_at` with its name). How it
differs from its class's now is only worked out to be shown (`plan_diff`): nothing of it is kept.

A record keeps what was seen of each part (PartValue; nothing for a part not looked at: 「記録なし」, never 「不明」); a
shared store keeps them as rows of their own (TBL_OBS_PART, one row a part, a table without shapes), joined to the
record by its OBS_ID. Nothing of them is drawn on the map.
"""
from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, NamedTuple, Optional, Sequence

from ..util import is_number, is_record
from .geo import js_round

#: The colours of well-known states (the same state the same colour on every part: 開 green, 閉 grey…).
STATE_COLORS = {
    "開": "#2f9e44", "開放": "#2f9e44", "閉": "#868e96", "閉鎖": "#868e96", "半開": "#f08c00",
    "起立": "#d9480f", "伏せ": "#0a9396", "格納": "#7048e8", "展開": "#d9480f",
    "上げ": "#1971c2", "下げ": "#e8590c", "下ろし": "#e8590c",
    "点灯": "#f59f00", "消灯": "#495057", "あり": "#2f9e44", "なし": "#868e96",
    "稼働": "#d9480f", "停止": "#868e96",
}
#: The colours of a part's other states, in order (checked for colour-blind readers, 2026-12-01); a state past them is
#: drawn grey (its name is always written beside it).
DEFAULT_STATE_COLORS = ("#d9480f", "#0a9396", "#7048e8", "#b08800", "#c2255c")
OTHER_STATE_COLOR = "#6b7280"
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

#: The shapes of a part on the plan.
SHAPES = {"rect": "四角", "circle": "丸", "turn": "回る部品", "rail": "移動部品"}
#: How long the JSON of a class's plan may be (the shared table's PART_PLAN is text of 4000).
PLAN_LIMIT = 4000
#: How far (degrees) a part turns to be a change.
TURN = 30.0
#: How far (% of its rail) a part moves to be a change.
MOVE = 10.0
#: How near (%) a position is to a named place of its rail to be there.
AT_PLACE = 0.5
#: How near (%) one dragged is to a named place to be put there.
SNAP_PLACE = 2.0
#: The size of a moving part drawn when its plan gives none (along the rail, across it; plan units).
BODY = (26.0, 18.0)
#: The most named places (定位置) of a rail.
MAX_STOPS = 20


def new_part_id() -> str:
    """A new part's id (kept across a rename, as a class's)."""
    return uuid.uuid4().hex[:12]


#: The namespace of the ids parts written without one get (the same name, the same id: ids need only differ in a class).
_PART_NAMESPACE = uuid.UUID("6f1f3e0a-7c55-4d55-9a49-5b8f2c1d0e21")


def default_part_id(name: str) -> str:
    """The id of a part written without one (a settings file): made from its name, so the same every time it is read."""
    return uuid.uuid5(_PART_NAMESPACE, name.strip()).hex[:12]


def _n(v: float) -> Any:
    """A plan's number as kept: whole when it is, else to 0.1."""
    v = round(float(v), 1)
    return int(v) if v.is_integer() else v


@dataclass(frozen=True)
class PartDef:
    """A movable part of a class's plan (可動部の定義)."""
    name: str
    #: Its id within the class (kept across a rename): what a record's value of it is joined by.
    id: str = ""
    #: Its states (状態の選択肢), in order; none: no 状態.
    states: tuple[str, ...] = ()
    #: Each state's colour (#rrggbb), as `states`; '' (or missing): its own (STATE_COLORS), else the default of its place.
    colors: tuple[str, ...] = ()
    #: Its shape on the plan: rect, circle or turn (its angle recorded).
    shape: str = "rect"
    #: Where it is on the plan (plan units, the front to the right, y down): rect (x, y, w, h); circle (cx, cy, r);
    #: turn (pivot x, pivot y, length); rail (x0, y0, x1, y1, …), the rail's corners from its first end. () not placed
    #: (laid out under the outline).
    at: tuple[float, ...] = ()
    #: A turning part's angle (a moving one's arm's) drawn when none is recorded (degrees from the front, clockwise).
    rest: float = 0.0
    #: Its number (仰角), and that number's unit (°); '' none.
    value_name: str = ""
    value_unit: str = ""
    #: A moving part's (rail) size on the plan: along its rail, across it.
    body: tuple[float, float] = BODY
    #: The length of a moving part's arm (plan units), its angle recorded; 0 no arm.
    arm: float = 0.0
    #: Where on its rail a moving part is drawn when no position is recorded (%).
    stand: float = 50.0
    #: The rail's ends by name (0%, 100%); '' called by where they are (船尾側・船首側).
    ends: tuple[str, str] = ("", "")
    #: The rail's real length (m); 0 not known (positions in % only).
    length_m: float = 0.0
    #: The rail's named places (定位置), by position: (name, %).
    stops: tuple[tuple[str, float], ...] = ()

    @property
    def turns(self) -> bool:
        """Whether its angle is recorded (a turning part, a moving one with an arm)."""
        return self.shape == "turn" or (self.shape == "rail" and self.arm > 0)

    @property
    def moves(self) -> bool:
        """Whether its position on a rail is recorded (a moving part)."""
        return self.shape == "rail"

    def color_of(self, state: str) -> str:
        """A state's colour (its own, a well-known state's, else the default of its place; grey past them or not offered)."""
        if state not in self.states:
            return STATE_COLORS.get(state, OTHER_STATE_COLOR)
        i = self.states.index(state)
        own = self.colors[i] if i < len(self.colors) else ""
        return own or STATE_COLORS.get(state) or (DEFAULT_STATE_COLORS[i] if i < len(DEFAULT_STATE_COLORS) else OTHER_STATE_COLOR)

    def records(self) -> bool:
        """Whether it records anything (a state, an angle or a number); one that does not is a 目印."""
        return bool(self.states or self.turns or self.moves or self.value_name)

    def placed(self) -> bool:
        if self.shape == "rail":
            return len(self.at) >= 4 and len(self.at) % 2 == 0 and all(is_number(v) for v in self.at) and self.rail_length() > 0
        need = 3 if self.shape in ("circle", "turn") else 4
        return len(self.at) == need and all(is_number(v) for v in self.at) and self.at[need - 1] > 0 and (
            self.shape != "rect" or self.at[2] > 0)

    def box(self) -> tuple[float, float, float, float]:
        """What it covers on the plan (x0, y0, x1, y1): a turning part all it can reach."""
        if not self.placed():
            return (0.0, 0.0, 0.0, 0.0)
        if self.shape == "rect":
            x, y, w, h = self.at
            return (x, y, x + w, y + h)
        if self.shape == "rail":
            reach = max(self.arm, math.hypot(*self.body) / 2)
            xs, ys = self.at[::2], self.at[1::2]
            return (min(xs) - reach, min(ys) - reach, max(xs) + reach, max(ys) + reach)
        x, y, r = self.at
        return (x - r, y - r, x + r, y + r)

    # ---- a moving part's rail ------------------------------------------------------------------------------------

    def rail(self) -> list[tuple[float, float]]:
        """The rail's corners, from its first end (0%)."""
        return list(zip(self.at[::2], self.at[1::2])) if self.shape == "rail" else []

    def rail_length(self) -> float:
        """The rail's length on the plan (plan units)."""
        points = self.rail()
        return sum(math.dist(a, b) for a, b in zip(points, points[1:]))

    def along(self, pos: Optional[float] = None) -> tuple[float, float, float]:
        """Where a position of the rail (%; None: where it is drawn) is: x, y, and the rail's direction there (degrees)."""
        points = self.rail()
        left = self.rail_length() * min(100.0, max(0.0, self.stand if pos is None else pos)) / 100
        x, y, way = (*points[0], 0.0) if points else (0.0, 0.0, 0.0)
        for a, b in zip(points, points[1:]):
            d = math.dist(a, b)
            if d == 0:
                continue
            t = min(1.0, left / d)
            x, y, way = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
            if left <= d:
                break
            left -= d
        return (x, y, way)

    def nearest(self, x: float, y: float) -> float:
        """The position (%) of the rail nearest a point of the plan."""
        points, whole = self.rail(), self.rail_length()
        best, found, before = math.inf, 0.0, 0.0
        for a, b in zip(points, points[1:]):
            d = math.dist(a, b)
            if d == 0:
                continue
            t = min(1.0, max(0.0, ((x - a[0]) * (b[0] - a[0]) + (y - a[1]) * (b[1] - a[1])) / (d * d)))
            away = math.hypot(x - a[0] - (b[0] - a[0]) * t, y - a[1] - (b[1] - a[1]) * t)
            if away < best:
                best, found = away, before + d * t
            before += d
        return 100 * found / whole if whole > 0 else 0.0

    def places(self) -> list[tuple[str, float]]:
        """The rail's places with a name, by position: its ends when named (「閉」, 「陸側の端」), and its 定位置."""
        first, last = (f"{e}の端" if e.endswith("側") else e for e in self.ends)
        taken = [p for _, p in self.stops]
        out = [(n, p) for n, p in ((first, 0.0), (last, 100.0)) if n and not any(abs(p - q) <= AT_PLACE for q in taken)]
        return sorted([*out, *self.stops], key=lambda x: x[1])

    def place_at(self, pos: float) -> str:
        """The name of the rail's place at a position ('' none there)."""
        near = [(abs(pos - p), n) for n, p in self.places() if abs(pos - p) <= AT_PLACE]
        return min(near)[1] if near else ""

    def snapped(self, pos: float) -> float:
        """A position dragged as kept: a named place near it, else whole %."""
        near = [(abs(pos - p), p) for _, p in self.places() if abs(pos - p) <= SNAP_PLACE]
        return min(near)[1] if near else float(js_round(min(100.0, max(0.0, pos))))

    def center(self) -> tuple[float, float]:
        if self.shape == "rail" and self.placed():
            return self.along()[:2]
        x0, y0, x1, y1 = self.box()
        return ((x0 + x1) / 2, (y0 + y1) / 2) if self.shape == "rect" else (self.at[0], self.at[1]) if self.placed() else (0.0, 0.0)

    def tip(self, angle: Optional[float], pos: Optional[float] = None) -> tuple[float, float]:
        """A turning part's tip at an angle (its rest one when None); a moving one's arm's, at a position of its rail."""
        if self.shape == "rail":
            x, y, r = (*self.along(pos)[:2], self.arm) if self.placed() else (0.0, 0.0, 0.0)
        else:
            x, y, r = self.at if self.placed() else (0.0, 0.0, 0.0)
        a = math.radians(self.rest if angle is None else angle)
        return (x + r * math.cos(a), y + r * math.sin(a))

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "name": self.name}
        if self.states:
            out["states"] = list(self.states)
            if any(self.colors):
                out["colors"] = [c or "" for c in list(self.colors)[:len(self.states)]]
        out["shape"] = self.shape
        if self.placed():
            out["at"] = [_n(v) for v in self.at]
        if self.turns and self.rest:
            out["rest"] = _n(self.rest % 360)
        if self.moves:
            out["body"] = [_n(v) for v in self.body]
            if self.arm > 0:
                out["arm"] = _n(self.arm)
            out["stand"] = _n(self.stand)
            if any(self.ends):
                out["ends"] = list(self.ends)
            if self.length_m > 0:
                out["length"] = _n(self.length_m)
            if self.stops:
                out["stops"] = [[n, _n(p)] for n, p in self.stops]
        if self.value_name:
            out["value"] = {"name": self.value_name, **({"unit": self.value_unit} if self.value_unit else {})}
        return out

    def summary(self) -> str:
        """What it records, in a line (「開・閉・半開」, 「起立・伏せ／角度／仰角（°）」, 「稼働・停止／位置」, 「目印」)."""
        bits = ["・".join(self.states)] if self.states else []
        if self.moves:
            bits.append("位置")
        if self.turns:
            bits.append("角度")
        if self.value_name:
            bits.append(self.value_name + (f"（{self.value_unit}）" if self.value_unit else ""))
        return "／".join(bits) or "目印（記録しない）"


def _words(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,、，\n]", value)
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(v.strip() for v in value if isinstance(v, str) and v.strip()))


def _numbers(value: Any, n: int) -> tuple[float, ...]:
    if isinstance(value, (list, tuple)) and len(value) == n and all(is_number(v) for v in value):
        return tuple(float(v) for v in value)
    return ()


def _rail_of(value: Any) -> tuple[float, ...]:
    """A rail's corners as written: `[x0, y0, x1, y1, …]`, or `[[x0, y0], [x1, y1], …]`."""
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, (list, tuple)) and len(v) == 2 for v in value):
        value = [c for v in value for c in v]
    return _numbers(value, len(value)) if isinstance(value, (list, tuple)) and len(value) >= 4 and len(value) % 2 == 0 else ()


def stops_of(value: Any) -> tuple[tuple[str, float], ...]:
    """A rail's named places as written (`[[name, %], …]`), by position; those without a name or outside 0–100 left out."""
    out: dict[str, float] = {}
    for v in value if isinstance(value, (list, tuple)) else ():
        if isinstance(v, (list, tuple)) and len(v) == 2 and isinstance(v[0], str) and v[0].strip() and is_number(v[1]) and 0 <= v[1] <= 100:
            out.setdefault(v[0].strip()[:50], float(v[1]))
    return tuple(sorted(out.items(), key=lambda x: x[1])[:MAX_STOPS])


def _rail_fields(value: Mapping[str, Any]) -> dict[str, Any]:
    """What a moving part has besides the others, as written (`body`, `arm`, `stand`, `ends`, `length`, `stops`)."""
    def positive(key: str) -> float:
        v = value.get(key)
        return float(v) if is_number(v) and v > 0 else 0.0

    body = _numbers(value.get("body"), 2)
    ends = value.get("ends")
    named = [e.strip()[:50] if isinstance(e, str) else "" for e in ends] if isinstance(ends, (list, tuple)) and len(ends) == 2 else ["", ""]
    stand = value.get("stand")
    return {"body": (body[0], body[1]) if body and min(body) > 0 else BODY, "arm": positive("arm"),
            "stand": min(100.0, max(0.0, float(stand))) if is_number(stand) else 50.0, "ends": (named[0], named[1]),
            "length_m": positive("length"), "stops": stops_of(value.get("stops"))}


def part_of(value: Any, problems: Optional[list[str]] = None, at: str = "parts") -> Optional[PartDef]:
    """One part as written (`{id, name, states, colors, shape, at, rest, value: {name, unit}}`, a moving one's
    `body, arm, stand, ends, length, stops` too); None when it has no name."""
    problems = problems if problems is not None else []
    if not is_record(value) or not isinstance(value.get("name"), str) or not value["name"].strip():
        problems.append(f"{at} は name のある可動部で指定")
        return None
    states = tuple(_words(value.get("states")))
    raw = value.get("colors") if isinstance(value.get("colors"), list) else []
    colors = tuple((c.strip() if isinstance(c, str) and _COLOR.match(c.strip()) else "") for c in raw[:len(states)])
    number = value.get("value")
    name = unit = ""
    if isinstance(number, str):
        name = number.strip()
    elif is_record(number):
        name = number.get("name").strip() if isinstance(number.get("name"), str) else ""
        unit = number.get("unit").strip() if isinstance(number.get("unit"), str) else ""
    known = isinstance(value.get("shape"), str) and value["shape"] in SHAPES
    shape = value["shape"] if known else "rect"
    if value.get("shape") is not None and not known:
        problems.append(f"{at}.shape は rect・circle・turn・rail のどれか")
    place = _rail_of(value.get("at")) if shape == "rail" else _numbers(value.get("at"), 4 if shape == "rect" else 3)
    pid = value.get("id")
    part = PartDef(name=value["name"].strip()[:100], id=pid.strip()[:64] if isinstance(pid, str) and pid.strip() else "",
                   states=states, colors=colors if any(colors) else (), shape=shape, at=place,
                   rest=float(value["rest"]) % 360 if is_number(value.get("rest")) else 0.0,
                   value_name=name[:50], value_unit=unit[:20], **(_rail_fields(value) if shape == "rail" else {}))
    return part if part.placed() or not place else replace(part, at=())


def _parts_list(value: Any, problems: Optional[list[str]], at: str) -> list[PartDef]:
    out: list[PartDef] = []
    names: set[str] = set()
    ids: set[str] = set()
    for i, v in enumerate(value if isinstance(value, list) else []):
        p = part_of(v, problems, f"{at}[{i}]")
        if p is None or p.name in names:
            continue
        if not p.id or p.id in ids:
            p = replace(p, id=default_part_id(p.name) if default_part_id(p.name) not in ids else new_part_id())
        names.add(p.name)
        ids.add(p.id)
        out.append(p)
    return out


# ---- the plan --------------------------------------------------------------------------------------------------------

#: The outlines a plan starts from (the front to the right): name → (label, points).
TEMPLATES: dict[str, tuple[str, tuple[tuple[float, float], ...]]] = {
    "ship": ("船", ((0, 4), (4, 0), (200, 0), (240, 5), (272, 20), (292, 38), (300, 50), (292, 62), (272, 80), (240, 95),
                   (200, 100), (4, 100), (0, 96))),
    "aircraft": ("航空機", ((300, 150), (290, 140), (270, 134), (190, 134), (120, 10), (98, 10), (140, 134), (55, 134), (25, 90),
                          (8, 90), (18, 138), (0, 146), (0, 154), (18, 162), (8, 210), (25, 210), (55, 166), (140, 166), (98, 290),
                          (120, 290), (190, 166), (270, 166), (290, 160))),
    "vehicle": ("車両", ((0, 10), (10, 0), (185, 0), (200, 15), (200, 75), (185, 90), (10, 90), (0, 80))),
    "building": ("建物（四角）", ((0, 0), (200, 0), (200, 140), (0, 140))),
    "none": ("なし", ()),
}
#: The template a class starts from, by its top class (else 建物（四角）).
DEFAULT_TEMPLATES = {"船舶": "ship", "艦船": "ship", "航空機": "aircraft", "車両": "vehicle"}

#: The state sets offered (状態の組), before those the classification uses.
STATE_SETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("開閉", ("開", "閉", "半開")),
    ("起伏", ("起立", "伏せ", "格納")),
    ("上げ下げ", ("上げ", "下げ")),
    ("展開・格納", ("展開", "格納")),
    ("点灯", ("点灯", "消灯")),
    ("有無", ("あり", "なし")),
    ("稼働", ("稼働", "停止")),
)


def template_of(kind_path: Sequence[str]) -> str:
    """The template a class's plan starts from."""
    return DEFAULT_TEMPLATES.get(kind_path[0], "building") if kind_path else "building"


@dataclass(frozen=True)
class Plan:
    """A class's plan (平面図): its outline and its parts (see the module)."""
    #: The outline (plan units, the front to the right, y down); () none.
    outline: tuple[tuple[float, float], ...] = ()
    parts: tuple[PartDef, ...] = ()

    def recorded(self) -> list[PartDef]:
        """The parts recorded (目印 left out)."""
        return [p for p in self.parts if p.records()]

    def part(self, part_id: str) -> Optional[PartDef]:
        return next((p for p in self.parts if p.id == part_id), None)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.outline:
            out["outline"] = [[_n(x), _n(y)] for x, y in self.outline]
        out["parts"] = [p.to_json() for p in self.parts]
        return out

    def outline_box(self) -> tuple[float, float, float, float]:
        if not self.outline:
            return (0.0, 0.0, 200.0, 100.0)
        xs, ys = [p[0] for p in self.outline], [p[1] for p in self.outline]
        return (min(xs), min(ys), max(xs), max(ys))

    def laid_out(self) -> "Plan":
        """The plan with its parts not placed put in rows under the outline (a part written in a settings file)."""
        if all(p.placed() for p in self.parts):
            return self
        x0, _y0, x1, y1 = self.outline_box()
        for p in self.parts:
            if p.placed():
                y1 = max(y1, p.box()[3])
        w, h, gap = 64.0, 36.0, 12.0
        per_row = max(1, int((max(x1 - x0, 4 * (w + gap)) + gap) // (w + gap)))
        out, k = [], 0
        for p in self.parts:
            if p.placed():
                out.append(p)
                continue
            x = x0 + (k % per_row) * (w + gap)
            y = y1 + 20 + (k // per_row) * (h + gap)
            k += 1
            if p.shape == "circle":
                at: tuple[float, ...] = (x + w / 2, y + h / 2, h / 2)
            elif p.shape == "turn":
                at = (x + w / 2, y + h / 2, h / 2)  # its sweep within its place
            elif p.shape == "rail":
                at = (x, y + h / 2, x + w, y + h / 2)
            else:
                at = (x, y, w, h)
            out.append(replace(p, at=at))
        return replace(self, parts=tuple(out))

    def bounds(self) -> tuple[float, float, float, float]:
        """What the plan covers (its outline and its parts), the parts laid out."""
        plan = self.laid_out()
        boxes = [p.box() for p in plan.parts if p.placed()]
        if self.outline:
            boxes.append(self.outline_box())
        if not boxes:
            return (0.0, 0.0, 200.0, 100.0)
        return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def plan_of(value: Any, problems: Optional[list[str]] = None, at: str = "plan") -> Optional[Plan]:
    """
    A class's plan as written (`{outline: [[x, y]…], parts: […]}`, a JSON text of it; a list: parts without an outline);
    None when it has neither.
    """
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            value = json.loads(value)
        except ValueError:
            if problems is not None:
                problems.append(f"{at} は平面図（JSON）で指定")
            return None
    if isinstance(value, list):
        value = {"parts": value}
    if not is_record(value):
        if value is not None and problems is not None:
            problems.append(f"{at} は平面図（outline と parts）で指定")
        return None
    corners = value.get("outline")
    if corners is not None and not isinstance(corners, (list, tuple)):
        if problems is not None:
            problems.append(f"{at}.outline は [[x, y], …] の一覧で指定")
        corners = None
    outline = tuple((float(p[0]), float(p[1])) for p in corners or []
                    if isinstance(p, (list, tuple)) and len(p) == 2 and all(is_number(x) for x in p))
    if len(outline) < 3:
        outline = ()
    parts = tuple(_parts_list(value.get("parts"), problems, f"{at}.parts"))
    return Plan(outline, parts) if outline or parts else None


def plan_json(plan: Optional[Plan]) -> str:
    """As kept in a table (PART_PLAN): a JSON object; '' with none."""
    return json.dumps(plan.to_json(), ensure_ascii=False, separators=(",", ":")) if plan else ""


class PlanOf(NamedTuple):
    """A thing's plan and whose it is: a class's (`path`), or one of its known individuals' own (`member`, its name)."""
    plan: Optional[Plan] = None
    path: tuple[str, ...] = ()
    member: str = ""


def plan_at(items: Sequence[Any], path: Sequence[str], member: str = "") -> tuple[Optional[Plan], list[str]]:
    """
    A class's plan: its own, else that of the nearest class above it that has one (and that class's path). With `member`,
    a known individual of the class: its own (said by `[*path, member]`), else its class's.
    """
    from .taxonomy import find

    t = find(list(items), list(path)) if member else None
    if t is not None and member in (t.members or []) and t.member(member).plan is not None:
        return t.member(member).plan, [*path, member]
    for d in range(len(path), 0, -1):
        t = find(list(items), list(path[:d]))
        plan = getattr(t, "plan", None) if t else None
        if plan is not None:
            return plan, list(path[:d])
    return None, []


def definitions_at(items: Sequence[Any], path: Sequence[str]) -> list[PartDef]:
    """The parts of a class's plan (目印 too; `records()` tells them apart)."""
    plan, _ = plan_at(items, path)
    return list(plan.parts) if plan else []


def state_sets(items: Iterable[Any] = ()) -> list[tuple[str, tuple[str, ...]]]:
    """The state sets offered: the usual ones, then those the classification's parts have (a set made once, used again)."""
    out = list(STATE_SETS)
    seen = {s for _, s in out}
    for t in items:
        for plan in (getattr(t, "plan", None), *(m.plan for m in (getattr(t, "member_info", None) or {}).values())):
            for p in plan.parts if plan else ():
                if len(p.states) >= 2 and p.states not in seen:
                    seen.add(p.states)
                    out.append(("・".join(p.states), p.states))
    return out


# ---- an individual's plan beside its class's ---------------------------------------------------------------------

#: What a part says that can differ, by the keys it is written with (to_json); one not here: ほか.
PART_ASPECTS = {"name": "名前", "shape": "形", "at": "位置・大きさ", "rest": "位置・大きさ", "body": "位置・大きさ", "stand": "位置・大きさ",
                "arm": "腕", "ends": "端の名前", "length": "全長", "stops": "定位置", "states": "状態", "colors": "色", "value": "数値"}


@dataclass(frozen=True)
class PlanDiff:
    """How a plan (an individual's) differs from another (its class's), its parts joined by their ids."""
    #: The parts only it has (追加).
    added: tuple[PartDef, ...] = ()
    #: The parts both have, said otherwise (変更), with what of them (「位置・大きさ」).
    changed: tuple[tuple[PartDef, tuple[str, ...]], ...] = ()
    #: The other's parts it does not have (なし).
    gone: tuple[PartDef, ...] = ()
    #: Whether the outlines differ.
    outline: bool = False

    def __bool__(self) -> bool:
        return bool(self.added or self.changed or self.gone or self.outline)

    def text(self) -> str:
        """In a line: 「追加 サイドランプ・変更 クレーン・なし ハッチ 3・輪郭」 ('' when they are the same)."""
        bits = [f"{word} {'、'.join(names)}" for word, names in (
            ("追加", [p.name for p in self.added]), ("変更", [p.name for p, _ in self.changed]), ("なし", [p.name for p in self.gone])) if names]
        return "／".join([*bits, *(["輪郭"] if self.outline else [])])


def part_diff(now: PartDef, was: PartDef) -> tuple[str, ...]:
    """What of a part differs (PART_ASPECTS), as it would be written."""
    a, b = now.to_json(), was.to_json()
    keys = [k for k in dict.fromkeys([*a, *b]) if k != "id" and a.get(k) != b.get(k)]
    return tuple(dict.fromkeys(PART_ASPECTS.get(k, "ほか") for k in keys))


def plan_diff(plan: Optional[Plan], base: Optional[Plan]) -> PlanDiff:
    """How `plan` differs from `base` (none: one of nothing), the parts of both laid out."""
    plan, base = (plan or Plan()).laid_out(), (base or Plan()).laid_out()
    was = {p.id: p for p in base.parts}
    changed = [(p, part_diff(p, was[p.id])) for p in plan.parts if p.id in was]
    ids = {p.id for p in plan.parts}
    return PlanDiff(tuple(p for p in plan.parts if p.id not in was), tuple((p, what) for p, what in changed if what),
                    tuple(p for p in base.parts if p.id not in ids),
                    [(_n(x), _n(y)) for x, y in plan.outline] != [(_n(x), _n(y)) for x, y in base.outline])


def joined_parts(plans: Iterable[Sequence[PartDef]]) -> list[PartDef]:
    """
    The parts of several plans together (a class's, then those of its individuals): each once, by its id or its name (as
    `match` finds a record's value); one said otherwise by a later plan gets that one's other states (in their colours)
    and its number when it had none.
    """
    out: list[PartDef] = []
    at: dict[str, int] = {}
    names: dict[str, int] = {}
    for parts in plans:
        for p in parts:
            i = at.get(p.id, names.get(p.name)) if p.id else names.get(p.name)
            if i is None:
                at[p.id], names[p.name] = len(out), len(out)
                out.append(p)
                continue
            had = out[i]
            at.setdefault(p.id, i)
            more = [s for s in p.states if s not in had.states]
            if more:
                colors = [*had.colors, *[""] * (len(had.states) - len(had.colors))]
                had = replace(had, states=(*had.states, *more), colors=(*colors, *(p.color_of(s) for s in more)))
            if p.value_name and not had.value_name:
                had = replace(had, value_name=p.value_name, value_unit=p.value_unit)
            out[i] = had
    return out


def numbered_name(name: str, taken: Iterable[str]) -> str:
    """The name of a copy of a part (ハッチ → ハッチ 2, ハッチ 1 → ハッチ 2): the next number not taken."""
    taken = set(taken)
    m = re.match(r"^(.*?)\s*(\d+)$", name.strip())
    stem = (m.group(1) if m else name).strip()
    k = int(m.group(2)) + 1 if m else 2
    while f"{stem} {k}" in taken:
        k += 1
    return f"{stem} {k}"


def on_rail(parts: Iterable[PartDef], old: PartDef, new: PartDef) -> list[PartDef]:
    """
    The parts of a plan with one of them changed (`old` → `new`), the others on its rail given the rail as it is now
    (its corners, the names of its ends, its length and its 定位置): two cranes on one rail keep one rail.
    """
    rail = {"at": new.at, "ends": new.ends, "length_m": new.length_m, "stops": new.stops}
    return [new if p.id == old.id else replace(p, **rail) if old.moves and new.moves and p.moves and old.at and p.at == old.at else p
            for p in parts]


def copied_part(p: PartDef, taken: Iterable[str]) -> PartDef:
    """A copy of a part beside it (ハッチ 2): its own id, the next number, as far to the right as it is wide; a moving
    one's on the same rail, further along it."""
    if p.moves and p.placed():
        step = 100 * p.body[0] / p.rail_length() + 4
        stand = p.stand + step if p.stand + step <= 100 else max(0.0, p.stand - step)
        return replace(p, id=new_part_id(), name=numbered_name(p.name, taken), stand=float(js_round(stand)))
    x0, _y0, x1, _y1 = p.box()
    dx = max(10.0, x1 - x0 + 8)
    at = (p.at[0] + dx, *p.at[1:]) if p.placed() else ()
    return replace(p, id=new_part_id(), name=numbered_name(p.name, taken), at=at)


# ---- what a record says of its parts -----------------------------------------------------------------------------


def _number(v: Any) -> Optional[float]:
    if is_number(v):
        return float(v)
    if isinstance(v, str) and v.strip():
        from ..util import read_number

        try:
            return read_number(v)
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class PartValue:
    """What a record says of one of its thing's parts (empty values: not said)."""
    part_id: str
    #: The part's name when recorded (read even when the plan no longer has it).
    name: str
    state: str = ""
    #: A turning part's angle: degrees from the thing's front, clockwise seen from above (右 90°).
    angle: Optional[float] = None
    #: The part's number (仰角).
    value: Optional[float] = None
    #: A moving part's position: % of its rail from the rail's first end (0–100).
    pos: Optional[float] = None

    def says(self) -> bool:
        """Whether it says anything (a part without anything said is not kept)."""
        return bool(self.state) or self.angle is not None or self.value is not None or self.pos is not None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.part_id, "name": self.name}
        if self.state:
            out["state"] = self.state
        for k, v in (("angle", self.angle), ("value", self.value), ("pos", self.pos)):
            if v is not None:
                out[k] = round(v, 6)
        return out


def value_of(v: Any) -> Optional[PartValue]:
    """A part's value as kept in JSON (`{id, name, state, angle, value, pos}`, or `part_id` as a dataclass makes it: a draft, a
    record kept while offline); None when it names no part or says nothing."""
    if isinstance(v, PartValue):
        return v if v.says() else None
    if not is_record(v):
        return None
    pid = v.get("id", v.get("part_id"))
    name = v.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    angle, pos = _number(v.get("angle")), _number(v.get("pos"))
    out = PartValue(part_id=pid.strip() if isinstance(pid, str) else "", name=name.strip(),
                    state=v.get("state").strip() if isinstance(v.get("state"), str) else "",
                    angle=None if angle is None else angle % 360, value=_number(v.get("value")),
                    pos=None if pos is None else min(100.0, max(0.0, pos)))
    return out if out.says() else None


def values_of(value: Any) -> tuple[PartValue, ...]:
    """A record's parts as kept (a list of them, or a JSON text of it); those saying nothing left out."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else []
        except ValueError:
            return ()
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(p for p in (value_of(v) for v in value) if p is not None)


def values_json(values: Iterable[PartValue]) -> str:
    return json.dumps([v.to_json() for v in values], ensure_ascii=False, separators=(",", ":"))


#: What a thing's front is called, by its top class (else 「前」), and its back.
FRONTS = {"船舶": "船首", "艦船": "船首", "航空機": "機首"}
BACKS = {"船首": "船尾", "機首": "機尾", "前": "後ろ"}


def front_of(kind_path: Sequence[str]) -> str:
    return FRONTS.get(kind_path[0], "前") if kind_path else "前"


def angle_text(a: Optional[float], front: str = "") -> str:
    """
    An angle from the thing's front: 「右 30°」, 「左 45°」, 「前」, 「後ろ」 (`front` named: 「船首から右 30°」, 「船首方向」,
    「船尾方向」); '' None.
    """
    if a is None:
        return ""
    d = js_round(a) % 360
    if d == 0:
        return f"{front}方向" if front and front != "前" else "前"
    if d == 180:
        back = BACKS.get(front, "後ろ") if front else "後ろ"
        return f"{back}方向" if front and front != "前" else "後ろ"
    side = f"右 {d}°" if d < 180 else f"左 {360 - d}°"
    return f"{front}から{side}" if front and front != "前" else side


def read_angle(text: str) -> Optional[float]:
    """
    An angle typed (degrees from the front, clockwise): 「30」, 「右 30」, 「左 45」 (315), 「前」 (0), 「後ろ」 (180); None
    when it is empty. ValueError when it cannot be read.
    """
    t = re.sub(r"\s+", "", str(text or "")).replace("°", "").replace("度", "")
    if not t:
        return None
    for word in ("船首", "機首", "船尾", "機尾"):
        t = t.replace(word + "から", "").replace(word + "方向", "前" if word in ("船首", "機首") else "後ろ")
    t = t.replace("方向", "")
    if t in ("前",):
        return 0.0
    if t in ("後", "後ろ"):
        return 180.0
    sign = 1
    if t[:1] in ("右", "左"):
        sign = 1 if t[0] == "右" else -1
        t = t[1:]
    from ..util import read_number

    n = read_number(t)
    if n is None:
        raise ValueError(text)
    return (sign * n) % 360


def _short(v: float) -> str:
    v = round(float(v), 1)
    return str(int(v)) if v.is_integer() else f"{v:.1f}"


def end_names(d: PartDef, front: str = "前") -> tuple[str, str]:
    """What a rail's ends are called (0%, 100%): their names, else where they are (船尾側・船首側, 左側・右側)."""
    points = d.rail()
    if not points:
        return d.ends
    dx, dy = points[-1][0] - points[0][0], points[-1][1] - points[0][1]
    front = front or "前"
    # The front to the right, seen from above: down on the plan is the thing's right.
    pair = (f"{BACKS.get(front, '後ろ')}側", f"{front}側") if abs(dx) >= abs(dy) else ("左側", "右側")
    if (dx if abs(dx) >= abs(dy) else dy) < 0:
        pair = (pair[1], pair[0])
    return (d.ends[0] or pair[0], d.ends[1] or pair[1])


def pos_text(pos: Optional[float], d: Optional[PartDef] = None) -> str:
    """A position on a rail: 「65%」, 「65%（156 m）」 (its length known), 「格納位置（0%）」 (a named place); '' None."""
    if pos is None:
        return ""
    percent = f"{_short(pos)}%"
    name = d.place_at(pos) if d is not None else ""
    if name:
        return f"{name}（{percent}）"
    return f"{percent}（{_short(pos * d.length_m / 100)} m）" if d is not None and d.length_m > 0 else percent


def pos_note(pos: Optional[float], d: PartDef, front: str = "前") -> str:
    """A position said in the form beside its number: 「船尾側から 156 m（全長 240 m）」, its place's name first; without the
    rail's length (or a position) what 0% and 100% are."""
    first, last = end_names(d, front)
    name = d.place_at(pos) if pos is not None else ""
    if pos is not None and d.length_m > 0:
        said = f"{first}から {_short(pos * d.length_m / 100)} m（全長 {_short(d.length_m)} m）"
    else:
        said = f"0% {first}〜100% {last}"
    return f"{name}・{said}" if name else said


def read_pos(text: str, d: PartDef) -> Optional[float]:
    """
    A position typed: 「65」, 「65%」, 「156 m」 (the rail's length known), a named place (「格納位置」); None when it is
    empty. ValueError when it cannot be read or is not on the rail.
    """
    t = re.sub(r"\s+", "", str(text or ""))
    if not t:
        return None
    named = next((p for n, p in (*d.places(), *zip(d.ends, (0.0, 100.0))) if n and re.sub(r"\s+", "", n) == t), None)
    if named is not None:
        return named
    from ..util import read_number

    metres = re.sub(r"(m|ｍ|M|メートル)$", "", t)
    n = read_number(metres if metres != t else re.sub(r"[%％]$", "", t))
    if n is None or (metres != t and d.length_m <= 0):
        raise ValueError(text)
    n = n / d.length_m * 100 if metres != t else n
    if not -1e-6 <= n <= 100 + 1e-6:
        raise ValueError(text)
    return min(100.0, max(0.0, n))


def value_text(p: PartValue, d: Optional[PartDef] = None, with_name: bool = True) -> str:
    """What a record says of a part (「ブーム 起立・右 30°・仰角 60°」; `with_name` False: without the part's name)."""
    bits = []
    if p.state:
        bits.append(p.state)
    if p.pos is not None:
        bits.append(pos_text(p.pos, d))
    if p.angle is not None:
        bits.append(angle_text(p.angle))
    if p.value is not None:
        label = d.value_name if d and d.value_name else "数値"
        bits.append(f"{label} {_short(p.value)}{d.value_unit if d else ''}")
    head = "・".join(bits)
    return f"{p.name} {head}".strip() if with_name else head


def values_text(values: Iterable[PartValue], defs: Sequence[PartDef] = ()) -> str:
    """A record's parts in a line (the list's 可動部 column): 「ブーム 起立・右 30°／ハッチ 1 開」."""
    by_id = {d.id: d for d in defs}
    by_name = {d.name: d for d in defs}
    return "／".join(value_text(v, by_id.get(v.part_id) or by_name.get(v.name)) for v in values if v.says())


def match(values: Iterable[PartValue], defs: Sequence[PartDef]) -> dict[str, PartValue]:
    """A record's values by its class's part ids (a value kept under another id, by name)."""
    out: dict[str, PartValue] = {}
    values = list(values)
    for d in defs:
        v = next((v for v in values if v.part_id and v.part_id == d.id), None) or next((v for v in values if v.name == d.name), None)
        if v is not None:
            out[d.id] = v
    return out


def turned(a: float, b: float) -> float:
    """How far apart two angles are (0–180°)."""
    d = abs(((a - b) % 360 + 360) % 360)
    return min(d, 360 - d)


def changed(now: Optional[PartValue], before: Optional[PartValue], turn: float = TURN) -> bool:
    """
    Whether a part changed from a record before (「!」): its state, its position by MOVE or more, its angle by `turn` or
    more, its number; only what
    both say (a part said now and not then, or not now, is not a change).
    """
    if now is None or before is None:
        return False
    if now.state and before.state and now.state != before.state:
        return True
    if now.angle is not None and before.angle is not None and turned(now.angle, before.angle) >= turn:
        return True
    if moved(now, before):
        return True
    return now.value is not None and before.value is not None and abs(now.value - before.value) > 1e-9


def moved(now: PartValue, before: PartValue) -> bool:
    """Whether a part is MOVE or more of its rail away from where it was (both said)."""
    return now.pos is not None and before.pos is not None and abs(now.pos - before.pos) >= MOVE - 1e-9


def change_text(before: PartValue, now: PartValue, turn: float = TURN, d: Optional[PartDef] = None) -> str:
    """How a part changed: 「閉→開」, 「位置 30%→65%」, 「角度 前→右 30°」, both 「伏せ→起立・角度 前→右 30°」 (`d` its part,
    for the names and the length of its rail)."""
    bits = []
    if now.state and before.state and now.state != before.state:
        bits.append(f"{before.state}→{now.state}")
    if moved(now, before):
        bits.append(f"位置 {pos_text(before.pos, d)}→{pos_text(now.pos, d)}")
    if now.angle is not None and before.angle is not None and turned(now.angle, before.angle) >= turn:
        bits.append(f"角度 {angle_text(before.angle)}→{angle_text(now.angle)}")
    if now.value is not None and before.value is not None and abs(now.value - before.value) > 1e-9:
        bits.append(f"数値 {_short(before.value)}→{_short(now.value)}")
    return "・".join(bits)


def same_state(a: Optional[PartValue], b: Optional[PartValue], turn: float = TURN) -> bool:
    """Whether two records say the same of a part: the same state, the position within MOVE, the angle within
    `turn` degrees, the same number."""
    if a is None or b is None:
        return a is None and b is None
    if a.state != b.state or (a.value is None) != (b.value is None) or (a.value is not None and abs(a.value - b.value) > 1e-9):
        return False
    if (a.angle is None) != (b.angle is None) or (a.pos is None) != (b.pos is None) or moved(a, b):
        return False
    return a.angle is None or turned(a.angle, b.angle) < turn


def with_states(values: Iterable[PartValue], defs: Sequence[PartDef], states: Mapping[str, str]) -> tuple[PartValue, ...]:
    """
    A record's parts with the states of some of its class's parts set (一括編集): {part id: state} ('' 記録なし: its state
    cleared, the part gone when it says nothing else). Parts its class does not have are left as they are.
    """
    values = list(values)
    by_id = match(values, defs)
    out = list(values)
    for d in defs:
        if d.id not in states:
            continue
        state = (states[d.id] or "").strip()
        v = by_id.get(d.id)
        if v is not None:
            out = [x for x in out if x is not v]
            v = replace(v, state=state, part_id=v.part_id or d.id)
        elif state:
            v = PartValue(d.id, d.name, state)
        if v is not None and v.says():
            out.append(v)
    return tuple(out)


#: What the columns of a part are called in 標準（CSV） (core/obs/csv.py), by what they hold: 「ブーム.状態」.
PART_COLUMN_WHATS = {"状態": "state", "位置（%）": "pos", "位置（％）": "pos", "位置": "pos", "角度（度）": "angle", "角度": "angle", "数値": "value"}


def part_columns_of(columns: Iterable[str]) -> dict[tuple[str, str], str]:
    """The columns of parts among a table's (「ブーム.状態」 → ("ブーム", "state")), as 標準（CSV） writes them."""
    out: dict[tuple[str, str], str] = {}
    for c in columns:
        name, dot, what = str(c).strip().rpartition(".")
        key = PART_COLUMN_WHATS.get(what.strip()) if dot else None
        if key and name.strip():
            out.setdefault((name.strip(), key), c)
    return out


def kept_parts(values: Iterable[PartValue], present: bool, quantity: Optional[int]) -> tuple[PartValue, ...]:
    """What a record keeps: nothing on a 消失 or 不可 record, nor on one of several things (数量 2 or more)."""
    if not present or (quantity or 1) >= 2:
        return ()
    return tuple(v for v in values if v.says())


# ---- the shared store's table (TBL_OBS_PART) -------------------------------------------------------------------------

#: The attributes of a table of parts' values (one row a part of a record) by role.
DEFAULT_PART_FIELDS: dict[str, str] = {
    "recordId": "OBS_ID",
    "partId": "PART_ID",
    "name": "PART_NAME",
    "state": "PART_STATE",
    "angle": "PART_ANGLE",
    "value": "PART_VALUE",
    "pos": "PART_POS",
}


@dataclass
class PartTableConfig:
    """`observationStores[].parts`: an editable Esri table of the records' parts, one row a part."""
    url: str
    fields: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PART_FIELDS))


def part_table_of(value: Any, problems: list[str], at: str) -> Optional[PartTableConfig]:
    """A store's `parts` (`URL` or `{url, fields}`); None (the reason in `problems`) when it cannot be used."""
    from .taxonomy import _table_of

    table = _table_of(value, DEFAULT_PART_FIELDS, problems, at)
    return PartTableConfig(url=table[0], fields=table[1]) if table else None
