"""
外部判読の取り込み (tsudo 2026-12-03: 「観測結果について、外部からの情報を取り込みたい…手動ではなく、裏から流し込む」
「CSVで受け取るのが多いので、そこのパース処理や、分類との紐付けはこちらで用意するので、規定形式で流し込めるAPIを」;
design https://claude.ai/artifact/9fjHsYjKNDpnpieMQkCnf5): the records of another reading system, in the file of
resources/schemas/observation-import.schema.json, written to an observation store without QGIS or the plugin's
screens (core/obs/import_job.py: the command import_observations.py and the function import_observations).

1. `parse_text` / `read_file` / `parse_value`: the JSON checked against the schema, `defaults` in each record.
2. `plan`: what each record becomes against the classification and the records read (nothing is written):
   - its 記録ID (OBS_ID) is made of `system` and `id` (uuid5), so the same file sent again gives the same records.
     A record there is overwritten with what is sent (更新; 変更なし when nothing differs; tsudo 「仮にきたことを
     考えて、上書きの方針で」), unless a person changed it in MIKAGE (its 更新者 is not its 記録者: 人が変更) or it was
     deleted (削除済み).
   - its thing (OBJECT_ID), the first that holds: `objectId`; one made of `system` and `thing` (the same external
     thing is always the same thing); the latest thing of the known individual its `name` is, of the same 大分類, written
     another way too (as 観測記録の一括取り込み; its name is then that thing's);
     else a new one. A record there keeps its thing unless `objectId` or `thing` says another.
   - its class: `kind` (a path of the classification) or `classId` (分類 ID); one in neither is an error (no free kinds).
     分類 ID and 個体 ID as the plugin saves them (core/obs/class_ids.py).
   - SOURCE 「外部判読」, AI_LAYER the system, AI_RESULT_ID its id (ai_origin.EXTERNAL_READING); 記録者 and 更新者名
     `recordedBy`, else the system; the building its point is in (建物台帳, not demolished) when the store keeps it.
3. `apply`: the new records and the changes saved in one save of the store (200 a request); what did not go through is
   told on each record (someone changed it meanwhile: 人が変更; the server refused it, or the save stopped: エラー).

Not taken (the first version): parts (可動部), 不可 records, checked areas, corrections and cancels of another kind.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Optional, Sequence

from .. import classification
from ..json_schema import validate
from ..time_text import parse_time
from .ai_origin import EXTERNAL_READING, AiOrigin
from .class_ids import ClassIndex, MemberIds
from .flows import flows
from .geo import get_distance
from .model import Observation, kept_quantity, new_object_id
from .same_thing import NamedThings, root_of, spellings
from .scope import RecordQuery
from .taxonomy import Taxon, find, kind_of, member_finder, name_label_of, path_of

#: The schema file (in the plugin and the repository).
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "resources",
                           "schemas", "observation-import.schema.json")
FORMAT = "mikage-observations"
RESULT_FORMAT = "mikage-observations-result"
RESULT_SUFFIX = ".result.json"
#: Records in one file at most (the schema's maxItems).
MOST_RECORDS = 10_000
#: The name space of the ids made of the system's ids (never changed: the records sent again would be new ones).
_NAMESPACE = uuid.UUID("08380a09-af32-430a-bc36-6240931ff5b0")
#: Letters of a thing id (as model.new_object_id: Crockford's base 32).
_ID_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
#: Within this many metres, a point is the one there.
SAME_POINT_M = 0.01

# What a record becomes (the result's words, and its codes for programs).
NEW, UPDATE, SAME, CHANGED, DELETED, ERROR = "新規", "更新", "変更なし", "人が変更", "削除済み", "エラー"
ACTIONS = (NEW, UPDATE, SAME, CHANGED, DELETED, ERROR)
CODES = {NEW: "new", UPDATE: "updated", SAME: "unchanged", CHANGED: "changedByPerson", DELETED: "deleted", ERROR: "error"}

#: The keys of a record `defaults` may give (the schema's).
DEFAULT_KEYS = ("present", "activity", "confidence", "quantity", "length", "width", "heading", "note", "recordedBy", "image")
#: What a key is called in a problem.
KEY_LABELS = {
    "id": "id", "time": "観測日時（time）", "lon": "経度（lon）", "lat": "緯度（lat）", "kind": "種別（kind）",
    "classId": "分類 ID（classId）", "name": "対象物の名前（name）", "thing": "対象物の ID（thing）", "objectId": "対象物 ID（objectId）",
    "present": "在不在（present）", "activity": "活動（activity）", "confidence": "確度（confidence）", "quantity": "数量（quantity）",
    "length": "長さ（length）", "width": "幅（width）", "heading": "向き（heading）", "note": "備考（note）",
    "recordedBy": "記録者（recordedBy）", "image": "画像（image）",
}
_TYPE_WORDS = {"string": "文字", "number": "数", "integer": "整数", "null": "null", "array": "配列", "object": "オブジェクト",
               "boolean": "true か false"}
#: The fields a resent record is compared by (変更なし: none differs).
_COMPARED = ("image_id", "image_name", "image_time", "object_id", "object_name", "kind", "read_kind", "class_id", "member_id", "activity",
             "present", "note", "length", "heading", "width", "confidence", "recorded_by", "satellite", "quantity", "ai",
             "building_id")


def schema() -> dict:
    """The file's JSON Schema."""
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        return json.load(f)


# ---- ids -----------------------------------------------------------------------------------------


def record_id_of(system: str, external_id: str) -> str:
    """The 記録ID (OBS_ID) of a system's record: the same for the same system and id, whenever sent."""
    return str(uuid.uuid5(_NAMESPACE, f"record\x1f{system}\x1f{external_id}"))


def thing_id_of(system: str, thing: str) -> str:
    """The 対象物 ID (OBJECT_ID) of a system's thing (`OBJ-` and 10 letters, as the plugin's own: model.new_object_id)."""
    digest = hashlib.sha256(f"thing\x1f{system}\x1f{thing}".encode("utf-8")).digest()
    n = int.from_bytes(digest[:8], "big") >> 14
    return "OBJ-" + "".join(_ID_LETTERS[(n >> (5 * i)) & 31] for i in range(10))


# ---- reading -------------------------------------------------------------------------------------


@dataclass
class ImportFile:
    """A file read: its system, its records (`defaults` in), why it cannot be used at all, each record's schema errors (by index)."""
    name: str = ""
    system: str = ""
    records: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    record_problems: dict[int, list[str]] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return not self.problems


def _friendly(message: str) -> tuple[Optional[int], str]:
    """A schema error as (the record's index, words without the schema's terms); None: not a record's."""
    m = re.match(r"^\$\.records\[(\d+)\](?:\.(\w+))?(?:\.(\w+))?: (.*)$", message)
    if not m:
        top = re.match(r"^\$(?:\.(\w+))?(?:\.(\w+))?: (.*)$", message)
        if top:
            key, sub, text = top.group(1), top.group(2), top.group(3)
            if text.startswith("定義になし "):
                name = text[len("定義になし "):]
                return None, f"defaults に書き込み不可のキー「{name}」" if key == "defaults" else f"知らないキー「{name}」"
            if not key and text.startswith("型が "):
                return None, "全体が { \"system\": …, \"records\": [ … ] } の形のオブジェクト以外"
            if not key and text.startswith("必須の "):
                name = text[len("必須の "):-len(" なし")]
                return None, {"system": "system（システムの名前）なし", "records": "records（記録の配列）なし"}.get(name, f"{name} なし")
            if key == "records" and "要素が" in text:
                return None, "records: " + text.replace("要素が", "記録が").replace("個", "件")
            if key == "system":
                return None, "system: " + ("空か前後に空白" if text.startswith("形式（") or text.endswith("文字未満") else
                                           "文字以外" if text.startswith("型が ") else text)
            if key in ("format", "version"):
                return None, f"{key}: {'mikage-observations' if key == 'format' else '1'} 以外"
            if key == "defaults":
                where = KEY_LABELS.get(sub or "", sub or "")
                return None, f"defaults の {where}: {_words(sub, text)}"
        return None, message[2:].lstrip(".: ") if message.startswith("$") else message
    index, key, sub, text = int(m.group(1)), m.group(2), m.group(3), m.group(4)
    if not key:
        if text.startswith("anyOf"):
            return index, "種別なし（kind か classId）"
        if text.startswith("必須の "):
            name = text[len("必須の "):-len(" なし")]
            return index, f"{KEY_LABELS.get(name, name)}なし"
        if text.startswith("定義になし "):
            return index, f"知らないキー「{text[len('定義になし '):]}」"
        if text.startswith("型が "):
            return index, "記録がオブジェクト以外"
        return index, text
    where = KEY_LABELS.get(key, key)
    if key == "image" and sub:
        where = {"id": "画像 ID（image.id）", "name": "画像名（image.name）", "satellite": "衛星名（image.satellite）"}.get(sub, f"image.{sub}")
    return index, f"{where}: {_words(sub or key, text)}"


def _words(key: Optional[str], text: str) -> str:
    """A schema error's words."""
    typed = re.match(r"^型が (.+) 以外$", text)
    if typed:
        types = [t for t in typed.group(1).split("・") if t != "null"] or ["null"]
        return "・".join(_TYPE_WORDS.get(t, t) for t in types) + "以外"
    if text.startswith("形式（") and key == "time":
        return "日時の形（2026-12-03T09:12:00+09:00 のように時差まで）以外"
    if text.startswith("形式（") and key in ("id", "classId", "system"):
        return "空か前後に空白"
    if text.startswith("形式（") or text.endswith("文字未満"):
        return "空"
    if text.startswith("anyOf"):
        return "形が違う（{ \"id\": …, \"name\": …, \"satellite\": … } か null）" if key == "image" else "形が違う"
    if text.startswith("必須の "):
        return f"{text[len('必須の '):-len(' なし')]} なし"
    if text.startswith("定義になし "):
        return f"知らないキー「{text[len('定義になし '):]}」"
    return text


def parse_value(value: Any, name: str = "") -> ImportFile:
    """A file's value (as json.load gives it) as records."""
    out = ImportFile(name=name)
    for e in validate(value, schema()):
        index, words = _friendly(e)
        if index is None:
            if words not in out.problems:
                out.problems.append(words)
        elif words not in out.record_problems.setdefault(index, []):
            out.record_problems[index].append(words)
    if not isinstance(value, dict) or not isinstance(value.get("records"), list) or not isinstance(value.get("system"), str):
        out.problems = out.problems or ["records（記録の配列）か system なし"]
        return out
    if out.problems:
        return out
    out.system = value["system"]
    defaults = value.get("defaults") or {}
    for record in value["records"]:
        if isinstance(record, dict):
            record = {**{k: v for k, v in defaults.items() if k in DEFAULT_KEYS}, **record}
        out.records.append(record)
    return out


def parse_text(text: str, name: str = "") -> ImportFile:
    """A file's text as records."""
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        return ImportFile(name=name, problems=[f"JSON として読み込み不可（{error.lineno} 行 {error.colno} 文字目: {error.msg}）"])
    return parse_value(value, name)


def read_file(path: str) -> ImportFile:
    """A file (UTF-8, with a BOM too) as records."""
    name = os.path.basename(path)
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except UnicodeDecodeError:
        return ImportFile(name=name, problems=["UTF-8 で読み込み不可（文字コードを UTF-8 にして保存）"])
    except OSError as error:
        return ImportFile(name=name, problems=[f"ファイルの読み込みに失敗: {error.strerror or error}"])
    return parse_text(text, name)


# ---- what is read before planning ----------------------------------------------------------------


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _image(record: dict) -> dict:
    image = record.get("image")
    return image if isinstance(image, dict) else {}


def record_query(data: ImportFile) -> RecordQuery:
    """The records there may be of the file's (by their 記録ID; the deleted too)."""
    ids = [record_id_of(data.system, _text(r.get("id"))) for i, r in enumerate(data.records)
           if i not in data.record_problems and _text(r.get("id"))]
    return RecordQuery(ids=tuple(dict.fromkeys(ids)))


def individual(taxa: Sequence[Taxon], name: str, kind: str) -> bool:
    """Whether a name names one thing of a kind: an individual's (its class says what its names are called), not a class's."""
    return bool(name) and name not in path_of(kind) and name != "対象物" and bool(name_label_of(list(taxa), path_of(kind)))


def thing_query(data: ImportFile, taxa: Sequence[Taxon]) -> Optional[RecordQuery]:
    """
    The records of the things the file's records go on (their `objectId`, `thing`) and of the known individuals their
    names are (for a record without either); None when there are none.
    """
    finder = member_finder(list(taxa)) if taxa else None
    index = ClassIndex(taxa)
    things, names = [], []
    for i, r in enumerate(data.records):
        if i in data.record_problems:
            continue
        if _text(r.get("objectId")):
            things.append(_text(r.get("objectId")))
        elif _text(r.get("thing")):
            things.append(thing_id_of(data.system, _text(r.get("thing"))))
        else:
            name = _text(r.get("name"))
            kind = _text(r.get("kind")) or index.by_id.get(_text(r.get("classId")), "")
            if individual(taxa, name, kind_of(path_of(kind))):
                names += spellings(name, wide=False)
                hit = finder(name) if finder is not None else None
                if hit is not None and hit.name != name:
                    names += spellings(hit.name, wide=False)
    if not things and not names:
        return None
    return RecordQuery(object_ids=tuple(dict.fromkeys(things)), names=tuple(dict.fromkeys(names)), living=True)


def points_of(data: ImportFile) -> list[tuple[float, float]]:
    """The points of the file's records (each once), for the buildings they are in."""
    out = []
    for i, r in enumerate(data.records):
        if i not in data.record_problems and _number(r.get("lon")) is not None and _number(r.get("lat")) is not None:
            out.append((float(r["lon"]), float(r["lat"])))
    return list(dict.fromkeys(out))


def image_ids(data: ImportFile) -> list[str]:
    """The ids of the images the file's records are of."""
    return list(dict.fromkeys(i for i in (_text(_image(r).get("id")) for r in data.records if isinstance(r, dict)) if i))


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ---- planning ------------------------------------------------------------------------------------


@dataclass
class Outcome:
    """What one record of the file became (or would become)."""
    #: Its place in `records` (from 0).
    index: int
    #: Its id in the system.
    id: str
    action: str
    reason: str = ""
    warnings: list[str] = field(default_factory=list)
    #: The record written (新規・更新), else the one there.
    record: Optional[Observation] = None
    #: The fields a 更新 changes.
    changed: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        r = self.record
        return {
            "index": self.index + 1, "id": self.id, "result": CODES[self.action], "label": self.action,
            "obsId": r.id if r is not None else "", "objectId": r.object_id if r is not None else "",
            "objectName": r.object_name if r is not None else "", "reason": self.reason, "warnings": list(self.warnings),
            **({"changed": list(self.changed)} if self.changed else {}),
        }


@dataclass
class Classes:
    """The classification a file is planned against: its classes (with ids), and the ids written."""
    taxa: list[Taxon] = field(default_factory=list)
    #: The known individuals' ids (MemberIds), for MEMBER_ID.
    members: Optional[MemberIds] = None
    #: Whether records are saved with 分類 ID and 個体 ID (the store's classification keeps them: class_ids_kept).
    keeps_ids: bool = False
    #: The levels of 確度 ('' none: any word).
    confidences: list[str] = field(default_factory=list)


def _same_person(a: str, b: str) -> bool:
    return (a or "").strip().upper() == (b or "").strip().upper()


def changed_by_person(was: Observation) -> bool:
    """
    Whether a record of the file's was changed in MIKAGE since it was imported: its 更新者名 is not its 記録者 (a save in
    the plugin writes the person's name there; a store without 更新者名 cannot say: never), or it is no 外部判読 record.
    """
    if was.ai is not None and was.ai.source != EXTERNAL_READING:
        return True
    return bool((was.updated_by or "").strip()) and not _same_person(was.updated_by, was.recorded_by)


def _same_value(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            return a is None and b is None
        return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(a)))
    return (a or None) == (b or None) if isinstance(a, str) or isinstance(b, str) else a == b


def _changes(was: Observation, now: Observation) -> list[str]:
    out = [k for k in _COMPARED if not _same_value(getattr(was, k), getattr(now, k))]
    if get_distance([was.lon, was.lat], [now.lon, now.lat]) > SAME_POINT_M:
        out.append("point")
    return out


def plan(data: ImportFile, records: Sequence[Observation], classes: Classes, now: int,
         buildings: Optional[dict[tuple[float, float], str]] = None,
         kept: Callable[[Observation], Observation] = lambda o: o,
         levels: Optional[Mapping[str, str]] = None) -> list[Outcome]:
    """
    What each record of the file would be (see the module's text). `records`: those read (record_query's and
    thing_query's, the deleted too); `buildings`: the building each point is in, by (lon, lat) (None: not kept or not read:
    a record there keeps its own); `kept`: a record as the store keeps it (as_kept: the values of columns it lacks left out);
    `levels`: the images' 機密区分 by id (core/catalog image_levels): a record's is never below them nor the table's (a
    change of them alone writes nothing).
    """
    system = data.system
    taxa = classes.taxa
    index = ClassIndex(taxa)
    finder = member_finder(list(taxa)) if taxa else None
    by_id = {o.id: o for o in records}
    things: dict[str, Observation] = {}
    for o in sorted((o for o in records if o.deleted_at is None), key=lambda o: (o.image_time or o.created_at, o.updated_at)):
        things[o.object_id] = o
    # The known individuals' latest things (flows: the most recently seen first).
    latest = NamedThings()
    for f in flows(records):
        latest.add(f.name, f.kind, f.object_id)
    seen: dict[str, int] = {}
    made = NamedThings()
    out: list[Outcome] = []
    for i, r in enumerate(data.records):
        external = _text(r.get("id")) if isinstance(r, dict) else ""
        if i in data.record_problems:
            out.append(Outcome(i, external, ERROR, "、".join(data.record_problems[i])))
            continue
        if external in seen:
            out.append(Outcome(i, external, ERROR, f"同じ id が {seen[external] + 1} 件目にもある"))
            continue
        seen[external] = i
        problems: list[str] = []
        warnings: list[str] = []

        # The class.
        kind_text, class_text = _text(r.get("kind")), _text(r.get("classId"))
        kind = ""
        if kind_text:
            t = find(taxa, path_of(kind_text)) if taxa else None
            if t is None:
                problems.append(f"分類体系にない種別「{kind_text}」" if taxa else "分類体系なし（保存先の分類の表か observationVocabulary）")
            else:
                kind = kind_of(t.path)
        if class_text:
            by_class = index.by_id.get(class_text, "")
            if not by_class:
                problems.append(f"分類体系にない分類 ID「{class_text}」")
            elif kind and by_class != kind:
                problems.append(f"種別「{kind}」と分類 ID「{class_text}」（{by_class}）が別の分類")
            else:
                kind = by_class
        time = parse_time(_text(r.get("time")))
        if time is None:
            problems.append(f"観測日時（time）が読み込み不可（{_text(r.get('time'))}）")
        confidence = _text(r.get("confidence"))
        if confidence and classes.confidences and confidence not in classes.confidences:
            problems.append(f"確度「{confidence}」なし（{'・'.join(classes.confidences)}）")
        if problems:
            out.append(Outcome(i, external, ERROR, "、".join(problems)))
            continue

        record_id = record_id_of(system, external)
        was = by_id.get(record_id)
        if was is not None and was.deleted_at is not None:
            out.append(Outcome(i, external, DELETED, "MIKAGE で削除された記録（上書きしない）", record=was))
            continue
        if was is not None and changed_by_person(was):
            who = was.updated_by or "ほかの人"
            out.append(Outcome(i, external, CHANGED, f"{who} が MIKAGE で直した記録（上書きしない）", record=was))
            continue

        # The thing.
        name = _text(r.get("name"))
        object_id = _text(r.get("objectId"))
        if object_id:
            if object_id not in things:
                warnings.append(f"対象物 ID「{object_id}」の記録はまだない")
        elif _text(r.get("thing")):
            object_id = thing_id_of(system, _text(r.get("thing")))
        elif was is not None:
            object_id = was.object_id
        elif individual(taxa, name, kind):
            # By its name or one of its other names (the individual's own name: one thing for both in a file).
            hit = finder(name) if finder is not None else None
            own = hit.name if hit is not None else name
            known = latest.find(name, kind) or latest.find(own, kind) or made.find(own, kind)
            if known is None:
                known = (new_object_id(), own)
                made.add(own, kind, known[0])
            elif known[1] not in (name, own):
                warnings.append(f"「{name}」は対象物「{known[1]}」とみなす")
                name = known[1]
            object_id = known[0]
        else:
            object_id = new_object_id()
        there = things.get(object_id)
        if there is not None and root_of(there.kind) not in ("", root_of(kind)) and (was is None or root_of(was.kind) != root_of(kind)):
            warnings.append(f"対象物「{there.object_name}」のほかの記録は「{root_of(there.kind)}」")
        if name:
            object_name = name
        elif object_id in things:
            object_name = things[object_id].object_name
        elif was is not None:
            object_name = was.object_name
        else:
            object_name = path_of(kind)[-1] if path_of(kind) else "対象物"

        present = r.get("present") is not False
        image = _image(r)
        image_id = _text(image.get("id"))
        recorded_by = _text(r.get("recordedBy")) or system
        heading = _number(r.get("heading"))
        values = dict(
            image_id=image_id, image_name=(_text(image.get("name")) or image_id) if image_id else "", image_time=time,
            object_id=object_id, object_name=object_name, kind=kind, read_kind=kind, activity=_text(r.get("activity")) if present else "",
            present=present, note=_text(r.get("note")), lon=float(r["lon"]), lat=float(r["lat"]), length=_number(r.get("length")),
            heading=None if heading is None else heading % 360, width=_number(r.get("width")), confidence=confidence,
            recorded_by=recorded_by, updated_by=recorded_by, satellite=_text(image.get("satellite")) if image_id else "",
            quantity=kept_quantity(r.get("quantity"), present), ai=AiOrigin(EXTERNAL_READING, layer=system, result_id=external),
            class_id=index.class_id(kind) if classes.keeps_ids else "",
            member_id=classes.members.find(object_name, kind) if classes.keeps_ids and classes.members is not None else "",
            level=classification.kept("TBL_OBSERVATION", was.level if was is not None else "", (levels or {}).get(image_id, "")),
        )
        at = (values["lon"], values["lat"])
        if buildings is not None:
            values["building_id"] = buildings.get(at, "")
        if was is None:
            record = Observation(id=record_id, created_at=now, updated_at=now, deleted_at=None, **values)
            out.append(Outcome(i, external, NEW, "", warnings, kept(record)))
            continue
        record = kept(replace(was, **values, updated_at=now))
        changed = _changes(kept(was), record)
        if not changed:
            out.append(Outcome(i, external, SAME, "", warnings, was))
        else:
            out.append(Outcome(i, external, UPDATE, "", warnings, record, changed))
    return out


# ---- saving --------------------------------------------------------------------------------------


@dataclass
class Saved:
    """What a save did: whether it stopped part way (the server could not be reached: the rest is sent again with the file)."""
    stopped: bool = False
    error: str = ""


def apply(store: Any, outcomes: Sequence[Outcome]) -> Saved:
    """
    Saves the new records and the changes (one save of the store); each record that did not go through is told on its
    outcome: someone changed it since it was read (人が変更), or the server refused it or could not be reached (エラー).
    """
    rows = [o.record for o in outcomes if o.action in (NEW, UPDATE) and o.record is not None]
    if not rows:
        return Saved()
    reviews = getattr(store, "reviews", None)
    if reviews is not None:
        # 確認の流れ (tsudo 2026-12-05): what a system sends waits for a person's review (system × image).
        from .reviews import WAITING

        rows = [replace(r, review_state=WAITING) for r in rows]
        by_id = {r.id: r for r in rows}
        for o in outcomes:
            if o.record is not None and o.record.id in by_id:
                o.record = by_id[o.record.id]
    expect = getattr(store, "expect_new", None)
    if expect is not None:
        expect([o.record.id for o in outcomes if o.action == NEW and o.record is not None])
    try:
        store.save(rows)
        if reviews is not None:
            _queue_external(reviews, rows)
        return Saved()
    except Exception as error:  # noqa: BLE001 (told on each record; the part that went through is kept)
        done = set(getattr(store, "last_saved", set()))
        conflicts = set(getattr(store, "last_conflicts", set()))
        code = getattr(error, "code", "")
        # E305: the server refused some (each told); E301: someone else's change; else the save stopped (sent again).
        stopped = code not in ("E305", "E301")
        text = str(error) or type(error).__name__
        for o in outcomes:
            if o.action not in (NEW, UPDATE) or o.record is None or o.record.id in done:
                continue
            if o.record.id in conflicts:
                o.action, o.reason = CHANGED, "取り込みの間にほかの人が変更（上書きしない）"
            else:
                o.action = ERROR
                o.reason = f"保存不可（{text}）" + ("。同じファイルをもう一度送ると残りだけ入る" if stopped else "")
        if reviews is not None:
            _queue_external(reviews, [r for r in rows if r.id in done])
        return Saved(stopped, text)


def _queue_external(reviews: Any, rows: Sequence[Observation]) -> None:
    """
    Records a system sent, put in the review queue: one review per system ×
    image (× day, the records without an image), joined while it waits.
    Best done: the records are saved whatever happens here.
    """
    from .flows import now_ms
    from .reviews import WAITING, new_review
    from datetime import datetime, timezone

    groups: dict[tuple[str, str], list[Observation]] = {}
    for r in rows:
        system = (r.ai.layer if r.ai else "") or r.recorded_by or "外部"
        when = r.image_time or r.created_at or 0
        key = r.image_id or "day:" + datetime.fromtimestamp(when / 1000, timezone.utc).strftime("%Y-%m-%d")
        groups.setdefault((system, key), []).append(r)
    if not groups:
        return
    now = now_ms()
    try:
        for (system, key), items in groups.items():
            first = items[0]
            area_id = f"system:{system}" + ("" if first.image_id else f":{key[4:]}")
            area_name = f"外部判読 {system}" + ("" if first.image_id else f"・{key[4:]}")
            open_rows = [r for r in (reviews.of_image(first.image_id) if first.image_id else reviews.find(
                f"{reviews.config.fields['areaId']} = '{area_id.replace(chr(39), chr(39) * 2)}'"))
                if r.area_id == area_id and r.state == WAITING]
            ids = [r.id for r in items]
            if open_rows:
                r = open_rows[0]
                review = replace(r, record_ids=tuple(dict.fromkeys([*r.record_ids, *ids])))
            else:
                review = new_review(image_id=first.image_id, image_name=first.image_name, area_id=area_id, area_name=area_name,
                                    subjects=(system,), submitted_at=now, record_ids=tuple(ids))
            reviews.save([review])
    except Exception:  # noqa: BLE001
        return


# ---- the result ----------------------------------------------------------------------------------


@dataclass
class ImportResult:
    """What an import of one file did (or would do: `dry_run`)."""
    file: str = ""
    system: str = ""
    store: str = ""
    dry_run: bool = False
    #: Why the file was not imported at all (its shape, the store not read).
    problems: list[str] = field(default_factory=list)
    #: Said of the whole run (the buildings not read…).
    notes: list[str] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)
    #: The save (or the reads before it) stopped as the server could not be reached: sending the file again does the rest.
    stopped: bool = False
    #: When it was done (ISO 8601, the PC's time with its offset).
    time: str = ""

    def counts(self) -> dict[str, int]:
        out = {a: 0 for a in ACTIONS}
        for o in self.outcomes:
            out[o.action] += 1
        return out

    @property
    def errors(self) -> int:
        return self.counts()[ERROR]

    @property
    def ok(self) -> bool:
        """Every record in (or there already, or left as a person changed or deleted it)."""
        return not self.problems and not self.stopped and not self.errors

    def text(self) -> str:
        """One line: 「新規 3・更新 1・変更なし 2・エラー 1（3 件目 A-3: …）」."""
        if self.problems:
            return "取り込み不可: " + "、".join(self.problems)
        counts = self.counts()
        said = "・".join(f"{a} {n}" for a, n in counts.items() if n) or "記録なし"
        first = next((o for o in self.outcomes if o.action == ERROR), None)
        if first is not None:
            said += f"（{first.index + 1} 件目 {first.id}: {first.reason}）"
        return ("試行: " if self.dry_run else "") + said

    def as_json(self) -> dict:
        counts = self.counts()
        return {
            "format": RESULT_FORMAT, "version": 1, "file": self.file, "system": self.system, "store": self.store,
            "dryRun": self.dry_run, "time": self.time, "ok": self.ok, "stopped": self.stopped,
            "counts": {CODES[a]: n for a, n in counts.items()}, "problems": list(self.problems), "notes": list(self.notes),
            "records": [o.as_json() for o in self.outcomes],
        }
