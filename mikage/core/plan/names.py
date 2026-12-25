"""
Satellite names that differ between catalogs: the satellite catalog says
「WorldView-3」 where the image catalog's sensor says 「WV03」. The tables
of `satelliteAliases` (Esri tables, so the names are kept with the data,
not in the settings file) give a satellite's other names, a row each (or
several in one row, separated by commas). Names are compared by their
letters and digits only, regardless of case (`WorldView-3` = `worldview3`).

A row may also say the kind (`kind`: 種別, a name of `satelliteKinds`) of the images of that name (tsudo 2026-12-25:
「光学衛星で、IRも積んでる場合の最適な登録方法」, card 「センサー名が別」): a satellite carrying a camera and an infrared
sensor is one row of the satellite catalog, and its images 「K3A」 are 光学, 「K3A-IR」 IR (kind_of).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence

from ..esri import EsriClient
from ..util import is_name, is_record, is_url, layer_url

#: `kind` may be left out (the images of the name are then of the satellite's kind, as before), and so may `satId` (SAT_ID):
#: the satellite's ID beside its name (2026-12-25; core/name_links.py reads and writes it, nobody else asks for it).
ALIAS_ROLES = ("satellite", "alias", "kind", "satId")
NEEDED_ROLES = ("satellite", "alias")
ALIAS_ROLE_LABELS = {"satellite": "衛星名", "alias": "別名", "kind": "種別", "satId": "衛星 ID"}
SAT_ID = "SAT_ID"
_TABLE = re.compile(r"/(FeatureServer|MapServer)/\d+/?$", re.IGNORECASE)
_SEPARATORS = re.compile(r"[,、，;；\r\n]+")


def plain(s: Any) -> str:
    """Letters and digits only, lower case: `WorldView-3` → `worldview3`."""
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


def aliases_of(value: Any) -> tuple[str, ...]:
    """The names of an `aliases` attribute: 「WV03, WV3」 (commas, 、 or semicolons between them), blanks left out."""
    if value is None or isinstance(value, (dict, bool)):
        return ()
    items = value if isinstance(value, (list, tuple)) else _SEPARATORS.split(str(value))
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return tuple(out)


@dataclass
class SatelliteNames:
    """Which names are one satellite's: each group holds a satellite's name, id and aliases (plain)."""
    groups: list[frozenset] = field(default_factory=list)
    #: (a name as written, the kind the table gives its images as written): the rows with a kind only.
    kinds: tuple = ()

    @staticmethod
    def of(entries: Iterable[Sequence[Any]], kinds: Iterable[Sequence[str]] = ()) -> "SatelliteNames":
        """The groups of (name, id, *aliases) entries; entries without aliases add nothing. `kinds`: (name, kind) of the names with one."""
        groups: list[frozenset] = []
        for entry in entries:
            names = frozenset(p for p in (plain(n) for n in entry) if p)
            if len(names) > 1 and names not in groups:
                groups.append(names)
        return SatelliteNames(groups, tuple(dict.fromkeys((str(n), str(k)) for n, k in kinds if plain(n) and str(k).strip())))

    def __bool__(self) -> bool:
        return bool(self.groups)

    def expand(self, *values: Any) -> set[str]:
        """The plain names of `values`, and of every name of the satellites they name."""
        given = {p for p in (plain(v) for v in values) if p}
        out = set(given)
        # Not passed on: 「SkySat」 may be an alias of SkySat-C12 and of SkySat-C13 without the two being one.
        for g in self.groups:
            if given & g:
                out |= g
        return out

    def same(self, a: Any, b: Any) -> bool:
        """Whether two names are one satellite's (the same plain name, or names of one group)."""
        pa, pb = plain(a), plain(b)
        if not pa or not pb:
            return False
        return pa == pb or any(pa in g and pb in g for g in self.groups)

    def kind_of(self, value: Any) -> Optional[str]:
        """
        The kind (its name in `satelliteKinds`) the table gives the images a catalog calls `value` (an image's sensor):
        that of the same name, else of the longest name `value` begins with as a satellite's (「K3A-IR 2」 of 「K3A-IR」, not of
        「K3A」; names_satellite). None when the table says none (a name it lists without a kind too), or several.
        """
        p = plain(value)
        if not p or not self.kinds:
            return None
        found = [k for n, k in self.kinds if plain(n) == p]
        if not found and any(p in g for g in self.groups):
            return None
        if not found:
            near = [(len(plain(n)), k) for n, k in self.kinds if names_satellite(value, {plain(n)}, (n,))]
            longest = max((size for size, _k in near), default=0)
            found = [k for size, k in near if size == longest]
        from .kinds import kinds

        named = {kinds().of_text(k).name for k in found}
        return named.pop() if len(named) == 1 else None


NO_NAMES = SatelliteNames()


def name_rank(value: Any, names: set[str]) -> int:
    """How well a catalog value (an image's sensor) names one of `names`: 2 the same, 1 one inside the other, 0 not."""
    s = plain(value)
    if not s or not names:
        return 0
    if s in names:
        return 2
    return 1 if any(s in n or n in s for n in names) else 0


def _words(s: Any) -> str:
    """Lower case, every run of other characters one space: `WorldView-3 PAN` → `worldview 3 pan`."""
    return " ".join("".join(ch if ch.isalnum() else " " for ch in str(s or "").lower()).split())


def names_satellite(value: Any, names: set[str], written: Iterable[Any] = ()) -> bool:
    """
    Whether a catalog value (an image's sensor) is of one of the satellites
    `names` (plain names, aliases included) or `written` (as written: a
    satellite or a series): the same plain name; a written name as whole
    words at the start (`OPT-X` → `OPT-X 2`, `WorldView-3` → `WorldView-3 PAN`);
    or a plain name followed by digits (`optx` → `optx2`). Not a model
    number running on (`KOMPSAT-3` is not `KOMPSAT-3A`), nor a shorter name
    (`ALOS` is not `ALOS-2`): those are other satellites (#78).
    """
    s = plain(value)
    if not s:
        return False
    if s in names:
        return True
    words = _words(value)
    for w in written:
        ww = _words(w)
        if ww and (words == ww or words.startswith(ww + " ")):
            # 「KOMPSAT 3」 then 「A」: the words go on, but a letter right after a number is another model.
            rest = words[len(ww):].split()
            if not (rest and ww[-1].isdigit() and rest[0][0].isalpha() and len(rest[0]) == 1):
                return True
    for n in names:
        if n and s.startswith(n) and len(s) > len(n) and n[-1].isalpha() and s[len(n):].isdigit():
            return True
    return False


def best_named(found: Sequence[dict], value_of: Callable[[dict], Any], names: set[str]) -> dict:
    """The feature whose value names the satellite best (the same name, then one inside the other), else the first."""
    best, rank = found[0], 0
    for f in found:
        r = name_rank(value_of(f), names)
        if r > rank:
            best, rank = f, r
            if r == 2:
                break
    return best


@dataclass
class AliasTableConfig:
    """One table of `satelliteAliases`: a row per other name of a satellite."""
    label: str
    url: str
    #: `satellite`: the satellite's name (or id) in the satellite catalog; `alias`: its other name(s); `kind`: the kind of
    #: the images of that name (left out: the satellite's); `satId`: the satellite's ID.
    fields: dict[str, str]
    where: Optional[str] = None


def alias_tables_of(value: Any, problems: list[str]) -> list[AliasTableConfig]:
    """The tables of `satelliteAliases` (one object, or an array of them), each checked on its own."""
    items = value if isinstance(value, list) else [value]
    out: list[AliasTableConfig] = []
    for i, item in enumerate(items):
        at = f"satelliteAliases[{i}]" if isinstance(value, list) else "satelliteAliases"
        if not is_record(item):
            problems.append(f"{at} はオブジェクトで指定")
            continue
        url = item.get("url")
        if not is_url(url) or not _TABLE.search(url.split("?", 1)[0]):
            problems.append(f"{at} の url は …/FeatureServer/2 のようなテーブルの URL で指定")
            continue
        fields = item.get("fields")
        if not is_record(fields):
            problems.append(f"{at} に fields（属性名の対応）なし")
            continue
        mapped: dict[str, str] = {"satId": SAT_ID}
        for role in ALIAS_ROLES:
            name = fields.get(role)
            if name is None or name == "":
                if role in NEEDED_ROLES:
                    problems.append(f"{at} に fields.{role}（{ALIAS_ROLE_LABELS[role]}の属性）なし")
            elif is_name(name):
                mapped[role] = name
            else:
                problems.append(f"{at} の fields.{role} は属性名（英数字と _）で指定")
        if any(role not in mapped for role in NEEDED_ROLES):
            continue
        label, where = item.get("label"), item.get("where")
        out.append(AliasTableConfig(
            label=label if isinstance(label, str) and label else f"衛星名の対応表 {i + 1}",
            url=layer_url(url), fields=mapped,
            where=where.strip() if isinstance(where, str) and where.strip() else None))
    return out


def load_satellite_names(client: EsriClient, tables: Sequence[AliasTableConfig],
                         cancelled: Optional[Callable[[], bool]] = None) -> tuple[SatelliteNames, list[str]]:
    """
    The names of the alias tables (rows of one satellite grouped together) with their kinds, and what failed. A table whose
    kind attribute cannot be read (the column not added yet) is read without it, and that is said.
    """
    by_satellite: dict[str, list[str]] = {}
    kinds: list[tuple[str, str]] = []
    problems: list[str] = []
    for table in tables:
        f = table.fields

        def read(*roles: str, table: AliasTableConfig = table, f: dict = f) -> list[dict]:
            return client.query_all(table.url, table.where or "1=1", out_fields=",".join(f[r] for r in roles), geometry=False,
                                    cancelled=cancelled)

        try:
            try:
                rows = read(*(r for r in ALIAS_ROLES if r in f and r != "satId"))
            except Exception as error:  # noqa: BLE001 (the names alone, when they can be read)
                if "kind" not in f:
                    raise
                rows = read(*NEEDED_ROLES)
                problems.append(f"{table.label} の種別（{f['kind']}）は読み込み不可: {error}")
        except Exception as error:  # noqa: BLE001 (reported, the others still read)
            problems.append(f"{table.label} の取得に失敗: {error}")
            continue
        for row in rows:
            a = row.get("attributes") or {}
            satellite = str(a.get(f["satellite"]) or "").strip()
            if plain(satellite):
                names = aliases_of(a.get(f["alias"]))
                by_satellite.setdefault(plain(satellite), [satellite]).extend(names)
                kind = str(a.get(f["kind"]) or "").strip() if "kind" in f else ""
                if kind:
                    kinds.extend((n, kind) for n in names)
    return SatelliteNames.of(by_satellite.values(), kinds), problems
