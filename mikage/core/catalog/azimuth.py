"""
A catalog's 方位角 put right by the settings file (`imageCatalogs[].azimuthRules`; tsudo 2026-12-28 「モノによって画像カタログに
偽の方位角が入ってる…ひとまず設定ファイルで調整できないか」): until the catalog itself is mended, some images' value is left out or
turned, told by an attribute of theirs (the sensor unless `field` names another):

    "azimuthRules": [
      { "match": "SAT-A*", "use": false },
      { "match": "SAT-B", "add": 180 },
      { "field": "MODE", "match": "SPOT*", "add": 90 }
    ]

The first rule an image meets counts; one met by none keeps its value. `match` is compared as the 対比表 of 機密区分 is (whole or
with `*`; width, case and spaces around aside); `*` alone is every image. `use: false`: the image is as one without a 方位角 (the
map's 向き then asks クイック幾何補正 and the file); `add`: degrees added, kept from 0 to 360; `use: true`: as it is (an exception
before a wider rule).

What is read (`corrected`, in search.record_of) and what is asked of the server (`azimuth_condition`, in query.where_of) go by the
same rules, so the list shows what was searched. The page's 新着画像 reads the catalog itself: its copy is mikage-analysis'
src/feed/azimuth.ts.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from ..esri import like_text
from ..util import folded, is_name, is_number, is_record, js_string, wildcard

#: `match` of every image.
ANY = "*"
#: The Esri field types compared as numbers.
_NUMBERS = ("esriFieldTypeInteger", "esriFieldTypeSmallInteger", "esriFieldTypeBigInteger", "esriFieldTypeDouble",
            "esriFieldTypeSingle", "esriFieldTypeOID")
#: The least and the most a catalog writes a direction as (−180 to 180, or 0 to 360).
_LEAST, _MOST = -180, 360


@dataclass(frozen=True)
class AzimuthRule:
    """A line of `azimuthRules`: the images whose `column` is `match`, and what is done with their 方位角."""
    #: The attribute ('' only when `match` is ANY).
    column: str
    match: str
    #: False: the catalog's value is not used.
    use: bool = True
    #: Degrees added to it.
    add: float = 0
    _pattern: "re.Pattern[str]" = field(init=False, repr=False, compare=False, default=re.compile(""))

    def __post_init__(self) -> None:
        object.__setattr__(self, "_pattern", wildcard(self.match))

    @property
    def number(self) -> Optional[float]:
        """`match` as a number, for an attribute that is one; None when it is none."""
        try:
            n = float(folded(self.match))
        except ValueError:
            return None
        return n if math.isfinite(n) else None

    def meets(self, value: Any) -> bool:
        """Whether an image whose `column` is `value` is one of the rule's. A number is met whole only, as the server is asked."""
        if self.match == ANY:
            return True
        if value is None or value == "":
            return False
        if is_number(value):
            return self.number == value
        return self._pattern.fullmatch(folded(js_string(value))) is not None

    def to_json(self) -> dict[str, Any]:
        """The rule for the page (`mikage/feed/plan`)."""
        return {"field": self.column, "match": self.match, "use": self.use, "add": self.add}


def azimuth_rules_of(entry: dict[str, Any], fields: dict[str, Any], problems: list[str], at: str) -> tuple[AzimuthRule, ...]:
    """
    `azimuthRules` of a catalog's entry in the settings file (`fields`: its attribute names by role); a line that cannot be
    used is left out (why in `problems`).
    """
    if "azimuthRules" not in entry:
        return ()
    value = entry["azimuthRules"]
    if not isinstance(value, list):
        problems.append(f"{at}.azimuthRules は {{ field, match, use, add }} の配列で指定")
        return ()
    found = [_rule_of(r, problems, f"{at}.azimuthRules[{i}]", fields.get("sensor", "")) for i, r in enumerate(value)]
    rules = tuple(r for r in found if r is not None)
    if rules and not fields.get("azimuth"):
        problems.append(f"{at} の azimuthRules は fields.azimuth（方位角の属性名）があるときのみ使用")
        return ()
    return rules


def _rule_of(value: Any, problems: list[str], at: str, sensor: str) -> Optional[AzimuthRule]:
    if not is_record(value):
        problems.append(f"{at} は {{ field, match, use, add }} で指定")
        return None
    match = value.get("match")
    if is_number(match):
        match = js_string(match)
    if not isinstance(match, str) or not folded(match):
        problems.append(f"{at}.match はカタログの値で指定（* は任意の文字、* のみならすべての画像）")
        return None
    match = ANY if folded(match) == ANY else match.strip()
    column = value.get("field") or sensor
    if match == ANY and not value.get("field"):
        column = ""
    elif not is_name(column):
        problems.append(f"{at}.field はカタログの属性名で指定（省略は fields.sensor があるときのみ可能）")
        return None
    use, add = value.get("use"), value.get("add")
    if use is not None and not isinstance(use, bool):
        problems.append(f"{at}.use は true か false で指定（false: カタログの方位角を使用しない）")
        return None
    if add is not None and not is_number(add):
        problems.append(f"{at}.add は加算する角度（度）の数値で指定")
        return None
    if use is None and add is None:
        problems.append(f"{at} に use（false: 使用しない）か add（加算する角度）を指定")
        return None
    if use is False and add is not None:
        problems.append(f"{at} は use: false（使用しない）と add（加算する角度）のどちらか一方のみ指定")
        return None
    return AzimuthRule(column, match, use is not False, add or 0)


def corrected(rules: Sequence[AzimuthRule], azimuth: Optional[float], get: Callable[[str], Any]) -> tuple[Optional[float], str]:
    """
    An image's 方位角 by the rules (`get`: its attribute of a name), and what was done with the catalog's value ('' when it is
    as it was).
    """
    if azimuth is None:
        return None, ""
    rule = next((r for r in rules if r.meets(get(r.column))), None)
    if rule is None or rule.use and not rule.add % 360:
        return azimuth, ""
    if not rule.use:
        return None, f"カタログの値 {js_string(azimuth)}° は設定により不使用"
    return round((azimuth + rule.add) % 360, 6) % 360, f"カタログの値 {js_string(azimuth)}° に設定で {js_string(rule.add)}° を加算した値"


# ---- the search's condition -----------------------------------------------------------------------

def azimuth_condition(name: str, low: Optional[float], high: Optional[float], rules: Sequence[AzimuthRule] = (),
                      types: Optional[dict[str, str]] = None) -> str:
    """
    The `where` of a 方位角 from `low` to `high` (through north when low > high; None: open) of the attribute `name` as the
    rules put it right; '' without either. An image whose value is not used is as one without: left out.
    """
    low, high = (low if is_number(low) else None), (high if is_number(high) else None)
    if low is None and high is None:
        return ""
    either: list[str] = []
    unmet: list[str] = []
    for rule in rules:
        met, not_met = _conditions(rule, types or {})
        if rule.use:
            either.append(" AND ".join([*unmet, *([met] if met else []), _range(name, low, high, rule.add)]))
        if rule.match == ANY:
            break
        unmet.append(not_met)
    else:
        either.append(" AND ".join([*unmet, _range(name, low, high)]))
    if not either:
        return "1=0"
    return either[0] if len(either) == 1 else f"({' OR '.join(f'({e})' for e in either)})"


def _range(name: str, low: Optional[float], high: Optional[float], add: float = 0) -> str:
    """The condition of `name` + `add` degrees between two directions."""
    if not add % 360:
        if low is not None and high is not None and low > high:
            return f"({name} >= {_num(low)} OR {name} <= {_num(high)})"
        return " AND ".join([*([f"{name} >= {_num(low)}"] if low is not None else []),
                             *([f"{name} <= {_num(high)}"] if high is not None else [])])
    start, end = 0 if low is None else low, 360 if high is None else high
    width = end - start if start <= end else end - start + 360
    if width >= 360:
        return f"{name} IS NOT NULL"
    # What the catalog holds, before `add`: the same arc turned back, wherever it falls among the values written.
    first = (start - add) % 360
    arcs = [(first - turn, first + width - turn) for turn in (0, 360, 720)]
    # (Open above: up to 360, which is 0 again and not among them.)
    upto = "<" if high is None else "<="
    parts = [f"({name} >= {_num(a)} AND {name} {upto} {_num(b)})" for a, b in arcs if b >= _LEAST and a <= _MOST]
    return parts[0] if len(parts) == 1 else f"({' OR '.join(parts)})"


def _conditions(rule: AzimuthRule, types: dict[str, str]) -> tuple[str, str]:
    """The conditions of an image that meets the rule ('' for every one) and of one that does not (an empty attribute does not)."""
    c = rule.column
    if rule.match == ANY:
        return "", "1=0"
    if types.get(c) in _NUMBERS:
        if rule.number is None:
            return "1=0", "1=1"  # (a word, or a part of a number: no number is it; `meets`)
        n = _num(rule.number)
        return f"{c} = {n}", f"({c} IS NULL OR {c} <> {n})"
    words = _written(rule.match)
    if any("*" in w for w in words):
        likes = ["%".join(like_text(p) for p in w.split("*")) for w in words]
        yes = [f"UPPER({c}) LIKE '{w}' ESCAPE '\\'" for w in likes]
        no = [f"UPPER({c}) NOT LIKE '{w}' ESCAPE '\\'" for w in likes]
    else:
        quoted = ["'" + w.replace("'", "''") + "'" for w in words]
        yes, no = [f"UPPER({c}) = {w}" for w in quoted], [f"UPPER({c}) <> {w}" for w in quoted]
    met = yes[0] if len(yes) == 1 else f"({' OR '.join(yes)})"
    return met, f"({c} IS NULL OR {no[0]})" if len(no) == 1 else f"({c} IS NULL OR ({' AND '.join(no)}))"


def _written(match: str) -> list[str]:
    """The ways a value may be written in the catalog, in capitals: as in the settings file, half-width and full-width (`*` kept)."""
    narrow = unicodedata.normalize("NFKC", match)
    wide = "".join(chr(ord(ch) + 0xFEE0) if "!" <= ch <= "~" and ch != "*" else ch for ch in narrow)
    return list(dict.fromkeys(w.upper() for w in (match.replace("＊", "*"), narrow, wide)))


def _num(v: float) -> str:
    v = round(float(v), 6)
    return str(int(v)) if v.is_integer() else repr(v)
