"""
機密区分の表示 (tsudo, 2026-12-23: 「Webダッシュボードだけじゃ無く、ミカゲ全体で」;
設計方針「MIKAGE 機密区分の表示」): the settings file's `classification`.

The organisation's levels (`levels`, the lowest first: a name, the mark put
before a file's name, a colour, a line on how to handle it) and which table
is which (`default`, and `tables` by their TBL_ names for those that differ).
What is shown or written takes the highest level of the tables it used:

- the screen: `screen()`, the highest of every table, on the map's band
  (only with `qgisBar: true`, tsudo 2026-12-24 「QGISのバーに出すのはオプト
  インに」);
- what is handed on (a file, a copied text, a mail, a report): `of_tables`
  of the tables it was made of, its mark before the file's name or the first
  line. A file another system reads (撮像計画ファイル, AI's training data, a
  web map's JSON) gets none: its name and contents are that system's.

A level without a mark is shown nowhere (the lowest, for what is public);
without `classification` nothing is shown at all, as before. Nothing here
keeps anyone from reading or saving: it shows and records, no more.

One item's own level (1件ごと, tsudo 2026-12-23 「観測記録にも」): the column
SECURITY_LEVEL, a level's code (its name for one without: `Level.value`),
empty for its table's. What a person sees is always its name (`own`,
`label`), and a file's column by its format the name, the English or the
code (tsudo 2026-12-24 「区分の登録、符号だけにして、表示のとき読み替え」,
「書式ごとに決める」): `levels` is the 対照表, so a level may be renamed
without touching what is recorded. A value read in is known by any of the
three (`find`).

- an image (TBL_IMAGE_CATALOG): what its catalog says, lower than the table's
  too (`of_image`); MIKAGE only reads it. A catalog with other words for the
  levels says which is which (`Words`, `imageCatalogs[].securityLevel`).
- a record (観測記録・不可範囲, 参考情報 …): never below its table's nor its
  image's (`kept`), a person may only raise it.

The screen goes up with what is open (`hold`), a file with what it is made
of (`of_items`).

What cannot be read is taken as the highest level, never as none: a name
not among `levels`, a `default` left out.

Shared base: every feature that writes a file or shows a screen asks it
(`of`, set by the plugin when the settings are read, as core/audit's log).
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional

from .util import is_record
from .view_tables import VIEWS, view_of

#: A level's colour when the settings file gives none (white text is read on it).
COLOR = "#334155"
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
#: What a file's name cannot hold (Windows).
_NOT_IN_NAMES = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_SECOND = re.compile(r"_\d+$")
#: A table's name (TBL_OBSERVATION, a view's VW_OBS_RECORD).
_TABLE = re.compile(r"^[^\W\d]\w*$")


def _key(text: Any) -> str:
    """A level's name compared: width, case and spaces around do not matter (機密性２ = 機密性2)."""
    return unicodedata.normalize("NFKC", "" if text is None else str(text)).strip().casefold()


@dataclass(frozen=True)
class Level:
    """One level of `classification.levels`."""
    name: str
    #: Before a file's name and a text's first line (【機2】); "" : this level is shown nowhere.
    mark: str = ""
    color: str = COLOR
    #: How to handle it (複製・転送は許可制).
    note: str = ""
    #: Its place in the list, the lowest 0.
    rank: int = 0
    #: What SECURITY_LEVEL holds for it ('' : its name).
    code: str = ""
    #: Its name in English ('' : none; a file's English column has its name then, never nothing).
    en: str = ""

    @property
    def shown(self) -> bool:
        return bool(self.mark)

    @property
    def ink(self) -> str:
        """The text's colour on the level's: white, or black on a light one."""
        r, g, b = (int(self.color[i:i + 2], 16) for i in (1, 3, 5))
        return "#ffffff" if 0.299 * r + 0.587 * g + 0.114 * b < 150 else "#111111"

    @property
    def value(self) -> str:
        """What a record's SECURITY_LEVEL holds: its code, or its name."""
        return self.code or self.name

    @property
    def keys(self) -> set[str]:
        """What it is known by in a value read in or a setting: its name, code and English."""
        return {k for k in (_key(self.name), _key(self.code), _key(self.en)) if k}

    def said(self, words: str = "name") -> str:
        """It in a file's column: by its "name", its "en" or its "code" (its name when it has none)."""
        return {"en": self.en, "code": self.code}.get(words) or self.name

    @property
    def line(self) -> str:
        """The name and how to handle it, in one line."""
        return f"{self.name}（{self.note}）" if self.note else self.name


@dataclass(frozen=True)
class Classification:
    """`classification`; an empty one (no levels) marks nothing."""
    levels: tuple[Level, ...] = ()
    #: The level of a table not in `tables`.
    default: Optional[Level] = None
    #: By table name (upper case).
    tables: Mapping[str, Level] = field(default_factory=dict)
    #: `qgisBar`: the screen's level on QGIS's map (the band) and status bar; not unless the settings file says so.
    qgis_bar: bool = False

    def __bool__(self) -> bool:
        return bool(self.levels)

    def find(self, value: Any) -> Optional[Level]:
        """The level of that name, code or English; None for one not in the list."""
        key = _key(value)
        return next((v for v in self.levels if key in v.keys), None) if key else None

    def named(self, value: Any) -> Optional[Level]:
        """As `find`, but the highest for a value not in the list; None for an empty one (or without levels)."""
        if not _key(value) or not self.levels:
            return None
        return self.find(value) or self.levels[-1]

    def unknown(self, name: Any) -> str:
        """What to say of a value read in with a record that is not among the levels ('' for one that is, or an empty one)."""
        if not _key(name) or not self.levels or self.find(name) is not None:
            return ""
        return f"機密区分「{name}」は区分（{'・'.join(v.name for v in self.levels)}）になし。いちばん高い「{self.levels[-1].name}」で登録"

    def of_table(self, table: str) -> Optional[Level]:
        """
        A table's level (TBL_IMAGE_CATALOG_2, the analyses' name of a second service of a kind: TBL_IMAGE_CATALOG's); a
        database view's (VW_OBS_RECORD) not in `tables` is the highest of the tables it is made of.
        """
        name = table.upper()
        own = self.tables.get(name) or self.tables.get(_SECOND.sub("", name))
        if own is None:
            view = view_of(name)
            own = self.tables.get(view) or self.of_tables(*VIEWS[view]) if view else None
        return own or self.default

    def of_tables(self, *tables: str) -> Optional[Level]:
        """The highest level of the tables used (None: no `classification`, or no table)."""
        return highest(self.of_table(t) for t in tables)

    def of_item(self, table: str, *names: Any) -> Optional[Level]:
        """A record's: the highest of its table's and those named (its own SECURITY_LEVEL, its image's; empty ones: none)."""
        return highest([self.of_table(table), *(self.named(n) for n in names)])

    def of_image(self, name: Any) -> Optional[Level]:
        """An image's: its catalog's word for it (lower than the table's too), else the table's."""
        return self.named(name) or self.of_table("TBL_IMAGE_CATALOG")

    def screen(self) -> Optional[Level]:
        """QGIS's screen: the highest of every table (any dock may show any of them)."""
        return highest([self.default, *self.tables.values()])


@dataclass(frozen=True)
class Words:
    """
    An image catalog's own words for the levels (`imageCatalogs[].securityLevel`, tsudo 2026-12-24 「外部のやつもあるから、
    コンフィグで読み替え」): its values (S・C・U, 1・2・3) by the settings' names or codes, and the level of an image it gives none.
    """
    #: The catalog's value → the level's name (or code); the values are compared as the names are (`_key`).
    values: Mapping[str, str] = field(default_factory=dict)
    #: An image without a value (an empty one, or a catalog without such a column); '' : its table's.
    default: str = ""
    _by_key: Mapping[str, str] = field(init=False, repr=False, compare=False, default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_key", {_key(word): name for word, name in self.values.items()})

    def name_of(self, value: str) -> str:
        """The level's name for a catalog's value (one not among `values`: as it is)."""
        key = _key(value)
        return self._by_key.get(key, value.strip()) if key else self.default


NONE = Classification()
#: A catalog whose values are the levels' names themselves.
AS_WRITTEN = Words()

#: What MIKAGE writes, copies and mails (the audit log's `action`) and the tables it is made of: a new one is added here
#: (tests/test_classification.py finds one left out).
USED: dict[str, tuple[str, ...]] = {
    "observations": ("TBL_OBSERVATION",),
    "observations-csv": ("TBL_OBSERVATION",),
    "observation-report": ("TBL_OBSERVATION", "TBL_OBSERVATION_AREA", "TBL_IMAGE_CATALOG"),
    "observation-summary": ("TBL_OBSERVATION",),
    "taxonomy-json": ("TBL_TAXONOMY", "TBL_TAXONOMY_MEMBER"),
    "taxonomy-csv": ("TBL_TAXONOMY", "TBL_TAXONOMY_MEMBER"),
    "alert-text": ("TBL_ALERT_LOG", "TBL_OBSERVATION"),
    "alert-log": ("TBL_ALERT_LOG", "TBL_OBSERVATION"),
    "alert-feed": ("TBL_ALERT_LOG", "TBL_OBSERVATION"),
    "alert-dashboard": ("TBL_ALERT_LOG", "TBL_OBSERVATION"),
    # With the records' and the 通報's own (core/obs/handover.level_of).
    "handover-memo": ("TBL_HANDOVER_MEMO", "TBL_OBSERVATION", "TBL_IMAGING_REQUEST", "TBL_ALERT_LOG", "TBL_ASSIGNMENT"),
    # With the tables of what is linked to the event (core/events.level_of).
    "event-csv": ("TBL_EVENT", "TBL_EVENT_LINK"),
    "event-summary": ("TBL_EVENT", "TBL_EVENT_LINK"),
    "reference-info": ("TBL_REFERENCE_INFO", "TBL_REFERENCE_LINK"),
    # A plan tells what is to be imaged, as the requests do.
    "imaging-plan-csv": ("TBL_SATELLITE", "TBL_IMAGING_REQUEST"),
    "imaging-plan-ics": ("TBL_SATELLITE", "TBL_IMAGING_REQUEST"),
    "spectrum-csv": ("TBL_IMAGE_CATALOG",),
    "image-paths": ("TBL_IMAGE_CATALOG",),
    "exercise-grades": ("TBL_TRAINING_EXERCISE", "TBL_TRAINING_RESULT"),
    "feature-use": ("TBL_FEATURE_USE",),
    # The tables its SQL read.
    "analysis-csv": (), "analysis-result": (), "data-chat-csv": (), "data-chat-result": (),
}
#: Read by other systems as they are agreed with them: never marked.
NOT_MARKED = ("plan-file", "plan-file-removed", "webmap-json")


def highest(levels: Iterable[Optional[Level]]) -> Optional[Level]:
    return max((v for v in levels if v is not None), key=lambda v: v.rank, default=None)


# ---------------------------------------------------------------- what is handed on

def mark_of(level: Optional[Level]) -> str:
    return level.mark if level is not None else ""


def file_name(name: str, level: Optional[Level]) -> str:
    """A file's name (or path) with the level's mark before it, once."""
    mark = mark_of(level)
    folder, base = os.path.split(name)
    return name if not mark or not base or base.startswith(mark) else os.path.join(folder, mark + base)


def text(body: str, level: Optional[Level]) -> str:
    """A text handed on (copied, a mail's subject) with the level's mark before its first line, once."""
    mark = mark_of(level)
    return body if not mark or not body or body.startswith(mark) else mark + body


def detail(level: Optional[Level], more: Optional[dict] = None) -> Optional[dict]:
    """An audit record's `detail` with the level's name (`level`); without one, `more` as it is."""
    return more if level is None else {**(more or {}), "level": level.name}


# ---------------------------------------------------------------- the settings in use

_current: Classification = NONE


def use(settings: Optional[Classification]) -> None:
    """The settings every screen and file is marked by (None: none)."""
    global _current
    _current = settings or NONE


def current() -> Classification:
    return _current


def of(what: str, *tables: str) -> Optional[Level]:
    """The level `what` (USED) is marked with: the highest of its tables and of `tables`, those used this time besides."""
    return _current.of_tables(*USED.get(what, ()), *tables)


def of_items(what: str, names: Iterable[Any], *tables: str) -> Optional[Level]:
    """As `of`, raised by the items' own levels (their SECURITY_LEVEL)."""
    return highest([of(what, *tables), *(_current.named(n) for n in set(names))])


def of_images(names: Iterable[Any]) -> Optional[Level]:
    """What is made of some images alone (their paths, a spectrum): the highest of theirs."""
    return highest(_current.of_image(n) for n in set(names))


def label(value: Any) -> str:
    """A SECURITY_LEVEL as a person sees it: the level's name (one not among them, and without `classification`: as it is)."""
    level = _current.find(value)
    return level.name if level is not None else str(value or "").strip()


def row_label(roles: Mapping[str, Any], words: Words = AS_WRITTEN, settings: Optional[Classification] = None) -> Optional[Callable[[Any], Any]]:
    """
    For a table read as it is (the SQL of データ分析 and ミカゲと話す): what puts the values of its SECURITY_LEVEL (`roles`) as a
    person sees them, by the levels' names, whichever way they are written (a code, the English, a catalog's own word: `words`),
    so that a row of a code and one of a name count as the same. An empty value and one not among the levels stay as they are.
    None where nothing needs it. The server holds other texts: conditions and keys on the column are not sent to it
    (core/analysis_plan.py; the page of 統合データ分析 does the same, its src/core/classification.ts).
    """
    s = settings if settings is not None else _current
    if not roles.get("securityLevel") or not s or not (words.values or any(v.code or v.en for v in s.levels)):
        return None

    def say(value: Any) -> Any:
        if value is None or not str(value).strip():
            return value
        name = words.name_of(str(value))
        level = s.find(name)
        return level.name if level is not None else name

    return say


def image_value(name: Any) -> str:
    """The SECURITY_LEVEL of an image read from its catalog (`name`: its column's; as it is without `classification`)."""
    level = _current.of_image(name)
    return level.value if level is not None else str(name or "").strip()


def highest_value(names: Iterable[Any]) -> str:
    """The highest of some SECURITY_LEVELs ('' of none; without `classification`: the first)."""
    given = [str(n).strip() for n in names if n and str(n).strip()]
    level = highest(_current.named(n) for n in given)
    return level.value if level is not None else given[0] if given else ""


def kept(table: str, own: str, *names: Any) -> str:
    """The SECURITY_LEVEL a record of `table` is saved with: never below the table's nor `names`' (as it is without `classification`)."""
    level = _current.of_item(table, own, *names)
    return level.value if level is not None else own


def own(table: str, name: str, words: str = "name") -> str:
    """The level an item of `table` is shown or written out with (its own, else its table's), in those words (`Level.said`)."""
    level = _current.of_item(table, name)
    return level.said(words) if level is not None else name


_held: dict[str, Level] = {}
_watcher: Optional[Callable[[], None]] = None


def watch(changed: Optional[Callable[[], None]]) -> None:
    """Told when what is open changes the screen's level (the plugin's marks; None: no more, and nothing is held)."""
    global _watcher
    _watcher = changed
    if changed is None:
        _held.clear()


def hold(key: str, names: Iterable[Any] = ()) -> None:
    """The levels (their names) of what a part of the screen shows now (`key`: 画像, 観測記録, 参考情報); none: nothing."""
    was = screen()
    _held.pop(key, None)
    level = highest(_current.named(n) for n in set(names))
    if level is not None:
        _held[key] = level
    if _watcher is not None and screen() != was:
        _watcher()


def held(key: str) -> Optional[Level]:
    """The highest level of what a part of the screen shows (`hold`): the images open, for a map drawn of the canvas."""
    return _held.get(key)


def screen() -> Optional[Level]:
    """The screen's level now: the tables' highest, raised while an image or a record above it is open."""
    base = _current.screen()
    return base if base is None else highest([base, *(_current.named(v.name) for v in _held.values())])


# ---------------------------------------------------------------- the settings file

def _level_of(value: Any, at: str, rank: int, problems: list[str]) -> Optional[Level]:
    value = {"name": value} if isinstance(value, str) else value
    name = value.get("name") if is_record(value) else None
    if not isinstance(name, str) or not name.strip():
        problems.append(f"{at} は区分の名前（文字列）か {{ code, name, en, mark, color, note }} で指定")
        return None
    out: dict[str, Any] = {"name": name.strip(), "rank": rank}
    for key in ("code", "en", "mark", "note"):
        v = value.get(key)
        if v is None:
            continue
        if key == "code" and isinstance(v, int) and not isinstance(v, bool):
            v = str(v)
        if isinstance(v, str):
            out[key] = " ".join(v.split())
        else:
            problems.append(f"{at}.{key} は文字列で指定")
    if _NOT_IN_NAMES.search(out.get("mark", "")):
        problems.append(f"{at}.mark はファイル名に使える文字で指定（\\ / : * ? \" < > | は不可）")
        out["mark"] = _NOT_IN_NAMES.sub("", out["mark"])
    color = value.get("color")
    if color is not None:
        if isinstance(color, str) and _COLOR.match(color.strip()):
            out["color"] = color.strip().lower()
        else:
            problems.append(f"{at}.color は #rrggbb で指定")
    return Level(**out)


def classification_of(value: Any, problems: list[str]) -> Classification:
    """`classification`: { levels: [{ code, name, en, mark, color, note }], default, tables: { TBL_…: name or code }, qgisBar } (false: none)."""
    if value is None or value is False:
        return NONE
    if not is_record(value) or not isinstance(value.get("levels"), list):
        problems.append("classification は { levels, default, tables } で指定（levels は区分を低い順に並べた配列）")
        return NONE
    levels: list[Level] = []
    for i, v in enumerate(value["levels"]):
        level = _level_of(v, f"classification.levels[{i}]", len(levels), problems)
        if level is None:
            continue
        if any(_key(x.name) == _key(level.name) for x in levels):
            problems.append(f"classification.levels の「{level.name}」が重複")
            continue
        for key, word in (("code", "符号"), ("en", "英語")):
            mine = getattr(level, key)
            other = next((x for x in levels if _key(mine) in x.keys), None) if mine else None
            if other is not None:
                problems.append(f"classification.levels の「{level.name}」の {key}（{word}）「{mine}」が「{other.name}」と重複。使わない")
                level = replace(level, **{key: ""})
        clash = next((x for x in levels if _key(level.name) in x.keys), None)
        if clash is not None:
            problems.append(f"classification.levels の「{level.name}」が「{clash.name}」の符号か英語と重複")
            continue
        levels.append(level)
    if not levels:
        problems.append("classification.levels に区分なし")
        return NONE
    for key, said in (("code", "符号）なし。この区分は名前のまま登録する"), ("en", "英語）なし。書き出しの英語の列には日本語の名前を書く")):
        without = [x.name for x in levels if not getattr(x, key)]
        if without and len(without) < len(levels):
            problems.append(f"classification.levels の{'・'.join(f'「{n}」' for n in without)}に {key}（{said}")
    names = {k: x for x in reversed(levels) for k in x.keys}

    def named(name: Any, at: str) -> Level:
        found = names.get(_key(name)) if isinstance(name, str) else None
        if found is None:
            problems.append(f"{at} は levels の名前か符号（{'・'.join(x.name for x in levels)}）で指定。いちばん高い「{levels[-1].name}」として扱う")
        return found or levels[-1]

    default = named(value.get("default"), "classification.default")
    tables: dict[str, Level] = {}
    given = value.get("tables")
    if is_record(given):
        for table, name in given.items():
            if not _TABLE.match(str(table)):
                problems.append(f"classification.tables の「{table}」は表の名前（TBL_OBSERVATION など）で指定")
                continue
            tables[str(table).upper()] = named(name, f"classification.tables.{table}")
    elif given is not None:
        problems.append("classification.tables は { 表の名前: 区分の名前 } で指定")
    bar = value.get("qgisBar", False)
    if not isinstance(bar, bool):
        problems.append("classification.qgisBar は true か false で指定（true: QGIS の地図の上端とステータスバーに出す）")
        bar = False
    return Classification(tuple(levels), default, tables, bar)


def words_of(value: Any, problems: list[str], at: str) -> Words:
    """`imageCatalogs[].securityLevel`: { values: { the catalog's value: a level's name }, default: a level's name }."""
    if value is None:
        return AS_WRITTEN
    if not is_record(value):
        problems.append(f"{at} は {{ values: {{ カタログの値: 区分の名前 }}, default: 区分の名前 }} で指定")
        return AS_WRITTEN
    values: dict[str, str] = {}
    given = value.get("values")
    if is_record(given):
        for word, name in given.items():
            if not _key(word):
                problems.append(f"{at}.values の空の値は {at}.default で指定")
            elif not isinstance(name, str) or not name.strip():
                problems.append(f"{at}.values の「{word}」は区分の名前（文字列）で指定")
            else:
                values[word.strip()] = name.strip()
    elif given is not None:
        problems.append(f"{at}.values は {{ カタログの値: 区分の名前 }} で指定")
    default = value.get("default")
    if default is not None and not isinstance(default, str):
        problems.append(f"{at}.default は区分の名前（文字列）で指定")
        default = None
    return Words(values, (default or "").strip())


def words_problems(settings: Classification, words: Words, at: str) -> list[str]:
    """What is wrong with a catalog's `Words` beside the settings' levels: none of them, or names not among them."""
    if words == AS_WRITTEN:
        return []
    if not settings:
        return [f"{at} は classification（機密区分の表示）がないため使わない"]
    said = [(f"{at}.values の「{word}」", name) for word, name in words.values.items()]
    said += [(f"{at}.default", words.default)] if words.default else []
    return [f"{where} は classification.levels の名前か符号（{'・'.join(v.name for v in settings.levels)}）で指定。いちばん高い「{settings.levels[-1].name}」として扱う"
            for where, name in said if settings.find(name) is None]
