"""
画像の評価に出す地域の基準 (tsudo, 2026-12-24: 「画像の評価に出す関心地域、基準って
決められないんだっけ 種別が〇〇とか」; card 「設定ファイルで指定」): which named areas
(TBL_NAMED_AREA) the window of an image's ratings lists, by their 種類 (KIND),
用途 (AREA_USE) and カテゴリー (CATEGORY_ID, those under it too). `imageReviews.areas`
of the settings file; without it every active named area the image shows, as before.

The rows of one attribute are alternatives, the attributes all hold (種類が港か
施設で、用途が関心地域か両方). 画像全体 and the areas already rated are listed
whatever the rule; 「基準外も表示」 lists the others too (areas_outside).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence

from .esri import EsriClient, EsriError, quote
from .named_areas import (
    AREA_USES, USE_BOTH, USE_INTEREST, USE_PLACE, NamedAreaSettings, OrgArea, areas_over, category_names, descendants, load_categories,
)
from .util import is_record

#: The keys of `imageReviews.areas` and the attribute each is of.
KEYS = {"kinds": "種類", "uses": "用途", "categories": "カテゴリー"}
#: The words of AREA_USE that are not a place name, upper case (core/obs/alerts.py area_use_of reads the same).
_USE_WORDS = {USE_INTEREST: ("関心地域", "関心", "AOI", "INTEREST"), USE_BOTH: ("両方", "BOTH")}


@dataclass(frozen=True)
class AreaRule:
    """The named areas listed: of one of `kinds`, of one of `uses`, of one of `categories` (each: () for any)."""
    kinds: tuple[str, ...] = ()
    uses: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()

    def takes(self, area: OrgArea, categories: Optional[Iterable[str]] = None) -> bool:
        """Whether an area is of the rule (`categories`: the rule's with those under them, casefolded; its own when None)."""
        ids = {c.casefold() for c in (self.categories if categories is None else categories)}
        return (not self.kinds or area.kind in self.kinds) and (not self.uses or area.use in self.uses) \
            and (not self.categories or area.category.casefold() in ids)

    def text(self, names: Optional[dict[str, str]] = None) -> str:
        """`種類 港・施設、用途 関心地域・両方` (`names`: the categories' names by id, casefolded)."""
        shown = [(names or {}).get(c.casefold(), c) for c in self.categories]
        return "、".join(f"{label} {'・'.join(values)}" for label, values in
                        zip(KEYS.values(), (self.kinds, self.uses, shown)) if values)


def area_rule_of(value: Any, at: str, problems: list[str]) -> Optional[AreaRule]:
    """`imageReviews.areas`: { "kinds": […], "uses": […], "categories": […] } (a text for one); None for no rule."""
    if value in (None, False):
        return None
    if not is_record(value):
        problems.append(f'{at} は {{ "kinds": ["港"], "uses": ["関心地域", "両方"], "categories": ["PORT"] }} の形で指定')
        return None
    read: dict[str, tuple[str, ...]] = {}
    for k, v in value.items():
        if k not in KEYS:
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(KEYS)}）")
            continue
        items = [v] if isinstance(v, str) else v
        if not isinstance(items, list) or not all(isinstance(x, str) and x.strip() for x in items):
            problems.append(f"{at}.{k} は{KEYS[k]}の配列（空の値は不可）")
            continue
        items = list(dict.fromkeys(x.strip() for x in items))
        if k == "uses" and [x for x in items if x not in AREA_USES]:
            problems.append(f"{at}.uses は {'・'.join(AREA_USES)} から指定（{'・'.join(x for x in items if x not in AREA_USES)} は不可）")
            items = [x for x in items if x in AREA_USES]
        read[k] = tuple(items)
    rule = AreaRule(**read)
    return rule if rule != AreaRule() else None


def rule_problems(rule: Optional[AreaRule], named: Optional[NamedAreaSettings], at: str) -> list[str]:
    """A rule that lists nothing: no named areas, or a 種類 that cannot be chosen (not in `namedAreas.kinds`)."""
    if rule is None:
        return []
    if named is None:
        return [f"{at} は地名の表（namedAreas）といっしょに指定"]
    unknown = [k for k in rule.kinds if named.kinds and k not in named.kind_names()]
    return [f"{at}.kinds の「{'・'.join(unknown)}」は namedAreas.kinds にない種類"] if unknown else []


# ---- reading the areas ------------------------------------------------------------------------------


@dataclass
class RuledAreas:
    """The named areas over an image: each (OrgArea, rings), whether more were left out, and the rule as shown ("" for none)."""
    found: list[tuple]
    more: bool = False
    text: str = ""


def _in(field: str, values: Sequence[str]) -> str:
    return f"{field} IN ({', '.join(quote(v) for v in values)})"


def _where(rule: AreaRule, fields: dict[str, str], categories: Iterable[str]) -> str:
    """The rule as SQL, so that the server leaves out the others (a wide image shows thousands of place names)."""
    parts = []
    if rule.kinds:
        parts.append(_in(fields["kind"], rule.kinds))
    if rule.uses and USE_PLACE not in rule.uses:  # (a place name is also an empty or unknown 用途: told apart by `takes`)
        parts.append(_in(f"UPPER({fields['use']})", [w for u in rule.uses for w in _USE_WORDS[u]]))
    if rule.categories:
        parts.append(_in(f"UPPER({fields['category']})", sorted(c.upper() for c in categories)))
    return " AND ".join(f"({p})" for p in parts)


def _categories(client: EsriClient, named: NamedAreaSettings, rule: AreaRule, token: Optional[str]) -> tuple[set[str], dict[str, str]]:
    """The rule's categories with those under them (casefolded), and the categories' names; only its own without the table."""
    ids = {c.casefold() for c in rule.categories}
    if not ids or named.categories is None:
        return ids, {}
    every = load_categories(client, named.categories, token)
    return ids.union(*(descendants(every, c) for c in rule.categories)), category_names(every)


def _check(client: EsriClient, named: NamedAreaSettings, rule: AreaRule, token: Optional[str]) -> None:
    """The layer has the attributes the rule is of (else none would be listed, and no one would know why)."""
    fields, types = named.areas.fields, client.layer(named.areas.url, token).field_types
    roles = [r for r, wanted in (("kind", rule.kinds), ("use", rule.uses), ("category", rule.categories)) if wanted]
    missing = [fields[r] for r in roles if fields[r] not in types]
    if missing:
        raise EsriError(f"地名のレイヤーに基準の項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")


def areas_in(client: EsriClient, named: NamedAreaSettings, footprint: Sequence, rule: Optional[AreaRule] = None,
             token: Optional[str] = None) -> RuledAreas:
    """The active named areas crossing a footprint that are of the rule (every one without a rule)."""
    if rule is None:
        return RuledAreas(*areas_over(client, named, footprint, token))
    _check(client, named, rule, token)
    ids, names = _categories(client, named, rule, token)
    found, more = areas_over(client, named, footprint, token, where=_where(rule, named.areas.fields, ids))
    return RuledAreas([x for x in found if rule.takes(x[0], ids)], more, rule.text(names))


def areas_outside(client: EsriClient, named: NamedAreaSettings, footprint: Sequence, rule: AreaRule,
                  token: Optional[str] = None) -> RuledAreas:
    """The others crossing the footprint (「基準外も表示」)."""
    ids, names = _categories(client, named, rule, token)
    found, more = areas_over(client, named, footprint, token)
    return RuledAreas([x for x in found if not rule.takes(x[0], ids)], more, rule.text(names))
