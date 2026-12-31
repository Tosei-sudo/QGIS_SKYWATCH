"""
共有の関心地域の取り込み (tsudo 2026-12-07: 「共有の関心地域、外部からインポートできるようにしたい」;
design approved as recommended): the features of a file (Shapefile, GeoJSON, KML, GeoPackage …) or a
layer of the project made rows of the named area layer (core/named_areas.py), each item of the row
from a column chosen (`guess_uses` guesses them from the columns' names), a dry run first (`plan_import`:
what each feature becomes, nothing written), then `apply_import`, undone with `undo_import` while the
window is open.

The decisions:
- An area is updated only when its 管理番号 is in the file (names repeat); a feature without one is a
  new area. A new area without a 管理番号 whose name an active area already has is marked and left out
  unless ticked.
- An update writes the items with a column only (an empty cell keeps the area's value); the values for
  items without a column (「新しい地域に入れる値」: 用途 関心地域 by default) are for new areas only.
- The features of one 管理番号 (else one name) are the parts of one area (`join_parts`); points are
  left out unless made circles (`point_radius`, metres); lines are never areas.
- A value the layer cannot take (a 種類 not in the settings' list, a category, country, parent or team
  not known, a priority out of range …) is left empty with a note; what cannot be saved at all (no
  name, no shape for a new area, a 管理番号 with a space, a text too long) leaves the feature out.

Pure Python: the files are read and the overlapping parts merged in qgis_io/area_import_io.py.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence

from . import audit, import_row
from .area_rules import RULE_ROLES, AreaChange, has_shape
from .esri import EsriClient, EsriError
from .named_areas import (
    PRIORITY_MAX, PRIORITY_MIN, USE_BOTH, USE_INTEREST, USE_PLACE, AreaCategory, NamedAreaSettings, OrgArea,
    _layer, _text, _values, alias_text, aliases_of, field_values, ids_in_use, next_number,
)
from .shapes import circle_around, point_inside
from .util import is_color, is_number

#: The items of a row, in the order the dialog shows them (role, label).
ITEMS = (
    ("name", "名前"), ("kana", "よみがな"), ("alias", "別名"), ("id", "管理番号"), ("use", "用途"), ("kind", "種類"),
    ("category", "カテゴリー"), ("country", "国"), ("parent", "上位の地域"), ("ownerGroup", "担当チーム"), ("priority", "重要度"),
    ("color", "色"), ("active", "有効"), ("nameEn", "英語名"), ("note", "メモ"),
)
LABELS = dict(ITEMS)
#: The items a value for every new area can be given for (「新しい地域に入れる値」).
DEFAULTABLE = ("use", "kind", "category", "country", "ownerGroup")
#: 国 of a new area: the country its shape lies in (looked up while importing).
FROM_SHAPE = "@shape"
#: The default circle around a point (metres).
POINT_RADIUS = 1000.0
#: What a line of the dry run becomes.
NEW, UPDATE, SAME, ERROR = "新規", "更新", "変更なし", "取り込み不可"
#: A file larger than this is not read (the dialog says so).
MAX_FEATURES = 50_000

#: Column names each item is guessed from (compared without case, width, spaces, _ and -), the first found wins.
HINTS = {
    "name": ("name", "名前", "名称", "地名", "地域名", "areaname", "title"),
    "kana": ("namekana", "kana", "よみがな", "よみ", "読み", "ふりがな", "フリガナ", "yomi", "reading"),
    "alias": ("namealias", "alias", "aliases", "別名", "略称", "通称"),
    "id": ("namedareaid", "areaid", "管理番号", "areano"),
    "use": ("areause", "use", "用途"),
    "kind": ("kind", "種類", "種別", "areakind", "areatype"),
    "category": ("categoryid", "category", "カテゴリー", "カテゴリ", "分類", "区分"),
    "country": ("countrycode", "country", "国コード", "国", "国名"),
    "parent": ("parentid", "parent", "上位の地域", "上位"),
    "ownerGroup": ("ownergroup", "担当チーム", "チーム", "team", "担当", "担当班"),
    "priority": ("priority", "重要度"),
    "color": ("color", "colour", "色"),
    "active": ("active", "有効"),
    "nameEn": ("nameen", "englishname", "英語名"),
    "note": ("note", "notes", "メモ", "備考", "description", "remarks", "comment", "説明"),
}
_TRUE = {"1", "true", "yes", "y", "on", "有効", "使用中", "はい", "○", "〇", "t"}
_FALSE = {"0", "false", "no", "n", "off", "無効", "停止", "いいえ", "×", "f"}
_USES = {"地名": USE_PLACE, "place": USE_PLACE, "関心地域": USE_INTEREST, "interest": USE_INTEREST, "aoi": USE_INTEREST,
         "両方": USE_BOTH, "both": USE_BOTH}
_ID = re.compile(r"[^'\"\s]{1,255}")


def norm(text: Any) -> str:
    """A name as compared: width and case aside, spaces squeezed."""
    return " ".join(unicodedata.normalize("NFKC", _text(text)).casefold().split())


def _column_key(name: str) -> str:
    return re.sub(r"[\s_\-・]", "", unicodedata.normalize("NFKC", name).casefold())


def guess_uses(columns: Sequence[str], fields: Optional[dict[str, str]] = None, roles: Optional[Iterable[str]] = None) -> dict[str, str]:
    """
    Each item's column guessed from the columns' names (role → column): the
    named area layer's own attribute names first (`fields`: a layer written
    from it, read back), then HINTS. A column is used once.
    """
    keys = {_column_key(c): c for c in reversed(columns)}
    wanted = [r for r, _l in ITEMS if roles is None or r in set(roles)]
    out: dict[str, str] = {}
    taken: set[str] = set()
    for pass_hints in (False, True):
        for role in wanted:
            if role in out:
                continue
            hints = HINTS.get(role, ()) if pass_hints else ((fields or {}).get(role, ""),)
            for h in hints:
                c = keys.get(_column_key(h)) if h else None
                if c is not None and c not in taken:
                    out[role] = c
                    taken.add(c)
                    break
    return {r: out[r] for r in wanted if r in out}


# ---- the source --------------------------------------------------------------------------------------------


@dataclass
class SourceRow:
    """One feature: its number (1 on), its attributes, its polygons' rings and its points (WGS 84), whether it is a line."""
    number: int
    values: dict[str, Any]
    rings: list = field(default_factory=list)
    points: list = field(default_factory=list)
    line: bool = False


@dataclass
class ImportRequest:
    """What the dialog asks: each item's column, the values for new areas and the options."""
    uses: dict[str, str] = field(default_factory=dict)
    defaults: dict[str, str] = field(default_factory=lambda: {"use": USE_INTEREST})
    #: The features of one 管理番号 (else one name) as the parts of one area.
    join_parts: bool = True
    #: Points as circles of this radius (metres); 0: points left out.
    point_radius: float = 0.0
    #: Existing areas keep their shapes (the attributes only updated).
    keep_shapes: bool = False


@dataclass
class Known:
    """What the rows are checked against: the areas read, the categories, countries, 種類, teams and the layer's attributes."""
    areas: Sequence[OrgArea] = ()
    categories: Sequence[AreaCategory] = ()
    countries: Sequence[tuple[str, str]] = ()
    #: The settings' 種類 (none: 種類 is not imported).
    kinds: Sequence[str] = ()
    #: The teams (None: not known, any text kept).
    teams: Optional[Sequence[str]] = None
    #: The items the layer has (None: all).
    roles: Optional[set[str]] = None
    #: The longest text of an item (role → characters).
    lengths: dict[str, int] = field(default_factory=dict)


@dataclass
class Line(import_row.ImportRow):
    """One area of the dry run: from which features, what it becomes and why."""
    COMES_TO = {NEW: import_row.NEW, UPDATE: import_row.UPDATE, SAME: import_row.SAME, ERROR: import_row.ERROR}
    key: str
    rows: list[int]
    action: str
    area: Optional[OrgArea] = None
    before: Optional[OrgArea] = None
    #: The items an update changes (labels; 「形」 for the shape).
    changes: list[str] = field(default_factory=list)
    #: The roles an update writes.
    roles: list[str] = field(default_factory=list)
    shape: bool = False
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    #: Imported unless unticked (a new area whose name an area has: not ticked at first).
    ticked: bool = True
    #: The line (key) of this file whose new area is the parent (its 管理番号 known once imported).
    parent_line: str = ""
    #: 国 looked up from the shape while importing.
    country_from_shape: bool = False

    @property
    def name(self) -> str:
        return self.area.name if self.area is not None else ""

    @property
    def can_import(self) -> bool:
        return self.written

    @property
    def reason(self) -> str:
        """What is wrong with it."""
        return "、".join(self.problems)

    @property
    def warnings(self) -> list[str]:
        return self.notes

    def text(self) -> str:
        """The dry run's 内容 column."""
        parts = []
        if self.action == UPDATE and self.changes:
            parts.append("変更: " + "・".join(self.changes))
        if len(self.rows) > 1:
            parts.append(f"地物 {len(self.rows)} 件を 1 つに")
        parts += ["✕ " + p for p in self.problems]
        parts += ["⚠ " + n for n in self.notes]
        return "。".join(parts)


@dataclass
class ImportPlan:
    lines: list[Line] = field(default_factory=list)
    #: Features read (all of them, whatever they became).
    features: int = 0

    def count(self, action: str) -> int:
        return sum(1 for line in self.lines if line.action == action)

    def chosen(self, ticks: Optional[dict[str, bool]] = None) -> list[Line]:
        """The lines imported: those that can be, ticked (as at first, but `ticks` changed by hand: key → ticked)."""
        ticks = ticks or {}
        return [line for line in self.lines if line.can_import and ticks.get(line.key, line.ticked)]

    def summary(self) -> str:
        parts = [f"{a} {self.count(a)} 件" for a in (NEW, UPDATE, SAME, ERROR) if self.count(a)]
        noted = sum(1 for line in self.lines if line.notes and line.can_import)
        if noted:
            parts.append(f"注意 {noted} 件")
        return "・".join(parts) if parts else "取り込むものなし"


# ---- the dry run -------------------------------------------------------------------------------------------


def _cell(row: SourceRow, column: Optional[str]) -> str:
    if not column:
        return ""
    v = row.values.get(column)
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return _text(v)


def _boolean(text: str) -> Optional[bool]:
    t = norm(text)
    if t in _TRUE:
        return True
    if t in _FALSE:
        return False
    return None


#: What a value that cannot be read leaves in a new area (an update keeps the area's: 「今のまま」).
FALLBACK = {"use": "既定の値", "priority": "既定", "color": "カテゴリーの色", "active": "有効"}


class _Values:
    """Reads one item's text as the layer keeps it: (value, "") or (the new area's fallback, why not)."""

    def __init__(self, known: Known):
        self.known = known
        self.categories: dict[str, str] = {}
        for c in known.categories:
            self.categories.setdefault(norm(c.id), c.id)
        for c in known.categories:
            self.categories.setdefault(norm(c.name), c.id)
        self.countries: dict[str, str] = {}
        for code, _name in known.countries:
            self.countries.setdefault(norm(code), code)
        for code, name in known.countries:
            self.countries.setdefault(norm(name), code)
        self.kinds = {norm(k): k for k in known.kinds}
        self.teams = {norm(t): t for t in known.teams} if known.teams is not None else None

    def read(self, role: str, text: str) -> tuple[Any, str]:
        if role == "use":
            use = _USES.get(norm(text))
            return (use, "") if use else (None, f"用途「{text}」は地名・関心地域・両方のどれにも該当なし")
        if role == "kind":
            kind = self.kinds.get(norm(text))
            return (kind, "") if kind else ("", f"種類「{text}」は設定の一覧になし")
        if role == "category":
            cid = self.categories.get(norm(text))
            return (cid, "") if cid else ("", f"カテゴリー「{text}」なし")
        if role == "country":
            code = self.countries.get(norm(text))
            if code:
                return code, ""
            return ("", f"国「{text}」が国の一覧になし") if self.known.countries else (text, "")
        if role == "ownerGroup":
            if self.teams is None:
                return text, ""
            team = self.teams.get(norm(text))
            return (team, "") if team else ("", f"担当チーム「{text}」なし")
        if role == "priority":
            try:
                n: Optional[float] = float(unicodedata.normalize("NFKC", text))
            except ValueError:
                n = None
            if n is None or not n.is_integer() or not PRIORITY_MIN <= n <= PRIORITY_MAX:
                return None, f"重要度「{text}」は {PRIORITY_MIN}〜{PRIORITY_MAX} の整数以外"
            return int(n), ""
        if role == "color":
            c = text if text.startswith("#") else "#" + text
            return (c.lower(), "") if is_color(c) else ("", f"色「{text}」は #rrggbb 以外")
        if role == "active":
            b = _boolean(text)
            return (b, "") if b is not None else (True, f"有効「{text}」は 1/0・有効/停止 以外")
        if role == "alias":
            return aliases_of(text), ""
        return text, ""


_FIELDS = {"name": "name", "kana": "kana", "alias": "aliases", "id": "id", "use": "use", "kind": "kind", "category": "category",
           "country": "country", "parent": "parent", "ownerGroup": "owner_group", "priority": "priority", "color": "color",
           "active": "active", "nameEn": "name_en", "note": "note"}


def _with(area: OrgArea, role: str, value: Any) -> OrgArea:
    return replace(area, **{_FIELDS[role]: value})


def _get(area: OrgArea, role: str) -> Any:
    return getattr(area, _FIELDS[role])


def _shape_of(rows: Sequence[SourceRow], radius: float, join: Callable[[list], list], notes: list[str]) -> Optional[list]:
    """The rings of a line's features (several joined), None without a polygon (a note for points and lines left out)."""
    shapes: list[list] = []
    points = lines = 0
    for r in rows:
        if r.rings:
            shapes.append(r.rings)
        elif r.points:
            if radius > 0:
                for p in r.points:
                    circle = circle_around([p], radius)
                    if circle:
                        shapes.append([circle])
            else:
                points += 1
        elif r.line:
            lines += 1
    if points:
        notes.append(f"点 {points} 件は取り込み対象外（「点は半径 … m の円として取り込む」にチェックで取り込み可能）")
    if lines:
        notes.append(f"線 {lines} 件は取り込まない")
    if not shapes:
        return None
    return shapes[0] if len(shapes) == 1 else join(shapes)


def _moved(a: Optional[list], b: Optional[list]) -> bool:
    from .request.api import rings_moved

    return a is None or b is None or rings_moved(a, b)


class _Areas:
    """The areas there, as the file's texts mean them: by their 管理番号, and the active ones by their name."""

    def __init__(self, areas: Sequence[OrgArea]):
        self.by_id: dict[str, OrgArea] = {}
        self.by_name: dict[str, list[OrgArea]] = {}
        for a in areas:
            if a.id:
                self.by_id.setdefault(norm(a.id), a)
            if a.active:
                self.by_name.setdefault(norm(a.name), []).append(a)

    def of_id(self, area_id: str) -> Optional[OrgArea]:
        return self.by_id.get(norm(area_id)) if area_id else None


def _groups(rows: Sequence[SourceRow], uses: dict[str, str], join_parts: bool) -> tuple[list[list[SourceRow]], set[str]]:
    """The features of one area (by 管理番号, else by name; without `join_parts` one each), and the 管理番号 written on two or more."""
    groups: dict[str, list[SourceRow]] = {}
    seen: Counter[str] = Counter()
    for r in rows:
        area_id, name = _cell(r, uses.get("id")), _cell(r, uses.get("name"))
        if join_parts and (area_id or name):
            key = ("id:" + norm(area_id)) if area_id else ("name:" + norm(name))
        else:
            key = f"row:{r.number}"
            if area_id:
                seen[norm(area_id)] += 1
        groups.setdefault(key, []).append(r)
    return list(groups.values()), {i for i, n in seen.items() if n > 1}


class _Planner:
    """Judges the areas of a file one after another (`plan_import`)."""

    def __init__(self, request: ImportRequest, known: Known, join: Callable[[list], list]):
        self.request, self.join = request, join
        self.roles = [r for r, _l in ITEMS if (known.roles is None or r in known.roles) and (known.kinds or r != "kind")]
        self.uses = {r: c for r, c in request.uses.items() if r in self.roles and c}
        self.values = _Values(known)
        self.areas = _Areas(known.areas)
        #: The new areas of the file by their name, and what the lines say of their 上位の地域 (both by the line's key).
        self.names: dict[str, str] = {}
        self.parents: dict[str, str] = {}

    def judge(self, group: list[SourceRow], repeated: set[str]) -> Line:
        """What the features of one area become; `repeated`: the 管理番号 on two or more features taken one by one."""
        line = Line(key=f"r{group[0].number}", rows=[r.number for r in group], action=NEW)
        texts = self._texts(group, line)
        name, area_id = texts.get("name", ""), texts.get("id", "")
        before = self.areas.of_id(area_id)
        if before is None and not name:
            line.problems.append("名前が空" if "name" in self.uses else "名前の列が未選択")
        if area_id and not _ID.fullmatch(area_id):
            line.problems.append(f"管理番号「{area_id}」に空白や引用符")
        if area_id and norm(area_id) in repeated:
            line.problems.append(f"ファイルの中で管理番号「{area_id}」が重なる")
        rings = _shape_of(group, self.request.point_radius, self.join, line.notes)
        if before is not None:
            line.action, line.before = UPDATE, before
            area = replace(before)
        else:
            area = self._new(area_id, texts, line)
        line.area = self._shaped(self._read(area, texts, line), rings, line)
        if name and before is None:
            self._look_at_name(name, area_id, line)
        if "parent" in texts:
            self.parents[line.key] = texts["parent"]
        return line

    def _texts(self, group: list[SourceRow], line: Line) -> dict[str, str]:
        """What the features say of each item: the first said (told when they differ)."""
        texts: dict[str, str] = {}
        for role in self.roles:
            found = [t for t in (_cell(r, self.uses.get(role)) for r in group) if t]
            if found:
                texts[role] = found[0]
                if len({norm(t) for t in found}) > 1:
                    line.notes.append(f"地物ごとに{LABELS[role]}が異なる（先頭の「{found[0]}」）")
        return texts

    def _new(self, area_id: str, texts: dict[str, str], line: Line) -> OrgArea:
        """A new area with the values given to new ones, where the file says none."""
        area = OrgArea(id=area_id, use=USE_INTEREST, active=True)
        for role in DEFAULTABLE:
            v = self.request.defaults.get(role, "")
            if role not in self.roles or not v or role in texts:
                continue
            if role == "country" and v == FROM_SHAPE:
                line.country_from_shape = True
            else:
                area = _with(area, role, v)
        return area

    def _read(self, area: OrgArea, texts: dict[str, str], line: Line) -> OrgArea:
        """The area with what the file says; a text that cannot be read leaves an area there as it is."""
        for role, text in texts.items():
            if role in ("parent", "id"):
                continue
            v, why = self.values.read(role, text)
            if why:
                line.notes.append(why + ("（変更なし）" if line.before is not None else f"（{FALLBACK.get(role, '空')}）"))
                if line.before is not None or v is None:
                    continue
            area = _with(area, role, v)
        return area

    def _shaped(self, area: OrgArea, rings: Optional[list], line: Line) -> OrgArea:
        """形: a new area needs one, one there takes the file's when it differs (unless shapes are kept)."""
        if line.before is None:
            if rings is None:
                line.problems.append("面の形なし")
            line.shape = rings is not None
        else:
            line.shape = rings is not None and not self.request.keep_shapes and _moved(line.before.rings, rings)
        return replace(area, rings=rings if line.before is None or line.shape else line.before.rings)

    def _look_at_name(self, name: str, area_id: str, line: Line) -> None:
        """A new area whose name one there has (told, and not ticked); its name is one the file's 上位の地域 may mean."""
        if not area_id and norm(name) in self.areas.by_name:
            same = self.areas.by_name[norm(name)][0]
            line.notes.append(f"同じ名前の地域「{same.name}」{('（' + same.id + '）') if same.id else ''}がある（取り込むならチェック）")
            line.ticked = False
        self.names.setdefault(norm(name), line.key)

    def find_parents(self, lines: Sequence[Line]) -> None:
        """上位の地域: a 管理番号 (an area's, or one in the file), else an area's name, else a new area's name in the file."""
        ids = {norm(line.area.id) for line in lines if line.area is not None and line.area.id}
        for line in lines:
            text = self.parents.get(line.key, "")
            if not text or line.area is None:
                continue
            parent, line.parent_line = self._parent(text, line, ids)
            if line.parent_line:
                continue
            left = "（変更なし）" if line.before is not None else "（空）"
            if not parent:
                line.notes.append(f"上位の地域「{text}」が見つからない{left}")
            elif line.area.id and norm(parent) == norm(line.area.id):
                line.notes.append(f"上位の地域に自分自身は選択不可{left}")
            else:
                line.area = replace(line.area, parent=parent)

    def _parent(self, text: str, line: Line, ids: set[str]) -> tuple[str, str]:
        """The 管理番号 a text of 上位の地域 means, else the line of the new area of that name ("" none)."""
        t = norm(text)
        if t in self.areas.by_id:
            return self.areas.by_id[t].id, ""
        if t in ids:
            return text, ""
        named = self.areas.by_name.get(t, [])
        if len(named) == 1 and named[0].id:
            return named[0].id, ""
        key = self.names.get(t, "")
        return "", key if key != line.key else ""


def plan_import(rows: Sequence[SourceRow], request: ImportRequest, known: Known,
                join: Callable[[list], list] = lambda shapes: [r for s in shapes for r in s]) -> ImportPlan:
    """
    What each area of the features becomes (nothing written): 新規, 更新,
    変更なし or 取り込み不可, with notes. `join` makes one area's rings of
    several features' (qgis_io: the overlapping ones merged).
    """
    planner = _Planner(request, known, join)
    groups, repeated = _groups(rows, planner.uses, request.join_parts)
    plan = ImportPlan([planner.judge(group, repeated) for group in groups], features=len(rows))
    planner.find_parents(plan.lines)
    for line in plan.lines:
        _settle(line, planner.roles, known)
    return plan


def _settle(line: Line, roles: Sequence[str], known: Known) -> None:
    """Too long texts, then what an update changes (変更なし when nothing)."""
    a = line.area
    if a is None:
        line.action = ERROR
        return
    for role in roles:
        limit = known.lengths.get(role)
        if not limit or role in ("priority", "active"):
            continue
        v = _get(a, role)
        text = alias_text(v) if role == "alias" else _text(v)
        if len(text) > limit:
            line.problems.append(f"{LABELS[role]}が {limit} 文字を超える（{len(text)} 文字）")
    if line.problems:
        line.action = ERROR
        line.ticked = False
        return
    if line.action != UPDATE or line.before is None:
        return
    b = line.before
    for role in roles:
        if _get(a, role) != _get(b, role):
            line.changes.append(LABELS[role])
            line.roles.append(role)
    if line.parent_line:
        line.changes.append(LABELS["parent"])
    if line.shape:
        line.changes.append("形")
    if not line.changes:
        line.action = SAME
        line.ticked = False


# ---- the import --------------------------------------------------------------------------------------------


@dataclass
class ImportResult:
    """What `apply_import` did: the areas added and updated, the updated rows as they were (to undo), what failed."""
    added: list[OrgArea] = field(default_factory=list)
    updated: list[OrgArea] = field(default_factory=list)
    #: The updated rows' attributes (the items' only) and shapes before (Esri features) for `undo_import`.
    before: list[dict] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    #: 管理番号 of the updated areas whose shape changed (their requests follow them).
    moved: list[str] = field(default_factory=list)
    numbered: int = 0
    #: The areas added, and those updated whose shape, 有効 or 用途 changed: their records' attribute rules
    #: are run again (core/area_rules.py).
    changes: list = field(default_factory=list)

    def text(self) -> str:
        parts = []
        if self.added:
            parts.append(f"新規 {len(self.added)} 件")
        if self.updated:
            parts.append(f"更新 {len(self.updated)} 件")
        out = "取り込み: " + ("・".join(parts) if parts else "なし")
        if self.failed:
            out += f"。失敗 {len(self.failed)} 件（" + "、".join(f"{n}: {m}" for n, m in self.failed[:3]) + (
                "…" if len(self.failed) > 3 else "") + "）"
        return out


def _error_of(r: dict, what: str) -> str:
    return what + ((r.get("error") or {}).get("description") or "")


class _Saving:
    """The steps of `apply_import`: what is saved, and what became of it (`result`)."""

    def __init__(self, client: EsriClient, settings: NamedAreaSettings, token: Optional[str]):
        self.client, self.settings, self.src, self.token = client, settings, settings.areas, token
        info = _layer(client, self.src, token)
        self.types, self.lengths, self.oid = info.field_types, info.field_lengths, info.object_id_field
        self.names = [self.oid] + [c for c in self.src.fields.values() if c in self.types]
        self.result = ImportResult()

    def edit(self, adds: Sequence[dict] = (), updates: Sequence[dict] = ()) -> Any:
        return self.client.apply_edits(self.src.url, adds=adds, updates=updates, token=self.token)

    @contextmanager
    def kept(self, names: Sequence[str], what: str) -> Iterator[None]:
        """
        A step that fails as a whole (the server's error, the network's) once areas are saved: told of the `names` it was
        for, so that what was saved stays in the result (its 取り消し too). With nothing saved yet, the import fails.
        """
        try:
            yield
        except EsriError as exc:
            if not (self.result.added or self.result.updated):
                raise
            self.result.failed += [(name, f"{what}{exc}") for name in names]

    def sort_out(self, lines: Sequence[Line], country_at: Optional[Callable[[float, float], str]]) -> tuple[list, list]:
        """The new areas and the updates, each with its line; a new one whose 管理番号 is taken by now is not saved."""
        taken = {i.casefold() for _oid, i in ids_in_use(self.client, self.src, self.token) if i}
        news, updates = [], []
        for line in lines:
            a = line.area
            if a is None or not line.can_import:
                continue
            if line.action != NEW:
                updates.append((line, a))
                continue
            if a.id and a.id.casefold() in taken:
                self.result.failed.append((a.name, f"管理番号「{a.id}」は他の地域が使用中"))
                continue
            if line.country_from_shape and country_at is not None and a.has_shape:
                p = point_inside(a.rings or [])
                a = replace(a, country=(country_at(p[0], p[1]) if p else "") or "")
            if self.settings.kinds:
                a = replace(a, kind_en=self.settings.kind_en(a.kind))
            news.append((line, a))
        return news, updates

    def rows_now(self, updates: list) -> dict[int, dict]:
        """The rows of the areas to update as they are now (to undo), by object id."""
        now: dict[int, dict] = {}
        oids = [a.oid for _line, a in updates if a.oid is not None]
        for k in range(0, len(oids), 200):
            chunk = oids[k:k + 200]
            for r in self.client.query_all(self.src.url, f"{self.oid} IN ({','.join(str(o) for o in chunk)})", self.token,
                                           out_fields=",".join(dict.fromkeys(self.names)), geometry=True, limit=len(chunk) + 10):
                o = (r.get("attributes") or {}).get(self.oid)
                if is_number(o):
                    now[int(o)] = r
        return now

    def add(self, news: list) -> None:
        """新規: added, then numbered (those without a 管理番号)."""
        result = self.result
        answer = self.edit(adds=[{"attributes": _values(a, self.src, self.types, self.lengths), "geometry": a.esri_geometry()} for _line, a in news])
        for (line, a), r in zip(news, answer.add_results):
            if r.get("success") and is_number(r.get("objectId")):
                line.area = replace(a, oid=int(r["objectId"]))
                result.added.append(line.area)
                result.changes.append(AreaChange(line.area.name, line.area.oid, line.area.rings))
            else:
                result.failed.append((a.name, _error_of(r, "追加: ")))
        blank = [a.oid for a in result.added if not a.id and a.oid is not None]
        if not blank or self.src.fields.get("id") not in self.types:
            return
        ids: dict[int, str] = {}
        with self.kept([a.name for a in result.added if a.oid in blank], "管理番号: "):
            ids = number_rows(self.client, self.settings, blank, self.token)
        result.numbered = sum(1 for o in blank if ids.get(o))
        result.added = [replace(a, id=ids.get(a.oid, a.id)) if not a.id else a for a in result.added]
        by_oid = {a.oid: a for a in result.added}
        for line, _a in news:
            if line.area is not None and line.area.oid in by_oid:
                line.area = by_oid[line.area.oid]

    def _feature(self, line: Line, a: OrgArea) -> dict[str, Any]:
        """An updated area as it is sent: the items that change (種類 with its English), its shape when that changes."""
        roles = list(line.roles)
        if self.settings.kinds and "kind" in roles:
            a = replace(a, kind_en=self.settings.kind_en(a.kind))
            roles.append("kindEn")
        feature = {"attributes": {**field_values(a, roles, self.src, self.types, self.lengths), self.oid: a.oid}}
        if line.shape:
            feature["geometry"] = a.esri_geometry()
        return feature

    def update(self, updates: list, now: dict[int, dict]) -> None:
        """更新: with what each row was (to undo), and what of it the records and requests follow."""
        result = self.result
        answer = self.edit(updates=[self._feature(line, a) for line, a in updates])
        for (line, a), r in zip(updates, answer.update_results):
            if not r.get("success"):
                result.failed.append((a.name, _error_of(r, "更新: ")))
                continue
            result.updated.append(a)
            was = now[a.oid]
            attrs = {k: v for k, v in (was.get("attributes") or {}).items() if k in self.names}
            result.before.append({"attributes": attrs, "geometry": was.get("geometry") if line.shape else None})
            if line.shape:
                if a.id:
                    result.moved.append(a.id)
                result.changes.append(AreaChange(a.name, a.oid, a.rings if has_shape(a.rings) else None, (was.get("geometry") or {}).get("rings")))
            elif any(role in RULE_ROLES for role in line.roles):
                result.changes.append(AreaChange(a.name, a.oid))

    def parents_of(self, lines: Sequence[Line]) -> list[tuple[Line, str]]:
        """上位の地域 of a new area in the file: its 管理番号, now that it has one."""
        by_key = {line.key: line for line in lines}
        column = self.src.fields.get("parent")
        parents = []
        for line in lines:
            if not line.parent_line or line.area is None or line.area.oid is None:
                continue
            p = by_key.get(line.parent_line)
            above = p.area if p is not None and p.area is not None and p.area.oid is not None else None
            if above is not None and above.id and column in self.types:
                parents.append((line, above.id))
            else:
                why = "上位の地域に管理番号なし" if above is not None and not above.id else "上位の地域の取り込みに失敗"
                self.result.failed.append((line.area.name, f"上位の地域の設定不可（{why}）"))
        return parents

    def set_parents(self, parents: list[tuple[Line, str]]) -> None:
        result, column = self.result, self.src.fields["parent"]
        answer = self.edit(updates=[{"attributes": {self.oid: line.area.oid, column: pid}} for line, pid in parents])
        for (line, pid), r in zip(parents, answer.update_results):
            if r.get("success"):
                line.area = replace(line.area, parent=pid)
                result.added = [line.area if a.oid == line.area.oid else a for a in result.added]
                result.updated = [line.area if a.oid == line.area.oid else a for a in result.updated]
            else:
                result.failed.append((line.area.name, _error_of(r, "上位の地域: ")))


def apply_import(client: EsriClient, settings: NamedAreaSettings, lines: Sequence[Line], token: Optional[str] = None,
                 country_at: Optional[Callable[[float, float], str]] = None, cancelled: Callable[[], bool] = lambda: False,
                 source: str = "") -> ImportResult:
    """
    Saves the lines (new areas added and numbered, then the updates, then
    the parents of new areas in the file); a line that fails is named in the
    result, the others are saved.
    """
    saving = _Saving(client, settings, token)
    result = saving.result
    news, updates = saving.sort_out(lines, country_at)
    now: dict[int, dict] = {}
    if updates and not cancelled():
        now = saving.rows_now(updates)
        result.failed += [(a.name, "別の PC で削除済み") for _line, a in updates if a.oid not in now]
        updates = [(line, a) for line, a in updates if a.oid in now]
    if news and not cancelled():
        saving.add(news)
    if updates and not cancelled():
        with saving.kept([a.name for _line, a in updates], "更新: "):
            saving.update(updates, now)
    parents = saving.parents_of(lines)
    if parents and not cancelled():
        with saving.kept([line.area.name for line, _pid in parents if line.area is not None], "上位の地域: "):
            saving.set_parents(parents)
    audit.record("edit", "area-import", source, count=len(result.added) + len(result.updated),
                 ids=[a.id for a in result.added + result.updated if a.id][:200],
                 detail={"added": len(result.added), "updated": len(result.updated), "failed": len(result.failed)},
                 result="ok" if not result.failed else "partial")
    return result


def number_rows(client: EsriClient, settings: NamedAreaSettings, oids: Sequence[int], token: Optional[str] = None,
                tries: int = 5) -> dict[int, str]:
    """
    The 管理番号 of rows just added without one (by object id): the
    geodatabase's rule's when it wrote one, else the plugin's (the largest
    of its form plus one, in object id order), read again after writing (a
    row numbered at the same moment on another PC: the later row takes the
    next number).
    """
    src = settings.areas
    info = client.layer(src.url, token)
    name, oid_field = src.fields["id"], info.object_id_field
    wanted = set(int(o) for o in oids)
    out: dict[int, str] = {}
    for _ in range(tries):
        rows = ids_in_use(client, src, token)
        for o, i in rows:
            if o in wanted and i:
                out[o] = i
        # A number another row (with a smaller object id) has too is given again.
        first: dict[str, int] = {}
        for o, i in sorted(rows):
            if i:
                first.setdefault(i.casefold(), o)
        again = sorted(o for o in wanted if not out.get(o) or first.get(out[o].casefold()) != o)
        if not again:
            return out
        number = next_number(settings, (i for _o, i in rows))
        updates = [{"attributes": {oid_field: o, name: settings.id_text(number + k)}} for k, o in enumerate(again)]
        answer = client.apply_edits(src.url, updates=updates, token=token)
        for u, r in zip(updates, answer.update_results):
            if not r.get("success"):
                raise EsriError(code="E305", detail=_error_of(r, "管理番号: "))
        for u in updates:
            out[u["attributes"][oid_field]] = u["attributes"][name]
    return out


def undo_import(client: EsriClient, settings: NamedAreaSettings, result: ImportResult, token: Optional[str] = None) -> list[str]:
    """
    「今回の取り込みを取り消し」: the areas added deleted, those updated as
    they were (their items and shapes); what could not be undone.
    """
    src = settings.areas
    problems: list[str] = []
    deletes = [a.oid for a in result.added if a.oid is not None]
    updates = []
    for b in result.before:
        feature = {"attributes": dict(b.get("attributes") or {})}
        if b.get("geometry"):
            feature["geometry"] = b["geometry"]
        updates.append(feature)
    if not deletes and not updates:
        return problems
    answer = client.apply_edits(src.url, updates=updates, deletes=deletes, token=token)
    names = {a.oid: a.name for a in result.added + result.updated}
    for r in answer.update_results:
        if not r.get("success"):
            problems.append(f"{names.get(r.get('objectId'), r.get('objectId'))}: " + _error_of(r, "取り消し不可 "))
    for r in answer.delete_results:
        if not r.get("success"):
            problems.append(f"{names.get(r.get('objectId'), r.get('objectId'))}: 削除不可")
    audit.record("edit", "area-import-undo", "", count=len(deletes) + len(updates), result="ok" if not problems else "partial")
    return problems


__all__ = [
    "DEFAULTABLE", "ERROR", "FROM_SHAPE", "ITEMS", "ImportPlan", "ImportRequest", "ImportResult", "Known", "LABELS", "Line",
    "MAX_FEATURES", "NEW", "POINT_RADIUS", "SAME", "SourceRow", "UPDATE", "apply_import", "guess_uses", "number_rows",
    "plan_import", "undo_import",
]
