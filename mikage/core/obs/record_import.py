"""
観測記録の一括取り込み (tsudo, 2026-11-08): rows of a CSV file or of a layer
(another section's table, old records, the plugin's own export) become
observation records of the chosen store.

1. `guess_mapping`: which column is which item (the plugin's own export
   headers, 標準（CSV） and 標準（JSON）, and the usual English names are known).
2. `plan`: a dry run: what each row would be (新規, 更新, 変更なし, 重複, 既存
   (not updated), エラー), with the reasons, against the records read.
3. `apply`: the planned new records and changes saved in one go; the store's
   checks hold (a record someone else changed since it was read is not
   overwritten), and what did not go through is told.

A row names its image by its id (the image does not need to be open). The
point is the layer's point (on its surface, for lines and polygons) or the
columns 経度・緯度. A thing named in a row is the thing of that name already
recorded (継続; of the same 大分類, its name written another way too), else a new one (the same new name in several
rows: one thing); without a name, a new thing is named in turn (船舶-1, 船舶-2 …). A record's name changed is its
thing's: every record of it is given it (core/obs/same_thing.py).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from .. import classification, errors, import_row
from .flows import flows, living, now_ms
from .geo import get_distance
from ..time_text import parse_time
from .model import Observation, kept_quantity, new_object_id, new_observation_id, read_quantity
from .class_ids import MemberPlans
from .former_names import NO_NAMES, FormerNames
from .kind_gate import kind_problem, settled_kind
from .parts import PartDef, PartValue, kept_parts, part_columns_of, plan_at, values_of, values_text
from .same_thing import NamedThings, root_of, same_writing, spellings
from .scope import RecordQuery
from .stores import PartsError
from .taxonomy import MemberHit, find, kind_of, member_finder, name_label_of, path_of

#: The items a column can be: key → (label, names a column is guessed by (any case)). Esri's aliases too
#: (モノの名前・在不在: the aliases kept when the screens said 対象物・消失).
TARGETS: list[tuple[str, str, tuple[str, ...]]] = [
    ("id", "観測ID（既存の記録の更新）", ("観測ID", "OBS_ID", "obs_id", "record_id", "observation_id")),
    ("image_id", "画像 ID（必須）", ("画像ID", "IMAGE_ID", "image_id", "imageid", "image", "IMG_ID", "scene_id")),
    ("image_name", "画像名", ("画像", "画像名", "IMAGE_NAME", "image_name")),
    ("image_time", "撮像日時", ("撮像日時", "IMAGE_TIME", "image_time", "acquired", "acquisition_time", "datetime")),
    ("object", "対象物（名前）", ("対象物", "対象物の名前", "モノの名前", "OBJECT_NAME", "object_name", "OBJ_NAME", "name", "名称")),
    ("kind", "種別", ("種別", "KIND", "kind", "class", "分類", "category")),
    ("activity", "活動", ("活動", "ACTIVITY", "activity")),
    ("present", "有無（あり・なし）", ("有無", "PRESENT", "present", "在不在")),
    ("confidence", "確度", ("確度", "CONFIDENCE", "confidence")),
    ("level", "機密区分", ("機密区分", "SECURITY_LEVEL", "security_level")),
    ("category", "情報の種類", ("情報の種類", "SECURITY_CATEGORY", "security_category")),
    ("note", "備考", ("備考", "NOTE", "note", "memo", "メモ", "comment")),
    ("length", "長さ（m）", ("長さ（m）", "長さ", "LENGTH_M", "length", "length_m")),
    ("heading", "向き（度）", ("向き（度）", "向き", "HEADING_DEG", "HEADING", "heading")),
    ("width", "幅（m）", ("幅（m）", "幅", "WIDTH_M", "width", "width_m")),
    ("quantity", "数量", ("数量", "QUANTITY", "quantity", "count", "台数", "個数", "数")),
    # 可動部 (core/obs/parts.py, 2026-12-01): a column of JSON (標準（JSON）'s PARTS), or PART_COLUMNS: 標準（CSV）'s 「ブーム.状態」….
    ("parts", "可動部", ("可動部", "PARTS", "parts")),
    ("lon", "経度（点がない場合）", ("経度", "LON", "lon", "lng", "longitude", "x")),
    ("lat", "緯度（点がない場合）", ("緯度", "LAT", "lat", "latitude", "y")),
]
LABELS = {k: label for k, label, _names in TARGETS}
#: The 「column」 of `parts` that stands for the columns 「ブーム.状態」「ブーム.角度（度）」… (as 標準（CSV） writes them).
PART_COLUMNS = "*"
#: Within this many metres, a new row of the same image, class and name (or no name) is the record already there.
SAME_PLACE_M = 5.0

NEW, UPDATE, SAME, DUPLICATE, EXISTING, ERROR = "new", "update", "same", "duplicate", "existing", "error"
ACTION_LABELS = {NEW: "新規", UPDATE: "更新", SAME: "変更なし", DUPLICATE: "重複（スキップ）", EXISTING: "既存（更新しない）", ERROR: "エラー"}


def guess_mapping(columns: Sequence[str]) -> dict[str, str]:
    """The column of each item, by its name (the first match; a column is used once)."""
    by_lower: dict[str, str] = {}
    for c in columns:
        by_lower.setdefault(c.strip().lower(), c)
    out: dict[str, str] = {}
    used: set[str] = set()
    for key, _label, names in TARGETS:
        for n in names:
            c = by_lower.get(n.lower())
            if c is not None and c not in used:
                out[key] = c
                used.add(c)
                break
    if "parts" not in out and part_columns_of(columns):
        out["parts"] = PART_COLUMNS
    return out


@dataclass
class SourceRow:
    """One row read: its values by column, and its point (WGS 84) when the layer has shapes."""
    number: int
    values: dict[str, Any]
    lon: Optional[float] = None
    lat: Optional[float] = None


@dataclass
class Planned(import_row.ImportRow):
    COMES_TO = {NEW: import_row.NEW, UPDATE: import_row.UPDATE, SAME: import_row.SAME, DUPLICATE: import_row.LEFT, EXISTING: import_row.LEFT,
                ERROR: import_row.ERROR}
    number: int
    action: str
    #: Why (an error, or what was found).
    reason: str = ""
    #: Warnings that do not stop the row (a class not in the classification …).
    warnings: list[str] = field(default_factory=list)
    #: The record as it would be saved (new or changed), or the one there (same, duplicate, existing).
    record: Optional[Observation] = None
    #: An update: item → (was, will be).
    changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return ACTION_LABELS[self.action]


@dataclass
class ImportOutcome:
    saved: list[Observation] = field(default_factory=list)
    added: int = 0
    updated: int = 0
    failed: int = 0
    conflicts: int = 0
    error: str = ""
    #: Other records of the things renamed (名前), given the new name with them; how many could not be.
    renamed: int = 0
    not_renamed: int = 0
    #: The records were saved but not their 可動部: why.
    parts_problem: str = ""
    #: 確認の流れ (submit_imported): the reviews put in the queue, and why some image's records could not be.
    queued: int = 0
    #: Records made sure at once (their recorders' teams do not double-check, 2026-12-07).
    sure: int = 0
    review_problem: str = ""

    def text(self) -> str:
        parts = [f"新規 {self.added} 件・更新 {self.updated} 件を保存"]
        if self.renamed:
            parts.append(f"名前を変更した対象物の他の記録 {self.renamed} 件の名前も変更")
        if self.not_renamed:
            parts.append(f"名前を変更した対象物の他の記録 {self.not_renamed} 件の名前は変更に失敗")
        if self.queued:
            parts.append(f"確認待ちに {self.queued} 件")
        if self.sure:
            parts.append(f"確認済み {self.sure} 件（二重確認なし）")
        if self.review_problem:
            parts.append(f"確認待ちにできない画像あり（{self.review_problem}）")
        if self.conflicts:
            parts.append(f"他の人が先に変更した {self.conflicts} 件は上書きなし")
        if self.failed:
            parts.append(f"保存できなかった {self.failed} 件" + (f"（{self.error}）" if self.error else ""))
        if self.parts_problem:
            parts.append(f"可動部は保存不可（{self.parts_problem}。次に記録を保存するときに再送）")
        return "、".join(parts)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _number(value: Any) -> tuple[Optional[float], bool]:
    """The number of a cell (None when empty) and whether it was readable."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, True
    if isinstance(value, bool):
        return None, False
    try:
        n = float(str(value).strip().replace(",", "")) if not isinstance(value, (int, float)) else float(value)
    except ValueError:
        return None, False
    return (n, True) if math.isfinite(n) else (None, False)


_YES = {"あり", "在", "1", "true", "yes", "y", "○", "有", "present"}
_NO = {"なし", "不在", "消失", "0", "false", "no", "n", "×", "無", "absent"}


def _present(value: Any) -> Optional[bool]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return True
    if isinstance(value, bool):
        return value
    t = _text(value).lower()
    return True if t in _YES else False if t in _NO else None


def _time(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        n = float(value)
        if 19000101 <= n <= 21001231 and parse_time(str(int(n))) is not None:
            return parse_time(str(int(n)))  # a date as a number (20261224), not seconds of 1970
        return int(n if n > 1e11 else n * 1000) if math.isfinite(n) else None
    if hasattr(value, "toMSecsSinceEpoch"):
        return int(value.toMSecsSinceEpoch()) if (not hasattr(value, "isValid") or value.isValid()) else None
    if hasattr(value, "timestamp"):
        return int(value.timestamp() * 1000)
    return parse_time(str(value))


def _time_wrong(value: Any) -> str:
    """Why a 撮像日時 can not be read ('' when it can, or nothing is said)."""
    said = _text(value) if isinstance(value, (str, int, float)) else ""
    return f"撮像日時が読み込み不可（{said}）" if said and _time(value) is None else ""


def _get(row: SourceRow, mapping: dict[str, str], key: str) -> Any:
    column = mapping.get(key)
    return row.values.get(column) if column else None


_PART_WHATS = {"angle": "角度", "value": "数値", "pos": "位置"}


def _row_parts(row: SourceRow, mapping: dict[str, str], defs: Sequence[PartDef], problems: list[str],
               warnings: list[str], member: str = "") -> tuple[Optional[tuple[PartValue, ...]], set[str]]:
    """
    What a row says of its thing's parts (None: the row does not say; `parts` not chosen) and the names of the parts it
    speaks of (an empty cell of a part's column: 記録なし). The parts of the record's class (or of `member`, the
    individual whose own plan they are) only (others told).
    """
    column = mapping.get("parts")
    if not column:
        return None, set()
    by_name = {d.name: d for d in defs}
    by_id = {d.id: d for d in defs}
    said: list[PartValue] = []
    if column == PART_COLUMNS:
        columns = part_columns_of(row.values)
        names = list(dict.fromkeys(name for name, _what in columns))
        for name in names:
            cells = {what: row.values.get(c) for (n, what), c in columns.items() if n == name}
            numbers: dict[str, Optional[float]] = {}
            for what in ("angle", "value", "pos"):
                n, ok = _number(cells.get(what))
                if not ok:
                    problems.append(f"{name}の{_PART_WHATS[what]}が数以外")
                numbers[what] = n
            value = PartValue("", name, _text(cells.get("state")), numbers["angle"], numbers["value"], numbers["pos"])
            if value.says():
                said.append(value)
        spoken = set(names)
    else:
        text = _text(_get(row, mapping, "parts"))
        try:
            said = list(values_of(json.loads(text))) if text else []
        except ValueError:
            problems.append("可動部が JSON の配列以外")
            said = []
        spoken = set(by_name)
    out: list[PartValue] = []
    for v in said:
        d = by_id.get(v.part_id) or by_name.get(v.name)
        if d is None:
            warnings.append(f"可動部「{v.name}」は{f'「{member}」の平面図' if member else '種別の分類'}になし（取り込まない）")
            continue
        if v.state and d.states and v.state not in d.states:
            warnings.append(f"{d.name}の状態「{v.state}」は{f'「{member}」の平面図' if member else '分類'}の状態（{'・'.join(d.states)}）になし")
        if v.angle is not None and not d.turns:
            warnings.append(f"{d.name}は回転部品以外（角度は取り込み対象外）")
        angle = None if v.angle is None or not d.turns else (v.angle % 360 + 360) % 360
        pos = v.pos if d.moves else None
        if v.pos is not None and not d.moves:
            warnings.append(f"{d.name}は移動部品以外（位置は取り込まない）")
        if pos is not None and not 0 <= pos <= 100:
            problems.append(f"{d.name}の位置が 0〜100% 以外")
            pos = None
        value = replace(v, part_id=d.id, name=d.name, angle=angle, pos=pos)
        if value.says():
            out.append(value)
    return tuple(out), spoken


def _with_parts(was: tuple[PartValue, ...], said: tuple[PartValue, ...], spoken: set[str], defs: Sequence[PartDef]) -> tuple:
    """A record's parts with what a row says: the parts it speaks of replaced, the others kept as they are."""
    ids = {d.id for d in defs if d.name in spoken}
    kept = tuple(v for v in was if v.name not in spoken and v.part_id not in ids)
    return kept + said


def _individual(taxonomy: Sequence[Any], name: str, kind: str) -> bool:
    """Whether a name names one thing of a kind: an individual's (its class has a `nameLabel`), not a class's name."""
    return bool(name) and name not in path_of(kind) and name != "対象物" and bool(name_label_of(list(taxonomy), path_of(kind)))


def _kind_for(finder, kind: str, name: str) -> tuple[str, Optional[MemberHit]]:
    """A row's 種別: as written, else the class of the known individual its name (or other name) is; and that individual."""
    hit = finder(name) if finder is not None and name else None
    return (kind or (kind_of(hit.path) if hit else "")), hit


def _kind_reader(taxonomy: Sequence[Any], former: FormerNames = NO_NAMES) -> Callable[[SourceRow, dict[str, str]], str]:
    """A row's 種別 as written, typed short written out (護衛艦 → 船舶 > 護衛艦), a class's former name its name now; each looked for once."""
    taxa = list(taxonomy)
    known: dict[str, str] = {}

    def read(row: SourceRow, mapping: dict[str, str]) -> str:
        text = _text(_get(row, mapping, "kind"))
        if text not in known:
            known[text] = settled_kind(text, taxa, former)
        return known[text]

    return read


def _kind_wrong(kind: str, taxonomy: Sequence[Any]) -> str:
    """Why a row's record may not be of its 種別 ('' when it may; 分類の必須化, core/obs/kind_gate.py)."""
    return "種別が空（分類は必須。大分類のみでも可能）" if not kind else kind_problem(kind, list(taxonomy)).split("。")[0]


def query_for(rows: Iterable[SourceRow], mapping: dict[str, str], taxonomy: Sequence[Any] = (), former: FormerNames = NO_NAMES):
    """
    What a shared store is asked before planning (scope.RecordQuery): the
    records of the rows' 観測ID, images and individuals' names (the records
    there already are left out or changed; a name links to its thing).
    """
    ids, images, names = [], [], []
    finder = member_finder(list(taxonomy)) if taxonomy else None
    kind_said = _kind_reader(taxonomy, former)
    for row in rows:
        record_id, image_id = _text(_get(row, mapping, "id")), _text(_get(row, mapping, "image_id"))
        name = _text(_get(row, mapping, "object"))
        kind, hit = _kind_for(finder, kind_said(row, mapping), name)
        if record_id:
            ids.append(record_id)
        if image_id:
            images.append(image_id)
        if _individual(taxonomy, name, kind):
            names += spellings(name, wide=False)
            if hit is not None and hit.name != name:
                names += spellings(hit.name, wide=False)
    return RecordQuery(ids=tuple(dict.fromkeys(ids)), image_ids=tuple(dict.fromkeys(images)), names=tuple(dict.fromkeys(names)))


def records_for(book: Any, rows: Sequence[SourceRow], mapping: dict[str, str], query: Any = None) -> list[Observation]:
    """
    The records of a shared store to plan against, read (in a task): `query_for`'s, and every record of the things of the
    rows' 観測ID (their names and 大分類 are the things': _of_whole_things).
    """
    query = query if query is not None else query_for(rows, mapping, book.kept_taxonomy(), book.former)
    if query.everything():
        book.know_classes()
        return []
    found = {o.id: o for o in book.fetch(query)}
    things = {found[i].object_id for i in query.ids if i in found}
    if things:
        found.update((o.id, o) for o in book.fetch_things(things))
    return list(found.values())


@dataclass
class _Said(import_row.Said):
    """What a row says, read."""
    row: SourceRow = field(default_factory=lambda: SourceRow(0, {}))
    record_id: str = ""
    image_id: str = ""
    lon: Optional[float] = None
    lat: Optional[float] = None
    #: length, heading, width.
    numbers: dict[str, Optional[float]] = field(default_factory=dict)
    present: bool = True
    quantity: Optional[int] = None
    confidence: str = ""
    level: str = ""
    category: str = ""
    name: str = ""
    kind: str = ""
    #: The known individual its name (or other name) is.
    hit: Optional[MemberHit] = None
    activity: str = ""
    note: str = ""
    #: Its parts (None: the row does not say), the names of those it speaks of, and the parts its thing has.
    parts: Optional[tuple[PartValue, ...]] = None
    spoken: set[str] = field(default_factory=set)
    defs: Sequence[PartDef] = ()

    def level_after(self, own: str = "") -> str:
        """The 機密区分 the row gives a record that has `own` (a part it does not say: kept)."""
        level, kinds = classification.split(own)
        level = classification.join(self.level or level, self.category or kinds)
        named = classification.current().named(level)
        return named.value if named is not None else level

    def planned(self, action: str, reason: str = "", record: Optional[Observation] = None, changes: Optional[dict] = None) -> Planned:
        return Planned(self.row.number, action, reason, self.warnings, record, changes or {})


def _read_place(row: SourceRow, mapping: dict[str, str], said: _Said) -> None:
    """The row's point: its columns' when they have one, else its shape's."""
    said.lon, said.lat = row.lon, row.lat
    if not (mapping.get("lon") or mapping.get("lat")):
        return
    lon, lon_ok = _number(_get(row, mapping, "lon"))
    lat, lat_ok = _number(_get(row, mapping, "lat"))
    if not (lon_ok and lat_ok):
        said.problems.append("経度・緯度が数以外")
    elif lon is not None and lat is not None:
        said.lon, said.lat = lon, lat


def _read_numbers(row: SourceRow, mapping: dict[str, str], said: _Said) -> None:
    """長さ・向き・幅 (0 or less is none; the heading within 360°)."""
    for key in ("length", "heading", "width"):
        n, ok = _number(_get(row, mapping, key))
        if not ok:
            said.problems.append(f"{LABELS[key]}が数以外")
        if n is not None:
            n = (n % 360 + 360) % 360 if key == "heading" else n if n > 0 else None
        said.numbers[key] = n


def _read_present(row: SourceRow, mapping: dict[str, str], said: _Said) -> None:
    """有無 and 数量 (2 or more is a group; none for 消失)."""
    present = _present(_get(row, mapping, "present"))
    if present is None:
        said.problems.append(f"有無が読み込み不可（{_text(_get(row, mapping, 'present'))}）")
        present = True
    said.present = present
    quantity = _text(_get(row, mapping, "quantity"))
    try:
        said.quantity = kept_quantity(read_quantity(quantity), present)
    except ValueError:
        said.problems.append(f"数量が 1 以上の整数以外（{quantity}）")


class _Planner:
    """Judges the rows one after another (`plan`): what is there, and what the rows before it make."""

    def __init__(self, mapping: dict[str, str], records: Sequence[Observation], confidences: Sequence[str], taxonomy: Sequence[Any],
                 update_existing: bool, image_times: Optional[dict[str, int]], image_names: Optional[dict[str, str]],
                 former: FormerNames):
        self.mapping, self.taxonomy, self.taxa, self.update_existing = mapping, taxonomy, list(taxonomy), update_existing
        self.now = now_ms()
        self.by_id = {o.id: o for o in records}
        self.alive = living(records)
        self.image_times = dict(image_times or {})
        self.image_names = dict(image_names or {})
        self.levels = [c for c in confidences if c]
        # Only individuals are told apart by name (tsudo 2026-11-18): a name links to a thing of a class with a `nameLabel`.
        self.names = NamedThings()
        for f in flows(records):
            if _individual(taxonomy, f.name, f.kind):
                self.names.add(f.name, f.kind, f.object_id)
        self.finder = member_finder(self.taxa) if taxonomy else None
        # The individuals' own plans (2026-12-23): a row's parts are those of its thing's.
        self.own_plans = MemberPlans(taxonomy)
        self.kind_said = _kind_reader(taxonomy, former)
        #: The things and the records the rows before make.
        self.made = NamedThings()
        self.new: list[Observation] = []

    def judge(self, row: SourceRow) -> Planned:
        said = self._read(row)
        was = self.by_id.get(said.record_id) if said.record_id else None
        if was is not None and not said.kind:
            # Its 種別 is not said (an empty cell): left as it is.
            said.kind = was.kind
        self._look_at_kind(said, was)
        self._read_parts(said, was)
        return self._new(said) if was is None else self._there(said, was)

    def _read(self, row: SourceRow) -> _Said:
        """A row's cells, but for its parts."""
        def text(key: str) -> str:
            return _text(_get(row, self.mapping, key))

        said = _Said(row=row, record_id=text("id"), image_id=text("image_id"), confidence=text("confidence"), level=text("level"),
                     category=text("category"), name=text("object"), note=text("note"))
        _read_place(row, self.mapping, said)
        _read_numbers(row, self.mapping, said)
        _read_present(row, self.mapping, said)
        said.activity = text("activity") if said.present else ""
        if said.confidence and self.levels and said.confidence not in self.levels:
            said.problems.append(f"確度「{said.confidence}」なし（{'・'.join(self.levels)}）")
        unknown = classification.current().unknown(said.level)
        if unknown:
            said.warnings.append(unknown)
        written = self.kind_said(row, self.mapping)
        said.kind, said.hit = _kind_for(self.finder, written, said.name)
        if said.hit and not written:
            said.warnings.append(f"種別は既知の個体「{said.hit.name}」の分類（{said.kind}）")
        if said.hit and said.hit.alias:
            said.warnings.append(f"「{said.name}」は既知の個体「{said.hit.name}」の別名")
        return said

    def _look_at_kind(self, said: _Said, was: Optional[Observation]) -> None:
        """A new record, and one given another 種別, must be of a class; one there of another is told."""
        if was is None or (self.update_existing and self.mapping.get("kind") and said.kind != was.kind):
            wrong = _kind_wrong(said.kind, self.taxonomy)
            if wrong:
                said.problems.append(wrong)
        elif self.taxonomy and self.mapping.get("kind") and said.kind and find(self.taxa, path_of(said.kind)) is None:
            said.warnings.append(f"分類体系にない種別「{said.kind}」")

    def _read_parts(self, said: _Said, was: Optional[Observation]) -> None:
        """Its parts: of the individual it will be, with a plan of its own, else of its class (the row's, else the record's)."""
        kind = said.kind if was is None or self.mapping.get("kind") else was.kind
        name = said.name or (was.object_name if was is not None else "")
        own = plan = None
        if kind:
            own = self.own_plans.find(name, kind, was.member_id if was is not None and name == was.object_name else "")
            plan = own.plan if own is not None else plan_at(self.taxa, path_of(kind))[0] if self.taxonomy else None
        said.defs = plan.recorded() if plan is not None else []
        said.parts, said.spoken = _row_parts(said.row, self.mapping, said.defs, said.problems, said.warnings, own.member if own is not None else "")

    def _there(self, said: _Said, was: Observation) -> Planned:
        """A row of a record there: changed, or left as it is."""
        if said.problems:
            return said.planned(ERROR, said.reason, was)
        if was.deleted_at is not None:
            return said.planned(ERROR, "削除済みの記録", was)
        if not self.update_existing:
            return said.planned(EXISTING, f"観測ID {said.record_id} の記録がある", was)
        wanted = self._wanted(said, was)
        if not wanted:
            return said.planned(SAME, "", was)
        changes = {k: (getattr(was, k), v) for k, v in wanted.items()}
        if "level" in wanted:
            changes["level"] = (classification.label(was.level), classification.label(wanted["level"]))
        if "parts" in wanted:
            changes["parts"] = (values_text(was.parts, said.defs), values_text(replace(was, parts=wanted["parts"]).parts, said.defs))
        return said.planned(UPDATE, "", replace(was, **wanted, updated_at=self.now), changes)

    def _wanted(self, said: _Said, was: Observation) -> dict[str, Any]:
        """The items a row changes of its record: those with a column (機密区分・位置・名前 when the row says them)."""
        chosen = self.mapping.get
        wanted: dict[str, Any] = {k: getattr(said, k) for k in ("kind", "activity", "present") if chosen(k) and getattr(said, k) != getattr(was, k)}
        if "present" in wanted and not said.present:
            wanted["activity"] = ""
        if chosen("confidence") and said.confidence != was.confidence:
            wanted["confidence"] = said.confidence
        level = classification.kept("TBL_OBSERVATION", said.level_after(was.level))
        if (said.level or said.category) and level != classification.kept("TBL_OBSERVATION", was.level):
            wanted["level"] = level
        if chosen("note") and said.note != was.note:
            wanted["note"] = said.note
        wanted.update((k, n) for k, n in said.numbers.items() if chosen(k) and not _same_number(n, getattr(was, k)))
        if chosen("quantity") and said.quantity != kept_quantity(was.quantity, said.present):
            wanted["quantity"] = said.quantity
        if said.lon is not None and said.lat is not None and get_distance([was.lon, was.lat], [said.lon, said.lat]) > 0.01:
            wanted["lon"], wanted["lat"] = said.lon, said.lat
        if said.name and said.name != was.object_name:
            wanted["object_name"] = said.name
        if said.parts is not None:
            parts = _kept_parts(_with_parts(was.parts, said.parts, said.spoken, said.defs), replace(was, **wanted), said.warnings)
            if replace(was, parts=parts).parts != was.parts:
                wanted["parts"] = parts
        return wanted

    def _new(self, said: _Said) -> Planned:
        """A row of no record there: a new one, unless the like is recorded."""
        if said.record_id:
            said.warnings.append(f"観測ID {said.record_id} の記録なし（新規として取り込む）")
        time = _get(said.row, self.mapping, "image_time")
        self._look_at_new(said, time)
        if said.problems:
            return said.planned(ERROR, said.reason)
        image_name, image_time = self._image(said, time)
        twin = self._twin(said)
        if twin is not None:
            return said.planned(DUPLICATE, f"同じ画像・種別・場所に記録あり（{twin.object_name}）", twin)
        object_id, object_name = self._thing(said)
        if any(o.image_id == said.image_id and o.object_id == object_id for rows in (self.alive, self.new) for o in rows):
            return said.planned(DUPLICATE, f"{object_name} はこの画像に記録済み")
        record = Observation(
            id=new_observation_id(), image_id=said.image_id, image_name=image_name, image_time=image_time, object_id=object_id,
            object_name=object_name, kind=said.kind, activity=said.activity, present=said.present, note=said.note, lon=said.lon, lat=said.lat,
            created_at=self.now, updated_at=self.now, deleted_at=None, **said.numbers, confidence=said.confidence, quantity=said.quantity,
            level=said.level_after(),
        )
        if said.parts:
            record = replace(record, parts=_kept_parts(said.parts, record, said.warnings))
        self.new.append(record)
        return said.planned(NEW, "", record)

    @staticmethod
    def _look_at_new(said: _Said, time: Any) -> None:
        """What a new record needs: its image and its place, a time that reads."""
        if not said.image_id:
            said.problems.append("画像 ID が空")
        if said.lon is None or said.lat is None:
            said.problems.append("位置なし（点のレイヤーか経度・緯度の列）")
        elif not (-180 <= said.lon <= 180 and -90 <= said.lat <= 90):
            said.problems.append("位置が経緯度の範囲外")
        wrong = _time_wrong(time)
        if wrong:
            said.problems.append(wrong)

    def _image(self, said: _Said, time: Any) -> tuple[str, Optional[int]]:
        """The name and the time of the row's image: the row's, else what is known of it (the rows before too)."""
        image_time = _time(time)
        if image_time is None:
            image_time = self.image_times.get(said.image_id)
        if image_time is not None:
            self.image_times.setdefault(said.image_id, image_time)
        image_name = _text(_get(said.row, self.mapping, "image_name")) or self.image_names.get(said.image_id) or said.image_id
        self.image_names.setdefault(said.image_id, image_name)
        return image_name, image_time

    def _twin(self, said: _Said) -> Optional[Observation]:
        """The same record already there (or earlier in this file)."""
        return next((o for rows in (self.alive, self.new) for o in rows
                     if o.image_id == said.image_id and o.kind == said.kind and (not said.name or same_writing(o.object_name, said.name))
                     and get_distance([o.lon, o.lat], [said.lon, said.lat]) <= SAME_PLACE_M), None)

    def _thing(self, said: _Said) -> tuple[str, str]:
        """The thing a new record is of, its id and name: one there, one earlier in the file, else a new one."""
        name, kind = said.name, said.kind
        # A class's name, given when none is typed, names no thing.
        default = not name or name in path_of(kind) or name == "対象物"
        known = None
        if _individual(self.taxonomy, name, kind):
            # The thing recorded, or named earlier in the file: as written, written alike, by its other name (別名).
            known = self.names.find(name, kind) or self.made.find(name, kind)
            if known is None and said.hit is not None and said.hit.alias:
                known = self.names.find(said.hit.name, kind) or self.made.find(said.hit.name, kind)
        elif not default:
            # The same name twice in the file: one thing.
            known = self.made.find(name, kind, alike=False)
        if known is not None:
            object_id, object_name = known
            if object_name != name:
                said.warnings.append(f"「{name}」は対象物「{object_name}」とみなす")
            return object_id, object_name
        object_id = new_object_id()
        object_name = name or (path_of(kind)[-1] if path_of(kind) else "対象物")
        if not default:
            self.made.add(object_name, kind, object_id)
        return object_id, object_name


def plan(rows: Iterable[SourceRow], mapping: dict[str, str], records: Sequence[Observation], confidences: Sequence[str] = (),
         taxonomy: Sequence[Any] = (), update_existing: bool = False, image_times: Optional[dict[str, int]] = None,
         image_names: Optional[dict[str, str]] = None, former: FormerNames = NO_NAMES) -> list[Planned]:
    """
    What each row would be (nothing is saved). `records` are the records
    read (deleted ones too); `confidences` the 確度 levels (an unknown one is
    an error); `taxonomy` the classification (a new record without a class of
    it is an error, and so is another 種別 given to a record; an empty 種別
    leaves a record's as it is; a row without a 種別 whose name is a known individual's, or one of its
    other names, is of that individual's class; an other name is told, never
    rewritten); `update_existing`: a row whose 観測ID is a record changes it,
    else it is left; `former`: what the classes were called before.
    """
    planner = _Planner(mapping, records, confidences, taxonomy, update_existing, image_times, image_names, former)
    return _of_whole_things([planner.judge(row) for row in rows], planner.alive, planner.names, taxonomy)


def _of_whole_things(planned: list[Planned], alive: Sequence[Observation], names: NamedThings, taxonomy: Sequence[Any]) -> list[Planned]:
    """
    The changes of a thing's name or 大分類 looked at over the whole thing (core/obs/same_thing.py): a new name is every
    record's (`apply` gives it them), so two rows may not say two, nor one another thing has; a 種別 of another 大分類
    must be said of every record of it.
    """
    by_thing: dict[str, list[Observation]] = {}
    for o in alive:
        by_thing.setdefault(o.object_id, []).append(o)
    changed: dict[str, list[Planned]] = {}
    for p in planned:
        if p.action == UPDATE and ("object_name" in p.changes or "kind" in p.changes):
            changed.setdefault(p.record.object_id, []).append(p)
    for object_id, ps in changed.items():
        said = {p.record.id: p.record for p in ps}
        after = [said.get(o.id, o) for o in by_thing.get(object_id, [])]
        news = list(dict.fromkeys(p.record.object_name for p in ps if "object_name" in p.changes))
        moved = [p for p in ps if "kind" in p.changes and root_of(p.changes["kind"][0]) != root_of(p.record.kind)]
        tops = {root_of(p.record.kind) for p in moved}
        rest = [o for o in after if root_of(o.kind) and root_of(o.kind) not in tops] if len(tops) == 1 else after if tops else []
        for p in ps:
            wrong = ""
            if "object_name" in p.changes:
                taken = names.find(p.record.object_name, p.record.kind) if _individual(taxonomy, p.record.object_name, p.record.kind) else None
                if len(news) > 1:
                    wrong = f"同じ対象物の名前が行によって異なる（{'・'.join(news[:4])}）"
                elif taken is not None and taken[0] != object_id:
                    wrong = f"「{taken[1]}」は他の対象物の名前（同じ対象物の場合は、観測記録ドックで統合）"
                elif len(after) > 1:
                    p.warnings.append(f"名前は対象物の記録 {len(after)} 件すべてに反映")
            if not wrong and p in moved and rest:
                wrong = (f"対象物「{p.record.object_name}」の他の記録は「{'・'.join(dict.fromkeys(root_of(o.kind) for o in rest))}」。"
                         "対象物のすべての記録の種別を変えるか、観測記録ドックで別の対象物に分割")
            if wrong:
                p.action, p.reason, p.changes = ERROR, wrong, {}
    return planned


def _kept_parts(parts: tuple, record: Observation, warnings: list[str]) -> tuple:
    """The parts a record keeps (none on a 消失 record or one of several things: told when the row gave some)."""
    kept = kept_parts(parts, record.present, record.quantity)
    if parts and not kept:
        warnings.append("消失・数量 2 以上の記録には可動部を付与しない")
    return kept


def _same_number(a: Optional[float], b: Optional[float]) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) < 1e-6


def counts(planned: Sequence[Planned]) -> dict[str, int]:
    return import_row.counted(planned, ACTION_LABELS)


def summary(planned: Sequence[Planned]) -> str:
    text = import_row.joined(counts(planned), ACTION_LABELS, "、", " 件")
    warned = sum(1 for p in planned if p.warnings)
    return (text or "0 件") + (f"（注意 {warned} 件）" if warned else "")


def apply(book: Any, planned: Sequence[Planned]) -> ImportOutcome:
    """Saves the new records and the changes of a plan (in one save of the book's store)."""
    rows = [p.record for p in planned if p.written and p.record is not None]
    outcome = ImportOutcome()
    if not rows:
        return outcome
    named = {p.record.object_id: p.record.object_name for p in planned if p.action == UPDATE and "object_name" in p.changes}
    others = _others_named(book, named, {o.id for o in rows}, outcome)
    known = {o.id for o in book.records}
    by = book.observer()
    rows = [replace(o, updated_by=by) if o.id in known else replace(o, recorded_by=by, updated_by=by) for o in rows]
    # 確認の流れ as the form has it: a new record 作業中 (確認待ち once its image's 担当 is 完了, after the import), one
    # 確認待ち or sure changed 作業中 again: the import takes each image's 担当 (assignment_bar.finish_imported), so a
    # sure record put right is on an image of one's 担当 (tsudo 2026-12-05 「担当中の画像の分は回す」).
    reviewed = getattr(book, "_reviewed", None)
    if callable(reviewed):
        rows = reviewed(rows, True, lambda _image_id: True)
    # The name alone of the thing's other records: not reviewed again (as 名前の変更).
    also = {o.id for o in others}
    rows += [replace(o, updated_by=by) for o in others]
    leveled = getattr(book, "_leveled", None)
    if callable(leveled):
        # 機密区分 (2026-12-23): not below their images', open or not.
        rows = leveled(rows, True)
    try:
        book.store.save(rows)
        saved = rows
    except PartsError as error:
        # The records went through, not their 可動部 (sent again at their next save).
        saved = rows
        outcome.parts_problem = str(error)
    except Exception as error:  # noqa: BLE001 (told; the part that went through is kept)
        done = getattr(book.store, "last_saved", set())
        saved = [o for o in rows if o.id in done]
        outcome.conflicts = len(getattr(book.store, "last_conflicts", set()) & {o.id for o in rows if o.id not in also})
        outcome.failed = max(0, sum(1 for o in rows if o.id not in also) - sum(1 for o in saved if o.id not in also) - outcome.conflicts)
        outcome.error = str(error) or type(error).__name__
    with book.lock:
        by_id = {o.id: o for o in saved}
        book.records = [by_id.pop(o.id, o) for o in book.records] + list(by_id.values())
    outcome.renamed = sum(1 for o in saved if o.id in also)
    outcome.not_renamed += len(others) - outcome.renamed
    saved = [o for o in saved if o.id not in also]
    outcome.saved = saved
    outcome.added = sum(1 for o in saved if o.id not in known)
    outcome.updated = len(saved) - outcome.added
    book._say(outcome.text())
    return outcome


def _others_named(book: Any, named: dict[str, str], planned: set[str], outcome: ImportOutcome) -> list[Observation]:
    """The other records of the things a plan renames ({object id: name}), with the new name: read whole first (a shared store)."""
    if not named:
        return []
    if not book.read_whole(named):
        outcome.not_renamed = len([o for o in living(book.records) if o.object_id in named and o.id not in planned])
        return []
    now = now_ms()
    return [replace(o, object_name=named[o.object_id], updated_at=now) for o in living(book.records)
            if o.object_id in named and o.id not in planned and o.object_name != named[o.object_id]]


def submit_imported(book: Any, outcome: ImportOutcome, mine: Callable[[str], bool],
                    areas_for: Optional[Callable[[list], list]] = None, double_check: Any = None) -> None:
    """
    確認の流れ of an import (tsudo 2026-12-05: the dry run is its 点検): on
    each image recorded on, one's records 確認待ち and their 地域 in the
    queue at once, as 「点検して完了」 does (the image's records read first);
    its 担当 is 完了 after (assignment_bar.finish_imported). Nothing without
    the store's reviews. `double_check` (reviews.Reviewing: core/request/groups.DoubleCheck): whose records
    are reviewed, by their recorder's team (None: everyone's).
    """
    if getattr(book, "reviews", None) is None or not outcome.saved:
        return
    images = {o.image_id: o.image_name for o in outcome.saved if o.image_id}
    for image_id, name in images.items():
        try:
            if getattr(book, "scoped", False):
                book.fetch(RecordQuery(image_ids=(image_id,)))
            done = book.submit_work(image_id, name or image_id, mine, "一括取り込み（取り込み前の確認で点検）", areas_for,
                                    double_check=double_check) or []
            outcome.queued += len(done)
            outcome.sure += getattr(done, "sure", 0)
        except Exception as error:  # noqa: BLE001 (told; its records stay 作業中, 完了 again from 「点検して完了」)
            outcome.review_problem = f"{name or image_id}: {getattr(error, 'message', '') or error}"


def read_csv(path: str) -> tuple[list[str], list[SourceRow]]:
    """The columns and rows of a CSV file (UTF-8 with or without BOM, else Shift_JIS; comma, tab or semicolon)."""
    import csv
    import io

    with open(path, "rb") as f:
        data = f.read()
    for encoding in ("utf-8-sig", "cp932"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise errors.Failed("文字コードは読み込み不可（UTF-8 か Shift_JIS で保存）", code="E405")
    head = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(head, delimiters=",\t;")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = "\t" if head.count("\t") > head.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [r for r in reader]
    if not rows:
        return [], []
    columns = []
    for i, c in enumerate(rows[0]):
        name = c.strip() or f"列{i + 1}"
        while name in columns:
            name += "_"
        columns.append(name)
    out = []
    for n, r in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in r):
            continue
        out.append(SourceRow(n, {c: (r[i] if i < len(r) else "") for i, c in enumerate(columns)}))
    return columns, out
