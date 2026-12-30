"""
機密区分の表示 (tsudo, 2026-12-23: 「Webダッシュボードだけじゃ無く、ミカゲ全体で」;
設計方針「MIKAGE 機密区分の表示」): the settings file's `classification`.

A 区分 is a level and the kinds of information under it (`Marking`; tsudo
2026-12-24 「まずレベル、それぞれのレベルの中でも、この情報(営業情報、技術情報、
特許)の組み合わせ」): the organisation's levels (`levels`, the lowest first: a
name, the mark put before a file's name, a colour, a line on how to handle it),
its kinds of information (`categories`, any number of them on one thing; none
in the settings: levels only, as before) and which table is which (`default`,
and `tables` by their TBL_ names for those that differ). What is shown or
written takes the highest level of the tables it used and every kind of
information of theirs (秘密の営業情報 and 秘密の技術情報: 秘密・営業情報・技術情報;
極秘の技術情報 and 秘密の営業情報: 極秘・営業情報・技術情報, tsudo 「高いレベルに
全種類」), so what follows says "the highest" for both (`highest`):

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
without touching what is recorded. A value read in is known by its name or
code (`find`). Its kinds of information are in a second column,
SECURITY_CATEGORY (their codes, or names, between commas). Inside MIKAGE the
two go together as one text, `level//category,category` (`join`, and `split`
where they are read and written), so that whatever carries a thing's level
carries its kinds of information too.

- an image (TBL_IMAGE_CATALOG): what its catalog says, lower than the table's
  too (`of_image`); MIKAGE only reads it. An outside catalog's rules for its own
  fields are put into ours by its 対比表 (`Words`, `imageCatalogs[].securityLevel`;
  tsudo 2026-12-24 「外部の画像カタログの機密フィールド規則を、対比表で中の区分に
  分けたい」).
- a record (観測記録・不可範囲, 参考情報 …): never below its table's nor its
  image's (`kept`), a person may only raise it and add kinds of information.

The screen goes up with what is open (`hold`), a file with what it is made
of (`of_items`).

What cannot be read is taken as the highest level, never as none: a name
not among `levels`, a `default` left out. A kind of information not among
`categories` is shown as it is written.

Shared base: every feature that writes a file or shows a screen asks it
(`of`, set by the plugin when the settings are read, as core/audit's log).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, TypeVar

from .setting import setting
from .util import folded as _key, is_name, is_record, wildcard
from .view_tables import VIEWS, view_of

#: A level's colour when the settings file gives none (white text is read on it).
COLOR = "#334155"
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
#: What a file's name cannot hold (Windows).
_NOT_IN_NAMES = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_SECOND = re.compile(r"_\d+$")
#: A table's name (TBL_OBSERVATION, a view's VW_OBS_RECORD).
_TABLE = re.compile(r"^[^\W\d]\w*$")
#: Between a level and its kinds of information, and between these, where the two columns go as one text (`join`).
_PARTS = "//"
_LIST = re.compile(r"[,、;]")
#: What a name or a code cannot hold, being the above.
_NOT_IN_LEVEL = re.compile(r"/{2,}")
_NOT_IN_CATEGORY = re.compile(r"/{2,}|[,、;]")
#: Between the kinds of information a person reads, by the words (`Marking.said`).
_BETWEEN = {"en": ", ", "code": ","}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def join(level: Any, categories: Any = "") -> str:
    """The columns SECURITY_LEVEL and SECURITY_CATEGORY as the one text a thing's 機密区分 is carried by (`split`)."""
    level, categories = _text(level), _text(categories)
    return f"{level}{_PARTS}{categories}" if categories else level


def split(value: Any) -> tuple[str, str]:
    """A 機密区分's text as the two columns: the level and the kinds of information ('' each: none)."""
    level, _parts, categories = _text(value).partition(_PARTS)
    return level.strip(), categories.strip()


def cells(value: Any) -> tuple[Optional[str], Optional[str]]:
    """A 機密区分's text as the two columns are written (None: an empty one)."""
    level, categories = split(value)
    return level or None, categories or None


class _Entry:
    """What a level and a kind of information have in common: known by a name and a code, written out in English too."""
    name: str
    code: str
    en: str

    @property
    def value(self) -> str:
        """What a record's column holds: its code, or its name."""
        return self.code or self.name

    @property
    def keys(self) -> set[str]:
        """What it is known by in a value read in or a setting: its name and code."""
        return {k for k in (_key(self.name), _key(self.code)) if k}

    def said(self, words: str = "name") -> str:
        """It in a file's column: by its "name", its "en" or its "code" (its name when it has none)."""
        return {"en": self.en, "code": self.code}.get(words) or self.name


@dataclass(frozen=True)
class Level(_Entry):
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
    #: Its name in English ('' : none; a file's English column has its name then, never nothing). Only written out, never
    #: read back as the level: two levels may share it (tsudo 2026-12-24 「ENはあくまで変換だから重複してOK」).
    en: str = ""


@dataclass(frozen=True)
class Category(_Entry):
    """One kind of information of `classification.categories` (営業情報, 技術情報, 特許)."""
    name: str
    #: Its short word inside the level's mark (営業 in 【秘・営業】); "" : its name.
    mark: str = ""
    #: Its place in the list; one not in it comes after.
    rank: int = 0
    #: What SECURITY_CATEGORY holds for it ('' : its name).
    code: str = ""
    #: As a level's.
    en: str = ""


def _parts_of(mark: str) -> tuple[str, str]:
    """A level's mark before and after its kinds of information (【秘 and 】)."""
    end = len(mark)
    while end and not mark[end - 1].isalnum():
        end -= 1
    end = end or len(mark)
    return mark[:end], mark[end:]


def _in_order(categories: Iterable[Category]) -> tuple[Category, ...]:
    """In the settings' order, those not in the list after them."""
    return tuple(sorted(categories, key=lambda c: (c.rank, _key(c.name))))


@dataclass(frozen=True)
class Marking:
    """A 区分: a level and the kinds of information under it."""
    level: Level
    #: In the settings' order.
    categories: tuple[Category, ...] = ()

    @property
    def rank(self) -> int:
        return self.level.rank

    @property
    def color(self) -> str:
        return self.level.color

    @property
    def note(self) -> str:
        return self.level.note

    @property
    def shown(self) -> bool:
        return bool(self.level.mark)

    @property
    def ink(self) -> str:
        """The text's colour on the level's: white, or black on a light one."""
        r, g, b = (int(self.color[i:i + 2], 16) for i in (1, 3, 5))
        return "#ffffff" if 0.299 * r + 0.587 * g + 0.114 * b < 150 else "#111111"

    @property
    def name(self) -> str:
        """As a person reads it: 秘密・営業情報・技術情報."""
        return self.said()

    @property
    def mark(self) -> str:
        """Before a file's name and a text's first line: the level's, the kinds of information inside its bracket (【秘・営業・技術】)."""
        head, tail = _parts_of(self.level.mark)
        return head + "".join(f"・{c.mark or c.name}" for c in self.categories if head) + tail

    @property
    def value(self) -> str:
        """What a record keeps (`join`): the codes, or names."""
        return join(self.level.value, ",".join(c.value for c in self.categories))

    def said(self, words: str = "name", part: str = "") -> str:
        """It by its names, its English or its codes (`Level.said`); `part`: the "level" or the "category" alone."""
        categories = [c.said(words) for c in self.categories]
        if part == "level":
            return self.level.said(words)
        if part == "category":
            return _BETWEEN.get(words, "・").join(categories)
        return "・".join([self.level.said(words), *categories])

    @property
    def line(self) -> str:
        """The name and how to handle it, in one line."""
        return f"{self.name}（{self.note}）" if self.note else self.name


@dataclass(frozen=True)
class Classification:
    """`classification`; an empty one (no levels) marks nothing."""
    levels: tuple[Level, ...] = ()
    #: The 区分 of a table not in `tables`.
    default: Optional[Marking] = None
    #: By table name (upper case).
    tables: Mapping[str, Marking] = field(default_factory=dict)
    #: `qgisBar`: the screen's level on QGIS's map (the band) and status bar; not unless the settings file says so.
    qgis_bar: bool = False
    #: The kinds of information, in the order they are shown.
    categories: tuple[Category, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.levels)

    def find(self, value: Any) -> Optional[Level]:
        """The level of that name or code (of a 区分's text: of its level); None for one not in the list."""
        key = _key(split(value)[0])
        return next((v for v in self.levels if key in v.keys), None) if key else None

    def categories_of(self, text: Any) -> tuple[Category, ...]:
        """The kinds of information of a SECURITY_CATEGORY (names or codes between commas), each once; one not in the list as written."""
        found: dict[str, Category] = {}
        for word in _LIST.split(_text(text)):
            for c in self._read(word):
                found.setdefault(_key(c.name), c)
        return _in_order(found.values())

    def _read(self, word: str) -> list[Category]:
        """A word's: one, or several as a person reads them (営業情報・技術情報; the longest of the names first), the rest as written."""
        known = {k: c for c in reversed(self.categories) for k in c.keys}
        parts, out, i = [p for p in word.split("・") if _key(p)], [], 0
        rest: list[str] = []

        def written() -> list[Category]:
            name = "・".join(rest).strip()
            rest.clear()
            return [Category(name, rank=len(self.categories))] if name else []

        while i < len(parts):
            j = next((j for j in range(len(parts), i, -1) if _key("・".join(parts[i:j])) in known), None)
            if j is None:
                rest.append(parts[i])
                i += 1
            else:
                out += [*written(), known[_key("・".join(parts[i:j]))]]
                i = j
        return out + written()

    def named(self, value: Any) -> Optional[Marking]:
        """
        The 区分 of a text (`join`): the highest level for one not in the list, the lowest for kinds of information alone;
        None for an empty text (or without levels).
        """
        if not self.levels:
            return None
        level, text = split(value)
        categories = self.categories_of(text)
        if not _key(level):
            return Marking(self.levels[0], categories) if categories else None
        return Marking(self.find(level) or self.levels[-1], categories)

    def unknown(self, name: Any) -> str:
        """What to say of a value read in with a record that is not among the levels ('' for one that is, or an empty one)."""
        level = split(name)[0]
        if not _key(level) or not self.levels or self.find(level) is not None:
            return ""
        return f"機密区分「{level}」は区分（{'・'.join(v.name for v in self.levels)}）になし。いちばん高い「{self.levels[-1].name}」で登録"

    def of_table(self, table: str) -> Optional[Marking]:
        """
        A table's (TBL_IMAGE_CATALOG_2, the analyses' name of a second service of a kind: TBL_IMAGE_CATALOG's); a
        database view's (VW_OBS_RECORD) not in `tables` is the highest of the tables it is made of.
        """
        name = table.upper()
        own = self.tables.get(name) or self.tables.get(_SECOND.sub("", name))
        if own is None:
            view = view_of(name)
            own = self.tables.get(view) or self.of_tables(*VIEWS[view]) if view else None
        return own or self.default

    def of_tables(self, *tables: str) -> Optional[Marking]:
        """The highest of the tables used (None: no `classification`, or no table)."""
        return highest(self.of_table(t) for t in tables)

    def of_item(self, table: str, *names: Any) -> Optional[Marking]:
        """A record's: the highest of its table's and those named (its own, its image's; empty ones: none)."""
        return highest([self.of_table(table), *(self.named(n) for n in names)])

    def of_image(self, name: Any) -> Optional[Marking]:
        """An image's: what its catalog says (lower than the table's too), else the table's (with the kinds of information it says alone)."""
        said = self.named(name)
        return said if _key(split(name)[0]) else highest([self.of_table("TBL_IMAGE_CATALOG"), said])

    def of_mark(self, name: str) -> Optional[Marking]:
        """The 区分 a file's name says with the mark before it (`file_name`: 【秘・営業】図.png); None without one, or for marks without a bracket."""
        known = "|".join(sorted({re.escape(w) for c in self.categories for w in (c.mark, c.name) if w}, key=len, reverse=True))
        for level in reversed(self.levels):
            head, tail = _parts_of(level.mark)
            found = re.match(f"{re.escape(head)}((?:・(?:{f'{known}|' if known else ''}[^・]+?))*){re.escape(tail)}", os.path.basename(name)) if head and tail else None
            if found is not None:
                words = {_key(w): c.value for c in reversed(self.categories) for w in (c.name, c.mark) if w}
                return Marking(level, self.categories_of(",".join(words.get(_key(w), w) for w in found[1].split("・") if w)))
        return None

    def screen(self) -> Optional[Marking]:
        """QGIS's screen: the highest of every table (any dock may show any of them)."""
        return highest([self.default, *self.tables.values()])


@dataclass(frozen=True)
class Rule:
    """A line of a catalog's 対比表: an attribute whose value is `match` says a level, kinds of information, or both."""
    #: The attribute.
    column: str
    #: Its value, whole; `*` in it: anything (S-TEC*, *PATENT*). Compared as the names are (`_key`).
    match: str
    #: A level's name or code; "" : the line says none.
    level: str = ""
    #: Names or codes.
    categories: tuple[str, ...] = ()
    _pattern: Any = field(init=False, repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_pattern", wildcard(self.match))

    def meets(self, value: str) -> bool:
        return self._pattern.fullmatch(_key(value)) is not None


@dataclass(frozen=True)
class Words:
    """
    How an image catalog says its images' 区分 (its `fields` and `securityLevel`): its columns of our own names or codes, and an
    outside catalog's 対比表, its fields' rules put into ours.
    """
    #: The catalog's attribute of the level, and of the kinds of information ('' : none).
    level: str = ""
    category: str = ""
    rules: tuple[Rule, ...] = ()
    #: An image whose attributes say nothing (empty ones, or a catalog without such a column): a 区分's text; '' : its table's.
    default: str = ""

    @property
    def columns(self) -> tuple[str, ...]:
        """The attributes read for it."""
        return tuple(dict.fromkeys(n for n in (self.level, self.category, *(r.column for r in self.rules)) if n))

    def value_of(self, get: Callable[[str], Any], settings: Optional[Classification] = None) -> str:
        """
        An image's 区分 (`join`) of its attributes (`get`): every line that meets counts, the highest level and all the kinds
        of information. A value no line gives a level for is taken as it is written (a level's name or code; else unknown:
        the highest).
        """
        s = settings if settings is not None else _current
        said, levels = _text(get(self.level)) if self.level else "", []
        categories = [_text(get(self.category))] if self.category else []
        for rule in self.rules:
            word = _text(get(rule.column))
            if not word:
                continue
            said = said or (word if rule.level else "")
            if rule.meets(word):
                levels += [rule.level] if rule.level else []
                categories += rule.categories
        if levels:
            top = highest(s.named(x) for x in levels)
            own = top.level.value if top is not None else levels[0]
        else:
            own, more = split(said or self.default)
            categories.append(more)
        return join(own, ",".join(c for c in categories if c))


@dataclass(frozen=True)
class Cap:
    """
    表示の上限 of a dashboard of 統合データ分析 (tsudo 2026-12-25 「設定しだいでは、機密区分を設定しておいて、それを超える
    データは出さない」「1 件ごとに除く」): the highest level shown on it and the kinds of information it may show. What the page
    reads by itself it leaves out itself; the page's windows (core/dash_inputs・core/dash_views・core/feed.py) leave out the
    same (`cap` of the request). It keeps nobody from reading elsewhere (SQL, ArcGIS). The page's rule: src/core/limit.ts.
    """
    #: As the page sends it: `level`, or `level//category,category` with the kinds of information allowed alone (none after `//`: none).
    key: str
    #: None: not in the settings' list (nothing is shown then).
    level: Optional[Level] = None
    #: The keys of the kinds of information allowed (None: any).
    categories: Optional[frozenset[str]] = None

    def allows(self, marking: Optional[Marking]) -> bool:
        """Whether what has this 区分 may be shown (one that cannot be told: no)."""
        if self.level is None or marking is None or marking.rank > self.level.rank:
            return False
        return self.categories is None or all(_key(c.name) in self.categories for c in marking.categories)


NONE = Classification()
#: A table that is no image catalog (its columns by its roles).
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
    "delivery-trial-csv": ("TBL_SATELLITE", "TBL_GROUND_STATION", "TBL_GROUND_STATION_LINK", "TBL_PROCESS_STEP"),
    "imaging-plan-ics": ("TBL_SATELLITE", "TBL_IMAGING_REQUEST"),
    "spectrum-csv": ("TBL_IMAGE_CATALOG",),
    "image-paths": ("TBL_IMAGE_CATALOG",),
    "exercise-grades": ("TBL_TRAINING_EXERCISE", "TBL_TRAINING_RESULT"),
    "feature-use": ("TBL_FEATURE_USE",),
    "ticket-file": ("TBL_TICKET",),
    # The tables its SQL read.
    "analysis-csv": (), "analysis-result": (), "data-chat-csv": (), "data-chat-result": (),
}
#: Read by other systems as they are agreed with them: never marked.
NOT_MARKED = ("plan-file", "plan-file-removed", "webmap-json")


def highest(markings: Iterable[Optional[Marking]]) -> Optional[Marking]:
    """Several 区分 on one thing: the highest level, with the kinds of information of all of them."""
    given = [m for m in markings if m is not None]
    if not given:
        return None
    categories = {_key(c.name): c for m in given for c in m.categories}
    return Marking(max((m.level for m in given), key=lambda v: v.rank), _in_order(categories.values()))


# ---------------------------------------------------------------- what is handed on

def mark_of(level: Optional[Marking]) -> str:
    return level.mark if level is not None else ""


def file_name(name: str, level: Optional[Marking]) -> str:
    """A file's name (or path) with the level's mark before it, once."""
    mark = mark_of(level)
    folder, base = os.path.split(name)
    return name if not mark or not base or base.startswith(mark) else os.path.join(folder, mark + base)


def text(body: str, level: Optional[Marking]) -> str:
    """A text handed on (copied, a mail's subject) with the level's mark before its first line, once."""
    mark = mark_of(level)
    return body if not mark or not body or body.startswith(mark) else mark + body


def detail(level: Optional[Marking], more: Optional[dict] = None) -> Optional[dict]:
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


def of(what: str, *tables: str) -> Optional[Marking]:
    """The level `what` (USED) is marked with: the highest of its tables and of `tables`, those used this time besides."""
    return _current.of_tables(*USED.get(what, ()), *tables)


def of_items(what: str, names: Iterable[Any], *tables: str) -> Optional[Marking]:
    """As `of`, raised by the items' own (their 機密区分)."""
    return highest([of(what, *tables), *(_current.named(n) for n in set(names))])


def of_images(names: Iterable[Any]) -> Optional[Marking]:
    """What is made of some images alone (their paths, a spectrum): the highest of theirs."""
    return highest(_current.of_image(n) for n in set(names))


def cap_of(value: Any) -> Optional[Cap]:
    """The 表示の上限 a request of the page says (None without one)."""
    if not isinstance(value, str) or not value.strip():
        return None
    level, limited, categories = value.strip().partition(_PARTS)
    kinds = frozenset(_key(c.name) for c in _current.categories_of(categories)) if limited else None
    return Cap(value.strip(), _current.find(level), kinds)


def label(value: Any, part: str = "") -> str:
    """
    A 機密区分's text (`join`) as a person sees it: by the names (one not among them, and without `classification`: as it is).
    `part`: its "level" or its "category" alone.
    """
    level, categories = split(value)
    found = _current.find(level)
    names = [c.name for c in _current.categories_of(categories)]
    return "・".join(n for n in [*([] if part == "category" else [found.name if found is not None else level]), *([] if part == "level" else names)] if n)


#: The analyses' columns of what a catalog's 対比表 says of its images (its own columns stay as they are).
LEVEL_COLUMN, CATEGORY_COLUMN = "SECURITY_LEVEL", "SECURITY_CATEGORY"


@dataclass(frozen=True)
class Said:
    """A table's columns of its rows' 区分 as the analyses show them (`row_says`)."""
    #: Each shown column's name → the "level" or the "category".
    columns: Mapping[str, str]
    #: The attributes read for them.
    reads: tuple[str, ...]
    #: The shown columns' values of a row (`get`: an attribute's).
    of: Callable[[Callable[[str], Any]], dict[str, Any]]


def analysis_roles(roles: Mapping[str, str], words: Words = AS_WRITTEN) -> dict[str, str]:
    """A table's roles in the analyses: a catalog with a 対比表 has its images' 区分 in the columns made of it."""
    return {**roles, **({"securityLevel": LEVEL_COLUMN, "securityCategory": CATEGORY_COLUMN} if words.rules else {})}


def row_says(roles: Mapping[str, Any], words: Words = AS_WRITTEN, settings: Optional[Classification] = None) -> Optional[Said]:
    """
    For a table read as it is (the SQL of データ分析 and ミカゲと話す): its rows' 機密区分 as a person sees it, by the levels' and
    the kinds of information's names, whichever way they are written (a code, an outside catalog's rules: `words`), so that
    a row of a code and one of a name count as the same. An empty value stays empty, one not among the names as it is.
    None where nothing needs it. The server holds other texts: conditions and keys on these columns are not sent to it
    (core/analysis_plan.py; the page of 統合データ分析 does the same, its src/core/classification.ts).
    """
    s = settings if settings is not None else _current
    if not s:
        return None
    if words.rules:
        def made(get: Callable[[str], Any]) -> dict[str, Any]:
            level, categories = split(words.value_of(get, s))
            found = s.find(level)
            return {LEVEL_COLUMN: found.name if found is not None else level or None,
                    CATEGORY_COLUMN: "・".join(c.name for c in s.categories_of(categories)) or None}

        return Said({LEVEL_COLUMN: "level", CATEGORY_COLUMN: "category"}, words.columns, made)
    level = roles.get("securityLevel") if any(v.code for v in s.levels) else None
    category = roles.get("securityCategory")
    columns = {name: part for name, part in ((level, "level"), (category, "category")) if isinstance(name, str) and name}

    def said(get: Callable[[str], Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, part in columns.items():
            value = get(name)
            if not _text(value):
                out[name] = value
            elif part == "level":
                found = s.find(value)
                out[name] = found.name if found is not None else _text(value)
            else:
                out[name] = "・".join(c.name for c in s.categories_of(value))
        return out

    return Said(columns, tuple(columns), said) if columns else None


def image_value(name: Any) -> str:
    """The 機密区分 of an image read from its catalog (`Words.value_of`; as it is without `classification`)."""
    level = _current.of_image(name)
    return level.value if level is not None else _text(name)


def highest_value(names: Iterable[Any]) -> str:
    """The highest of some 機密区分 ('' of none; without `classification`: the first)."""
    given = [str(n).strip() for n in names if n and str(n).strip()]
    level = highest(_current.named(n) for n in given)
    return level.value if level is not None else given[0] if given else ""


def kept(table: str, own: str, *names: Any) -> str:
    """The 機密区分 a record of `table` is saved with: never below the table's nor `names`' (as it is without `classification`)."""
    level = _current.of_item(table, own, *names)
    return level.value if level is not None else own


def raised(table: str, own: str, *names: str) -> str:
    """The 機密区分 of an item of `table` (`own`, "": the table's) with `names` laid on it; `own` as it is when they add nothing."""
    given = [n for n in names if n]
    return own if _current.of_item(table, own, *given) == _current.of_item(table, own) else kept(table, own, *given)


def own(table: str, name: str, words: str = "name", part: str = "") -> str:
    """The 機密区分 an item of `table` is shown or written out with (its own, else its table's), in those words (`Marking.said`)."""
    level = _current.of_item(table, name)
    if level is not None:
        return level.said(words, part)
    given = split(name)
    return {"level": given[0], "category": given[1]}.get(part, _text(name))


_held: dict[str, Marking] = {}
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


def held(key: str) -> Optional[Marking]:
    """The highest level of what a part of the screen shows (`hold`): the images open, for a map drawn of the canvas."""
    return _held.get(key)


def screen() -> Optional[Marking]:
    """The screen's level now: the tables' highest, raised while an image or a record above it is open."""
    base = _current.screen()
    return base if base is None else highest([base, *(_current.named(v.value) for v in _held.values())])


def parts() -> list[tuple[str, Marking]]:
    """What the screen's 区分 is made of, the highest first: each table's of its own, 「ほかの表」 and what is open (`hold`), those shown."""
    every = [*_current.tables.items(), *([("ほかの表", _current.default)] if _current.default is not None else []),
             *((f"開いている{key}", m) for key, m in _held.items())]
    return sorted(((what, m) for what, m in every if m.shown), key=lambda x: -x[1].rank)


# ---------------------------------------------------------------- the settings file

def _entry_of(value: Any, at: str, what: str, keys: Sequence[str], problems: list[str]) -> Optional[dict[str, Any]]:
    """A level's or a kind of information's texts (`keys`), one line each; None (said in `problems`) without a name."""
    value = {"name": value} if isinstance(value, str) else value
    name = value.get("name") if is_record(value) else None
    if not isinstance(name, str) or not name.strip():
        problems.append(f"{at} は{what}の名前（文字列）か {{ {', '.join(['code', 'name', 'en', 'mark', *(k for k in keys if k not in ('code', 'en', 'mark'))])} }} で指定")
        return None
    out: dict[str, Any] = {"name": name.strip()}
    for key in keys:
        v = value.get(key)
        if v is None or key == "color":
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
    return out


def _level_of(value: Any, at: str, rank: int, problems: list[str]) -> Optional[Level]:
    out = _entry_of(value, at, "区分", ("code", "en", "mark", "note", "color"), problems)
    if out is None:
        return None
    for key in ("name", "code"):
        if _NOT_IN_LEVEL.search(out.get(key, "")):
            problems.append(f"{at}.{key} に「//」は使用不可")
            out[key] = _NOT_IN_LEVEL.sub("/", out[key])
    color = value.get("color") if is_record(value) else None
    if color is not None:
        if isinstance(color, str) and _COLOR.match(color.strip()):
            out["color"] = color.strip().lower()
        else:
            problems.append(f"{at}.color は #rrggbb で指定")
    return Level(**out, rank=rank)


def _category_of(value: Any, at: str, rank: int, problems: list[str]) -> Optional[Category]:
    out = _entry_of(value, at, "情報の種類", ("code", "en", "mark"), problems)
    if out is None:
        return None
    for key in ("name", "code"):
        if _NOT_IN_CATEGORY.search(out.get(key, "")):
            problems.append(f"{at}.{key} に「,」「、」「;」「//」は使用不可")
            out[key] = _NOT_IN_CATEGORY.sub("・", out[key])
    return Category(**out, rank=rank)


_E = TypeVar("_E", Level, Category)


def _entries(values: list, at: str, make: Callable[[Any, str, int, list[str]], Optional[_E]], problems: list[str]) -> list[_E]:
    """The list's levels or kinds of information, each known by a name and a code of its own."""
    out: list[_E] = []
    for i, v in enumerate(values):
        entry = make(v, f"{at}[{i}]", len(out), problems)
        if entry is None:
            continue
        if any(_key(x.name) == _key(entry.name) for x in out):
            problems.append(f"{at} の「{entry.name}」が重複")
            continue
        other = next((x for x in out if _key(entry.code) in x.keys), None) if entry.code else None
        if other is not None:
            problems.append(f"{at} の「{entry.name}」の code（符号）「{entry.code}」が「{other.name}」と重複。使わない")
            entry = replace(entry, code="")
        clash = next((x for x in out if _key(entry.name) in x.keys), None)
        if clash is not None:
            problems.append(f"{at} の「{entry.name}」が「{clash.name}」の符号と重複")
            continue
        out.append(entry)
    for key, said in (("code", "符号）なし。名前のまま登録する"), ("en", "英語）なし。書き出しの英語の列には日本語の名前を書く")):
        without = [x.name for x in out if not getattr(x, key)]
        if without and len(without) < len(out):
            problems.append(f"{at} の{'・'.join(f'「{n}」' for n in without)}に {key}（{said}")
    return out


def _names(entries: Sequence[_Entry]) -> str:
    return "・".join(x.name for x in entries)


def _marking_text(value: Any) -> Optional[str]:
    """A setting's 区分 (a level's name, or { level, categories }) as one text (`join`); None for neither."""
    if isinstance(value, str):
        return value.strip()
    level, categories = (value.get("level", ""), value.get("categories", [])) if is_record(value) else (None, None)
    if not isinstance(level, str) or not isinstance(categories, list) or not all(isinstance(c, str) and _key(c) for c in categories):
        return None
    return join(level, ",".join(c.strip() for c in categories))


def _unlisted(settings: Classification, text: str, at: str) -> list[str]:
    """What a setting's 区分 names that is not among the levels and the kinds of information."""
    level, categories = split(text)
    out = []
    if settings.find(level) is None:
        out.append(f"{at} は classification.levels の名前か符号（{_names(settings.levels)}）で指定。いちばん高い「{settings.levels[-1].name}」として扱う")
    known = {k for c in settings.categories for k in c.keys}
    for c in settings.categories_of(categories):
        if _key(c.name) not in known:
            out.append(f"{at} の情報の種類「{c.name}」は classification.categories（{_names(settings.categories) or 'なし'}）になし。書いたまま表示する")
    return out


#: How a setting writes a 区分.
_MARKING = "区分の名前か { level: 区分の名前, categories: [情報の種類の名前] }"


def classification_of(value: Any, problems: list[str]) -> Classification:
    """
    `classification`: { levels: [{ code, name, en, mark, color, note }], categories: [{ code, name, en, mark }], default,
    tables: { TBL_…: a name or code, or { level, categories } }, qgisBar } (false: none).
    """
    if value is None or value is False:
        return NONE
    if not is_record(value) or not isinstance(value.get("levels"), list):
        problems.append("classification は { levels, categories, default, tables } で指定（levels は区分を低い順に並べた配列）")
        return NONE
    levels = _entries(value["levels"], "classification.levels", _level_of, problems)
    if not levels:
        problems.append("classification.levels に区分なし")
        return NONE
    given = value.get("categories")
    if given is not None and not isinstance(given, list):
        problems.append("classification.categories は情報の種類の配列で指定")
    categories = _entries(given, "classification.categories", _category_of, problems) if isinstance(given, list) else []
    all_ = Classification(tuple(levels), categories=tuple(categories))

    def named(said: Any, at: str) -> Marking:
        text = _marking_text(said)
        if text is None and said is not None:
            problems.append(f"{at} は{_MARKING} で指定。いちばん高い「{levels[-1].name}」として扱う")
        else:
            problems.extend(_unlisted(all_, text or "", at))
        found = all_.find(text)
        return Marking(found or levels[-1], all_.categories_of(split(text)[1]))

    default = named(value.get("default"), "classification.default")
    tables: dict[str, Marking] = {}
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
    return replace(all_, default=default, tables=tables, qgis_bar=bar)


class ClassificationKeys:
    #: `classification`: 機密区分の表示 (core/classification.py): the levels and which table is which; empty: nothing is marked.
    classification: Classification = setting("classification", classification_of, NONE)


def words_of(value: Any, problems: list[str], at: str, level: str = "", category: str = "") -> Words:
    """
    `imageCatalogs[].securityLevel`: { rules: [{ field, match, level, categories }], default: a 区分 }, beside the catalog's own
    columns (`level`: its `fields.securityLevel`, a rule's `field` when it names none; `category`: `fields.securityCategory`).
    """
    plain = Words(level, category)
    if value is None:
        return plain
    if not is_record(value):
        problems.append(f"{at} は {{ rules: [{{ field, match, level, categories }}], default }} で指定")
        return plain
    rules: list[Rule] = []
    given = value.get("rules")
    if given is not None and not isinstance(given, list):
        problems.append(f"{at}.rules は {{ field, match, level, categories }} の配列で指定")
    for i, r in enumerate(given if isinstance(given, list) else []):
        here = f"{at}.rules[{i}]"
        if not is_record(r):
            problems.append(f"{here} は {{ field, match, level, categories }} で指定")
            continue
        column, match = r.get("field") or level, r.get("match")
        if isinstance(match, int) and not isinstance(match, bool):
            match = str(match)
        said = _marking_text({k: r[k] for k in ("level", "categories") if r.get(k) is not None})
        if not is_name(column):
            problems.append(f"{here}.field はカタログの属性名で指定（省略は fields.securityLevel があるときだけ可能）")
        elif not isinstance(match, str) or not _key(match):
            problems.append(f"{here}.match はカタログの値で指定（* は任意の文字。空の値は {at}.default で指定）")
        elif not said:
            problems.append(f"{here} に level（区分の名前）か categories（情報の種類の名前の配列）を指定")
        else:
            own, more = split(said)
            rules.append(Rule(column, match.strip(), own, tuple(c for c in _LIST.split(more) if c)))
    default = _marking_text(value["default"]) if value.get("default") is not None else ""
    if default is None:
        problems.append(f"{at}.default は{_MARKING} で指定")
    return replace(plain, rules=tuple(rules), default=default or "")


def words_problems(settings: Classification, words: Words, at: str) -> list[str]:
    """What is wrong with a catalog's `Words` beside the settings' levels: none of them, or names not among them."""
    if not words.rules and not words.default:
        return []
    if not settings:
        return [f"{at} は classification（機密区分の表示）がないため使わない"]
    out: list[str] = []
    for r in words.rules:
        # (A line of kinds of information alone says no level: nothing to look up.)
        out += _unlisted(settings, join(r.level or settings.levels[0].name, ",".join(r.categories)), f"{at}.rules の「{r.match}」")
    return out + (_unlisted(settings, words.default, f"{at}.default") if words.default else [])
