"""
可動部 (tsudo 2026-12-01: 「観測対象に可動部（クレーンとか）があったときに、
その状態を構造的に観測記録したい」「最終的にグラフィックとかで可視化できる
ように」; design https://claude.ai/artifact/KceZFmhdtd7ZjJiJqvbhqA).

A class of the classification names its movable parts (クレーン船: ブーム,
ランプ), and the classes below it have them too (the same name below
replaces one above). A part says what can be recorded of it, only what can be
drawn:

- 状態: one of its states (起立・伏せ・格納), each with a colour;
- 向き・長さ: degrees from north, clockwise, root to tip, and its length (m),
  measured on the map by clicking the root, then the tip (a line);
- one number (仰角 °), drawn as a line over time.

A record keeps what was seen of each part (PartValue; nothing for a part not
looked at: 「記録なし」, never 「不明」); a shared store keeps them as rows of
their own (TBL_OBS_PART, one row a part, a line from the root to the tip,
tsudo 2026-12-01 「子テーブル」), joined to the record by its OBS_ID.
"""
from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Optional, Sequence

from ..util import is_number, is_record
from .geo import bearing, get_distance, js_round, offset

#: The colours of a part's states when it names none, in order (checked for colour-blind readers, 2026-12-01);
#: a state past them is drawn grey (its name is always written beside it).
DEFAULT_STATE_COLORS = ("#d9480f", "#0a9396", "#7048e8", "#b08800", "#c2255c")
OTHER_STATE_COLOR = "#6b7280"
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def new_part_id() -> str:
    """A new part's id (kept across a rename, as a class's)."""
    return uuid.uuid4().hex[:12]


#: The namespace of the ids parts written without one get (the same name, the same id: ids need only differ in a class).
_PART_NAMESPACE = uuid.UUID("6f1f3e0a-7c55-4d55-9a49-5b8f2c1d0e21")


def default_part_id(name: str) -> str:
    """The id of a part written without one (a settings file): made from its name, so the same every time it is read."""
    return uuid.uuid5(_PART_NAMESPACE, name.strip()).hex[:12]


@dataclass(frozen=True)
class PartDef:
    """A movable part a class names (可動部の定義)."""
    name: str
    #: Its id within the class (kept across a rename): what a record's value of it is joined by.
    id: str = ""
    #: Its states (状態の選択肢), in order; none: no 状態.
    states: tuple[str, ...] = ()
    #: Each state's colour (#rrggbb), as `states`; '' (or missing): the default of its place.
    colors: tuple[str, ...] = ()
    #: Whether its direction (and length) is recorded: measured on the map, root to tip.
    direction: bool = False
    #: Its number (仰角), and that number's unit (°); '' none.
    value_name: str = ""
    value_unit: str = ""

    def color_of(self, state: str) -> str:
        """A state's colour (its own, else the default of its place; grey past them or for a state not offered)."""
        if state not in self.states:
            return OTHER_STATE_COLOR
        i = self.states.index(state)
        own = self.colors[i] if i < len(self.colors) else ""
        return own or (DEFAULT_STATE_COLORS[i] if i < len(DEFAULT_STATE_COLORS) else OTHER_STATE_COLOR)

    def records(self) -> bool:
        """Whether it records anything (a state, a direction or a number)."""
        return bool(self.states or self.direction or self.value_name)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "name": self.name}
        if self.states:
            out["states"] = list(self.states)
            if any(self.colors):
                out["colors"] = [c or "" for c in list(self.colors)[:len(self.states)]]
        if self.direction:
            out["direction"] = True
        if self.value_name:
            out["value"] = {"name": self.value_name, **({"unit": self.value_unit} if self.value_unit else {})}
        return out

    def summary(self) -> str:
        """What it records, in a line (「起立・伏せ・格納／向き／仰角（°）」)."""
        bits = ["・".join(self.states)] if self.states else []
        if self.direction:
            bits.append("向き・長さ")
        if self.value_name:
            bits.append(self.value_name + (f"（{self.value_unit}）" if self.value_unit else ""))
        return "／".join(bits) or "（記録する項目なし）"


def _words(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,、，\n]", value)
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(v.strip() for v in value if isinstance(v, str) and v.strip()))


def part_of(value: Any, problems: Optional[list[str]] = None, at: str = "parts") -> Optional[PartDef]:
    """One part as written (`{id, name, states, colors, direction, value: {name, unit}}`); None when it has no name."""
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
    pid = value.get("id")
    return PartDef(name=value["name"].strip()[:100], id=pid.strip()[:64] if isinstance(pid, str) and pid.strip() else "",
                   states=states, colors=colors if any(colors) else (), direction=value.get("direction") is True,
                   value_name=name[:50], value_unit=unit[:20])


def parts_of(value: Any, problems: Optional[list[str]] = None, at: str = "parts") -> Optional[list[PartDef]]:
    """A class's parts as written (a list; a JSON text too); the names kept once, ids given where missing. None: none."""
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            value = json.loads(value)
        except ValueError:
            if problems is not None:
                problems.append(f"{at} は可動部の配列（JSON）で指定")
            return None
    if not isinstance(value, list):
        if value is not None and problems is not None:
            problems.append(f"{at} は可動部の配列で指定")
        return None
    out: list[PartDef] = []
    names: set[str] = set()
    for i, v in enumerate(value):
        p = part_of(v, problems, f"{at}[{i}]")
        if p is None or p.name in names:
            continue
        names.add(p.name)
        out.append(p if p.id else replace(p, id=default_part_id(p.name)))
    return out or None


def parts_json(parts: Optional[Sequence[PartDef]]) -> str:
    """As kept in a table (PARTS): a JSON list; '' with none."""
    return json.dumps([p.to_json() for p in parts], ensure_ascii=False, separators=(",", ":")) if parts else ""


def parts_at(items: Sequence[Any], path: Sequence[str]) -> list[tuple[PartDef, list[str]]]:
    """
    The parts of a class (each with the class that names it): those of the
    classes above it and its own, from the top; one named again below takes
    the place of the one above (where that one stood).
    """
    from .taxonomy import find

    out: list[tuple[PartDef, list[str]]] = []
    for d in range(1, len(path) + 1):
        t = find(list(items), list(path[:d]))
        for p in (getattr(t, "parts", None) or []) if t else []:
            at = next((i for i, (q, _) in enumerate(out) if q.name == p.name), None)
            if at is None:
                out.append((p, list(path[:d])))
            else:
                out[at] = (p, list(path[:d]))
    return out


def definitions_at(items: Sequence[Any], path: Sequence[str]) -> list[PartDef]:
    """The parts of a class, without where they come from."""
    return [p for p, _ in parts_at(items, path)]


# ---- what a record says of its parts ---------------------------------------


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
    #: The part's name when recorded (read even when the classification no longer names it).
    name: str
    state: str = ""
    #: Degrees from north, clockwise, root to tip.
    direction: Optional[float] = None
    #: m, root to tip.
    length: Optional[float] = None
    #: The part's number (仰角).
    value: Optional[float] = None
    #: Where its root is (lon, lat) when measured on the map; None: the record's place.
    base: Optional[tuple[float, float]] = None

    def says(self) -> bool:
        """Whether it says anything (a part without anything said is not kept)."""
        return bool(self.state) or self.direction is not None or self.value is not None

    def root(self, lon: float, lat: float) -> tuple[float, float]:
        """Where its root is: measured, else the record's place."""
        return self.base if self.base is not None else (lon, lat)

    def tip(self, lon: float, lat: float) -> Optional[tuple[float, float]]:
        """Where its tip is (its root, direction and length); None without both."""
        if self.direction is None or not self.length:
            return None
        x, y = offset(self.root(lon, lat), self.length, math.radians(self.direction))
        return (x, y)

    def line(self, lon: float, lat: float) -> Optional[list[tuple[float, float]]]:
        """Root to tip (the row's shape in TBL_OBS_PART); None without a direction and a length."""
        tip = self.tip(lon, lat)
        return [self.root(lon, lat), tip] if tip else None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.part_id, "name": self.name}
        if self.state:
            out["state"] = self.state
        for k, v in (("dir", self.direction), ("len", self.length), ("value", self.value)):
            if v is not None:
                out[k] = round(v, 6)
        if self.base is not None:
            out["base"] = [round(self.base[0], 8), round(self.base[1], 8)]
        return out


def value_of(v: Any) -> Optional[PartValue]:
    """A part's value as kept in JSON (`{id, name, state, dir, len, value, base}`, or `part_id`, `direction`… as a dataclass
    makes it: a draft, a record kept while offline); None when it names no part or says nothing."""
    if isinstance(v, PartValue):
        return v if v.says() else None
    if not is_record(v):
        return None
    pid = v.get("id", v.get("part_id"))
    name = v.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    direction = _number(v.get("dir", v.get("direction")))
    length = _number(v.get("len", v.get("length")))
    base = v.get("base")
    base = (float(base[0]), float(base[1])) if isinstance(base, (list, tuple)) and len(base) == 2 and all(is_number(x) for x in base) else None
    out = PartValue(part_id=pid.strip() if isinstance(pid, str) else "", name=name.strip(),
                    state=v.get("state").strip() if isinstance(v.get("state"), str) else "",
                    direction=None if direction is None else direction % 360,
                    length=length if length is not None and length > 0 else None,
                    value=_number(v.get("value")), base=base if direction is not None else None)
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
    out = [p for p in (value_of(v) for v in value) if p is not None]
    return tuple(out)


def values_json(values: Iterable[PartValue]) -> str:
    return json.dumps([v.to_json() for v in values], ensure_ascii=False, separators=(",", ":"))


def angle_text(d: Optional[float]) -> str:
    return "" if d is None else f"{js_round(d) % 360}°"


def value_text(p: PartValue, d: Optional[PartDef] = None, with_name: bool = True, length: bool = False) -> str:
    """What a record says of a part (「ブーム 起立 45°・仰角 60°」; `with_name` False: without the part's name)."""
    bits = []
    if p.state:
        bits.append(p.state)
    if p.direction is not None:
        bits.append(angle_text(p.direction) + (f" {_short(p.length)} m" if length and p.length else ""))
    head = " ".join(bits)
    if p.value is not None:
        label = (d.value_name if d and d.value_name else "数値")
        unit = d.value_unit if d else ""
        head = "・".join(x for x in (head, f"{label} {_short(p.value)}{unit}") if x)
    return f"{p.name} {head}".strip() if with_name else head


def _short(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.1f}"


def values_text(values: Iterable[PartValue], defs: Sequence[PartDef] = ()) -> str:
    """A record's parts in a line (the list's 可動部 column, the map's label): 「ブーム 起立 45°／ランプ 上げ」."""
    by_id = {d.id: d for d in defs}
    by_name = {d.name: d for d in defs}
    return "／".join(value_text(v, by_id.get(v.part_id) or by_name.get(v.name)) for v in values if v.says())


#: What a thing's front is called, by its top class (else 「前」).
FRONTS = {"船舶": "船首", "航空機": "機首"}


def front_of(kind_path: Sequence[str]) -> str:
    return FRONTS.get(kind_path[0], "前") if kind_path else "前"


def relative_text(direction: Optional[float], heading: Optional[float], front: str = "前") -> str:
    """A part's direction from its thing's front (「船首から左 45°」, 「船首方向」, 「船尾方向」); '' without both."""
    if direction is None or heading is None:
        return ""
    d = js_round(((direction - heading) % 360 + 360) % 360) % 360
    if d == 0:
        return f"{front}方向"
    if d == 180:
        return "後ろ方向" if front == "前" else f"{front}の反対方向"
    return f"{front}から右 {d}°" if d < 180 else f"{front}から左 {360 - d}°"


def measured(root: Sequence[float], tip: Sequence[float]) -> tuple[float, float]:
    """The direction (degrees from north) and length (m) of a part measured on the map, root then tip."""
    return bearing(root, tip), get_distance(root, tip)


def match(values: Iterable[PartValue], defs: Sequence[PartDef]) -> dict[str, PartValue]:
    """A record's values by its class's part ids (a value kept before an id was given, or under another id, by name)."""
    out: dict[str, PartValue] = {}
    values = list(values)
    for d in defs:
        v = next((v for v in values if v.part_id and v.part_id == d.id), None) or next((v for v in values if v.name == d.name), None)
        if v is not None:
            out[d.id] = v
    return out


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
PART_COLUMN_WHATS = {"状態": "state", "向き（度）": "direction", "向き": "direction", "長さ（m）": "length", "長さ": "length",
                     "数値": "value"}


def part_columns_of(columns: Iterable[str]) -> dict[tuple[str, str], str]:
    """The columns of parts among a table's (「ブーム.状態」 → ("ブーム", "state")), as 標準（CSV） writes them."""
    out: dict[tuple[str, str], str] = {}
    for c in columns:
        name, dot, what = str(c).strip().rpartition(".")
        key = PART_COLUMN_WHATS.get(what.strip()) if dot else None
        if key and name.strip():
            out.setdefault((name.strip(), key), c)
    return out


def same_state(a: Optional[PartValue], b: Optional[PartValue], turn: float = 30.0) -> bool:
    """Whether two records say the same of a part: the same state, the direction within `turn` degrees, the same number."""
    if a is None or b is None:
        return a is None and b is None
    if a.state != b.state or (a.value is None) != (b.value is None) or (a.value is not None and abs(a.value - b.value) > 1e-9):
        return False
    if (a.direction is None) != (b.direction is None):
        return False
    return a.direction is None or turned(a.direction, b.direction) < turn


def turned(a: float, b: float) -> float:
    """How far apart two directions are (0–180°)."""
    d = abs(((a - b) % 360 + 360) % 360)
    return min(d, 360 - d)


def kept_parts(values: Iterable[PartValue], present: bool, quantity: Optional[int]) -> tuple[PartValue, ...]:
    """What a record keeps: nothing on a 消失 or 不可 record, nor on one of several things (数量 2 or more)."""
    if not present or (quantity or 1) >= 2:
        return ()
    return tuple(v for v in values if v.says())


# ---- the shared store's table (TBL_OBS_PART) -------------------------------

#: The attributes of a table of parts' values (one row a part of a record) by role.
DEFAULT_PART_FIELDS: dict[str, str] = {
    "recordId": "OBS_ID",
    "partId": "PART_ID",
    "name": "PART_NAME",
    "state": "PART_STATE",
    "direction": "DIRECTION",
    "length": "LENGTH_M",
    "value": "PART_VALUE",
}


@dataclass
class PartTableConfig:
    """`observationStores[].parts`: an editable Esri line layer (or table) of the records' parts, one row a part."""
    url: str
    fields: dict[str, str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.fields is None:
            self.fields = dict(DEFAULT_PART_FIELDS)


def part_table_of(value: Any, problems: list[str], at: str) -> Optional[PartTableConfig]:
    """A store's `parts` (`URL` or `{url, fields}`); None (the reason in `problems`) when it cannot be used."""
    from .taxonomy import _table_of

    table = _table_of(value, DEFAULT_PART_FIELDS, problems, at)
    return PartTableConfig(url=table[0], fields=table[1]) if table else None
