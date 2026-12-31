"""
参考情報の JSON 取り込み (tsudo, 2026-11-25: 「参考情報をJSONからバルクインポート
できるようにしてほしい フォーマットは任せるけど、JSONスキームを作成してほしい」):
infos written in a JSON file (a list of navigational warnings, another
system's output) added to or updated in the info layer (core/reference_info.py)
in one go.

The file's shape is resources/schemas/reference-info.schema.json, and the file
is checked with it (one definition; the repository keeps it for whoever writes
the files):

    { "format": "mikage-reference-info", "version": 1,
      "defaults": { "source": "海上保安庁" },
      "infos": [ { "id": "NAV-2026-0123", "title": "…", "time": "2026-11-28T09:00:00+09:00",
                   "area": "NA-000012", "links": [ { "type": "event", "id": "EV-…" } ] } ] }

1. `read_file` / `parse_text`: the JSON, checked against the schema (a file
   that does not fit as a whole is refused; a row that does not is an error
   row), `defaults` put into the rows that do not have those keys.
2. `plan_import`: a dry run against the layer: each row 新規 (its `id` not
   there, or no `id`: a new REF-… one), 更新 (only the keys written change; ""
   or null clears; new links count), 変更なし, 重複 (no `id`, and an info of the
   same title, time to the minute and source is there or earlier in the
   file) or エラー, with what changes and why. The place: `lon`/`lat`, else a
   point inside the named area `area` (its 管理番号, else its name or an alias),
   else none. Errors: a time that is not a day, one of lon/lat only, text
   longer than the layer's attribute (never cut), the same id twice. A
   reliability or class not among the known ones, and an area found nowhere
   or found twice (the row goes in without an area, below), are only
   warnings.
3. `apply_import`: plans again (what is there now) and saves the new and
   changed infos, then adds the links (add only; the same pair stays one
   row); error rows are skipped, the rest go through, and what the server
   did not take is told.

地名の対応 (tsudo, 2026-11-30: 「参考情報のインポート、一致する地名がないとき
に新規で作ったり、既存と繋ぎ変えたりしたいな〜」): the plan also lists each
way the file writes an area (`ImportPlan.areas`, one AreaLine per text: the
area it found, or why none, with similar names), and a person settles a
text by hand (`Known.choices`): an existing area (LINK: also one found by
the text, 繋ぎ変え), a new area made on importing (MAKE: only for a text
found nowhere; its shape drawn, picked or a circle around the rows'
points) or no area (NONE: as if the rows did not write `area`). The dry run
still writes nothing: on importing, the new areas are saved first (one of
that name made meanwhile used instead), a text found nowhere and linked by
hand is added to the area's 別名 (`Known.add_aliases`: next time it is
found), then the infos; a row whose new area could not be made is not
saved, the others are.

地名なしでも取り込む (tsudo, 2026-12-07: 「参考情報の取り込み、地名なしでも
OKにできないかな」): a text found nowhere or found twice no longer stops its
rows. They go in without an area (a new info has none, an update keeps its
own), with a warning, as if 「地名なしで取り込み」 had been chosen; a person
can still link the text or make an area in 地名の対応. The text written is
not lost: whenever a row's text comes to no area (by itself or by hand),
「地名（未紐付け）: <text>」 is added to the info's メモ as a line of its own
(once: a line already there is not added again, so importing the same file
again changes nothing).
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from . import classification, import_row
from .esri import EsriClient, EsriError
from .json_schema import validate
from .named_areas import OrgArea
from .reference_info import (
    LinkTarget, ReferenceInfo, ReferenceSettings, _info_layer, add_link_pairs, feature_of,
    load_infos, load_links, new_id,
)
from .shapes import point_inside
from .time_text import parse_time
from .util import is_number

#: The schema file (in the plugin and the repository).
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "schemas",
                           "reference-info.schema.json")
FORMAT = "mikage-reference-info"
VERSION = 1
#: The keys `defaults` may give.
DEFAULT_KEYS = ("published", "source", "sourceRef", "reliability", "summary", "kind", "area", "note", "securityLevel", "securityCategory")
#: The texts of a row: its key → the info's attribute and the layer's role.
TEXTS = {"title": ("title", "title"), "source": ("source", "source"), "sourceRef": ("source_ref", "sourceRef"),
         "reliability": ("reliability", "reliability"), "summary": ("summary", "summary"), "kind": ("kind", "kind"),
         "note": ("note", "note"), "securityLevel": ("level", "securityLevel")}
TIMES = {"time": "time", "published": "published"}
#: What the keys are called on screen.
KEY_LABELS = {"id": "情報ID", "title": "題名", "time": "出来事の日時", "published": "発表日時", "source": "出典", "sourceRef": "文書番号・URL",
              "reliability": "確からしさ", "summary": "要旨", "kind": "分類", "area": "地名", "lon": "経度", "lat": "緯度", "note": "メモ", "securityLevel": "機密区分", "securityCategory": "情報の種類",
              "links": "紐付け", "place": "地点"}
#: What happens to a row.
NEW, UPDATE, SAME, DUPLICATE, ERROR = "new", "update", "same", "duplicate", "error"
ACTION_LABELS = {NEW: "新規", UPDATE: "更新", SAME: "変更なし", DUPLICATE: "重複（スキップ）", ERROR: "エラー"}
#: How a text of `area` is settled by hand (「地名の対応」): an existing area, a new one made on importing, no area.
LINK, MAKE, NONE = "link", "make", "none"
#: What a text of `area` comes to: found (by 管理番号, name or 別名), found nowhere, found twice or more, settled by hand
#: (linked, made on importing, no area), or not looked for (no named area layer).
FOUND, MISSING, AMBIGUOUS, LINKED, MADE, NO_AREA, UNCHECKED = "found", "missing", "ambiguous", "linked", "made", "no-area", "unchecked"
AREA_LABELS = {FOUND: "一致", MISSING: "見つからない", AMBIGUOUS: "2 つ以上ある", LINKED: "紐付けの変更", MADE: "取り込みで作る",
               NO_AREA: "地名なし", UNCHECKED: "確認しない"}
#: The line added to メモ when a text of `area` comes to no area (the text after it).
UNLINKED_NOTE = "地名（未紐付け）: "
#: Similar names offered for a text found nowhere: how many, how alike at least (0–1), for how many texts.
SIMILAR_MOST, SIMILAR_LEAST, SIMILAR_TEXTS = 5, 0.45, 200
#: What 別名 are written apart by (such a text is never made one: it would be several).
_ALIAS_MARKS = re.compile(r"[,、，;；\n]")
#: How a time is written (the schema's pattern, said in words).
TIME_WORDS = "日時の形（2026-11-24、2026-11-24T10:30、2026-11-24T10:30:00+09:00 など）以外"
_TYPE_WORDS = {"string": "文字", "number": "数", "integer": "整数", "null": "null", "array": "配列", "object": "オブジェクト", "boolean": "真偽値"}


def schema() -> dict:
    """The file's JSON Schema."""
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        return json.load(f)


@dataclass
class ImportFile:
    """A file read: its rows (`defaults` in), why it cannot be used at all, and each row's schema errors (by index)."""
    name: str = ""
    rows: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    row_problems: dict[int, list[str]] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return not self.problems


@dataclass(frozen=True)
class AreaChoice:
    """How a text of `area` is settled by hand: LINK to `area`, MAKE `area` (a draft, no object id) on importing, or NONE."""
    kind: str
    area: Optional[OrgArea] = None


@dataclass
class Known:
    """What the rows are checked against besides the info layer."""
    #: The named areas (all rows of the layer; None: no named area layer, an area is kept as written).
    areas: Optional[Sequence[OrgArea]] = None
    #: Reads the shapes of areas: `shapes(areas)` → their rings by object id (None: those read already only).
    shapes: Optional[Callable[[Sequence[OrgArea]], dict]] = None
    #: 観測記録's 確度 levels and the classification's classes (empty: not checked).
    reliabilities: Sequence[str] = ()
    kinds: Sequence[str] = ()
    #: 地名の対応: the texts of `area` settled by hand, by `area_key(text)`.
    choices: dict = field(default_factory=dict)
    #: A text found nowhere and linked by hand is added to the area's 別名 (when the layer has them: `can_alias`).
    add_aliases: bool = True
    can_alias: bool = False
    #: The plugin's 管理番号 prefix (NA-): a text of that form is never made a name or an 別名.
    id_prefix: str = ""
    #: Saves a new area: `make_area(draft)` → (the area as saved, whether one of that name was there and is used instead).
    make_area: Optional[Callable[[OrgArea], tuple]] = None
    #: Adds an 別名: `add_alias(area, text)` → whether it was added.
    add_alias: Optional[Callable[[OrgArea, str], bool]] = None


@dataclass
class AreaLine:
    """One way the file writes `area` (the same text, width, case and spaces aside), the rows writing it and what it comes to."""
    key: str
    #: The text as the first row writes it.
    text: str
    rows: list[int] = field(default_factory=list)
    state: str = UNCHECKED
    #: What it was before a choice by hand (FOUND, MISSING, AMBIGUOUS or UNCHECKED).
    natural: str = UNCHECKED
    #: The area used (found, linked or the draft made on importing).
    area: Optional[OrgArea] = None
    #: Why none is found (MISSING, AMBIGUOUS).
    why: str = ""
    #: The areas of that name (AMBIGUOUS) or of a similar one (MISSING), the likeliest first.
    candidates: list[OrgArea] = field(default_factory=list)
    #: The text is added to the area's 別名 on importing.
    alias: bool = False
    #: The rows' points (lon, lat): the circle of a new area holds them.
    points: list[tuple[float, float]] = field(default_factory=list)
    #: Imported: the new area made, the 別名 added.
    done: bool = False

    @property
    def label(self) -> str:
        return AREA_LABELS[self.state]

    @property
    def settled(self) -> bool:
        return self.state not in (MISSING, AMBIGUOUS)

    @property
    def text_of_state(self) -> str:
        """What it comes to, in a line (the dialog's 対応 column)."""
        a = self.area
        named = f"{a.name}（{a.id}）" if a is not None and a.id else (a.name if a is not None else "")
        if self.state == FOUND:
            return named
        if self.state == LINKED:
            return f"→ {named}" + (("　別名に追加済み" if self.done else "　別名に追加") if self.alias else "")
        if self.state == MADE:
            if self.done and a is not None:
                return f"＋ {named}　作成済み"
            return f"＋ {a.name if a is not None else ''}（取り込みで作成）"
        if self.state == NO_AREA:
            return "地名なしで取り込み"
        if self.state == UNCHECKED:
            return "確認しない（地名のレイヤーなし）"
        names = "・".join(f"{c.name}" + (f" {c.id}" if c.id else "") for c in self.candidates[:3])
        word = "候補" if self.state == MISSING else ""
        return f"✕ {self.label} → 地名なし" + (f"（{word + ': ' if word else ''}{names}）" if names else "")

    @property
    def no_area_warning(self) -> str:
        """Why the rows of a text found nowhere or twice go in without an area, in a line."""
        return self.why.removesuffix("（管理番号で指定）") + "ため地名なし"


@dataclass
class Planned(import_row.ImportRow):
    """What one row becomes."""
    COMES_TO = {NEW: import_row.NEW, UPDATE: import_row.UPDATE, SAME: import_row.SAME, DUPLICATE: import_row.LEFT, ERROR: import_row.ERROR}
    number: int
    action: str
    #: The info as it will be saved (None for an error), and the one there now (updates, duplicates).
    info: Optional[ReferenceInfo] = None
    was: Optional[ReferenceInfo] = None
    #: What changes (the keys' names), why it is an error or a duplicate, what to know.
    changes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: The links to add (those there already left out).
    links: list[LinkTarget] = field(default_factory=list)
    #: Whether the info itself is written (an update of its links only is not).
    write: bool = False
    title: str = ""
    time: Optional[int] = None
    #: The area of `area` as settled (its line's key, the area used, and LINKED / MADE / NO_AREA when settled by hand).
    area_key: str = ""
    area: Optional[OrgArea] = None
    area_how: str = ""

    @property
    def label(self) -> str:
        return ACTION_LABELS[self.action]

    @property
    def reason(self) -> str:
        """Why it is left out: what is wrong with it, or the info it is."""
        if self.action == DUPLICATE and self.was is not None:
            return f"同じ題名・日時・出典の参考情報がある（{self.was.id}）"
        return "、".join(self.problems)

    @property
    def text(self) -> str:
        """The row's changes, problems and warnings in a line."""
        if self.action == ERROR:
            return self.reason
        parts = []
        if self.action == DUPLICATE and self.was is not None:
            parts.append(self.reason)
        elif self.changes:
            parts.append(("変更: " if self.action == UPDATE else "") + "・".join(self.changes))
        return "　".join(parts + [f"注意: {w}" for w in self.warnings])


@dataclass
class ImportPlan:
    rows: list[Planned] = field(default_factory=list)
    #: What to know about the whole file (no link table and the like).
    notes: list[str] = field(default_factory=list)
    #: 地名の対応: each way the file writes `area`, in the order of the file.
    areas: list[AreaLine] = field(default_factory=list)
    #: Whether a text linked by hand can become the area's 別名 (the layer has them and takes edits).
    can_alias: bool = False

    @property
    def unsettled(self) -> list[AreaLine]:
        """The texts of `area` found nowhere or twice and not settled by hand (their rows go in without an area)."""
        return [a for a in self.areas if not a.settled]

    def counts(self) -> dict[str, int]:
        return import_row.counted(self.rows, ACTION_LABELS)

    @property
    def to_save(self) -> list[Planned]:
        return [r for r in self.rows if r.written]

    def summary(self) -> str:
        text = import_row.joined(self.counts(), ACTION_LABELS)
        warned = sum(1 for r in self.rows if r.warnings and r.action != ERROR)
        return text + (f"（注意 {warned} 件）" if warned else "") if text else "取り込むものなし"


@dataclass
class ImportResult:
    plan: ImportPlan
    added: int = 0
    updated: int = 0
    links: int = 0
    #: Rows the server did not take: (row number, why).
    failures: list[tuple[int, str]] = field(default_factory=list)
    #: The infos saved, as saved.
    saved: list[ReferenceInfo] = field(default_factory=list)
    #: The areas made: (the text, the area as saved, whether one of that name was there and used instead).
    areas_made: list[tuple[str, OrgArea, bool]] = field(default_factory=list)
    #: The 別名 added: (the text, the area).
    aliases: list[tuple[str, OrgArea]] = field(default_factory=list)
    #: What to know that stopped nothing (an 別名 not added).
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        n = self.plan.counts()
        parts = [f"追加 {self.added}", f"更新 {self.updated}"]
        if self.links:
            parts.append(f"紐付け {self.links}")
        made = sum(1 for _t, _a, there in self.areas_made if not there)
        if made:
            parts.append(f"地名を作成 {made}")
        if self.aliases:
            parts.append(f"別名を追加 {len(self.aliases)}")
        for k in (SAME, DUPLICATE, ERROR):
            if n[k]:
                parts.append(f"{ACTION_LABELS[k]} {n[k]}")
        if self.failures:
            parts.append(f"保存不可 {len(self.failures)}")
        return "・".join(parts)


# ---- reading -------------------------------------------------------------------------------------


def _friendly(message: str) -> tuple[Optional[int], str]:
    """A schema error as (the row's index, words without the schema's terms); None: not a row's."""
    m = re.match(r"^\$\.infos\[(\d+)\](?:\.(\w+))?(?:\[(\d+)\](?:\.(\w+))?)?: (.*)$", message)
    if not m:
        top = re.match(r"^\$(?:\.(\w+))?: (.*)$", message)
        if top and top.group(2).startswith("定義になし "):
            name = top.group(2)[len("定義になし "):]
            return None, f"defaults に書き込み不可のキー「{name}」" if top.group(1) == "defaults" else f"未対応のキー「{name}」"
        if top and not top.group(1) and top.group(2).startswith("型が "):
            return None, "全体が { \"infos\": [ … ] } の形のオブジェクト以外"
        if top and top.group(1) == "infos" and "要素が" in top.group(2):
            return None, "infos: " + top.group(2).replace("要素が", "参考情報が").replace("個", "件")
        return None, message[2:].lstrip(".: ") if message.startswith("$") else message
    index, key, item, sub, text = int(m.group(1)), m.group(2), m.group(3), m.group(4), m.group(5)
    where = KEY_LABELS.get(key or "", key or "")
    if key == "links" and item is not None:
        where = f"紐付け {int(item) + 1} 番目" + ({"type": "の種類", "id": "の ID", "label": "の名前"}.get(sub or "", f"の {sub}" if sub else ""))
        key = f"link.{sub or ''}"
    typed = re.match(r"^型が (.+) 以外$", text)
    if typed:
        types = [t for t in typed.group(1).split("・") if t != "null"] or ["null"]
        text = "・".join(_TYPE_WORDS.get(t, t) for t in types) + "以外"
    elif (text.startswith("形式（") or text.startswith("anyOf")) and key in TIMES:
        text = TIME_WORDS
    elif text.startswith("形式（") and key == "id":
        text = "前後に空白"
    elif text.startswith("形式（") or text.endswith("文字未満"):
        text = "空"
    elif text.startswith("定義になし "):
        name = text[len("定義になし "):]
        return index, f"未対応のキー「{name}」" + (f"（{where}）" if key else "")
    elif text.startswith("必須の "):
        name = text[len("必須の "):-len(" なし")]
        return index, f"{KEY_LABELS.get(name, name)}（{name}）なし" if not key else f"{where}: {name} なし"
    elif " があるのに " in text:
        return index, "経度と緯度は両方を記入"
    elif "は ['event'" in text:
        text = "event・thing・observation のどれか"
    return index, f"{where}: {text}" if where else text


def parse_text(text: str, name: str = "") -> ImportFile:
    """A file's text as rows (see the module's text)."""
    out = ImportFile(name=name)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        out.problems.append(f"JSON として読み込み不可（{error.lineno} 行 {error.colno} 文字目: {error.msg}）")
        return out
    errors = validate(value, schema())
    for e in errors:
        index, words = _friendly(e)
        if index is None:
            out.problems.append(words)
        elif words not in out.row_problems.setdefault(index, []):
            out.row_problems[index].append(words)
    if out.problems or not isinstance(value, dict) or not isinstance(value.get("infos"), list):
        out.problems = out.problems or ["infos（参考情報の配列）なし"]
        return out
    defaults = value.get("defaults") or {}
    for row in value["infos"]:
        if isinstance(row, dict):
            row = {**{k: v for k, v in defaults.items() if k in DEFAULT_KEYS}, **row}
        out.rows.append(row)
    return out


def read_file(path: str) -> ImportFile:
    """A file (UTF-8, with a BOM too) as rows."""
    name = os.path.basename(path)
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except UnicodeDecodeError:
        return ImportFile(name=name, problems=["UTF-8 で読み込み不可（文字コードを UTF-8 にして保存）"])
    except OSError as error:
        return ImportFile(name=name, problems=[f"ファイルの読み込みに失敗: {error.strerror or error}"])
    return parse_text(text, name)


# ---- planning ------------------------------------------------------------------------------------


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def _kind_text(text: str) -> str:
    """A class as the classification writes it (`船舶 > 支援船`)."""
    return re.sub(r"\s*>\s*", " > ", text.strip())


def _minute(ms: Optional[int]) -> Optional[int]:
    return None if ms is None else ms // 60_000


def duplicate_key(info: ReferenceInfo) -> tuple:
    """What makes two infos without an id in the file the same: the title, the time to the minute and the source."""
    return _norm(info.title), _minute(info.time), _norm(info.source)


def match_area(text: str, areas: Sequence[OrgArea]) -> tuple[Optional[OrgArea], str, list[OrgArea]]:
    """
    The named area of a 管理番号, else of a name or an alias: (the area, "",
    [it]), or (None, why, the areas of that 管理番号 or name) when none or
    two or more.
    """
    key = text.strip().casefold()
    by_id = [a for a in areas if a.id and a.id.strip().casefold() == key]
    if len(by_id) == 1:
        return by_id[0], "", by_id
    if len(by_id) > 1:
        return None, f"管理番号「{text}」の地名が {len(by_id)} つある", by_id
    name = _norm(text)
    found = [a for a in areas if _norm(a.name) == name or any(_norm(x) == name for x in a.aliases)]
    if len(found) > 1:
        found = [a for a in found if a.active] or found
    if len(found) == 1:
        return found[0], "", found
    if found:
        return None, f"「{text}」という地名が {len(found)} つある（管理番号で指定）", found
    return None, f"地名「{text}」が見つからない", []


def find_area(text: str, areas: Sequence[OrgArea]) -> tuple[Optional[OrgArea], str]:
    """The named area of a 管理番号, else of a name or an alias; (None, why) when none or two."""
    area, why, _found = match_area(text, areas)
    return area, why


def area_key(text: str) -> str:
    """What texts of `area` are told apart by (width, case and spaces aside): the key of `Known.choices`."""
    return _norm(text)


def id_like(text: str, prefix: str) -> bool:
    """Whether a text is a 管理番号 of the plugin's form (NA-000123)."""
    t = text.strip()
    return bool(prefix) and t.upper().startswith(prefix.upper()) and t[len(prefix):].isdigit()


def _grams(text: str) -> set[str]:
    t = _norm(text).replace(" ", "")
    return {t[i:i + 2] for i in range(len(t) - 1)} or ({t} if t else set())


class NameIndex:
    """
    The active areas' names (名前・別名・よみがな・英語名) by their pairs of
    letters, to offer the areas of names like a text found nowhere
    (「横須賀新港」 → 横須賀港・横須賀市): how alike = the pairs both have
    (Dice), at least 0.75 when one name holds the other.
    """

    def __init__(self, areas: Sequence[OrgArea]):
        self.entries: list[tuple[int, str, int]] = []
        self.areas = [a for a in areas if a.active]
        self.postings: dict[str, list[int]] = {}
        for i, a in enumerate(self.areas):
            for name in a.names():
                grams = _grams(name)
                if not grams:
                    continue
                e = len(self.entries)
                self.entries.append((i, _norm(name).replace(" ", ""), len(grams)))
                for g in grams:
                    self.postings.setdefault(g, []).append(e)

    def similar(self, text: str, most: int = SIMILAR_MOST, least: float = SIMILAR_LEAST) -> list[OrgArea]:
        grams = _grams(text)
        if not grams:
            return []
        t = _norm(text).replace(" ", "")
        shared: dict[int, int] = {}
        for g in grams:
            for e in self.postings.get(g, ()):
                shared[e] = shared.get(e, 0) + 1
        best: dict[int, tuple[float, float]] = {}
        letters = set(t)
        for e, n in shared.items():
            i, name, size = self.entries[e]
            score = 2 * n / (len(grams) + size)
            if len(name) >= 2 and len(t) >= 2 and (name in t or t in name):
                score = max(score, 0.75)
            # As alike: the one more of whose letters the text has (横須賀新港: 横須賀港 before 横須賀市).
            rank = (score, len(set(name) & letters) / len(set(name)))
            if score >= least and rank > best.get(i, (0, 0)):
                best[i] = rank
        order = sorted(best, key=lambda i: (-best[i][0], -best[i][1], not self.areas[i].is_place, self.areas[i].name))
        return [self.areas[i] for i in order[:most]]


def _changes(was: ReferenceInfo, now: ReferenceInfo) -> list[str]:
    out = []
    for key, (attr, _role) in TEXTS.items():
        if (getattr(was, attr) or "") != (getattr(now, attr) or ""):
            out.append(KEY_LABELS[key])
    for key, attr in TIMES.items():
        # To the second: an Oracle DATE keeps no milliseconds.
        a, b = getattr(was, attr), getattr(now, attr)
        if (a is None) != (b is None) or (a is not None and a // 1000 != b // 1000):
            out.append(KEY_LABELS[key])
    if (was.area_id or "").casefold() != (now.area_id or "").casefold():
        out.append(KEY_LABELS["area"])
    if was.has_place != now.has_place or (now.has_place and (abs(was.lon - now.lon) > 1e-9 or abs(was.lat - now.lat) > 1e-9)):
        out.append(KEY_LABELS["place"])
    return out


def _value_text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _texts_of(rows: Sequence[dict]) -> dict[str, AreaLine]:
    """The texts of `area`, by their key, in the file's order: the rows writing each and their points."""
    lines: dict[str, AreaLine] = {}
    for number, r in enumerate(rows, start=1):
        text = _value_text(r.get("area")) if isinstance(r, dict) else ""
        if not text:
            continue
        line = lines.setdefault(area_key(text), AreaLine(area_key(text), text))
        line.rows.append(number)
        lon, lat = r.get("lon"), r.get("lat")
        if is_number(lon) and is_number(lat) and not isinstance(lon, bool) and not isinstance(lat, bool):
            line.points.append((float(lon), float(lat)))
    return lines


def _look_for(lines: Iterable[AreaLine], areas: Sequence[OrgArea]) -> None:
    """Each text looked for in the areas: found, of two or more, or nowhere (then the names like it, for the first SIMILAR_TEXTS)."""
    index: Optional[NameIndex] = None
    looked = 0
    for line in lines:
        found, why, matches = match_area(line.text, areas)
        if found is not None:
            line.state, line.area = FOUND, found
        elif matches:
            line.state, line.why, line.candidates = AMBIGUOUS, why, matches
        else:
            line.state, line.why = MISSING, why
            if looked < SIMILAR_TEXTS:
                looked += 1
                index = index or NameIndex(areas)
                line.candidates = index.similar(line.text)
        line.natural = line.state


def _settle_by_hand(line: AreaLine, choice: AreaChoice, known: Known, by_key: dict[Any, OrgArea]) -> None:
    """What a choice of 地名の対応 makes of a text: no area, an area there, or a new one (only of a text found nowhere)."""
    if choice.kind == NONE:
        line.state, line.area = NO_AREA, None
    elif choice.kind == LINK and choice.area is not None:
        _link(line, choice.area, known, by_key)
    elif choice.kind == MAKE and choice.area is not None and line.natural == MISSING:
        draft = choice.area
        if _alias_for(line, (draft.name, draft.id, *draft.aliases), known):
            # Named otherwise than the file writes it: the text its 別名, so the file finds it next time.
            draft = replace(draft, aliases=(*draft.aliases, line.text))
        line.state, line.area = MADE, draft


def _link(line: AreaLine, chosen: OrgArea, known: Known, by_key: dict[Any, OrgArea]) -> None:
    """A text linked by hand to an area there (told, and left as it was, when that is no area's)."""
    found = line.area
    area = by_key.get(chosen.key)
    if area is None and chosen.oid is None:
        # Only a 管理番号 or a name (the Python API): the area it names now.
        wanted = chosen.id or chosen.name
        area, why, _found = match_area(wanted, known.areas or ())
        if area is None:
            line.why = f"{line.why or line.label}（対応の「{wanted}」: {why}）"
            return
    area = area or chosen
    line.state = FOUND if found is not None and area.key == found.key else LINKED
    line.area = area
    line.alias = line.natural == MISSING and _alias_for(line, (area.name, *area.aliases), known)


def _alias_for(line: AreaLine, names: Iterable[str], known: Known) -> bool:
    """Whether a text becomes another name of an area of these names."""
    return known.add_aliases and known.can_alias and _aliasable(line.text, known) and _norm(line.text) not in {_norm(n) for n in names}


def _read_shapes(lines: Iterable[AreaLine], known: Known) -> None:
    """The shapes of the areas used, read together (a place name's is not read with the list)."""
    if known.shapes is None:
        return
    without = [line for line in lines if line.area is not None and line.state in (FOUND, LINKED) and line.area.rings is None]
    wanted: dict[int, OrgArea] = {}
    for line in without:
        if line.area.oid is not None:
            wanted.setdefault(line.area.oid, line.area)
    if not wanted:
        return
    rings = known.shapes(list(wanted.values()))
    for line in without:
        if line.area.oid in rings:
            line.area = replace(line.area, rings=rings[line.area.oid])


def area_lines(rows: Sequence[dict], known: Known) -> dict[str, AreaLine]:
    """
    地名の対応: each way the rows write `area` (by `area_key`, in the file's
    order), what it is found as and what a choice by hand makes it, the
    shapes of the areas used read together (a row without lon/lat takes a
    point inside its area).
    """
    lines = _texts_of(rows)
    if known.areas is None:
        return lines
    _look_for(lines.values(), known.areas)
    by_key = {a.key: a for a in known.areas if a.key}
    for line in lines.values():
        choice = known.choices.get(line.key)
        if isinstance(choice, AreaChoice):
            _settle_by_hand(line, choice, known, by_key)
    _read_shapes(lines.values(), known)
    return lines


def _note_unlinked(values: dict, base: ReferenceInfo, text: str, most: Optional[int], p: Planned) -> None:
    """
    「地名（未紐付け）: <text>」 added to the メモ (the file's, else the info's
    now) as a line of its own, unless that line is there already; a メモ that
    would grow past the attribute's length is left as it is (a warning).
    """
    note = values["note"] if "note" in values else (base.note or "")
    line = UNLINKED_NOTE + text
    if line in note.splitlines():
        return
    longer = f"{note}\n{line}" if note else line
    if most and len(longer) > most:
        p.warnings.append(f"メモが {most} 文字を超えるため、地名「{text}」はメモに残さない")
        return
    values["note"] = longer


def _aliasable(text: str, known: Known) -> bool:
    """Whether a text can be an 別名: not a 管理番号 of the plugin's form, not several 別名 at once."""
    return not id_like(text, known.id_prefix) and not _ALIAS_MARKS.search(text)


class _There:
    """What is there of a file's infos: those of its 情報ID, those of the same 題名・日時・出典, their links; the layer's attributes."""

    def __init__(self, client: EsriClient, settings: ReferenceSettings, rows: Sequence[dict], token: Optional[str], links_token: Optional[str]):
        layer = _info_layer(client, settings, token, refresh=True)
        self.fields = settings.layer.fields
        self.lengths = layer.field_lengths
        ids = [_value_text(r.get("id")) for r in rows if isinstance(r.get("id"), str) and r["id"].strip()]
        self.by_id = {x.id: x for x in load_infos(client, settings, token, ids=ids)} if ids else {}
        titles = [r["title"].strip() for r in rows if isinstance(r.get("title"), str) and r["title"].strip()]
        self.by_key: dict[tuple, ReferenceInfo] = {}
        for x in load_infos(client, settings, token, titles=titles) if titles and self.fields["title"] in set(layer.field_types) else []:
            self.by_key.setdefault(duplicate_key(x), x)
        self.links_on = settings.links is not None
        self.linked: dict[str, set] = {}
        if self.links_on and self.by_id and any(_has_links(r) for r in rows):
            for x in load_links(client, settings, list(self.by_id), token=links_token):
                self.linked.setdefault(x.info_id, set()).add((x.type, x.item_id))

    def longest(self, role: str) -> int:
        """How long an attribute of the layer may be (0: not said, or no such attribute)."""
        return self.lengths.get(self.fields.get(role)) or 0


def _has_links(row: dict) -> bool:
    return isinstance(row.get("links"), list) and bool(row["links"])


class _Planner:
    """Judges the rows one after another (`plan_import`): what is there, and the infos the rows before make."""

    def __init__(self, there: _There, known: Known, lines: dict[str, AreaLine], row_problems: dict[int, list[str]], now: Optional[float]):
        self.there, self.known, self.lines, self.row_problems, self.now = there, known, lines, row_problems, now
        self.reliabilities = {_norm(x): x for x in known.reliabilities}
        self.kinds = {_norm(_kind_text(x)): _kind_text(x) for x in known.kinds}
        #: The 情報ID the rows before have, those there or made.
        self.seen: set[str] = set()
        self.made: set[str] = set(there.by_id)

    def judge(self, index: int, row: dict) -> Planned:
        p = Planned(index + 1, ERROR, title=_value_text(row.get("title")))
        problems = list(self.row_problems.get(index, []))
        if not row:
            p.problems = problems or ["参考情報（オブジェクト）以外"]
            return p
        info_id = _value_text(row.get("id"))
        if info_id:
            if info_id in self.seen:
                problems.append(f"同じ情報ID「{info_id}」がファイルの前の行にもある")
            self.seen.add(info_id)
        was = self.there.by_id.get(info_id) if info_id else None
        times = self._times(row, problems)
        p.time = times.get("time", was.time if was else None)
        if problems:
            p.problems = problems
            return p
        base = was or ReferenceInfo(id=info_id or "", title="")
        info = replace(base, **self._values(row, base, times, was is not None, p, problems))
        if not problems and not info.title:
            problems.append("題名が空")
        elif not problems and info.time is None:
            problems.append("出来事の日時なし")
        if problems:
            p.problems = problems
            return p
        self._look_at_words(info, p)
        p.title, p.time = info.title, info.time
        targets = self._links(row, info, p)
        if was is not None:
            self._change(p, was, info, targets)
        else:
            self._new(p, info, targets)
        return p

    @staticmethod
    def _times(row: dict, problems: list[str]) -> dict[str, Optional[int]]:
        """The times the row says (null: cleared)."""
        times: dict[str, Optional[int]] = {}
        for key, attr in TIMES.items():
            if key in row and isinstance(row[key], str):
                times[attr] = parse_time(row[key])
                if times[attr] is None:
                    problems.append(f"{KEY_LABELS[key]}: {row[key]} は日時として読み込み不可")
            elif key in row and row[key] is None:
                times[attr] = None
        return times

    def _values(self, row: dict, base: ReferenceInfo, times: dict[str, Optional[int]], there: bool, p: Planned, problems: list[str]) -> dict[str, Any]:
        """The info's attributes the row says; what a value too long, or half a place, is wrong with goes to `problems`."""
        values: dict[str, Any] = dict(times)
        self._texts(row, values, problems)
        if "securityLevel" in row or "securityCategory" in row:
            self._level(row, base, values, p)
        if base.id and len(base.id) > self.there.lengths.get(self.there.fields["id"], 64) > 0:
            problems.append(f"情報IDが {self.there.lengths[self.there.fields['id']]} 文字を超える")
        # The named area, and the place: lon/lat, else a point inside the area (as 「地名から…」), else as it was.
        area_point, unlinked = self._area(row, values, there, p) if "area" in row else (None, "")
        most = self.there.longest("areaId")
        if "area" in row and values.get("area_id") and most and len(values["area_id"]) > most:
            problems.append(f"地名の管理番号が {most} 文字を超える")
        if "lon" in row and "lat" in row:
            lon, lat = row.get("lon"), row.get("lat")
            if (lon is None) != (lat is None):
                problems.append("経度と緯度の片方のみ（消去する場合は両方 null）")
            else:
                values["lon"], values["lat"] = (float(lon), float(lat)) if lon is not None else (None, None)
        elif area_point is not None:
            values["lon"], values["lat"] = area_point
        if unlinked:
            _note_unlinked(values, base, unlinked, self.there.longest("note"), p)
        return values

    def _texts(self, row: dict, values: dict[str, Any], problems: list[str]) -> None:
        """The texts of the row, 分類 and 確度 as the classification and the levels write them."""
        for key, (attr, role) in TEXTS.items():
            if key not in row:
                continue
            text = _value_text(row[key])
            if key == "kind" and text:
                text = self.kinds.get(_norm(_kind_text(text)), _kind_text(text))
            if key == "reliability" and text:
                text = self.reliabilities.get(_norm(text), text)
            most = self.there.longest(role)
            if most and len(text) > most:
                problems.append(f"{KEY_LABELS[key]}が {most} 文字を超える（{len(text)} 文字）")
            values[attr] = text

    @staticmethod
    def _level(row: dict, base: ReferenceInfo, values: dict[str, Any], p: Planned) -> None:
        """機密区分 and 情報の種類 as one text; the part the row does not say: as it was."""
        level, kinds = classification.split(base.level)
        said = row.get("securityCategory") or [] if "securityCategory" in row else [kinds]
        level = classification.join(values.get("level", level), ",".join(x.strip() for x in said if x.strip()))
        unknown = classification.current().unknown(level)
        if unknown:
            p.warnings.append(unknown)
        # As it is saved (a name and its code are the same).
        values["level"] = classification.kept("TBL_REFERENCE_INFO", level) if level else ""

    def _area(self, row: dict, values: dict[str, Any], there: bool, p: Planned) -> tuple[Optional[tuple[float, float]], str]:
        """The named area of the row as settled: a point inside it, or the text that comes to no area (kept in メモ)."""
        text = _value_text(row["area"])
        line = self.lines.get(area_key(text)) if text else None
        if self.known.areas is None or line is None:
            values["area_id"] = text
            return None, ""
        area = line.area
        if line.state == NO_AREA or area is None:
            # 地名なし: by hand, or found nowhere / twice (a warning).
            p.area_key, p.area_how = line.key, NO_AREA
            if line.state != NO_AREA:
                p.warnings.append(line.no_area_warning)
            return None, text
        values["area_id"] = area.id
        p.area_key, p.area = line.key, area
        p.area_how = line.state if line.state in (LINKED, MADE) else ""
        if not area.id and line.state != MADE:
            p.warnings.append(f"地名「{area.name}」には管理番号なし（地点のみ）")
        point = point_inside(area.rings or [])
        if point is None and "lon" not in row:
            p.warnings.append(f"地名「{area.name}」の形状がないため地点は{'変更なし' if there else 'なし'}")
        return point, ""

    def _look_at_words(self, info: ReferenceInfo, p: Planned) -> None:
        """A 確度 that is no level, a 分類 that is no class: told."""
        if info.reliability and self.reliabilities and _norm(info.reliability) not in self.reliabilities:
            p.warnings.append(f"確度「{info.reliability}」は確度の段階（{'・'.join(self.known.reliabilities)}）になし")
        if info.kind and self.kinds and _norm(info.kind) not in self.kinds:
            p.warnings.append(f"分類「{info.kind}」は分類体系になし")

    def _links(self, row: dict, info: ReferenceInfo, p: Planned) -> list[LinkTarget]:
        """The links to add: those the info does not have, each once."""
        links = row.get("links") or []
        if links and not self.there.links_on:
            p.warnings.append("紐付けは使用不可の設定のため links はスキップ")
            return []
        had = set(self.there.linked.get(info.id, ()))
        targets = []
        for link in links:
            t = LinkTarget(link["type"], link["id"].strip(), _value_text(link.get("label")))
            if (t.type, t.item_id) not in had:
                had.add((t.type, t.item_id))
                targets.append(t)
        return targets

    @staticmethod
    def _change(p: Planned, was: ReferenceInfo, info: ReferenceInfo, targets: list[LinkTarget]) -> None:
        """A row of an info there: what changes."""
        p.was, p.info, p.links = was, info, targets
        p.changes = _changes(was, info)
        if p.area_how == MADE and KEY_LABELS["area"] not in p.changes:
            # The new area's 管理番号 is given on importing: the area changes even when both are empty now.
            p.changes.insert(0, KEY_LABELS["area"])
        p.write = bool(p.changes)
        if targets:
            p.changes.append(f"紐付け +{len(targets)}")
        p.action = UPDATE if p.write or targets else SAME

    def _new(self, p: Planned, info: ReferenceInfo, targets: list[LinkTarget]) -> None:
        """A row of no info there: a new one; without a 情報ID, one of the same 題名・日時・出典 is it."""
        key = duplicate_key(info)
        other = self.there.by_key.get(key)
        if not info.id and other is not None:
            p.action, p.was, p.info = DUPLICATE, other, other
            return
        if other is not None and other.id != info.id:
            p.warnings.append(f"同じ題名・日時・出典の参考情報がある（{other.id}）")
        if not info.id:
            info = replace(info, id=self._new_id())
        self.made.add(info.id)
        self.there.by_key.setdefault(key, info)
        p.action, p.info, p.write, p.links = NEW, info, True, targets
        p.changes = [f"紐付け {len(targets)}"] if targets else []

    def _new_id(self) -> str:
        made = new_id(self.now)
        while made in self.made:
            made = new_id(self.now)
        return made


def plan_import(client: EsriClient, settings: ReferenceSettings, data: ImportFile, known: Optional[Known] = None,
                token: Optional[str] = None, links_token: Optional[str] = None, now: Optional[float] = None) -> ImportPlan:
    """What each row of the file would become (nothing written)."""
    plan = ImportPlan()
    if not data.usable:
        return plan
    known = known or Known()
    rows = [r if isinstance(r, dict) else {} for r in data.rows]
    there = _There(client, settings, rows, token, links_token)
    if not there.links_on and any(_has_links(r) for r in rows):
        plan.notes.append("紐付けは使用不可の設定のため、links は取り込み対象外（管理者に連絡: referenceInfo.links）")
    if known.areas is None and any(_value_text(r.get("area")) for r in rows):
        plan.notes.append("地名のレイヤーがないため、area は確認せずに管理番号として保存")
    lines = area_lines(rows, known)
    plan.areas = list(lines.values())
    plan.can_alias = known.can_alias and known.areas is not None
    planner = _Planner(there, known, lines, data.row_problems, now)
    plan.rows = [planner.judge(index, row) for index, row in enumerate(rows)]
    return plan


# ---- saving --------------------------------------------------------------------------------------


def apply_import(client: EsriClient, settings: ReferenceSettings, data: ImportFile, known: Optional[Known] = None,
                 token: Optional[str] = None, links_token: Optional[str] = None, now: Optional[float] = None) -> ImportResult:
    """
    Plans the file again (against what is there now) and saves it: the new and
    changed infos, then their links. Error rows are skipped; a row the server
    does not take is told, the others stay saved.
    """
    known = known or Known()
    plan = plan_import(client, settings, data, known, token, links_token, now)
    result = ImportResult(plan)
    s = settings.layer
    stopped = _make_areas(plan, known, result)
    _add_aliases(plan, known, result)
    writes = [p for p in plan.to_save if p.write and p.info is not None and p.number not in stopped]
    if writes:
        layer = _info_layer(client, settings, token, refresh=True)
        adds = [p for p in writes if p.info.oid is None]
        updates = [p for p in writes if p.info.oid is not None]
        answer = client.apply_edits(s.url, adds=[feature_of(p.info, s.fields, layer) for p in adds],
                                    updates=[feature_of(p.info, s.fields, layer) for p in updates], token=token, key=s.fields["id"])
        for p, r in zip(adds, answer.add_results or []):
            if r.get("success"):
                result.added += 1
                oid = r.get("objectId")
                p.info = replace(p.info, oid=int(oid) if isinstance(oid, (int, float)) else None)
                result.saved.append(p.info)
            else:
                result.failures.append((p.number, (r.get("error") or {}).get("description") or "追加不可"))
                p.links = []
        for p, r in zip(updates, answer.update_results or []):
            if r.get("success"):
                result.updated += 1
                result.saved.append(p.info)
            else:
                result.failures.append((p.number, (r.get("error") or {}).get("description") or "更新不可（他の人が削除済みの可能性）"))
                p.links = []
        answered = len(answer.add_results or []) + len(answer.update_results or [])
        if answered < len(writes):
            for p in (adds[len(answer.add_results or []):] + updates[len(answer.update_results or []):]):
                result.failures.append((p.number, "サーバーの答えなし"))
                p.links = []
    for p in plan.rows:
        if p.action == UPDATE and not p.write and p.links and p.info is not None:
            result.saved.append(p.info)
    pairs = [(p.info.id, t) for p in plan.to_save if p.info is not None and p.number not in stopped
             for t in p.links]
    if pairs and settings.links is not None:
        try:
            result.links, _skipped = add_link_pairs(client, settings, pairs, links_token)
        except EsriError as error:
            result.failures.append((0, f"紐付けの一部は保存不可: {error}"))
    return result


def _make_areas(plan: ImportPlan, known: Known, result: ImportResult) -> set[int]:
    """
    The new areas of the rows to save, saved first (or one of that name made
    meanwhile), their 管理番号 put into those rows; the numbers of the rows
    not saved because their area could not be made.
    """
    stopped: set[int] = set()
    using: dict[str, list[Planned]] = {}
    for p in plan.to_save:
        if p.area_how == MADE and p.info is not None:
            using.setdefault(p.area_key, []).append(p)
    for line in plan.areas:
        rows = using.get(line.key)
        if not rows or line.area is None:
            continue
        try:
            if known.make_area is None:
                raise ValueError("地名のレイヤーに書き込み不可")
            made, there = known.make_area(line.area)
        except (EsriError, ValueError, OSError) as error:
            for p in rows:
                stopped.add(p.number)
                p.links = []
                result.failures.append((p.number, f"地名「{line.area.name}」は作成不可: {error}"))
            continue
        line.area, line.done = made, True
        result.areas_made.append((line.text, made, bool(there)))
        for p in rows:
            p.area = made
            p.info = replace(p.info, area_id=made.id)
            if not made.id:
                p.warnings.append(f"地名「{made.name}」に管理番号が付かない（地点のみ）")
    return stopped


def _add_aliases(plan: ImportPlan, known: Known, result: ImportResult) -> None:
    """The texts found nowhere and linked by hand, added to their areas' 別名 (when a row of theirs is not an error)."""
    if known.add_alias is None:
        return
    for line in plan.areas:
        if not line.alias or line.area is None or all(plan.rows[n - 1].action == ERROR for n in line.rows):
            continue
        try:
            if known.add_alias(line.area, line.text):
                result.aliases.append((line.text, line.area))
                line.done = True
        except (EsriError, ValueError, OSError) as error:
            result.notes.append(f"「{line.area.name}」の別名に「{line.text}」の追加に失敗: {error}")


def plan_lines(plan: ImportPlan) -> list[dict]:
    """The plan as plain values (the Python API's answer)."""
    return [{"row": p.number, "action": p.action, "label": p.label, "id": p.info.id if p.info else "", "title": p.title,
             "changes": list(p.changes), "problems": list(p.problems), "warnings": list(p.warnings),
             "links": [{"type": t.type, "id": t.item_id} for t in p.links],
             **({"area": {"text": next((a.text for a in plan.areas if a.key == p.area_key), ""), "how": p.area_how or "found",
                          "id": p.area.id if p.area is not None else ""}} if p.area_key else {})} for p in plan.rows]


def area_lines_of(plan: ImportPlan) -> list[dict]:
    """地名の対応 as plain values (the Python API's answer)."""
    return [{"text": a.text, "rows": list(a.rows), "state": a.state, "label": a.label,
             "area": {"id": a.area.id, "name": a.area.name} if a.area is not None else None, "why": a.why,
             "candidates": [{"id": c.id, "name": c.name} for c in a.candidates], "alias": a.alias} for a in plan.areas]

