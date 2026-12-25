"""
Observations (観測記録), as the viewer (observations.ts): one record per
thing per image — when, where, what thing (対象物) and what it was doing
(活動), that it went (消失) or was away (不在), or that
it could not be seen there (不可: under cloud, haze, a shadow…; tsudo 2026-11-19).

This module holds the record, the vocabulary (活動・確度・分類) and the
`observationStores` / `observationVocabulary` entries of the settings file.
"""
from __future__ import annotations

import json
import math
import re
import secrets
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Optional

from ..classification import highest_value
from ..listed_image import ListedImage, rings_of
from ..util import is_number, is_record, layer_url, words
from .ai_origin import AiOrigin, origin_of
from .areas import AreaStoreConfig, area_store_of
from .candidates import KindCandidate, candidates_of
from .first_confidence import FirstConfidence, first_confidence_of
from .parts import PartTableConfig, PartValue, part_table_of, values_of
from .size_match import DEFAULT_LENGTH_TOLERANCE
from .taxonomy import DEFAULT_SPEC_FIELDS, SpecField, Taxon, TaxonomyTableConfig, from_kinds, spec_fields_of, taxonomy_of, taxonomy_table_of

if TYPE_CHECKING:
    from .reviews import ReviewConfig


@dataclass
class Observation:
    """One observation of one thing in one image (times in ms since the epoch)."""
    id: str
    #: The image's catalog id, else its file name.
    image_id: str
    image_name: str
    #: When the image was taken, when known.
    image_time: Optional[int]
    #: The thing's id, the same in every image it is recorded in.
    object_id: str
    object_name: str
    #: 種別: the path of its class (`船舶 > 支援船 > 〇〇級`).
    kind: str
    #: 活動.
    activity: str
    #: False for 「消失」.
    present: bool
    note: str
    lon: float
    lat: float
    created_at: int
    updated_at: int
    deleted_at: Optional[int] = None
    #: m, front to rear, when measured by two points.
    length: Optional[float] = None
    #: Degrees from north, clockwise, rear to front, when measured.
    heading: Optional[float] = None
    #: 確度 ('' none).
    confidence: str = ""
    recorded_by: str = ""
    updated_by: str = ""
    #: m, side to side (across the heading), when measured by three or four points.
    width: Optional[float] = None
    #: 「不可」: why the thing could not be seen in this image (雲・霞・影…); '' when it was looked at (継続 or 消失).
    #: A 不可 record is neither: `present` is False, and the thing goes on from its last record that saw it.
    unseen: str = ""
    #: Where the record is in the image file, in its full-resolution pixels from the file's top-left corner (x
    #: right, y down; outside the image: below 0 or past its size), as the image lay on the map when the record
    #: was placed (位置ずらし too: the file's own pixel, so AI training finds it whatever the image's move then;
    #: tsudo 2026-11-19); None when the image was not open (an older record, a move made without the image).
    pixel_x: Optional[float] = None
    pixel_y: Optional[float] = None
    #: The file those pixels are of (a catalog record's image below its folder, else the file's name); '' with none.
    image_file: str = ""
    #: 衛星名: the satellite (or sensor) that took the image, as the image catalog writes it (its 「センサー」: WV03), else
    #: as the file's metadata or name says or as typed for the image (tsudo 2026-11-20: images outside the catalog have
    #: no catalog row to look it up by); '' when not known (an older record, an image that does not say).
    satellite: str = ""
    #: 数量: how many things of its kind the one record stands for (車両 ×30: a group not placed one by one; tsudo
    #: 2026-11-24). None stands for 1 (a record of one thing, an older record); never set below 2, nor on a 消失 or
    #: 不可 record (quantity_of).
    quantity: Optional[int] = None
    #: The AI result it was made from (SOURCE, AI_LAYER, AI_RESULT_ID…, core/obs/ai_origin.py; tsudo 2026-11-27);
    #: None for a record a person made.
    ai: Optional[AiOrigin] = None
    #: 建物 ID: the building of 建物台帳 (TBL_BUILDING's BUILDING_ID, core/buildings.py; 2026-11-29 段階 2) the record is at —
    #: the one its point is inside when it was placed, or one chosen (the aircraft in front of a hangar); '' none (an older
    #: record, a store without it, taken off).
    building_id: str = ""
    #: 分類 ID: the id of its kind's class (core/obs/class_ids.py; tsudo 2026-12-01), kept across a rename or a move of the
    #: class; '' when its kind is not a class (typed freely, none), an older record, a store without it.
    class_id: str = ""
    #: 個体 ID: the known individual (TBL_TAXONOMY_MEMBER's MEMBER_ID) its 対象物の名前 names (its name or one of its other
    #: names), kept when the individual is renamed; '' when it names none.
    member_id: str = ""
    #: 可動部: what was seen of its thing's movable parts (core/obs/parts.py; tsudo 2026-12-01), one each; () none (not
    #: looked at, a class without parts, a store without the table of parts: TBL_OBS_PART).
    parts: tuple[PartValue, ...] = ()
    #: 判読の種別 (READ_KIND; tsudo 2026-12-05, 判読と同定): the kind as read in this image (what its sensor showed), kept
    #: when the thing's kind is narrowed later from another image (同定: `kind` rewritten on all its records). '' for a
    #: record not saved since (then its `kind`: read_kind_of), a store without it.
    read_kind: str = ""
    #: 確認の状態 (REVIEW_STATE; tsudo 2026-12-05, 確認の流れ: core/obs/reviews.py): 作業中・確認待ち・差し戻し・確認済み;
    #: '' kept before the reviews (taken as 確認済み) or a store without them.
    review_state: str = ""
    #: 候補の種別 (KIND_CANDIDATES; tsudo 2026-12-10, core/obs/candidates.py): the classes (or known individuals) it was
    #: read as one of (あさぎり型 か むらさめ型), its `kind` and `read_kind` their common class; kept as read when the thing
    #: is found out later (同定: candidate_state). () none (one kind read, an older record, a store without it).
    candidates: tuple[KindCandidate, ...] = ()
    #: 機密区分 (SECURITY_LEVEL and SECURITY_CATEGORY as one text, core/classification.join; tsudo 2026-12-23, 12-24): its
    #: image's or raised by a person, never below; '' its table's (an older record, a store without it, no `classification`).
    level: str = ""

    def __post_init__(self) -> None:
        if self.ai is not None and not isinstance(self.ai, AiOrigin):
            # As kept in JSON (a draft, a record kept while offline).
            self.ai = origin_of(self.ai)
        if not isinstance(self.candidates, tuple) or not all(isinstance(c, KindCandidate) for c in self.candidates):
            # As kept in JSON (a draft, a record kept while offline: a list of dicts), or a list.
            self.candidates = candidates_of(self.candidates)
        if not isinstance(self.parts, tuple) or not all(isinstance(p, PartValue) for p in self.parts):
            # As kept in JSON (a list of dicts), or a list.
            self.parts = values_of(self.parts)
        if len(self.parts) > 1:
            # In one order whatever the order read (a record read back is the one saved).
            self.parts = tuple(sorted(self.parts, key=lambda p: (p.name, p.part_id)))


def read_kind_of(o: "Observation") -> str:
    """A record's 判読の種別: as read in its image (READ_KIND), its kind for a record without it."""
    return o.read_kind or o.kind


#: A pixel this far from the image's corner is of no image (the longest are some 300,000 pixels): its place could not be
#: read. A Double made in ArcGIS Pro 3.2–3.6 holds up to 999,999.9 (NUMBER(7,1)), and one number past it has the
#: whole record refused (ORA-01438; tsudo 2026-12-24).
NO_PIXEL = 999_999


def sound_pixel(o: Observation) -> Observation:
    """The record, without its pixel when that is of no image (NO_PIXEL): saved without it rather than refused."""
    if all(v is None or abs(v) < NO_PIXEL for v in (o.pixel_x, o.pixel_y)):
        return o
    return replace(o, pixel_x=None, pixel_y=None, image_file="")


#: The record's attributes by role, the names used when the settings do not map them.
#: The form's (FormValues.building) word for a record taken off its building (「外す」); '' is not said.
NO_BUILDING = "-"

DEFAULT_OBSERVATION_FIELDS: dict[str, str] = {
    "id": "OBS_ID",
    "imageId": "IMAGE_ID",
    "imageName": "IMAGE_NAME",
    "imageTime": "IMAGE_TIME",
    "objectId": "OBJECT_ID",
    "objectName": "OBJECT_NAME",
    "kind": "KIND",
    "activity": "ACTIVITY",
    "present": "PRESENT",
    "note": "NOTE",
    "length": "LENGTH_M",
    "heading": "HEADING",
    "width": "WIDTH_M",
    "pixelX": "PIXEL_X",
    "pixelY": "PIXEL_Y",
    "imageFile": "IMAGE_FILE",
    #: 衛星名 (2026-11-20): optional, like PIXEL_X; empty for older records.
    "satellite": "SATELLITE",
    #: 数量 (2026-11-24): optional, like SATELLITE; empty stands for 1 (older records too).
    "quantity": "QUANTITY",
    #: 建物 ID (2026-11-29): optional, like SATELLITE; empty for older records and those at no building.
    "buildingId": "BUILDING_ID",
    #: 分類 ID・個体 ID (2026-12-01): optional, like BUILDING_ID; empty for older records (tools/arcgis/class_ids.py fills them).
    "classId": "CLASS_ID",
    "memberId": "MEMBER_ID",
    #: 判読の種別 (2026-12-05): optional, like CLASS_ID; empty for older records (tools/arcgis/obs_quality_migrate.py fills them).
    "readKind": "READ_KIND",
    "reviewState": "REVIEW_STATE",
    #: 候補の種別 (2026-12-10): optional, like READ_KIND; JSON of the candidates (core/obs/candidates.py), empty for none.
    "candidates": "KIND_CANDIDATES",
    #: 機密区分 (2026-12-23): optional, like READ_KIND; a level's name, empty for the table's.
    "securityLevel": "SECURITY_LEVEL",
    #: Its kinds of information (2026-12-24): optional, their codes or names between commas.
    "securityCategory": "SECURITY_CATEGORY",
    #: 出どころ (2026-11-27): the AI result a record was made from (core/obs/ai_origin.py); empty for a person's record.
    "aiSource": "SOURCE",
    "aiLayer": "AI_LAYER",
    "aiResultId": "AI_RESULT_ID",
    "aiScore": "AI_SCORE",
    "aiModel": "AI_MODEL",
    "aiDetectedAt": "AI_DETECTED_AT",
    "aiContinuation": "AI_CONTINUATION",
    "confidence": "CONFIDENCE",
    "recordedBy": "OBSERVER",
    "updatedBy": "UPDATED_BY",
    "created": "CREATED_AT",
    "updated": "UPDATED_AT",
    "deleted": "DELETED_AT",
    #: 不可の理由 (2026-11-19): empty for a record that looked at the thing; PRESENT is left empty when it is set.
    "unseen": "UNSEEN_REASON",
    #: The OBJECTID of the named area (TBL_NAMED_AREA) holding the record, filled by an attribute rule of the
    #: enterprise geodatabase (2026-11-17). The plugin never writes it (a save leaves the server's value as it is);
    #: it is the key the data analysis joins 観測記録 to 地名のポリゴン by.
    "namedAreaObjectId": "NAMED_AREA_OBJECTID",
}


@dataclass
class ConfidenceLevel:
    """One level of 確度, the surest first."""
    label: str
    color: Optional[str] = None
    note: Optional[str] = None
    #: Its name in English (the 通報's `confidence.en`).
    en: Optional[str] = None
    #: Other values the settings give it (`{"label": "確定", "code": "A"}`: the 通報's `confidence.code`).
    extra: dict[str, str] = field(default_factory=dict)


#: The levels offered when the settings give none.
DEFAULT_CONFIDENCES = [
    ConfidenceLevel("確定", "#15803d", "識別済み", "Confirmed"),
    ConfidenceLevel("推定", "#d97706", "特徴からの推定", "Probable"),
    ConfidenceLevel("不明", "#6b7280", "識別不可", "Unknown"),
]
#: Things farther than this (m) are not offered as the same one.
MATCH_METRES = 2000.0
DEFAULT_ACTIVITIES = ["停泊", "航行", "駐機", "移動", "工事", "集積", "活動なし"]
#: Why a thing (or a part of an image) could not be seen, offered when the settings give none (`unseenReasons`).
DEFAULT_UNSEEN_REASONS = ["雲", "霞", "影", "画像の欠け", "その他"]
#: The reason written when none is given.
UNSEEN = "不可"
#: What a record of a thing not there (`present` False, not 不可) is called, worked out from the thing's records in
#: image-time order each time (flows.away_ids), never kept (PRESENT 0 both): 「消失」 the first one after it was seen
#: (it went: the one time it left), 「不在」 any other (not come yet, or still away after its 消失). tsudo 2026-12-18:
#: 「…前の画像にも今、消失オプションが出る…直感的には消失じゃなくて不在」 (card 「場面で言い分ける」), then 「画像登録の
#: 前後により同じものが2回消失になるけど、これデータガバナンス的にはどうなの？」 (card 「画面と出力で不在に」): an image
#: registered late between them makes its record the 消失 and the later one 不在, without rewriting any record.
GONE, AWAY = "消失", "不在"


#: What may follow the number of a 数量 typed (30 台, ×30): a counter word or the times sign.
_COUNTER = re.compile(r"^(?:[×xX*]\s*)?(\d+)\s*(?:台|隻|機|両|輌|個|基|棟|人|名|本|枚|匹|頭|羽|件|つ|ヶ|箇|か所|カ所)?$")


def read_quantity(text: str) -> Optional[int]:
    """
    A 数量 typed in the form: a whole number of 1 or more (full-width digits,
    a thousands comma, 「30 台」 and 「×30」 are read too). None when empty;
    raises ValueError for anything else (0, 2.5, a word): 消失 says none is
    left, and a group is counted in whole things.
    """
    t = unicodedata.normalize("NFKC", text or "").strip()
    if not t:
        return None
    m = _COUNTER.match(re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", t))
    if not m or int(m.group(1)) < 1:
        raise ValueError(text)
    return int(m.group(1))


def kept_quantity(n: Any, present: bool = True) -> Optional[int]:
    """A 数量 as a record keeps it: 2 or more (a whole number), else None (one thing; 消失・不可 keep none)."""
    if not present or not is_number(n) or isinstance(n, bool):
        return None
    whole = int(round(float(n)))
    return whole if whole >= 2 else None


def quantity_of(o: Any) -> int:
    """How many things a record stands for: its 数量, 1 when none is given; 0 for 消失 and 不可 (none seen)."""
    if not getattr(o, "present", True) or getattr(o, "unseen", ""):
        return 0
    return kept_quantity(getattr(o, "quantity", None)) or 1


def quantity_mark(o: Any) -> str:
    """「×30」 after a record's name when it stands for several things, '' for one."""
    n = quantity_of(o)
    return f"×{n}" if n >= 2 else ""


def unseen_label(reason: str) -> str:
    """What a 不可 record (or area) says: 「不可（雲）」, 「不可」 when no reason is known."""
    reason = (reason or "").strip()
    return f"不可（{reason}）" if reason and reason != UNSEEN else UNSEEN


def state_text(o: "Observation", away: bool = False) -> str:
    """What a record says of its thing: its activity, 「消失」 (「不在」 when `away`: flows.away_ids) or 「不可（雲）」."""
    if o.unseen:
        return unseen_label(o.unseen)
    return o.activity if o.present else absent_word(away)


def absent_word(away: bool) -> str:
    """「不在」 for a thing away (not come yet, or still away), 「消失」 for the record of its going."""
    return AWAY if away else GONE


def default_taxonomy() -> list[Taxon]:
    """The classes offered at first: each branch with its own levels."""
    return [
        Taxon(["船舶"], levels=["大分類", "種別", "級"], name_label="船名", activities=["停泊", "航行", "入港", "出港", "荷役", "活動なし"],
              fields=[SpecField("排水量", "number", "t")]),
        Taxon(["航空機"], levels=["大分類", "種別", "型式"], name_label="機番", activities=["駐機", "移動", "離陸準備", "整備", "活動なし"]),
        Taxon(["車両"], levels=["大分類", "種別", "車種"], activities=["駐車", "移動", "集積", "活動なし"]),
        Taxon(["建物"], levels=["大分類", "用途"], activities=["工事", "使用中", "活動なし"]),
        Taxon(["構造物"], levels=["大分類", "種別"], activities=["工事", "集積", "活動なし"]),
        Taxon(["その他"]),
    ]


def without_activities(taxa: list[Taxon]) -> list[Taxon]:
    """The classes without their own activities (so a list of activities set alone is the one offered everywhere)."""
    return [replace(t, activities=None) for t in taxa]


@dataclass
class ObservationVocabulary:
    """The kinds, activities and levels offered first (`observationVocabulary`)."""
    kinds: list[str] = field(default_factory=lambda: [t.path[0] for t in default_taxonomy()])
    activities: list[str] = field(default_factory=lambda: list(DEFAULT_ACTIVITIES))
    confidences: list[ConfidenceLevel] = field(default_factory=lambda: list(DEFAULT_CONFIDENCES))
    match_radius: float = MATCH_METRES
    #: 長さからの候補 (size_match.py): how far (percent of 全長) a measured length may be (`lengthTolerance`).
    length_tolerance: float = DEFAULT_LENGTH_TOLERANCE
    taxonomy: list[Taxon] = field(default_factory=default_taxonomy)
    spec_fields: list[SpecField] = field(default_factory=lambda: list(DEFAULT_SPEC_FIELDS))
    #: Why a thing could not be seen (「不可」), the first offered first.
    unseen_reasons: list[str] = field(default_factory=lambda: list(DEFAULT_UNSEEN_REASONS))
    #: 確度の初期値 (`defaultConfidence`, first_confidence.py): what a new record's form starts with; 確度なし unless given.
    first_confidence: FirstConfidence = field(default_factory=FirstConfidence)


#: The map's labels of the records (their names, activities…), in points: 12 since tsudo 2026-12-02 (9 before, small).
LABEL_SIZE = 12.0
#: How small and how large `observationMap.labelSize` may be (points).
LABEL_SIZES = (6.0, 36.0)


@dataclass
class ObservationMap:
    """`observationMap`: how the records are drawn on the map while 観測記録 is open (the same for everyone)."""
    #: `labelSize`: the size of the labels (points; the records' names, activities, the areas' names).
    label_size: float = LABEL_SIZE


def observation_map_of(value: Any, problems: list[str]) -> ObservationMap:
    """`observationMap`."""
    if not is_record(value):
        problems.append("observationMap はオブジェクトで指定（例: { \"labelSize\": 14 }）")
        return ObservationMap()
    size = value.get("labelSize", LABEL_SIZE)
    low, high = LABEL_SIZES
    if not is_number(size) or not low <= size <= high:
        problems.append(f"observationMap.labelSize は地図のラベルの大きさ（ポイント）を {low:g}〜{high:g} の数で指定")
        size = LABEL_SIZE
    return ObservationMap(label_size=float(size))


@dataclass
class ObservationStoreConfig:
    """One entry of `observationStores`."""
    label: str
    url: str
    fields: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_OBSERVATION_FIELDS))
    where: Optional[str] = None
    #: False: deleting removes the feature instead of marking it.
    soft_delete: bool = True
    kinds: Optional[list[str]] = None
    activities: Optional[list[str]] = None
    confidences: Optional[list[ConfidenceLevel]] = None
    #: 確度の初期値 of this store (`defaultConfidence`); None: the vocabulary's.
    first_confidence: Optional[FirstConfidence] = None
    areas: Optional[AreaStoreConfig] = None
    taxonomy: Optional[list[Taxon]] = None
    taxonomy_table: Optional[TaxonomyTableConfig] = None
    authcfg: Optional[str] = None
    #: Minutes between quiet reads of others' records (`refreshMinutes`); None: only on another image, after a conflict and 「最新を取得」.
    refresh_minutes: Optional[float] = None
    #: The table of the records' parts (可動部, `parts`: TBL_OBS_PART, one row a part); None: parts are not kept.
    parts: Optional[PartTableConfig] = None
    #: 確認の流れ (`reviews`: TBL_OBS_REVIEW, core/obs/reviews.py); None: records are not reviewed.
    reviews: Optional["ReviewConfig"] = None
    #: `rerunRulesOnAreaChange` (tsudo 2026-12-08): a shared area saved in MIKAGE with its shape, 有効 or 用途 changed,
    #: the records in it are updated as they are, so that the geodatabase's attribute rules run on them again
    #: (core/area_rules.py).
    rerun_rules: bool = False


_COLOR = re.compile(r"^(#[0-9a-f]{3,8}|[a-z]+|(rgb|hsl)a?\([\d\s.,%]+\))$", re.IGNORECASE)
_FEATURE_LAYER = re.compile(r"/FeatureServer/\d+/?$", re.IGNORECASE)
_NAME = re.compile(r"^[\w.]+$", re.ASCII)


def confidences_of(value: Any, problems: list[str], at: str) -> Optional[list[ConfidenceLevel]]:
    """
    The levels of 確度 (`["確定", …]` or `[{label, color, note, en, …}, …]`:
    other keys with a text or number are kept as `extra`); None when none can be used.
    """
    if not isinstance(value, list):
        problems.append(f"{at} は配列で指定")
        return None
    out: list[ConfidenceLevel] = []
    for i, v in enumerate(value):
        item = {"label": v} if isinstance(v, str) else v if is_record(v) else None
        label = item["label"].strip() if item and isinstance(item.get("label"), str) else ""
        if not label:
            problems.append(f"{at}[{i}] は文字列か {{ label }} で指定")
            continue
        if any(c.label == label for c in out):
            problems.append(f"{at}[{i}] の「{label}」は重複")
            continue
        raw = item.get("color")
        color = raw.strip() if isinstance(raw, str) and _COLOR.match(raw.strip()) else None
        if "color" in item and not color:
            problems.append(f"{at}[{i}] の color は CSS の色で指定")
        note, en = item.get("note"), item.get("en")
        if "en" in item and en is not None and not isinstance(en, str):
            problems.append(f"{at}[{i}] の en（英語の名前）は文字列で指定")
        extra = {}
        for k, x in item.items():
            if k in ("label", "color", "note", "en"):
                continue
            if isinstance(x, str) or (is_number(x) and not isinstance(x, bool)):
                extra[str(k)] = x.strip() if isinstance(x, str) else (str(int(x)) if float(x).is_integer() else str(x))
            elif x is not None:
                problems.append(f"{at}[{i}] の {k} は文字列か数で指定")
        out.append(ConfidenceLevel(label, color, note.strip() if isinstance(note, str) and note.strip() else None,
                                   en.strip() if isinstance(en, str) and en.strip() else None, extra))
    return out or None


def observation_store_of(value: Any, problems: list[str], index: int) -> Optional[ObservationStoreConfig]:
    """One `observationStores` entry; None (the reason in `problems`) when it cannot be used."""
    at = f"observationStores[{index}]"
    if not is_record(value):
        problems.append(f"{at} はオブジェクトで指定")
        return None
    url = value.get("url")
    if not isinstance(url, str) or not _FEATURE_LAYER.search(url.split("?", 1)[0]):
        problems.append(f"{at} の url は編集可能 …/FeatureServer/0 のようなポイントレイヤーの URL で指定")
        return None
    kinds = words(value.get("kinds"))
    if "taxonomy" in value:
        classes = taxonomy_of(value["taxonomy"], problems, f"{at}.taxonomy")
    else:
        classes = from_kinds(kinds) if kinds else None
    table = taxonomy_table_of(value["taxonomyTable"], problems, f"{at}.taxonomyTable") if "taxonomyTable" in value else None
    parts = part_table_of(value["parts"], problems, f"{at}.parts") if value.get("parts") is not None else None
    if parts is not None and parts.url == layer_url(url):
        problems.append(f"{at}.parts は観測記録とは別のレイヤーで指定")
        parts = None
    reviews = None
    if value.get("reviews") is not None:
        from .reviews import review_table_of

        reviews = review_table_of(value["reviews"], problems, f"{at}.reviews")
        if reviews is not None and reviews.url == layer_url(url):
            problems.append(f"{at}.reviews は観測記録とは別のテーブルで指定")
            reviews = None
    levels = confidences_of(value["confidences"], problems, f"{at}.confidences") if "confidences" in value else None
    first = first_confidence_of(value["defaultConfidence"], problems, f"{at}.defaultConfidence") if "defaultConfidence" in value else None
    areas = area_store_of(value["areas"], problems, f"{at}.areas") if "areas" in value else None
    mapped = dict(DEFAULT_OBSERVATION_FIELDS)
    fields = value.get("fields")
    if is_record(fields):
        for key, v in fields.items():
            if key not in DEFAULT_OBSERVATION_FIELDS:
                problems.append(f"{at} の fields.{key} は使用不可の役割")
            elif isinstance(v, str) and _NAME.match(v):
                mapped[key] = v
            else:
                problems.append(f"{at} の fields.{key} は属性名で指定")
    label, where = value.get("label"), value.get("where")
    activities = words(value.get("activities"))
    refresh = value.get("refreshMinutes")
    if refresh is not None and not (is_number(refresh) and 0.5 <= refresh <= 1440):
        problems.append(f"{at} の refreshMinutes は 0.5〜1440 の数で指定")
        refresh = None
    rerun = value.get("rerunRulesOnAreaChange", False)
    if not isinstance(rerun, bool):
        problems.append(f"{at} の rerunRulesOnAreaChange は true か false で指定")
        rerun = False
    return ObservationStoreConfig(
        label=label if isinstance(label, str) and label else f"観測の保存先 {index + 1}",
        url=layer_url(url),
        fields=mapped,
        where=where.strip() if isinstance(where, str) and where.strip() else None,
        soft_delete=value.get("softDelete") is not False,
        kinds=kinds or None,
        activities=activities or None,
        confidences=levels,
        first_confidence=first,
        areas=areas,
        taxonomy=classes or None,
        taxonomy_table=table,
        refresh_minutes=float(refresh) if refresh is not None else None,
        parts=parts,
        reviews=reviews,
        rerun_rules=rerun,
    )


def vocabulary_of(value: Any, problems: list[str]) -> ObservationVocabulary:
    """`observationVocabulary`."""
    if not is_record(value):
        problems.append("observationVocabulary はオブジェクトで指定")
        return ObservationVocabulary()
    kinds = words(value.get("kinds"))
    if "taxonomy" in value:
        taxonomy = taxonomy_of(value["taxonomy"], problems, "observationVocabulary.taxonomy")
    else:
        taxonomy = from_kinds(kinds) if kinds else None
    base = ObservationVocabulary()
    activities = words(value.get("activities"))
    if activities and not taxonomy:
        # Activities set without a classification: they are offered for every class, not the defaults' own.
        base.taxonomy = without_activities(base.taxonomy)
    spec_fields = spec_fields_of(value["specFields"], problems, "observationVocabulary.specFields") if "specFields" in value else None
    confidences = confidences_of(value["confidences"], problems, "observationVocabulary.confidences") if "confidences" in value else None
    first = first_confidence_of(value["defaultConfidence"], problems, "observationVocabulary.defaultConfidence") \
        if "defaultConfidence" in value else None
    return ObservationVocabulary(
        kinds=list(dict.fromkeys(t.path[0] for t in taxonomy)) if taxonomy else kinds if kinds else base.kinds,
        activities=activities if activities else base.activities,
        taxonomy=taxonomy if taxonomy else base.taxonomy,
        spec_fields=spec_fields if spec_fields is not None else base.spec_fields,
        confidences=confidences if confidences is not None else base.confidences,
        match_radius=_match_radius_of(value.get("matchRadius"), "matchRadius" in value, problems),
        length_tolerance=_length_tolerance_of(value.get("lengthTolerance"), "lengthTolerance" in value, problems),
        unseen_reasons=_unseen_reasons_of(value["unseenReasons"], problems) if "unseenReasons" in value else base.unseen_reasons,
        first_confidence=first if first is not None else base.first_confidence,
    )


def _unseen_reasons_of(value: Any, problems: list[str]) -> list[str]:
    reasons = [r[:40] for r in words(value) or []]
    if not reasons:
        problems.append("observationVocabulary.unseenReasons は不可の理由（雲・霞など）の文字列の配列で指定")
        return list(DEFAULT_UNSEEN_REASONS)
    return list(dict.fromkeys(reasons))


def _match_radius_of(value: Any, given: bool, problems: list[str]) -> float:
    if not given:
        return MATCH_METRES
    if is_number(value) and value > 0:
        return value
    problems.append("observationVocabulary.matchRadius は正の数（m）で指定")
    return MATCH_METRES


def _length_tolerance_of(value: Any, given: bool, problems: list[str]) -> float:
    if not given:
        return DEFAULT_LENGTH_TOLERANCE
    if is_number(value) and 0 < value <= 100:
        return float(value)
    problems.append("observationVocabulary.lengthTolerance は 0 より大きく 100 以下の数（%）で指定")
    return DEFAULT_LENGTH_TOLERANCE


def new_observation_id() -> str:
    """A new record id."""
    return str(uuid.uuid4())


#: Letters of a thing id (Crockford's base 32: no I, L, O, U, so none is read as another).
_ID_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
#: Letters after `OBJ-`: 10 of 32 = 50 bits. With 8 hex digits (32 bits) two of 100,000 things were
#: likely to share an id, and 10 pairs of 300,000 (2026-11-19, 200 people); with 50 bits, a pair is
#: unlikely before tens of millions.
_ID_LENGTH = 10


def new_object_id() -> str:
    """A new thing id: short, to be read and typed (`OBJ-K3F9Q2TX7M`). Ids made before (8 hex digits) stay as they are."""
    n = secrets.randbits(5 * _ID_LENGTH)
    return "OBJ-" + "".join(_ID_LETTERS[(n >> (5 * i)) & 31] for i in range(_ID_LENGTH))


def recorded_images(records: list[Observation]) -> list[ListedImage]:
    """The images the records name, newest first: for picking one of them again."""
    by_id: dict[str, ListedImage] = {}
    for o in records:
        if o.deleted_at is not None:
            continue
        known = by_id.get(o.image_id)
        if known is None:
            by_id[o.image_id] = ListedImage(o.image_id, o.image_name or o.image_id, o.image_time, None, satellite=o.satellite, level=o.level)
        else:
            if known.time is None and o.image_time is not None:
                known.time = o.image_time
            if not known.satellite and o.satellite:
                known.satellite = o.satellite
            known.level = highest_value([known.level, o.level])
    return sorted(by_id.values(), key=lambda i: (-(i.time if i.time is not None else -math.inf), i.id))


def parse_listed_images(text: Optional[str]) -> list[ListedImage]:
    """Listed images read back (bad entries left out, one per id)."""
    try:
        value = json.loads(text if text is not None else "[]")
    except ValueError:
        return []
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    out: list[ListedImage] = []
    for v in value:
        if not is_record(v):
            continue
        id_, name, t, box = v.get("id"), v.get("name"), v.get("time"), v.get("box")
        if not isinstance(id_, str) or not id_.strip() or id_ in seen:
            continue
        seen.add(id_)
        ok_box = list(box) if isinstance(box, list) and len(box) == 4 and all(is_number(n) for n in box) else None
        satellite = v.get("satellite")
        scenes, level = v.get("scenes"), v.get("level")
        out.append(ListedImage(id_, name if isinstance(name, str) and name.strip() else id_, t if is_number(t) else None, ok_box,
                               rings_of(v.get("rings")), satellite.strip() if isinstance(satellite, str) else "",
                               [x for x in scenes if isinstance(x, str) and x.strip()] if isinstance(scenes, list) else [],
                               level=level.strip() if isinstance(level, str) else ""))
    return out


