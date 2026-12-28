"""
結合ルール (tsudo 2026-12-09: 「合成ルールを先に定めて（撮像が同じで前のn文字が一致とか、同じ衛星で特定の値属性が連続とか）
おくこともできたい」, then 「共有の表にしつつ、チームごとに所属発動するかどうかを管理したい」): the scenes a rule finds of
one take are a 結合画像 (core/image_joins.py) as soon as they are opened, nobody choosing them.

A rule (a row of TBL_IMAGE_JOIN_RULE, setting `imageJoinRules`, edited in 「結合ルール…」 by the administrators):

* where it applies: a catalog (its label or group; '' any) and sensors (a comma list; '' any);
* SAME_KEYS: what the scenes of one take share: `sensor`, `id` (the image id), or an attribute's name, each whole or
  its first n characters (`id:20`): 「sensor, id:20」;
* CONSECUTIVE and STEP: an attribute (a number) going up by STEP from one scene to the next (FRAME_NO by 1);
* WITHIN_MIN: the most minutes between neighbouring scenes (10 by default, 60 at most);
* OVERLAP_ONLY (tsudo 2026-12-09 「条件として、重なる部分があるもののみみたいなオプションがほしいな」): a scene is joined to
  the one before it (in the chain's order) only when their footprints share some area (touching is not enough, a scene
  without a footprint is not joined): `overlaps` of rule_joins (qgis_io/catalog_io.footprints_overlap: the polygons;
  here without it: their boxes).

The scenes alike and close in time make chains; a chain of two or more is a joined image, its id its first scene's
(core/image_joins.new_join). Rules go in their order (SORT_ORDER): a scene joined by one is left out of the next.
Joined by hand (TBL_IMAGE_JOIN) goes first: those scenes are no rule's.

Which rules: the teams (TBL_REQUEST_GROUP.JOIN_RULE_IDS, or the names in JOIN_RULES) pick them, a team's people use those of their team and
of the teams above it; a person's 主たるチーム (core/users.py) and those above it when they have one, else all
their teams (core/request/groups.join_rules_picked, then `rules_for`). When a scene opens, the rest of its take is read from its catalog (the same keys, an hour
either side: `rule_where`), so its joined image is the same whichever scene, or search, it was found by.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional, Sequence

from . import name_links
from .esri import EsriClient, EsriError, changed_only, fit_value, like_text, quote, too_long
from .image_joins import MOST_SCENES, ImageJoin, new_join, scene_order
from .setting import setting
from .sources import EsriSource, esri_source_of
from .util import is_number, js_string, ms_of

#: The table's attributes by role.
DEFAULT_RULE_FIELDS = {
    "name": "RULE_NAME", "catalog": "CATALOG", "sensors": "SENSORS", "same": "SAME_KEYS", "consecutive": "CONSECUTIVE",
    "step": "STEP", "within": "WITHIN_MIN", "overlap": "OVERLAP_ONLY", "active": "ACTIVE", "order": "SORT_ORDER", "note": "NOTE",
    # The rule's 識別符号, which the teams' JOIN_RULE_IDS point at (core/name_links.py).
    "id": "JOIN_RULE_ID",
}
#: The attributes without which the table cannot be used.
NEEDED = ("name", "same")
#: Minutes between neighbouring scenes when WITHIN_MIN is empty, and the most it may be.
WITHIN_DEFAULT, WITHIN_MAX = 10.0, 60.0
#: How far either side of a scene opened its take is read from the catalog (ms): a take longer than that is cut there.
SPAN_MS = 60 * 60 * 1000
#: The most records one read of a take brings.
MOST_CANDIDATES = 500
#: The roles a key may name besides an attribute: the image id, the sensor (as the catalog's `fields` map them).
ROLES = ("id", "sensor")
NAME_MAX, NOTE_MAX = 255, 1000
#: What is typed of a rule and how long each may be (the columns of TBL_IMAGE_JOIN_RULE; a table with shorter ones: save_rule).
TEXTS = {"name": ("名前", NAME_MAX), "catalog": ("カタログ", 255), "sensors": ("センサー", 1000), "same": ("同じ属性", 1000),
         "consecutive": ("連続する属性", 255), "note": ("メモ", NOTE_MAX)}
#: A key 「name」 or 「name:n」 (the first n characters).
_KEY = re.compile(r"^\s*([^:\s][^:]*?)\s*(?::\s*(\d+)\s*)?$")


@dataclass(frozen=True)
class SameKey:
    """What the scenes of one take share: a role (id, sensor) or an attribute, whole (`first` 0) or its first characters."""
    name: str
    first: int = 0

    def text(self) -> str:
        return f"{self.name}:{self.first}" if self.first else self.name


@dataclass(frozen=True)
class JoinRule:
    """One 結合ルール."""
    name: str
    same: tuple = ()
    #: The catalog it applies to (its label or group, any case); '' any.
    catalog: str = ""
    sensors: tuple = ()
    consecutive: str = ""
    step: float = 1.0
    within_min: float = WITHIN_DEFAULT
    #: Only scenes whose footprints overlap the one before's are joined.
    overlap: bool = False
    active: bool = True
    order: Optional[float] = None
    note: str = ""
    #: Its rows in the table (the first is saved on).
    object_ids: tuple = field(default=(), compare=False)

    @property
    def within_ms(self) -> int:
        return int(min(max(self.within_min, 0), WITHIN_MAX) * 60 * 1000)

    def same_text(self) -> str:
        return ", ".join(k.text() for k in self.same)

    def text(self) -> str:
        """The rule in words, for lists: 「sensor, id:20 が同じ・FRAME_NO が 1 ずつ・10 分以内・範囲が重なる」."""
        parts = []
        if self.same:
            parts.append(f"{self.same_text()} が同じ")
        if self.consecutive:
            parts.append(f"{self.consecutive} が {_number_text(self.step)} ずつ")
        parts.append(f"{_number_text(self.within_min)} 分以内")
        if self.overlap:
            parts.append("範囲が重なる")
        return "・".join(parts)


def _number_text(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def same_keys_of(text: Any) -> tuple[tuple, list[str]]:
    """The keys of a SAME_KEYS text (「sensor, id:20」; commas or 、 between them) and what is wrong with it."""
    keys, problems = [], []
    for part in re.split(r"[,、，\n]+", _text(text)):
        if not part.strip():
            continue
        m = _KEY.match(part)
        if m is None:
            problems.append(f"「{part.strip()}」は「属性名」か「属性名:文字数」で書く")
            continue
        name = m.group(1).strip()
        if name.casefold() in ROLES:
            name = name.casefold()
        first = int(m.group(2) or 0)
        if m.group(2) is not None and first <= 0:
            problems.append(f"「{part.strip()}」の文字数は 1 以上")
            continue
        if any(k.name.casefold() == name.casefold() for k in keys):
            continue
        keys.append(SameKey(name, first))
    return tuple(keys), problems


def names_of(value: Any) -> tuple:
    """The sensors of SENSORS: 「ALOS-2, ASNARO-2」 (commas, 、 or lines), or a team's rules (JOIN_RULES)."""
    return tuple(name_links.names_in(value))


def check_rule(rule: JoinRule, others: Sequence[JoinRule] = ()) -> list[str]:
    """Why a rule cannot be saved as it is ([] when it can)."""
    out = []
    if not rule.name.strip():
        out.append("名前を入れる")
    elif any(o.name.strip().casefold() == rule.name.strip().casefold() and o.object_ids != rule.object_ids for o in others):
        out.append(f"「{rule.name.strip()}」という名前のルールがすでにある")
    if not rule.same:
        out.append("同じでなければならない属性（例: sensor, id:20）を 1 つ以上入れる")
    if rule.consecutive and not (math.isfinite(rule.step) and rule.step > 0):
        out.append("連続とみなす差は 0 より大きい数")
    if not (math.isfinite(rule.within_min) and 0 < rule.within_min <= WITHIN_MAX):
        out.append(f"隣のシーンとの撮像日時の差は 0 より大きく {int(WITHIN_MAX)} 分以下")
    problem = too_long({role: (label, _texts(rule)[role]) for role, (label, _n) in TEXTS.items()}, {role: n for role, (_l, n) in TEXTS.items()})
    if problem:
        out.append(problem)
    return out


def _texts(rule: JoinRule) -> dict[str, str]:
    """What is typed of a rule, as it is written."""
    return {"name": rule.name.strip(), "catalog": rule.catalog.strip(), "sensors": ", ".join(rule.sensors), "same": rule.same_text(),
            "consecutive": rule.consecutive.strip(), "note": rule.note.strip()}


# ---- the settings file and the table ---------------------------------------------------------------------------


def rule_source_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`imageJoinRules`: the URL of the editable table TBL_IMAGE_JOIN_RULE, or { url, fields, where }."""
    return esri_source_of(value, "imageJoinRules", DEFAULT_RULE_FIELDS, problems, editable=True)


class ImageJoinRuleKeys:
    #: `imageJoinRules`: the Esri table of the 結合ルール the teams pick (scenes of one take joined as they open); None: none.
    image_join_rules: Optional[EsriSource] = setting("imageJoinRules", rule_source_of)


def _number(v: Any) -> Optional[float]:
    if isinstance(v, str):
        try:
            v = float(v.strip())
        except ValueError:
            return None
    return float(v) if is_number(v) and math.isfinite(v) else None


def _active(v: Any) -> bool:
    if v is None or v == "":
        return True
    if v is False or (is_number(v) and v == 0):
        return False
    return not re.fullmatch(r"(0|false|no|off|いいえ|無効|停止)", _text(v), re.IGNORECASE)


def _on(v: Any) -> bool:
    """A switch that is off unless set (OVERLAP_ONLY: 1, true, はい …)."""
    if v is None or v == "":
        return False
    return _active(v)


def rule_of(a: dict, f: dict, oid: Optional[int] = None) -> Optional[JoinRule]:
    """The rule of a row's attributes (None without a name)."""
    name = _text(a.get(f["name"]))
    if not name:
        return None
    same, _problems = same_keys_of(a.get(f["same"]))
    step = _number(a.get(f.get("step") or ""))
    within = _number(a.get(f.get("within") or ""))
    return JoinRule(name=name[:NAME_MAX], same=same, catalog=_text(a.get(f.get("catalog") or "")),
                    sensors=names_of(a.get(f.get("sensors") or "")), consecutive=_text(a.get(f.get("consecutive") or "")),
                    step=step if step is not None and step > 0 else 1.0,
                    within_min=within if within is not None and within > 0 else WITHIN_DEFAULT,
                    overlap=_on(a.get(f.get("overlap") or "")),
                    active=_active(a.get(f["active"])) if f.get("active") in a else True,
                    order=_number(a.get(f.get("order") or "")), note=_text(a.get(f.get("note") or "")),
                    object_ids=(oid,) if oid is not None else ())


def rules_of(rows: Sequence[tuple[dict, Optional[int]]], f: dict) -> list[JoinRule]:
    """The rules of the table's rows in their order (SORT_ORDER, then name); a name given twice is its first row."""
    out: dict[str, JoinRule] = {}
    for a, oid in rows:
        r = rule_of(a, f, oid)
        if r is None:
            continue
        key = r.name.casefold()
        if key in out:
            out[key] = replace(out[key], object_ids=out[key].object_ids + r.object_ids)
        else:
            out[key] = r
    return sorted(out.values(), key=lambda r: (r.order is None, r.order or 0, r.name.casefold()))


def _info(client: EsriClient, source: EsriSource, token: Optional[str], refresh: bool = False):
    info = client.layer(source.url, token, refresh=refresh)
    missing = [source.fields[k] for k in NEEDED if source.fields[k] not in info.field_types]
    if missing:
        raise EsriError(f"結合ルールの表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return info


def load_rules(client: EsriClient, source: EsriSource, token: Optional[str] = None,
               cancelled: Optional[Callable[[], bool]] = None) -> list[JoinRule]:
    """Every rule of the table (the stopped ones too), in their order."""
    info = _info(client, source, token)
    rows = client.query_all(source.url, source.where or "1=1", token, geometry=False, limit=10_000, cancelled=cancelled)
    oid_field = info.object_id_field
    out = []
    for row in rows:
        a = row.get("attributes") or {}
        oid = a.get(oid_field)
        out.append((a, int(oid) if is_number(oid) else None))
    return rules_of(out, source.fields)


def rule_attributes(rule: JoinRule, fields: dict, types: dict) -> dict:
    """The row of a rule as the table takes it (only the attributes it has)."""
    values = {**{role: text or None for role, text in _texts(rule).items()}, "step": rule.step if rule.consecutive else None,
              "within": rule.within_min, "overlap": rule.overlap, "active": rule.active, "order": rule.order}
    out = {}
    for role, v in values.items():
        name = fields.get(role)
        if not name or name not in types:
            continue
        t = types[name]
        if role in ("active", "overlap"):
            v = ("1" if v else "0") if t == "esriFieldTypeString" else (1 if v else 0)
        elif role == "order" and v is not None and "Integer" in (t or ""):
            v = int(round(v))
        out[name] = fit_value(v, t)
    return out


def save_rule(client: EsriClient, source: EsriSource, rule: JoinRule, token: Optional[str] = None,
              original: Optional[JoinRule] = None) -> JoinRule:
    """
    Adds a rule, or changes it (on its first row; its other rows deleted). Its object ids back. With `original` (as it
    was read) only what differs from it is written: what someone else changed of it since stays (「上へ」 wrote the whole
    rule as this window had read it). A text longer than its column: a ValueError, not cut (センサー cut in the middle of
    a name was another sensor's rule).
    """
    info = _info(client, source, token, refresh=True)
    fields, types = source.fields, info.field_types
    texts = _texts(rule)
    problem = too_long({fields[role]: (label, texts[role]) for role, (label, _n) in TEXTS.items() if fields.get(role) in types}, info.field_lengths)
    if problem:
        raise ValueError(problem)
    attributes = rule_attributes(rule, fields, types)
    oids = list(rule.object_ids)
    if oids:
        row = {"attributes": {**attributes, info.object_id_field: oids[0]}}
        if original is not None:
            row = changed_only(row, {"attributes": rule_attributes(original, fields, types)}, info.object_id_field)
        if not row and not oids[1:]:
            return rule
        result = client.apply_edits(source.url, updates=[row] if row else [], deletes=oids[1:], token=token)
    else:
        result = client.apply_edits(source.url, adds=[{"attributes": attributes}], token=token)
    failures = result.failures()
    if failures:
        raise EsriError(code="E305", detail="結合ルールの表: " + "、".join(failures[:3]))
    if oids:
        return replace(rule, object_ids=(oids[0],))
    added = [r.get("objectId") for r in result.add_results if isinstance(r, dict)]
    return replace(rule, object_ids=tuple(int(o) for o in added if is_number(o))[:1])


def rename_rule(client: EsriClient, source: EsriSource, old: str, new: str, token: Optional[str] = None) -> tuple[dict[str, int], list[str]]:
    """A rule saved under a new name: the teams that use it have the new name too (how many, and why others not)."""
    return name_links.rename(client, source.url, (old,), (new,), token)


def delete_rules(client: EsriClient, source: EsriSource, rules: Sequence[JoinRule], token: Optional[str] = None) -> int:
    """Deletes rules' rows; how many."""
    oids = [o for r in rules for o in r.object_ids]
    if not oids:
        return 0
    result = client.apply_edits(source.url, deletes=oids, token=token)
    failures = result.failures()
    if failures:
        raise EsriError(code="E305", detail="結合ルールの表: " + "、".join(failures[:3]))
    return len(oids)


def order_changes(rules: Sequence[JoinRule]) -> list[JoinRule]:
    """The rules whose SORT_ORDER changes when numbered 1, 2, 3… in the order given."""
    return [replace(r, order=float(n)) for n, r in enumerate(rules, start=1) if r.order != float(n)]


# ---- which rules a person uses -------------------------------------------------------------------------------


def rules_for(picked: Sequence[str], rules: Sequence[JoinRule]) -> list[JoinRule]:
    """
    The rules in use of those a person's teams pick (their names: core/request/groups.join_rules_picked, by the
    主たるチーム or else all their teams), in the rules' order.
    """
    names = {(n or "").strip().casefold() for n in picked if (n or "").strip()}
    return [r for r in rules if r.active and r.name.strip().casefold() in names]


# ---- joining by rules ------------------------------------------------------------------------------------------


def _attribute(record: Any, name: str) -> Any:
    a = getattr(record, "attributes", None) or {}
    if name in a:
        return a[name]
    folded = name.casefold()
    return next((v for k, v in a.items() if str(k).casefold() == folded), None)


def _value(record: Any, key: str) -> Any:
    if key == "id":
        return (getattr(record, "id", "") or "").strip()
    if key == "sensor":
        return (getattr(record, "sensor", "") or "").strip()
    return _attribute(record, key)


def key_of(rule: JoinRule, record: Any) -> Optional[tuple]:
    """What a record's take shares under a rule (its same keys' values), None when one is missing."""
    out = []
    for k in rule.same:
        v = _value(record, k.name)
        text = _text(v)
        if not text:
            return None
        out.append(text[:k.first] if k.first else text)
    return tuple(out)


def _catalog_names(record: Any) -> set:
    catalog = getattr(record, "catalog", None)
    return {n.strip().casefold() for n in (getattr(catalog, "label", "") or "", getattr(catalog, "group", "") or "") if n and n.strip()}


def applies(rule: JoinRule, record: Any) -> bool:
    """Whether a rule may join a record: its catalog and sensor, its keys, its time (and its number to go up)."""
    if not rule.active or not rule.same:
        return False
    if rule.catalog.strip() and rule.catalog.strip().casefold() not in _catalog_names(record):
        return False
    if rule.sensors and (getattr(record, "sensor", "") or "").strip().casefold() not in {s.casefold() for s in rule.sensors}:
        return False
    if ms_of(getattr(record, "acquired", None)) is None or not (getattr(record, "id", "") or "").strip():
        return False
    if rule.consecutive and _number(_attribute(record, rule.consecutive)) is None:
        return False
    return key_of(rule, record) is not None


def boxes_overlap(a: Any, b: Any) -> bool:
    """Whether two records' footprint boxes share some area (rule_joins without a better `overlaps`); unknown: no."""
    from .catalog.api import listed_image

    x, y = listed_image(a), listed_image(b)
    p, q = (x.box if x is not None else None), (y.box if y is not None else None)
    if not p or not q:
        return False
    return min(p[2], q[2]) > max(p[0], q[0]) and min(p[3], q[3]) > max(p[1], q[1])


def _overlapping(chain: list[Any], overlaps: Callable[[Any, Any], bool]) -> list[list[Any]]:
    """A chain cut where a scene's footprint does not overlap the one before's."""
    out: list[list[Any]] = []
    for r in chain:
        if out and overlaps(out[-1][-1], r):
            out[-1].append(r)
        else:
            out.append([r])
    return out


def _chains(rule: JoinRule, records: Sequence[Any], overlaps: Callable[[Any, Any], bool] = boxes_overlap) -> list[list[Any]]:
    """
    A key's records cut where the time from the one before is more than WITHIN_MIN (or the number does not go up by
    STEP, or, OVERLAP_ONLY, their footprints do not overlap).
    """
    chains = _time_chains(rule, records)
    if rule.overlap:
        chains = [part for chain in chains for part in _overlapping(chain, overlaps)]
    return chains


def _time_chains(rule: JoinRule, records: Sequence[Any]) -> list[list[Any]]:
    ordered = scene_order(records)
    chains: list[list[Any]] = []
    for r in ordered:
        if chains and ms_of(r.acquired) - ms_of(chains[-1][-1].acquired) <= rule.within_ms:
            chains[-1].append(r)
        else:
            chains.append([r])
    if not rule.consecutive:
        return chains
    out = []
    for chain in chains:
        by_number = sorted(chain, key=lambda r: (_number(_attribute(r, rule.consecutive)), ms_of(r.acquired), r.id))
        run: list[Any] = []
        for r in by_number:
            n = _number(_attribute(r, rule.consecutive))
            if run and abs(n - _number(_attribute(run[-1], rule.consecutive)) - rule.step) <= 1e-9 * max(1.0, abs(rule.step)):
                run.append(r)
            else:
                if run:
                    out.append(run)
                run = [r]
        if run:
            out.append(run)
    return out


def rule_joins(rules: Sequence[JoinRule], records: Sequence[Any], taken: Callable[[str], bool] = lambda _i: False,
               overlaps: Callable[[Any, Any], bool] = boxes_overlap) -> list[ImageJoin]:
    """
    The joined images the rules make of `records` (catalog records), in the rules' order: a scene one rule joins is
    no later rule's. `taken`: scenes joined otherwise (by hand), left out. `overlaps`: whether two records'
    footprints share some area (the rules with OVERLAP_ONLY).
    """
    left = {}
    for r in records:
        rid = (getattr(r, "id", "") or "").strip()
        if rid and not taken(rid) and rid not in left:
            left[rid] = r
    out: list[ImageJoin] = []
    for rule in rules:
        by_key: dict[tuple, list[Any]] = {}
        for r in left.values():
            if applies(rule, r):
                by_key.setdefault(key_of(rule, r), []).append(r)
        for group in by_key.values():
            for chain in _chains(rule, group, overlaps):
                if len(chain) < 2:
                    continue
                join = new_join(scene_order(chain)[:MOST_SCENES], rule.name)
                out.append(join)
                for s in join.scenes:
                    left.pop(s, None)
    return out


def rule_where(rule: JoinRule, record: Any, fields: dict, types: dict) -> Optional[str]:
    """
    The condition that reads a record's take from its catalog under a rule: the same keys, taken within SPAN_MS either
    side (a date or number time field; a text one is left out and the time looked at after). None when a key cannot be
    asked (an attribute the catalog does not have).
    """
    parts = []
    for k in rule.same:
        name = fields.get(k.name) if k.name in ROLES else next((n for n in types if n.casefold() == k.name.casefold()), None)
        if not isinstance(name, str) or not name:
            return None
        text = _text(_value(record, k.name))
        t = types.get(name) or ""
        if k.first:
            parts.append(f"{name} LIKE '{like_text(text[:k.first])}%' ESCAPE '\\'")
        elif re.search(r"Integer|Double|Single|OID", t) and _number(text) is not None:
            parts.append(f"{name} = {_number_text(_number(text))}")
        else:
            parts.append(f"{name} = {quote(text)}")
    if rule.sensors and isinstance(fields.get("sensor"), str) and "sensor" not in {k.name for k in rule.same}:
        parts.append(f"{fields['sensor']} IN ({', '.join(quote(s) for s in rule.sensors)})")
    acquired, at = fields.get("acquired"), ms_of(getattr(record, "acquired", None))
    t = types.get(acquired) if isinstance(acquired, str) else None
    if at is not None and t:
        from . import sql

        if t in ("esriFieldTypeDate", "esriFieldTypeTimestampOffset"):
            parts.append(f"{acquired} >= {sql.timestamp(at - SPAN_MS)} AND {acquired} <= {sql.timestamp(at + SPAN_MS)}")
        elif re.search(r"Integer|Double|Single", t):
            parts.append(f"{acquired} >= {at - SPAN_MS} AND {acquired} <= {at + SPAN_MS}")
    return " AND ".join(parts) if parts else None


def near(record: Any, others: Sequence[Any]) -> list[Any]:
    """Those of `others` taken within SPAN_MS of `record` (a take read from the catalog: its time looked at here too)."""
    at = ms_of(getattr(record, "acquired", None))
    if at is None:
        return []
    return [o for o in others if ms_of(getattr(o, "acquired", None)) is not None and abs(ms_of(o.acquired) - at) <= SPAN_MS]
