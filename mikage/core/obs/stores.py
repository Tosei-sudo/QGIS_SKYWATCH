"""
Where observations, checked areas, the classification and its photos are
kept, as the viewer (observations.ts, observation-areas.ts, taxonomy.ts,
taxon-photos.ts): an Esri feature service shared by everyone using it, or
the local GeoPackage (the viewer's 「このブラウザ」) with the same attribute
names.

The Esri stores ask through an EsriClient (its transport injected), so the
tests use a fake server; in QGIS they run inside a QgsTask.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Iterable, Optional, Protocol, Sequence

from .. import classification
from ..esri import DELETE_BATCH, ConflictError, EsriClient, EsriError, TooManyError, fit_value, numbers_sent, point_geometry, quote, ring_geometry
from ..edit_stamp import tracked_fields
from ..gpkg import AREAS, OBSERVATIONS, PHOTOS, TAXONOMY, GeoPackage, datetime_ms, datetime_text, encode_point, encode_polygon
from ..together import read_together
from ..util import is_number, js_string, ms_of
from .ai_origin import AREA_ROLES, RECORD_ROLES, origin_values, read_origin
from .candidates import candidates_json, candidates_of
from .areas import AreaStoreConfig, ObsArea, used
from .class_ids import MARK_ROLES, ClassMark, MarkQuery
from .flows import now_ms, time_key
from .former_names import NO_NAMES, FormerNames
from .model import Observation, ObservationStoreConfig, kept_quantity, sound_pixel
from .parts import PartTableConfig, PartValue, plan_json, plan_of, value_of, values_json, values_of
from .scope import RecordQuery, envelope, kind_condition, mark_wheres, merged, time_condition
from .size_match import LENGTH_SPEC, spec_number
from .taxonomy import (
    ALIAS_FIELD, FIELDS_ROW, SEPARATOR, Member, fields_json, SpecField, Taxon, TaxonomyTableConfig, kind_of, members_of, new_member_id, normalize,
    path_of, with_ids,
    segment_name, spec_fields_of, specs_of, split_list, taxa_from_json,
)

if TYPE_CHECKING:
    from .data_changes import DataChanges
    from .reviews import ReviewConfig

#: The label of the local stores (the viewer's 「このブラウザ」).
LOCAL_LABEL = "ローカル"


class ObservationStore(Protocol):
    label: str

    def load(self) -> list[Observation]:
        """Every record (deleted ones too)."""
        ...

    def save(self, records: list[Observation]) -> None:
        """Adds or replaces records."""
        ...

    def remove(self, records: list[Observation], now: Optional[int] = None) -> list[Observation]:
        """Deletes records: marks them (returns them marked), or removes them where the store says so."""
        ...


class AreaStore(Protocol):
    label: str

    def load(self) -> list[ObsArea]: ...

    def save(self, areas: list[ObsArea]) -> None: ...

    def remove(self, areas: list[ObsArea], now: Optional[int] = None) -> list[ObsArea]: ...


class TaxonomyStore(Protocol):
    label: str
    #: Whether what known individuals say of themselves (別名・諸元・参考写真・備考) is kept (else their names only).
    keeps_members: bool

    def load(self) -> Optional[list[Taxon]]:
        """The classification kept, or None when none is kept yet (the configured one applies)."""
        ...

    def save(self, taxa: list[Taxon]) -> None: ...

    def load_fields(self) -> Optional[list[SpecField]]:
        """The specification fields kept, or None when none are kept yet."""
        ...

    def save_fields(self, fields: list[SpecField]) -> None: ...


def present_value(o: Observation) -> Optional[int]:
    """PRESENT as kept: 在 1・消失 0, empty for a 不可 record (neither)."""
    return None if o.unseen else 1 if o.present else 0


def unseen_supported(store: Any) -> bool:
    """
    Whether a store keeps 「不可」 (its layer has the 不可の理由 attribute):
    the local ones do; an Esri one once its layer has been read (no question
    is asked here), else not.
    """
    can = getattr(store, "keeps_unseen", None)
    return bool(can()) if callable(can) else False


def satellite_supported(store: Any) -> bool:
    """
    Whether a store keeps 衛星名 (its layer has SATELLITE, 2026-11-20): the
    local ones do; an Esri one once its layer has been read with it (no
    question is asked here), else not.
    """
    can = getattr(store, "keeps_satellite", None)
    return bool(can()) if callable(can) else False


def level_supported(store: Any) -> bool:
    """Whether a store keeps the records' 機密区分 (SECURITY_LEVEL, 2026-12-23): as satellite_supported."""
    can = getattr(store, "keeps_level", None)
    return bool(can()) if callable(can) else False


def category_supported(store: Any) -> bool:
    """Whether a store keeps the kinds of information of the records' 機密区分 (SECURITY_CATEGORY, 2026-12-24): as satellite_supported."""
    can = getattr(store, "keeps_category", None)
    return bool(can()) if callable(can) else False


def _level_cells(level: str, name: str, category: str) -> dict[str, Any]:
    """A record's 機密区分 in its two columns."""
    return dict(zip((name, category), classification.cells(level)))


def _level_kept(rows: list, fields: dict[str, str], types: Any) -> list:
    """The records or areas as a layer of `types` keeps their 機密区分: without what it has no column for."""
    if fields["securityLevel"] not in types:
        return [replace(r, level="") if r.level else r for r in rows]
    if fields["securityCategory"] not in types:
        return [replace(r, level=classification.split(r.level)[0]) if classification.split(r.level)[1] else r for r in rows]
    return rows


def quantity_supported(store: Any) -> bool:
    """
    Whether a store keeps 数量 (its layer has QUANTITY, 2026-11-24): the
    local ones do; an Esri one once its layer has been read with it (no
    question is asked here), else not.
    """
    can = getattr(store, "keeps_quantity", None)
    return bool(can()) if callable(can) else False


def parts_supported(store: Any) -> bool:
    """Whether a store keeps the records' 可動部: a local one does; an Esri one when its table of parts (TBL_OBS_PART) is set."""
    can = getattr(store, "keeps_parts", None) if store is not None else None
    return bool(can()) if callable(can) else False


def building_supported(store: Any) -> bool:
    """Whether a store keeps 建物 ID (BUILDING_ID): a local one does; an Esri one when its layer has the attribute."""
    if store is None:
        return False
    can = getattr(store, "keeps_building", None)
    return bool(can()) if callable(can) else False


def candidates_supported(store: Any) -> bool:
    """Whether a store keeps 候補の種別 (KIND_CANDIDATES, 2026-12-10): a local one does; an Esri one once its layer was read with it."""
    can = getattr(store, "keeps_candidates", None) if store is not None else None
    return bool(can()) if callable(can) else False


def _quantity_of(v: Any) -> Optional[int]:
    """QUANTITY as read: 2 or more, else None (empty, 1, or not a number: one thing)."""
    return kept_quantity(_number_of(v))


def ai_missing(store: Any, ask: bool = False) -> list[str]:
    """
    The AI columns (SOURCE, AI_LAYER…, 2026-11-27) a store's layer lacks: an
    AI result is not recorded there (the import says which to add). [] for
    the local ones; an Esri layer as read, else [] (`ask`: its fields are
    asked first, as a save would; [] when they cannot be, the save says why).
    """
    can = getattr(store, "missing_ai", None)
    return list(can(ask)) if callable(can) else []


def _missing_of(layer: "_EsriLayer", fields: dict[str, str], roles: dict, ask: bool) -> list[str]:
    types = layer.known_types()
    if types is None and ask:
        try:
            types, _oid = layer.ready()
        except Exception:  # noqa: BLE001 (the save that follows says why)
            types = None
    return [] if types is None else [fields[r] for r in roles if fields[r] not in types]


def _local_origin(row: dict[str, Any], roles: dict) -> Any:
    return read_origin(row.get, {}, roles, lambda v: "" if v is None else str(v), _number_of, datetime_ms)


def _local_origin_values(ai: Any, roles: dict) -> dict[str, Any]:
    values = origin_values(ai, {}, roles)
    if values.get("AI_DETECTED_AT") is not None:
        values["AI_DETECTED_AT"] = datetime_text(values["AI_DETECTED_AT"])
    return values


def _mark_of(o: Observation) -> ClassMark:
    return ClassMark(o.id, o.kind, o.class_id, o.object_name, o.member_id, o.read_kind, candidates_json(o.candidates), o.object_id, o.deleted_at is not None,
                     o.activity, o.image_id, time_key(o))


def _marked(items: list, now: Optional[int]) -> list:
    now = now_ms() if now is None else now
    return [replace(x, deleted_at=now, updated_at=now) for x in items]


# ---------------------------------------------------------------------------
# Local (the GeoPackage in the user profile)


class LocalObservationStore:
    """Observations in the local GeoPackage (`observations`)."""

    label = LOCAL_LABEL

    def __init__(self, gpkg: GeoPackage):
        self.gpkg = gpkg

    def load(self) -> list[Observation]:
        out = []
        for r in self.gpkg.rows(OBSERVATIONS):
            g = r.get("geom")
            if not isinstance(g, tuple) or not r.get("OBS_ID") or not r.get("OBJECT_ID"):
                continue
            created = datetime_ms(r.get("CREATED_AT")) or 0
            unseen = (r.get("UNSEEN_REASON") or "").strip()
            out.append(Observation(
                id=r["OBS_ID"], image_id=r.get("IMAGE_ID") or "", image_name=r.get("IMAGE_NAME") or "",
                image_time=datetime_ms(r.get("IMAGE_TIME")), object_id=r["OBJECT_ID"], object_name=r.get("OBJECT_NAME") or "",
                kind=r.get("KIND") or "", activity=r.get("ACTIVITY") or "", present=not unseen and r.get("PRESENT") != 0,
                unseen=unseen, note=r.get("NOTE") or "",
                lon=g[0], lat=g[1], created_at=created, updated_at=datetime_ms(r.get("UPDATED_AT")) or created,
                deleted_at=datetime_ms(r.get("DELETED_AT")), length=r.get("LENGTH_M"), heading=r.get("HEADING"), width=r.get("WIDTH_M"),
                confidence=r.get("CONFIDENCE") or "", recorded_by=r.get("OBSERVER") or "", updated_by=r.get("UPDATED_BY") or "",
                pixel_x=r.get("PIXEL_X"), pixel_y=r.get("PIXEL_Y"), image_file=r.get("IMAGE_FILE") or "",
                satellite=r.get("SATELLITE") or "", quantity=_quantity_of(r.get("QUANTITY")) if not unseen and r.get("PRESENT") != 0 else None,
                ai=_local_origin(r, RECORD_ROLES), building_id=r.get("BUILDING_ID") or "",
                class_id=r.get("CLASS_ID") or "", member_id=r.get("MEMBER_ID") or "", parts=values_of(r.get("PARTS") or ""),
                read_kind=r.get("READ_KIND") or "", review_state=r.get("REVIEW_STATE") or "",
                candidates=candidates_of(r.get("KIND_CANDIDATES") or ""), level=classification.join(r.get("SECURITY_LEVEL"), r.get("SECURITY_CATEGORY")),
            ))
        return out

    def save(self, records: list[Observation]) -> None:
        self.gpkg.upsert(OBSERVATIONS, [{
            "OBS_ID": o.id, "OBJECT_ID": o.object_id, "OBJECT_NAME": o.object_name, "IMAGE_ID": o.image_id,
            "IMAGE_NAME": o.image_name, "IMAGE_TIME": datetime_text(o.image_time), "KIND": o.kind, "ACTIVITY": o.activity,
            "PRESENT": present_value(o), "UNSEEN_REASON": o.unseen or None, "CONFIDENCE": o.confidence, "LENGTH_M": o.length, "HEADING": o.heading, "WIDTH_M": o.width,
            "PIXEL_X": o.pixel_x, "PIXEL_Y": o.pixel_y, "IMAGE_FILE": o.image_file or None, "SATELLITE": o.satellite or None,
            "QUANTITY": o.quantity, "BUILDING_ID": o.building_id or None, "CLASS_ID": o.class_id or None, "MEMBER_ID": o.member_id or None,
            "READ_KIND": o.read_kind or None, "REVIEW_STATE": o.review_state or None,
            "KIND_CANDIDATES": candidates_json(o.candidates) or None, **_level_cells(o.level, "SECURITY_LEVEL", "SECURITY_CATEGORY"),
            "PARTS": values_json(o.parts) if o.parts else None, "NOTE": o.note, "OBSERVER": o.recorded_by, "UPDATED_BY": o.updated_by, "CREATED_AT": datetime_text(o.created_at),
            "UPDATED_AT": datetime_text(o.updated_at), "DELETED_AT": datetime_text(o.deleted_at), "geom": encode_point(o.lon, o.lat),
            **_local_origin_values(o.ai, RECORD_ROLES),
        } for o in records])

    def remove(self, records: list[Observation], now: Optional[int] = None) -> list[Observation]:
        marked = _marked(records, now)
        self.save(marked)
        return marked

    def keeps_unseen(self) -> bool:
        return True

    def keeps_satellite(self) -> bool:
        return True

    def keeps_quantity(self) -> bool:
        return True

    def keeps_level(self) -> bool:
        return True

    def keeps_category(self) -> bool:
        return True

    def keeps_building(self) -> bool:
        return True

    def keeps_class_ids(self) -> bool:
        return True

    def keeps_candidates(self) -> bool:
        return True

    def keeps_parts(self) -> bool:
        return True

    def missing_ai(self, ask: bool = False) -> list[str]:
        return []

    def class_marks(self, kinds: Sequence[str] = (), ids: Sequence[str] = ()) -> list[ClassMark]:
        """Every record's kind, 分類 ID, 対象物の名前 and 個体 ID (those of some classes: `kinds`, or with some ids)."""
        query = RecordQuery(kinds=tuple(kinds))
        wanted = set(ids)
        return [_mark_of(o) for o in self.load() if (not kinds or query.matches(o) or (o.class_id and o.class_id in wanted))]

    def marks(self, query: MarkQuery) -> list[ClassMark]:
        """The marks of the records a merge of classes is about."""
        return [m for m in map(_mark_of, self.load()) if query.matches(m)]

    def marks_kept(self) -> set[str]:
        """What `relabel` sets here (ClassMark's names)."""
        return set(MARK_ROLES)

    def relabel(self, changes: dict[str, dict[str, str]]) -> set[str]:
        """Sets some records' kind, 分類 ID and 個体 ID ({record id: {kind, class_id, member_id}}, those given), nothing else
        (not their 修正日時: tidying the classification's names); the ids done."""
        names = {"kind": "KIND", "class_id": "CLASS_ID", "member_id": "MEMBER_ID", "read_kind": "READ_KIND", "candidates": "KIND_CANDIDATES",
                 "review_state": "REVIEW_STATE", "object_name": "OBJECT_NAME", "object_id": "OBJECT_ID", "activity": "ACTIVITY"}
        self.gpkg.upsert(OBSERVATIONS, [{"OBS_ID": rid, **{names[k]: v if k in ("kind", "object_name", "object_id", "activity") else v or None for k, v in c.items()}}
                                        for rid, c in changes.items()])
        return set(changes)

    def set_review_states(self, states: dict[str, str]) -> set[str]:
        """Sets some records' 確認の状態 ({record id: state}) and nothing else (not 更新者名・修正日時); the ids done."""
        self.gpkg.upsert(OBSERVATIONS, [{"OBS_ID": rid, "REVIEW_STATE": s or None} for rid, s in states.items()])
        return set(states)

    def clear(self, deleted_only: bool = False) -> int:
        """Removes the records for good (only the deleted ones when asked); how many."""
        return self.gpkg.delete(OBSERVATIONS, '"DELETED_AT" IS NOT NULL' if deleted_only else "1")

    def find(self, query: RecordQuery) -> list[Observation]:
        """The records of a query (read from the file on this computer, so every record may be read)."""
        return [o for o in self.load() if query.matches(o)]


class LocalAreaStore:
    """不可範囲 and 誤検出 in the local GeoPackage (`checked_areas`), one set per observation store."""

    label = LOCAL_LABEL

    def __init__(self, gpkg: GeoPackage, of: str):
        self.gpkg = gpkg
        self.of = of

    def load(self) -> list[ObsArea]:
        out = []
        for r in self.gpkg.rows(AREAS, '"STORE" = ?', [self.of]):
            g = r.get("geom")
            if not isinstance(g, list) or not g or len(g[0]) < 4 or not r.get("AREA_ID"):
                continue
            created = datetime_ms(r.get("CREATED_AT")) or 0
            out.append(ObsArea(
                id=r["AREA_ID"], image_id=r.get("IMAGE_ID") or "", image_name=r.get("IMAGE_NAME") or "",
                image_time=datetime_ms(r.get("IMAGE_TIME")), ring=g[0], note=r.get("NOTE") or "",
                created_at=created, updated_at=datetime_ms(r.get("UPDATED_AT")) or created,
                deleted_at=datetime_ms(r.get("DELETED_AT")), recorded_by=r.get("OBSERVER") or "",
                unseen=(r.get("UNSEEN_REASON") or "").strip(), satellite=r.get("SATELLITE") or "", ai=_local_origin(r, AREA_ROLES),
                level=classification.join(r.get("SECURITY_LEVEL"), r.get("SECURITY_CATEGORY")),
            ))
        return [a for a in out if used(a)]

    def save(self, areas: list[ObsArea]) -> None:
        self.gpkg.upsert(AREAS, [{
            "AREA_ID": a.id, "IMAGE_ID": a.image_id, "IMAGE_NAME": a.image_name, "IMAGE_TIME": datetime_text(a.image_time),
            "NOTE": a.note, "OBSERVER": a.recorded_by, "CREATED_AT": datetime_text(a.created_at),
            "UPDATED_AT": datetime_text(a.updated_at), "DELETED_AT": datetime_text(a.deleted_at), "STORE": self.of,
            "UNSEEN_REASON": a.unseen or None, "SATELLITE": a.satellite or None, **_level_cells(a.level, "SECURITY_LEVEL", "SECURITY_CATEGORY"),
            "geom": encode_polygon([a.ring]),
            **_local_origin_values(a.ai, AREA_ROLES),
        } for a in areas])

    def remove(self, areas: list[ObsArea], now: Optional[int] = None) -> list[ObsArea]:
        marked = _marked(areas, now)
        self.save(marked)
        return marked

    def keeps_unseen(self) -> bool:
        return True

    def keeps_satellite(self) -> bool:
        return True

    def missing_ai(self, ask: bool = False) -> list[str]:
        return []

    def clear(self, deleted_only: bool = False) -> int:
        """Removes this store's areas for good (only the deleted ones when asked); how many."""
        return self.gpkg.delete(AREAS, '"STORE" = ?' + (' AND "DELETED_AT" IS NOT NULL' if deleted_only else ""), [self.of])

    def find(self, image_ids: Sequence[str] = (), start: Optional[float] = None, end: Optional[float] = None) -> list[ObsArea]:
        """The areas of some images, or of a period (area_in)."""
        return [a for a in self.load() if area_in(a, image_ids, start, end)]


def area_in(a: ObsArea, image_ids: Sequence[str] = (), start: Optional[float] = None, end: Optional[float] = None) -> bool:
    """Whether an area is of one of the images (none given: any) and in the period (its image's time, else when made)."""
    if image_ids and a.image_id not in image_ids:
        return False
    t = a.image_time if a.image_time is not None else a.created_at
    return (start is None or (t is not None and t >= start)) and (end is None or (t is not None and t <= end))


def _row_key(store: str, path: str) -> str:
    return f"{store}\u0000{path}"


class LocalTaxonomyStore:
    """A classification in the local GeoPackage (`taxonomy`), one per observation store."""

    label = LOCAL_LABEL
    keeps_members = True
    #: 分類 ID kept (CLASS_ID; a file made before gets the column when opened).
    keeps_class_ids = True
    #: Kept on this computer only (not with a shared store's records).
    shared = False

    def __init__(self, gpkg: GeoPackage, name: str):
        self.gpkg = gpkg
        self.name = name

    def _rows(self) -> list[dict[str, Any]]:
        return self.gpkg.rows(TAXONOMY, '"STORE" = ?', [self.name])

    def load(self) -> Optional[list[Taxon]]:
        rows = [r for r in self._rows() if r.get("PATH") and r["PATH"] != FIELDS_ROW]
        if not rows:
            return None
        rows.sort(key=lambda r: (r.get("SORT_ORDER") if is_number(r.get("SORT_ORDER")) else 1e12))
        return with_ids(normalize(_taxon_of_row(r, DEFAULT_LOCAL_FIELDS) for r in rows if path_of(r["PATH"])))

    def save(self, taxa: list[Taxon]) -> None:
        taxa = normalize(taxa)
        keep = {_row_key(self.name, kind_of(t.path)) for t in taxa} | {_row_key(self.name, FIELDS_ROW)}
        for r in self._rows():
            if r["ROW_KEY"] not in keep:
                self.gpkg.delete(TAXONOMY, '"ROW_KEY" = ?', [r["ROW_KEY"]])
        self.gpkg.upsert(TAXONOMY, [{"ROW_KEY": _row_key(self.name, kind_of(t.path)), "STORE": self.name, **_row_of_taxon(t, i, DEFAULT_LOCAL_FIELDS)} for i, t in enumerate(taxa)])

    def load_fields(self) -> Optional[list[SpecField]]:
        row = next((r for r in self._rows() if r.get("PATH") == FIELDS_ROW), None)
        return _json_of(row.get("SPECS") if row else None, lambda v: spec_fields_of(v, []))

    def save_fields(self, fields: list[SpecField]) -> None:
        self.gpkg.upsert(TAXONOMY, [{"ROW_KEY": _row_key(self.name, FIELDS_ROW), "STORE": self.name, "PATH": FIELDS_ROW,
                                     "SPECS": json.dumps([f.to_json() for f in fields], ensure_ascii=False, separators=(",", ":"))}])


PHOTO_PREFIX = "local:"


def is_local_photo(ref: str) -> bool:
    """Whether a photo is kept locally (not seen by others sharing the classification)."""
    return ref.startswith(PHOTO_PREFIX)


class LocalPhotoStore:
    """Reference photos added from files, kept in the local GeoPackage (`taxon_photos`); named `local:<id>` in the classification."""

    def __init__(self, gpkg: GeoPackage):
        self.gpkg = gpkg

    def add(self, data: bytes, name: str = "", mime: str = "") -> str:
        photo_id = str(uuid.uuid4())
        self.gpkg.upsert(PHOTOS, [{"PHOTO_ID": photo_id, "NAME": name, "MIME": mime, "DATA": data, "CREATED_AT": datetime_text(now_ms())}])
        return PHOTO_PREFIX + photo_id

    def get(self, ref: str) -> Optional[bytes]:
        if not is_local_photo(ref):
            return None
        rows = self.gpkg.rows(PHOTOS, '"PHOTO_ID" = ?', [ref[len(PHOTO_PREFIX):]])
        return rows[0]["DATA"] if rows else None

    def remove(self, ref: str) -> None:
        if is_local_photo(ref):
            self.gpkg.delete(PHOTOS, '"PHOTO_ID" = ?', [ref[len(PHOTO_PREFIX):]])


def photo_url(ref: str) -> Optional[str]:
    """The URL a photo that is not local is shown from (http(s), data: images, relative paths); None for others."""
    return ref if re.match(r"^(https?:|data:image/|\.{0,2}/)", ref, re.IGNORECASE) else None


# ---------------------------------------------------------------------------
# Esri


def _text(v: Any) -> str:
    return "" if v is None else js_string(v)


def _present_of(v: Any) -> bool:
    if v is False or (is_number(v) and v == 0):
        return False
    return not re.fullmatch(r"(0|false|no|なし|いない|不在|消失)", _text(v).strip(), re.IGNORECASE)


def _number_of(v: Any) -> Optional[float]:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n == n and n not in (float("inf"), float("-inf")) else None


class _EsriLayer:
    """A layer's field types and object id field, asked once."""

    def __init__(self, client: EsriClient, url: str, token: Optional[str], label: str, required: Iterable[str]):
        self.client, self.url, self.token, self.label = client, url, token, label
        self.required = list(required)
        self._types: Optional[dict[str, str]] = None
        self._oid = "OBJECTID"

    def has(self, name: str) -> bool:
        """Whether the layer has an attribute, as read (False before it was read: nothing is asked here)."""
        return self._types is not None and name in self._types

    def ready(self) -> tuple[dict[str, str], str]:
        if self._types is None:
            info = self.client.layer_with(self.url, self.token, self.required)
            types = info.field_types
            for name in self.required:
                if name not in types:
                    raise EsriError(f"{self.label}に必要な項目なし（管理者に連絡: {name}）", code="E704")
            self._types, self._oid = types, info.object_id_field
        return self._types, self._oid

    def known_types(self) -> Optional[dict[str, str]]:
        """The attributes' types when read already (None: not yet; nothing is asked)."""
        return self._types


#: How far apart two 更新日時 may be and still be the same save (services that keep whole seconds).
STAMP_SLACK_MS = 1000
#: The most records one question may bring (TooManyError past it: a narrower period or condition then).
FIND_LIMIT = 200_000
#: How many records near an image's footprint are read, at or before its time and after it (load_around).
AROUND_BEFORE = 2000
AROUND_AFTER = 500


class PartsError(EsriError):
    """The records were saved, but not (all) their parts (可動部): said, the records kept as saved."""


#: How many records' parts one question asks for (OBS_ID IN (…), sent in a form POST).
PARTS_CHUNK = 300


def _plain(error: Exception) -> str:
    """An error's text without its code (the code of the error that says it is given instead)."""
    return getattr(error, "message", "") or str(error)


def _part_key(p: PartValue) -> str:
    return p.part_id or f"name:{p.name}"


class _EsriParts:
    """
    The records' parts (可動部) in an Esri table (TBL_OBS_PART, tsudo 2026-12-01): one row a part of a record, joined by
    OBS_ID; no shape (a layer with shapes is given none).
    """

    def __init__(self, config: PartTableConfig, client: EsriClient, token: Optional[str]):
        self.config, self.client, self.token = config, client, token
        f = config.fields
        self.layer = _EsriLayer(client, config.url, token, "可動部の表", [f["recordId"], f["name"]])
        #: Each record's rows as read (or last saved here): {record id: {part key: (object id, attributes)}}.
        self.rows: dict[str, dict[str, tuple[int, dict[str, Any]]]] = {}
        #: Rows of a part a record has twice (an add whose answer was lost, sent again): removed at its next save.
        self.extra: dict[str, list[int]] = {}

    def _value_of(self, a: dict[str, Any]) -> Optional[PartValue]:
        f = self.config.fields
        return value_of({"id": _text(a.get(f["partId"])).strip(), "name": _text(a.get(f["name"])).strip(),
                         "state": _text(a.get(f["state"])).strip(), "angle": _number_of(a.get(f["angle"])),
                         "value": _number_of(a.get(f["value"])), "pos": _number_of(a.get(f["pos"]))})

    def read(self, records: Sequence[Observation]) -> dict[str, tuple[PartValue, ...]]:
        """The parts of some records (by record id; every one asked for is in it, those without parts with none)."""
        types, oid = self.layer.ready()
        f = self.config.fields
        ids = list(dict.fromkeys(o.id for o in records))
        chunks = [ids[i:i + PARTS_CHUNK] for i in range(0, len(ids), PARTS_CHUNK)]
        answers = read_together(*[lambda c=c: self.client.query_all(
            self.config.url, f"{f['recordId']} IN ({','.join(quote(i) for i in c)})", self.token, geometry=False, limit=200_000)
            for c in chunks])
        rows: dict[str, dict[str, tuple[int, dict[str, Any]]]] = {i: {} for i in ids}
        extra: dict[str, list[int]] = {i: [] for i in ids}
        values: dict[str, dict[str, PartValue]] = {i: {} for i in ids}
        for features in answers:
            for feature in sorted(features, key=lambda x: _number_of((x.get("attributes") or {}).get(oid)) or 0):
                a = feature.get("attributes") or {}
                rid = _text(a.get(f["recordId"])).strip()
                if rid not in rows or not is_number(a.get(oid)):
                    continue
                v = self._value_of(a)
                if v is None:
                    continue
                key = _part_key(v)
                if key in rows[rid]:
                    # The same part twice (an add whose answer was lost, sent again): the later one is the one read.
                    extra[rid].append(rows[rid][key][0])
                rows[rid][key] = (int(a[oid]), self._attributes(v, rid, types))
                values[rid][key] = v
        self.rows.update(rows)
        self.extra.update({rid: x for rid, x in extra.items() if x})
        for rid in ids:
            if not extra[rid]:
                self.extra.pop(rid, None)
        return {rid: tuple(v.values()) for rid, v in values.items()}

    def _attributes(self, v: PartValue, record_id: str, types: dict[str, str]) -> dict[str, Any]:
        f = self.config.fields
        values = {f["recordId"]: record_id, f["partId"]: v.part_id or None, f["name"]: v.name, f["state"]: v.state or None,
                  f["angle"]: None if v.angle is None else round(v.angle, 6), f["value"]: v.value,
                  f["pos"]: None if v.pos is None else round(v.pos, 6)}
        return {name: fit_value(x, types[name]) for name, x in values.items() if name in types}

    def write(self, records: Sequence[Observation], fresh: Iterable[str] = (), skip: Iterable[str] = ()) -> None:
        """
        Makes the rows of some records (just saved) what their parts say: added, changed, removed. `fresh`: records
        made just now (no rows can be there); `skip`: records whose parts could not be read (theirs are left alone
        unless they say some). Raises PartsError when the table cannot be asked or refuses some.
        """
        fresh, skip = set(fresh), set(skip)
        try:
            types, oid = self.layer.ready()
            unread = [o for o in records if o.id not in self.rows and o.id not in fresh and not (o.id in skip and not o.parts)]
            if unread:
                self.read(unread)
        except EsriError as error:
            raise PartsError(f"可動部の表は読み込み不可（記録は保存）: {_plain(error)}", code="E305", detail=getattr(error, "detail", "")) from error
        adds: list[tuple[str, str, dict, dict]] = []
        updates: list[tuple[str, str, dict, dict]] = []
        deletes: list[tuple[str, str, int]] = []
        # A table without PART_POS (made before 2026-12-23): all but the positions is saved, and that is said.
        no_pos = self.config.fields["pos"] not in types
        unplaced = 0
        for o in records:
            if o.id in skip and not o.parts:
                continue
            have = self.rows.setdefault(o.id, {})
            want = {_part_key(v): v for v in o.parts}
            if no_pos and any(v.pos is not None for v in o.parts):
                unplaced += 1
                want = {k: v for k, v in ((k, replace(v, pos=None)) for k, v in want.items()) if v.says()}
            for key, v in want.items():
                attributes = self._attributes(v, o.id, types)
                if key not in have:
                    adds.append((o.id, key, {"attributes": attributes}, attributes))
                elif have[key][1] != attributes:
                    updates.append((o.id, key, {"attributes": {**attributes, oid: have[key][0]}}, attributes))
            deletes += [(o.id, key, row[0]) for key, row in have.items() if key not in want]
            deletes += [(o.id, "", x) for x in self.extra.get(o.id, [])]
        lost = PartsError(f"移動部品の位置は保存不可（記録と他の可動部は保存。管理者に連絡: {self.config.fields['pos']}）", code="E305")
        if not (adds or updates or deletes):
            if unplaced:
                raise lost
            return
        try:
            result = self.client.apply_edits(self.config.url, [x[2] for x in adds], [x[2] for x in updates], [x[2] for x in deletes],
                                             token=self.token)
        except EsriError as error:
            # What went through is not known: read again before the next change.
            for rid in {x[0] for x in (*adds, *updates, *deletes)}:
                self.rows.pop(rid, None)
                self.extra.pop(rid, None)
            raise PartsError(f"可動部は保存不可（記録は保存）: {_plain(error)}", code="E305", detail=getattr(error, "detail", "")) from error
        failed: list[str] = []
        for (rid, key, object_id), r in zip(deletes, result.delete_results):
            if r.get("success"):
                if key and self.rows[rid].get(key, (None,))[0] == object_id:
                    self.rows[rid].pop(key, None)
                elif object_id in self.extra.get(rid, []):
                    self.extra[rid].remove(object_id)
            else:
                failed.append((r.get("error") or {}).get("description") or "削除失敗")
        for (rid, key, _feature, attributes), r in zip(adds, result.add_results):
            if r.get("success") and is_number(r.get("objectId")):
                self.rows[rid][key] = (int(r["objectId"]), attributes)
            else:
                failed.append((r.get("error") or {}).get("description") or "追加失敗")
        for (rid, key, feature, attributes), r in zip(updates, result.update_results):
            if r.get("success"):
                self.rows[rid][key] = (feature["attributes"][oid], attributes)
            else:
                failed.append((r.get("error") or {}).get("description") or "更新失敗")
        if failed:
            raise PartsError(f"可動部 {len(failed)} 件をサーバーが拒否（記録は保存）", code="E305", detail=failed[0])
        if unplaced:
            raise lost

    def drop(self, record_ids: Iterable[str]) -> None:
        """Removes the rows of records removed for good (best done: rows left behind are joined to no record)."""
        ids = [i for i in record_ids if i]
        if not ids:
            return
        try:
            _, oid = self.layer.ready()
            unknown = [i for i in ids if i not in self.rows]
            if unknown:
                f = self.config.fields
                for c in range(0, len(unknown), PARTS_CHUNK):
                    where = f"{f['recordId']} IN ({','.join(quote(i) for i in unknown[c:c + PARTS_CHUNK])})"
                    for feature in self.client.query_all(self.config.url, where, self.token, geometry=False, limit=200_000):
                        a = feature.get("attributes") or {}
                        if is_number(a.get(oid)):
                            self.rows.setdefault(_text(a.get(f["recordId"])).strip(), {})[str(a[oid])] = (int(a[oid]), {})
            oids = [row[0] for i in ids for row in self.rows.get(i, {}).values()] + [x for i in ids for x in self.extra.get(i, [])]
            if oids:
                self.client.apply_edits(self.config.url, deletes=oids, token=self.token)
        except EsriError:
            return
        for i in ids:
            self.rows.pop(i, None)
            self.extra.pop(i, None)


class ReviewTaken(EsriError):
    """A review someone else took (or finished) since it was read."""


class EsriReviewStore:
    """
    確認の記録 (TBL_OBS_REVIEW, core/obs/reviews.py; tsudo 2026-12-05): the
    reviews of a store's records, the queue and their record in one table.
    """

    def __init__(self, config: "ReviewConfig", client: EsriClient, token: Optional[str], label: str = "確認の記録"):
        self.config, self.client, self.token, self.label = config, client, token, label
        self.layer = _EsriLayer(client, config.url, token, label, [config.fields["id"], config.fields["state"]])
        #: Each review's object id, as read.
        self.oids: dict[str, int] = {}

    def find(self, where: str = "1=1") -> list:
        """The reviews of a condition (the table's attribute names), the newest first."""
        from .reviews import review_of

        _, oid = self.layer.ready()
        out = []
        for feature in self.client.query_all(self.config.url, where or "1=1", self.token, geometry=False, limit=FIND_LIMIT):
            a = feature.get("attributes") or {}
            r = review_of(a, self.config.fields)
            if r is None:
                continue
            if is_number(a.get(oid)):
                self.oids[r.id] = int(a[oid])
            out.append(r)
        return sorted(out, key=lambda r: -(r.submitted_at or 0))

    def of_image(self, image_id: str) -> list:
        return self.find(f"{self.config.fields['imageId']} = {quote(image_id)}")

    def get(self, review_id: str):
        found = self.find(f"{self.config.fields['id']} = {quote(review_id)}")
        return found[0] if found else None

    def save(self, reviews: Sequence) -> None:
        """Adds or updates reviews (by their ids: those read or saved here are updated); raises when the table refuses one."""
        from .reviews import attributes_of

        types, oid = self.layer.ready()
        unknown = [r.id for r in reviews if r.id not in self.oids]
        if unknown:
            f = self.config.fields
            for feature in self.client.query_all(self.config.url, f"{f['id']} IN ({','.join(quote(i) for i in unknown)})", self.token,
                                                 out_fields=f"{f['id']},{oid}", geometry=False, limit=FIND_LIMIT):
                a = feature.get("attributes") or {}
                if is_number(a.get(oid)):
                    self.oids[_text(a.get(f["id"]))] = int(a[oid])
        adds, updates = [], []
        for r in reviews:
            attributes = {name: fit_value(v, types[name]) for name, v in attributes_of(r, self.config.fields).items() if name in types}
            if r.id in self.oids:
                updates.append((r, {"attributes": {**attributes, oid: self.oids[r.id]}}))
            else:
                adds.append((r, {"attributes": attributes}))
        if not adds and not updates:
            return
        result = self.client.apply_edits(self.config.url, [x[1] for x in adds], [x[1] for x in updates], token=self.token,
                                         key=self.config.fields["id"])
        failed = []
        for (r, _feature), answer in zip(adds, result.add_results):
            if answer.get("success") and is_number(answer.get("objectId")):
                self.oids[r.id] = int(answer["objectId"])
            else:
                failed.append((answer.get("error") or {}).get("description") or "追加失敗")
        for (_r, _feature), answer in zip(updates, result.update_results):
            if not answer.get("success"):
                failed.append((answer.get("error") or {}).get("description") or "更新失敗")
        if failed:
            raise EsriError(f"{self.label}に {len(failed)} 件は保存不可", code="E305", detail=failed[0])

    def take(self, review_id: str, reviewer: str, now: float, self_review: bool = False):
        """
        A review in the queue taken (確認中, the reviewer's): read again
        first, ReviewTaken when someone took or finished it meanwhile.
        """
        from .reviews import REVIEWING, WAITING

        r = self.get(review_id)
        if r is None:
            raise ReviewTaken("確認の記録が見つからない（削除済みの可能性）", code="E305")
        if r.state != WAITING and not (r.state == REVIEWING and r.reviewer == reviewer):
            who = f"{r.reviewer} さんが" if r.reviewer else ""
            raise ReviewTaken(f"{who}{r.state}にしている", code="E305")
        r = replace(r, state=REVIEWING, reviewer=reviewer, taken_at=now, self_review=self_review)
        self.save([r])
        return r


class EsriObservationStore:
    """Observations in an Esri point feature layer (one record per feature)."""

    def __init__(self, config: ObservationStoreConfig, client: EsriClient, token: Optional[str] = None):
        self.config = config
        self.label = config.label
        self.token = token
        self.client = client
        #: The object id of each record (by its own id) as the layer gave it.
        self.oids: dict[str, int] = {}
        #: Each record's 更新日時 as read (or last saved here): a record changed by someone else since is not overwritten (#74).
        self.stamps: dict[str, Optional[float]] = {}
        #: The 更新日時 of saves whose answer was lost (a timeout): the server may hold them.
        self.pending: dict[str, float] = {}
        #: Earlier such saves of records kept while offline (core/offline.py): none of them is someone else's change either.
        self.tried: dict[str, tuple[float, ...]] = {}
        self.last_saved: set[str] = set()
        self.last_conflicts: set[str] = set()
        #: The ids the last remove went through for, and the records of them marked (kept): when it raises, part may be done.
        self.last_removed: set[str] = set()
        self.last_marked: list[Observation] = []
        #: Records just made here and never sent (expect_new): added without asking the layer about them first.
        self.new: set[str] = set()
        self._layer = _EsriLayer(client, config.url, token, config.label, [config.fields["id"], config.fields["objectId"]])
        #: The table of the records' parts (可動部, TBL_OBS_PART); None: not kept.
        self.parts = _EsriParts(config.parts, client, token) if config.parts else None
        #: 確認の記録 (TBL_OBS_REVIEW); None: the records are not reviewed.
        self.reviews = EsriReviewStore(config.reviews, client, token, f"{config.label}の確認の記録") if config.reviews else None
        #: Records whose parts could not be read (the table refused): theirs are not removed by a save.
        self.parts_unread: set[str] = set()
        #: Why the parts could not be read or saved last ('' when they were).
        self.parts_problem = ""

    def keeps_parts(self) -> bool:
        """Whether the records' parts are kept (a table of parts set)."""
        return self.parts is not None

    def _with_parts(self, records: list[Observation]) -> list[Observation]:
        """Records with their parts read (none when the table is not set; left as none, and said, when it cannot be read)."""
        if self.parts is None or not records:
            return records
        try:
            read = self.parts.read(records)
        except EsriError as error:
            self.parts_unread |= {o.id for o in records}
            self.parts_problem = f"可動部の表は読み込み不可: {_plain(error)}"
            return records
        self.parts_unread -= set(read)
        self.parts_problem = ""
        return [replace(o, parts=read.get(o.id, ())) if read.get(o.id, ()) != o.parts else o for o in records]

    def _feature_of(self, o: Observation, types: dict[str, str], oid: str) -> dict[str, Any]:
        o = sound_pixel(o)
        f = self.config.fields
        values = {
            f["id"]: o.id, f["imageId"]: o.image_id, f["imageName"]: o.image_name, f["imageTime"]: o.image_time,
            f["objectId"]: o.object_id, f["objectName"]: o.object_name, f["kind"]: o.kind, f["activity"]: o.activity,
            f["present"]: None if o.unseen else o.present, f["note"]: o.note, f["length"]: o.length, f["heading"]: o.heading, f["width"]: o.width,
            f["pixelX"]: o.pixel_x, f["pixelY"]: o.pixel_y, f["imageFile"]: o.image_file or None, f["satellite"]: o.satellite or None,
            f["quantity"]: o.quantity, f["buildingId"]: o.building_id or None, f["classId"]: o.class_id or None,
            f["memberId"]: o.member_id or None, f["readKind"]: o.read_kind or None, f["reviewState"]: o.review_state or None,
            f["candidates"]: candidates_json(o.candidates) or None, **_level_cells(o.level, f["securityLevel"], f["securityCategory"]), f["confidence"]: o.confidence or "", f["recordedBy"]: o.recorded_by or "", f["updatedBy"]: o.updated_by or "",
            f["created"]: o.created_at, f["updated"]: o.updated_at, f["deleted"]: o.deleted_at, f["unseen"]: o.unseen or None,
            **origin_values(o.ai, f, RECORD_ROLES),
        }
        if o.unseen and f["unseen"] not in types:
            # Without it the record would read back as 在 (PRESENT empty): not saved.
            raise EsriError(f"{self.label}では「不可」は保存不可（管理者に連絡: {f['unseen']}）", code="E704")
        attributes = {name: fit_value(v, types[name]) for name, v in values.items() if name in types}
        if o.id in self.oids:
            attributes[oid] = self.oids[o.id]
        return {"attributes": attributes, "geometry": point_geometry(o.lon, o.lat)}

    def keeps_unseen(self) -> bool:
        """Whether the layer (as read) has the 不可の理由 attribute."""
        return self._layer.has(self.config.fields["unseen"])

    def keeps_satellite(self) -> bool:
        """Whether the layer (as read) has the 衛星名 attribute."""
        return self._layer.has(self.config.fields["satellite"])

    def keeps_level(self) -> bool:
        """Whether the layer (as read) has the 機密区分 attribute."""
        return self._layer.has(self.config.fields["securityLevel"])

    def keeps_category(self) -> bool:
        """Whether the layer (as read) has the 情報の種類 attribute beside it."""
        return self.keeps_level() and self._layer.has(self.config.fields["securityCategory"])

    def keeps_quantity(self) -> bool:
        """Whether the layer (as read) has the 数量 attribute."""
        return self._layer.has(self.config.fields["quantity"])

    def keeps_building(self) -> bool:
        """Whether the layer (as read) has the 建物 ID attribute (BUILDING_ID, 2026-11-29)."""
        return self._layer.has(self.config.fields["buildingId"])

    def keeps_class_ids(self) -> bool:
        """Whether the layer (as read) has the 分類 ID attribute (CLASS_ID, 2026-12-01)."""
        return self._layer.has(self.config.fields["classId"])

    def keeps_candidates(self) -> bool:
        """Whether the layer (as read) has the 候補の種別 attribute (KIND_CANDIDATES, 2026-12-10)."""
        return self._layer.has(self.config.fields["candidates"])

    def class_marks(self, kinds: Sequence[str] = (), ids: Sequence[str] = ()) -> list[ClassMark]:
        """
        Every record's kind, 分類 ID, 対象物の名前 and 個体 ID (only those
        attributes: 「記録の種別の統一」 looks over the whole layer), or
        those of some classes (`kinds` and below, or with one of `ids`).
        """
        types, _oid = self._layer.ready()
        f = self.config.fields
        return self._marks(kind_condition(f, kinds, ids if f["classId"] in types else ()) if kinds else "")

    def marks(self, query: MarkQuery) -> list[ClassMark]:
        """The marks of the records a merge of classes is about (each once)."""
        types, _oid = self._layer.ready()
        wheres = mark_wheres(self.config.fields, types, query)
        return list({m.id: m for found in read_together(*[lambda where=where: self._marks(where) for where in wheres]) for m in found}.values())

    def marks_kept(self) -> set[str]:
        """What `relabel` sets here (ClassMark's names): those the layer has an attribute for."""
        types, _oid = self._layer.ready()
        return {k for k, role in MARK_ROLES.items() if self.config.fields[role] in types}

    def _marks(self, where: str) -> list[ClassMark]:
        types, oid = self._layer.ready()
        f = self.config.fields
        whole = " AND ".join(f"({p})" for p in (self.config.where, where) if p) or "1=1"
        names = [n for n in (f["id"], f["kind"], f["classId"], f["objectName"], f["memberId"], f["readKind"], f["candidates"], f["objectId"], f["deleted"], f["activity"],
                             f["imageId"], f["imageTime"], f["created"], oid)
                 if n in types or n == oid]
        out = []
        for feature in self.client.query_all(self.config.url, whole, self.token, out_fields=",".join(names), geometry=False, limit=5_000_000):
            a = feature.get("attributes") or {}
            record_id = _text(a.get(f["id"]))
            if not record_id:
                continue
            if is_number(a.get(oid)):
                self.oids[record_id] = int(a[oid])
            taken = ms_of(a.get(f["imageTime"]))
            out.append(ClassMark(record_id, _text(a.get(f["kind"])), _text(a.get(f["classId"])).strip(), _text(a.get(f["objectName"])),
                                 _text(a.get(f["memberId"])).strip(), _text(a.get(f["readKind"])).strip(), _text(a.get(f["candidates"])),
                                 _text(a.get(f["objectId"])), a.get(f["deleted"]) not in (None, ""), _text(a.get(f["activity"])), _text(a.get(f["imageId"])),
                                 taken if taken is not None else ms_of(a.get(f["created"]))))
        return out

    def glance(self, where: str, roles: Sequence[str], extra: Optional[dict[str, str]] = None, said: Optional[dict[str, dict[str, Any]]] = None,
               most: Optional[int] = None, order: str = "") -> list[Observation]:
        """
        The records of a where (deleted ones too), many at once: they say only what `roles` ask, besides which they are and their place. `extra`: the
        query's own (a geometry); `said`: filled with what each says by role, as it is written ({record id: …}; some roles an Observation has not).
        `most`: the first of them only, by `order` (attributes, as ORDER BY has them; the same ones each time: the object id last).
        To be looked at, never saved: what was not asked is empty in them.
        """
        types, oid = self._layer.ready()
        f = self.config.fields
        names = dict.fromkeys(n for n in (*(f[r] for r in ("id", "objectId", *roles)), oid) if n in types or n == oid)
        whole = " AND ".join(f"({p})" for p in (self.config.where, where) if p) or "1=1"
        if order:
            extra = {**(extra or {}), "orderByFields": f"{order},{oid}"}
        out = []
        for row in self.client.query_all(self.config.url, whole, self.token, out_fields=",".join(names), extra=extra, limit=most or 1_000_000, cut=most is not None):
            o = self._record_of(row, oid)
            if o is not None:
                out.append(o)
                if said is not None:
                    said[o.id] = {r: row["attributes"].get(f[r]) for r in roles}
        return out

    def how_many(self, where: str, extra: Optional[dict[str, str]] = None) -> int:
        """How many records a where (with `extra`: glance) has."""
        whole = " AND ".join(f"({p})" for p in (self.config.where, where) if p) or "1=1"
        return self.client.count(self.config.url, whole, self.token, extra)

    def relabel(self, changes: dict[str, dict[str, str]], stamp: Optional[tuple[str, float]] = None) -> set[str]:
        """
        Sets some records' kind, 分類 ID, 個体 ID and the like ({record id:
        {MARK_ROLES}}, those given) and nothing else: not their
        修正日時 (tidying the classification's names is not a change of
        what was seen), unless `stamp` says who changed them and when (they were
        given another class: 記録の付け直し). The ids done; raises when some are not (last_saved: those done).
        """
        types, oid = self._layer.ready()
        f = self.config.fields
        names = {k: f[role] for k, role in MARK_ROLES.items()}
        stamped = {f[r]: fit_value(v, types[f[r]]) for r, v in zip(("updatedBy", "updated"), stamp or ()) if f[r] in types}
        rows, ids = [], []
        for rid, c in changes.items():
            if rid not in self.oids:
                continue
            attributes = {names[k]: fit_value(v or (None if k != "kind" else ""), types[names[k]]) for k, v in c.items()
                          if k in names and names[k] in types}
            if attributes:
                rows.append({"attributes": {**attributes, **stamped, oid: self.oids[rid]}})
                ids.append(rid)
        done: set[str] = set()
        reason = ""
        if rows:
            result = self.client.apply_edits(self.config.url, updates=rows, token=self.token)
            for rid, r in zip(ids, result.update_results):
                if r.get("success"):
                    done.add(rid)
                else:
                    reason = reason or (r.get("error") or {}).get("description") or ""
        self.last_saved = done
        missed = len(changes) - len(done)
        if missed:
            raise EsriError(f"記録 {missed} 件の種別・分類 ID をサーバーが拒否", code="E305", detail=reason)
        return done

    def set_review_states(self, states: dict[str, str]) -> set[str]:
        """
        Sets some records' 確認の状態 ({record id: state}) and nothing else (not
        更新者名・修正日時: a review is not a change of what was seen); the ids
        done (none when the layer has no REVIEW_STATE). Raises as relabel.
        """
        types, _ = self._layer.ready()
        if self.config.fields["reviewState"] not in types:
            return set()
        return self.relabel({rid: {"review_state": s} for rid, s in states.items()})

    def missing_ai(self, ask: bool = False) -> list[str]:
        """The AI columns the layer lacks (as read; `ask`: asked first when not read yet)."""
        return _missing_of(self._layer, self.config.fields, RECORD_ROLES, ask)

    def _record_of(self, feature: dict[str, Any], oid: str) -> Optional[Observation]:
        f = self.config.fields
        a = feature.get("attributes") or {}
        g = feature.get("geometry") or {}
        record_id, object_id = _text(a.get(f["id"])), _text(a.get(f["objectId"]))
        x, y = g.get("x"), g.get("y")
        if not record_id or not object_id or not is_number(x) or not is_number(y):
            return None
        if is_number(a.get(oid)):
            self.oids[record_id] = int(a[oid])
        self.stamps[record_id] = ms_of(a.get(f["updated"]))
        created = ms_of(a.get(f["created"])) or 0
        unseen = _text(a.get(f["unseen"])).strip()
        return Observation(
            id=record_id, image_id=_text(a.get(f["imageId"])), image_name=_text(a.get(f["imageName"])),
            image_time=ms_of(a.get(f["imageTime"])), object_id=object_id, object_name=_text(a.get(f["objectName"])),
            kind=_text(a.get(f["kind"])), activity=_text(a.get(f["activity"])),
            present=not unseen and (_present_of(a[f["present"]]) if f["present"] in a else True), unseen=unseen,
            note=_text(a.get(f["note"])),
            length=_number_of(a.get(f["length"])), heading=_number_of(a.get(f["heading"])),
            width=_number_of(a.get(f["width"])), confidence=_text(a.get(f["confidence"])),
            pixel_x=_number_of(a.get(f["pixelX"])), pixel_y=_number_of(a.get(f["pixelY"])), image_file=_text(a.get(f["imageFile"])),
            satellite=_text(a.get(f["satellite"])), quantity=_quantity_of(a.get(f["quantity"])) if not unseen else None,
            recorded_by=_text(a.get(f["recordedBy"])), updated_by=_text(a.get(f["updatedBy"])), lon=float(x), lat=float(y),
            created_at=created, updated_at=ms_of(a.get(f["updated"])) or created, deleted_at=ms_of(a.get(f["deleted"])),
            ai=read_origin(a.get, f, RECORD_ROLES, _text, _number_of, ms_of), building_id=_text(a.get(f["buildingId"])),
            class_id=_text(a.get(f["classId"])).strip(), member_id=_text(a.get(f["memberId"])).strip(),
            read_kind=_text(a.get(f["readKind"])).strip(), review_state=_text(a.get(f["reviewState"])).strip(),
            candidates=candidates_of(_text(a.get(f["candidates"]))), level=classification.join(a.get(f["securityLevel"]), a.get(f["securityCategory"])),
        )

    def as_kept(self, records: list[Observation]) -> list[Observation]:
        """
        The records as the layer keeps them: the values of the optional
        attributes it does not have left out (a layer made before PIXEL_X・PIXEL_Y・IMAGE_FILE, 2026-11-19, SATELLITE, 2026-11-20,
        QUANTITY, 2026-11-24, BUILDING_ID, 2026-11-29, CLASS_ID・MEMBER_ID, 2026-12-01, READ_KIND, 2026-12-05, or
        SECURITY_LEVEL, 2026-12-23, SECURITY_CATEGORY, 2026-12-24),
        and a pixel of no image (sound_pixel), so a record read back is the one saved (not 「ほかの人の記録」 changed since).
        """
        records = [sound_pixel(o) for o in records]
        types = self._layer.known_types()
        if types is None:
            # No table of parts: none kept.
            return [replace(o, parts=()) if o.parts else o for o in records] if self.parts is None else records
        f = self.config.fields
        blank = {name: value for role, name, value in (
            ("length", "length", None), ("heading", "heading", None), ("width", "width", None), ("pixelX", "pixel_x", None),
            ("pixelY", "pixel_y", None), ("imageFile", "image_file", ""), ("satellite", "satellite", ""), ("quantity", "quantity", None),
            ("confidence", "confidence", ""), ("aiSource", "ai", None), ("buildingId", "building_id", ""), ("classId", "class_id", ""),
            ("memberId", "member_id", ""), ("readKind", "read_kind", ""), ("reviewState", "review_state", ""),
            ("candidates", "candidates", ()),
        ) if f[role] not in types}
        if self.parts is None:
            blank["parts"] = ()
        return _level_kept([replace(o, **blank) for o in records] if blank else records, f, types)

    #: Read only as asked (scope.py): what a feature needs, never every record (EsriObservationStore.find).
    scoped = True

    def load(self) -> list[Observation]:
        """Every record. Not used by the plugin (a shared layer may hold millions): see find and load_around."""
        _, oid = self._layer.ready()
        features = self.client.query_all(self.config.url, self.config.where or "1=1", self.token, limit=200_000)
        return self._with_parts([o for o in (self._record_of(f, oid) for f in features) if o is not None])

    def _read(self, where: str, extra: Optional[dict] = None, limit: int = FIND_LIMIT, cut: bool = False) -> list[Observation]:
        _, oid = self._layer.ready()
        features = self.client.query_all(self.config.url, where, self.token, extra=extra, limit=limit, cut=cut)
        return self._with_parts([o for o in (self._record_of(f, oid) for f in features) if o is not None])

    def find(self, query: RecordQuery, limit: int = FIND_LIMIT) -> list[Observation]:
        """
        The records of a query (scope.RecordQuery): asked of the layer, in
        parts when a list is long. A query without any condition is refused
        (every record of a shared layer). More than `limit` records is an
        error (TooManyError: a period or condition narrower then).
        """
        if query.everything():
            raise EsriError("条件なしの全件取得は不可（期間・画像・範囲などを指定）")
        types, _ = self._layer.ready()
        extra = envelope(query.box) if query.box else None
        out: list[Observation] = []
        for where in query.wheres(self.config.fields, types, self.config.where):
            out = merged(out, self._read(where, extra, limit))
            if len(out) > limit:
                raise TooManyError(f"件数が上限（{limit:,} 件）を超過。期間や条件で絞り込んで取得")
        # What the layer could not be asked (an attribute it lacks) is tested here.
        return [o for o in out if query.matches(o)]

    def load_around(self, images: Sequence[tuple], before: int = AROUND_BEFORE, after: int = AROUND_AFTER) -> list[Observation]:
        """
        What recording on some images needs (each `(id, box or None, time or
        None)`): every record of the images (the deleted too), and for each
        with a footprint the latest `before` records near it at or before its
        time and the first `after` after it, with their things' records of
        that stretch of time anywhere. That is enough for 「前後の画像の対象物」
        and 「同一候補」 (each thing's record nearest in time to the image):
        a thing's nearest record is never older than its latest one near the
        image. The stretch follows how often the place is imaged (a busy port:
        days; a place imaged twice a year: years).
        """
        types, _ = self._layer.ready()
        f = self.config.fields
        base = [f"({self.config.where})"] if self.config.where else []
        living = [f"{f['deleted']} IS NULL"] if f["deleted"] in types else []
        timed = f["imageTime"] if f["imageTime"] in types else None
        # The images' own records and those near each image before and after its time: read at once (core/together.py).
        reads = [lambda: self.find(RecordQuery(image_ids=tuple(dict.fromkeys(i for i, _, _ in images if i)))) if images else []]
        sides: list[list[int]] = []
        for _, box, t in images:
            mine = []
            for op, order, count in (("<=", "DESC", before), (">", "ASC", after)):
                if not box or (op == ">" and (t is None or not timed or count <= 0)):
                    continue
                when = [time_condition(timed, types.get(timed), op, t)] if timed and t is not None else []
                where = " AND ".join([*base, *living, *when]) or "1=1"
                order_by = {"orderByFields": f"{timed} {order}"} if timed else {}
                mine.append(len(reads))
                reads.append(lambda where=where, box=box, order_by=order_by, count=count:
                             self._read(where, {**envelope(box), **order_by}, limit=count, cut=True))
            sides.append(mine)
        answers = read_together(*reads)
        out = answers[0]
        spans: dict[str, list[float]] = {}
        for (_, box, t), mine in zip(images, sides):
            if not box:
                continue
            near: list[Observation] = [o for i in mine for o in answers[i]]
            times = [time_key(o) for o in near]
            low = min([*times, *([t] if t is not None else [])], default=None)
            high = max([*times, *([t] if t is not None else [])], default=None)
            for o in near:
                span = spans.setdefault(o.object_id, [low, high])
                span[0] = None if span[0] is None or low is None else min(span[0], low)
                span[1] = None if span[1] is None or high is None else max(span[1], high)
            out = merged(out, near)
        # Each thing's records of that stretch (things of the same stretch asked together).
        groups: dict[tuple, list[str]] = {}
        for object_id, (low, high) in spans.items():
            groups.setdefault((low, high), []).append(object_id)
        for (low, high), ids in groups.items():
            out = merged(out, self.find(RecordQuery(object_ids=tuple(ids), start=low, end=high, living=True)))
        return out

    def load_changed(self, since: float) -> Optional[list[Observation]]:
        """
        The records saved at or after `since` (ms; the 更新日時 field), to be
        merged into those read before; None when the layer has no 更新日時
        or deletes for good (a removed feature cannot be seen this way): read
        everything then.
        """
        from ..sql import since_condition

        types, oid = self._layer.ready()
        updated = self.config.fields["updated"]
        if updated not in types or self.removes_for_good():
            return None
        changed = since_condition(updated, types.get(updated), since)
        where = f"({self.config.where}) AND {changed}" if self.config.where else changed
        features = self.client.query_all(self.config.url, where, self.token, limit=200_000)
        return self._with_parts([o for o in (self._record_of(f, oid) for f in features) if o is not None])

    def load_made(self, names: Sequence[str], since: Optional[float]) -> list[Observation]:
        """
        「自分の記録」: the records made by `names` (記録者, capitals aside;
        empty: anyone) at or after `since` (ms, the 登録日時; None: ever),
        asked of the layer alone (not every record read). The 記録者 and
        登録日時 not on the layer are left out of the question; the list then
        says what to show.
        """
        from ..sql import since_condition

        types, oid = self._layer.ready()
        f = self.config.fields
        parts = [f"({self.config.where})"] if self.config.where else []
        observer = f["recordedBy"]
        if names and observer in types:
            parts.append(f"UPPER({observer}) IN ({', '.join(quote(n.strip().upper()) for n in names)})")
        created = f["created"]
        if since is not None and created in types:
            parts.append(since_condition(created, types.get(created), since))
        features = self.client.query_all(self.config.url, " AND ".join(parts) or "1=1", self.token, limit=200_000)
        return self._with_parts([o for o in (self._record_of(f, oid) for f in features) if o is not None])

    def written_kinds(self) -> list[str]:
        """Each 種別 as the records not deleted have it ('' for none): distinct values asked of the layer, not the records."""
        types, _oid = self._layer.ready()
        f = self.config.fields
        kind, deleted = f["kind"], f["deleted"]
        ands = [f"({self.config.where})"] if self.config.where else []
        if deleted and deleted in types:
            ands.append(f"{deleted} IS NULL")
        rows = self.client.query_all(self.config.url, " AND ".join(ands) or "1=1", self.token, out_fields=kind, geometry=False,
                                     extra={"returnDistinctValues": "true", "orderByFields": kind})
        return list(dict.fromkeys(_text((r.get("attributes") or {}).get(kind)) for r in rows))

    def expect_new(self, record_ids: Iterable[str]) -> None:
        """
        Records made just now, with ids of their own never sent (the book's
        record_from): the next save adds them without asking the layer about
        them first (a slow server: one request a save, not two; 2026-11-28).
        One whose add then gets no answer is asked about when sent again, as
        any other (#73).
        """
        self.new |= {i for i in record_ids if i}

    def _unseen_yet(self, o: Observation) -> bool:
        """Whether a record is one made just now that the layer cannot hold (expect_new; never sent, nor tried)."""
        return o.id in self.new and o.id not in self.oids and o.id not in self.pending and o.id not in self.tried

    def _check(self, records: list[Observation], types: dict[str, str], oid: str) -> list[str]:
        """
        Asks the layer about the records before saving: those already there
        but not known here (an add whose answer was lost, #73) become
        updates; those changed by someone else since read are left out
        (their reasons returned, #74). Records made just now (expect_new)
        are not asked about: the layer cannot have them.
        """
        f = self.config.fields
        updated = f["updated"] if f["updated"] in types else None
        asked = [o.id for o in records if not self._unseen_yet(o)]
        if not asked:
            return []
        found = self.client.find(self.config.url, f["id"], asked, self.token,
                                 out_fields=",".join(n for n in (f["id"], oid, updated) if n))
        conflicts = []
        for o in list(records):
            a = found.get(o.id)
            if a is None:
                if o.id in self.oids:
                    # Deleted by someone else: added again as it is here (it was kept, not removed, here).
                    self.oids.pop(o.id, None)
                continue
            if is_number(a.get(oid)):
                known = o.id in self.oids
                self.oids[o.id] = int(a[oid])
                if not known:
                    continue
            if updated:
                server, seen = ms_of(a.get(updated)), self.stamps.get(o.id)
                ours = [s for s in (self.pending.get(o.id), *self.tried.get(o.id, ())) if s is not None]
                if (server is not None and seen is not None and abs(server - seen) > STAMP_SLACK_MS
                        and not any(abs(server - s) <= STAMP_SLACK_MS for s in ours)):
                    conflicts.append(o.id)
        return conflicts

    def save(self, records: list[Observation]) -> None:
        #: The ids this save wrote, and those it left for someone else's change (for a bulk change to tell which went through).
        self.last_saved, self.last_conflicts = set(), set()
        if not records:
            return
        types, oid = self._layer.ready()
        failed: list[tuple[str, str]] = []  # why, and the numbers sent
        fresh = {o.id for o in records if self._unseen_yet(o)}
        try:
            conflicts = set(self._check(records, types, oid))
        finally:
            # Asked about once: sent again (an answer lost, a refusal), a record is asked about as any other.
            self.new -= {o.id for o in records}
        self.last_conflicts = set(conflicts)
        records = [o for o in records if o.id not in conflicts]
        for i in range(0, len(records), 200):
            batch = records[i:i + 200]
            adds = [o for o in batch if o.id not in self.oids]
            updates = [o for o in batch if o.id in self.oids]
            added, changed = ([self._feature_of(o, types, oid) for o in rows] for rows in (adds, updates))
            try:
                result = self.client.apply_edits(self.config.url, added, changed, token=self.token, key=self.config.fields["id"])
            except EsriError:
                for o in batch:
                    self.pending[o.id] = o.updated_at
                raise
            for o, f, r in zip(adds, added, result.add_results):
                if r.get("success") and is_number(r.get("objectId")):
                    self.oids[o.id] = int(r["objectId"])
                    self.stamps[o.id], _ = o.updated_at, self.pending.pop(o.id, None)
                    self.tried.pop(o.id, None)
                    self.last_saved.add(o.id)
                elif not r.get("success"):
                    failed.append(((r.get("error") or {}).get("description") or "追加失敗", numbers_sent(f, types)))
            for o, f, r in zip(updates, changed, result.update_results):
                if r.get("success"):
                    self.stamps[o.id], _ = o.updated_at, self.pending.pop(o.id, None)
                    self.tried.pop(o.id, None)
                    self.last_saved.add(o.id)
                else:
                    failed.append(((r.get("error") or {}).get("description") or "更新失敗", numbers_sent(f, types)))
        if conflicts or failed:
            parts = [f"{len(conflicts)} 件は他の人が先に変更。「最新を取得」を押してから変更"] if conflicts else []
            if failed:
                parts.append(f"{len(failed)} 件をサーバーが拒否")
            if failed:
                raise EsriError("・".join(parts), code="E305", detail=failed[0][0], values=failed[0][1])
            raise ConflictError("・".join(parts))
        if self.parts is not None:
            saved = [o for o in records if o.id in self.last_saved]
            try:
                self.parts.write(saved, fresh, self.parts_unread)
                self.parts_problem = ""
            except PartsError as error:
                self.parts_problem = str(error)
                raise

    def know(self, record_ids: list[str]) -> None:
        """Asks the layer for the object ids of records not known here (before deleting them for good)."""
        new = [i for i in record_ids if i not in self.oids]
        if not new:
            return
        _, oid = self._layer.ready()
        for record_id, attrs in self.client.find(self.config.url, self.config.fields["id"], new, self.token,
                                                  out_fields=f"{self.config.fields['id']},{oid}").items():
            if is_number(attrs.get(oid)):
                self.oids[record_id] = int(attrs[oid])

    def expect(self, record_id: str, seen: Optional[float], sending: Optional[float] = None,
               tried: Iterable[float] = ()) -> None:
        """
        Before sending a change made while the server could not be reached
        (core/obs/offline_stores.py): the record was on the server, with the
        更新日時 `seen` then, so a change someone else made meanwhile is not
        saved over (#74); `sending` is the 更新日時 sent (an answer lost then is
        no conflict), `tried` those of earlier saves whose answer was lost (the
        timeout that started the offline work: the server may hold them).
        """
        self.oids.setdefault(record_id, -1)
        if seen is not None:
            self.stamps[record_id] = seen
        if sending is not None:
            self.pending[record_id] = sending
        tried = tuple(tried)
        if tried:
            self.tried[record_id] = tried

    def removes_for_good(self) -> bool:
        """Whether a delete removes the features (no 削除日時 field to mark, or `softDelete: false`)."""
        types, _ = self._layer.ready()
        return not (self.config.soft_delete and self.config.fields["deleted"] in types)

    def remove(self, records: list[Observation], now: Optional[int] = None) -> list[Observation]:
        marked = _marked(records, now)
        self.last_removed, self.last_marked = set(), []
        if not self.removes_for_good():
            try:
                self.save(marked)
            finally:
                self.last_removed = set(self.last_saved)
                self.last_marked = [o for o in marked if o.id in self.last_saved]
            return marked
        self.last_removed = {o.id for o in records if o.id not in self.oids}
        known = [o for o in records if o.id in self.oids]
        failed: set[int] = set()
        reason = ""
        # DELETE_BATCH to a request; a request that fails leaves what the earlier ones deleted told (last_removed).
        for start in range(0, len(known), DELETE_BATCH):
            part = known[start:start + DELETE_BATCH]
            results = self.client.delete_features(self.config.url, [self.oids[o.id] for o in part], token=self.token)
            # Each record is deleted or not on its own: the ones the server kept stay known, and the person is told.
            kept: set[int] = set()
            for r in results:
                if r.get("success") or not is_number(r.get("objectId")):
                    continue
                kept.add(int(r["objectId"]))
                reason = reason or (r.get("error") or {}).get("description") or ""
            for o in part:
                if self.oids.get(o.id, -1) not in kept:
                    self.oids.pop(o.id, None)
                    self.last_removed.add(o.id)
            failed |= kept
        if self.parts is not None:
            self.parts.drop([i for i in self.last_removed])
        if failed:
            raise EsriError(f"{len(failed)} 件の削除をサーバーが拒否", code="E305", detail=reason)
        return []


class EsriAreaStore:
    """不可範囲 and 誤検出 in an Esri polygon feature layer (TBL_OBSERVATION_AREA)."""

    def __init__(self, label: str, config: AreaStoreConfig, client: EsriClient, token: Optional[str] = None):
        self.label = label
        self.config = config
        self.client = client
        self.token = token
        self.oids: dict[str, int] = {}
        self._layer = _EsriLayer(client, config.url, token, label, [config.fields["id"]])
        #: Areas just made here and never sent (expect_new): added without asking the layer about them first.
        self.new: set[str] = set()

    def _feature_of(self, a: ObsArea, types: dict[str, str], oid: str) -> dict[str, Any]:
        f = self.config.fields
        values = {
            f["id"]: a.id, f["imageId"]: a.image_id, f["imageName"]: a.image_name, f["imageTime"]: a.image_time,
            f["note"]: a.note, f["recordedBy"]: a.recorded_by or "", f["created"]: a.created_at,
            f["updated"]: a.updated_at, f["deleted"]: a.deleted_at, f["unseen"]: a.unseen or None, f["satellite"]: a.satellite or None,
            **_level_cells(a.level, f["securityLevel"], f["securityCategory"]),
            **origin_values(a.ai, f, AREA_ROLES),
        }
        if a.unseen and f["unseen"] not in types:
            # Without it the area would read back as nothing (no reason, no AI result): not saved.
            raise EsriError(f"{self.label}では不可範囲は保存不可（管理者に連絡: {f['unseen']}）", code="E704")
        attributes = {name: fit_value(v, types[name]) for name, v in values.items() if name in types}
        if a.id in self.oids:
            attributes[oid] = self.oids[a.id]
        return {"attributes": attributes, "geometry": ring_geometry([a.ring])}

    def keeps_unseen(self) -> bool:
        """Whether the layer (as read) has the 不可の理由 attribute."""
        return self._layer.has(self.config.fields["unseen"])

    def keeps_satellite(self) -> bool:
        """Whether the layer (as read) has the 衛星名 attribute."""
        return self._layer.has(self.config.fields["satellite"])

    def missing_ai(self, ask: bool = False) -> list[str]:
        """The AI columns the layer lacks (as read; `ask`: asked first when not read yet)."""
        return _missing_of(self._layer, self.config.fields, AREA_ROLES, ask)

    def as_kept(self, areas: list[ObsArea]) -> list[ObsArea]:
        """
        The areas as the layer keeps them: 衛星名 left out when it has no such attribute (a layer made before 2026-11-20),
        the AI result without SOURCE (before 2026-11-27).
        """
        types = self._layer.known_types()
        if types is None:
            return areas
        blank = {name: value for role, name, value in (("satellite", "satellite", ""), ("aiSource", "ai", None))
                 if self.config.fields[role] not in types}
        return _level_kept([replace(a, **blank) for a in areas] if blank else areas, self.config.fields, types)

    scoped = True

    def load(self) -> list[ObsArea]:
        """Every area. Not used by the plugin (find)."""
        return self._read("1=1")

    def find(self, image_ids: Sequence[str] = (), start: Optional[float] = None, end: Optional[float] = None) -> list[ObsArea]:
        """The areas of some images (none given: any), or of a period (their image's time, else when made)."""
        types, _ = self._layer.ready()
        f = self.config.fields
        ands = []
        if start is not None or end is not None:
            ands += RecordQuery(start=start, end=end).wheres(f, types)
        ids = [i for i in dict.fromkeys(image_ids) if i]
        if not ids:
            if not ands:
                raise EsriError("条件なしの全件取得は不可（画像・期間を指定）")
            return [a for a in self._read(" AND ".join(ands)) if area_in(a, (), start, end)]
        out: dict[str, ObsArea] = {}
        for i in range(0, len(ids), 100):
            listed = f"{f['imageId']} IN ({','.join(quote(x) for x in ids[i:i + 100])})"
            for a in self._read(" AND ".join([*ands, listed])):
                out[a.id] = a
        return [a for a in out.values() if area_in(a, ids, start, end)]

    def _read(self, where: str) -> list[ObsArea]:
        _, oid = self._layer.ready()
        f = self.config.fields
        out = []
        for feature in self.client.query_all(self.config.url, where, self.token, limit=100_000):
            a = feature.get("attributes") or {}
            rings = (feature.get("geometry") or {}).get("rings") or []
            area_id = _text(a.get(f["id"]))
            if not area_id or not rings or len(rings[0]) < 4:
                continue
            if is_number(a.get(oid)):
                self.oids[area_id] = int(a[oid])
            created = ms_of(a.get(f["created"])) or 0
            out.append(ObsArea(
                id=area_id, image_id=_text(a.get(f["imageId"])), image_name=_text(a.get(f["imageName"])),
                image_time=ms_of(a.get(f["imageTime"])), ring=rings[0], note=_text(a.get(f["note"])),
                recorded_by=_text(a.get(f["recordedBy"])), created_at=created, updated_at=ms_of(a.get(f["updated"])) or created,
                deleted_at=ms_of(a.get(f["deleted"])), unseen=_text(a.get(f["unseen"])).strip(),
                satellite=_text(a.get(f["satellite"])), ai=read_origin(a.get, f, AREA_ROLES, _text, _number_of, ms_of),
                level=classification.join(a.get(f["securityLevel"]), a.get(f["securityCategory"])),
            ))
        # 確認範囲 made before 2026-12-05 (no reason, no AI result) are not read.
        return [a for a in out if used(a)]

    def save(self, areas: list[ObsArea]) -> None:
        if not areas:
            return
        types, oid = self._layer.ready()
        # Already there but not known here (an add whose answer was lost): changed, not added again (#73). One made
        # just now (expect_new) cannot be there: not asked about (a slow server: one request, 2026-11-28).
        new = [a.id for a in areas if a.id not in self.oids and a.id not in self.new]
        self.new -= {a.id for a in areas}
        if new:
            for area_id, attrs in self.client.find(self.config.url, self.config.fields["id"], new, self.token,
                                                    out_fields=f"{self.config.fields['id']},{oid}").items():
                if is_number(attrs.get(oid)):
                    self.oids[area_id] = int(attrs[oid])
        adds = [a for a in areas if a.id not in self.oids]
        updates = [a for a in areas if a.id in self.oids]
        result = self.client.apply_edits(self.config.url, [self._feature_of(a, types, oid) for a in adds],
                                         [self._feature_of(a, types, oid) for a in updates], token=self.token, key=self.config.fields["id"])
        failed = []
        for a, r in zip(adds, result.add_results):
            if r.get("success") and is_number(r.get("objectId")):
                self.oids[a.id] = int(r["objectId"])
            elif not r.get("success"):
                failed.append((r.get("error") or {}).get("description") or "追加失敗")
        for r in result.update_results:
            if not r.get("success"):
                failed.append((r.get("error") or {}).get("description") or "更新失敗")
        if failed:
            raise EsriError(f"{len(failed)} 件をサーバーが拒否", code="E305", detail=failed[0])

    def expect_new(self, area_ids: Iterable[str]) -> None:
        """Areas made just now with ids of their own: the next save adds them without asking about them first."""
        self.new |= {i for i in area_ids if i}

    def know(self, area_ids: list[str]) -> None:
        """Asks the layer for the object ids of areas not known here (before deleting them for good)."""
        new = [i for i in area_ids if i not in self.oids]
        if not new:
            return
        _, oid = self._layer.ready()
        for area_id, attrs in self.client.find(self.config.url, self.config.fields["id"], new, self.token,
                                                out_fields=f"{self.config.fields['id']},{oid}").items():
            if is_number(attrs.get(oid)):
                self.oids[area_id] = int(attrs[oid])

    def removes_for_good(self) -> bool:
        types, _ = self._layer.ready()
        return not (self.config.soft_delete and self.config.fields["deleted"] in types)

    def remove(self, areas: list[ObsArea], now: Optional[int] = None) -> list[ObsArea]:
        marked = _marked(areas, now)
        types, _ = self._layer.ready()
        if self.config.soft_delete and self.config.fields["deleted"] in types:
            self.save(marked)
            return marked
        ids = [self.oids[a.id] for a in areas if a.id in self.oids]
        failed: set[int] = set()
        reason = ""
        if ids:
            # Each one deleted or not on its own: those the server kept stay known, and the person is told (#81).
            for r in self.client.delete_features(self.config.url, ids, token=self.token):
                if not r.get("success") and is_number(r.get("objectId")):
                    failed.add(int(r["objectId"]))
                    reason = reason or (r.get("error") or {}).get("description") or ""
        for a in areas:
            if self.oids.get(a.id, -1) not in failed:
                self.oids.pop(a.id, None)
        if failed:
            raise EsriError(f"不可範囲・誤検出 {len(failed)} 件の削除をサーバーが拒否", code="E305", detail=reason)
        return []


#: The local table's attribute names (the default role names; the individuals' details as JSON in MEMBER_INFO).
DEFAULT_LOCAL_FIELDS = {"path": "PATH", "levels": "LEVELS", "nameLabel": "NAME_LABEL", "members": "MEMBERS", "specs": "SPECS",
                        "photos": "PHOTOS", "activities": "ACTIVITIES", "order": "SORT_ORDER", "memberInfo": "MEMBER_INFO", "id": "CLASS_ID",
                        "plan": "PART_PLAN", "fields": "SPEC_FIELDS", "parentNameLevels": "PARENT_NAME_LEVELS"}


def _list(text: Any) -> list[str]:
    return [s.strip() for s in re.split(r"[,、\n]", _text(text)) if s.strip()]


def _replace(mine: dict, read: dict) -> None:
    """`mine` made `read` (the same dict kept: others may hold it)."""
    mine.clear()
    mine.update(read)


def _json_of(text: Any, read):
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return read(json.loads(text)) or None
    except ValueError:
        return None


def _order_of(v: Any) -> Optional[float]:
    if is_number(v):
        return float(v)
    if isinstance(v, str) and v.strip():
        try:
            return float(v)
        except ValueError:
            return None
    return None


def _lines(v: Any) -> list[str]:
    return [p for p in re.split(r"\s*\n\s*", _text(v)) if p]


def _with_length(specs: Optional[dict[str, str]], a: dict[str, Any], f: dict[str, str]) -> Optional[dict[str, str]]:
    """
    The specifications with the row's LENGTH_M as their 全長 when it says
    another number (set in ArcGIS Pro or SQL: it wins); SPECS's text kept
    when it says the same number (「約 248」).
    """
    v = a.get(f["length"]) if f.get("length") else None
    if not is_number(v) or v <= 0 or spec_number((specs or {}).get(LENGTH_SPEC)) == float(v):
        return specs
    return {**(specs or {}), LENGTH_SPEC: js_string(v)}


def _length_of(specs: Optional[dict[str, str]]) -> Optional[float]:
    """LENGTH_M of a class or an individual: the number its own 全長 says (None: empty)."""
    return spec_number((specs or {}).get(LENGTH_SPEC))


def _taxon_of_row(a: dict[str, Any], f: dict[str, str]) -> Taxon:
    members = _list(a.get(f["members"])) or None
    info = None
    if f.get("memberInfo"):
        # {name: {specs, photos, note, id}}: the details of the individuals that have some.
        details = _json_of(a.get(f["memberInfo"]), lambda v: v if isinstance(v, dict) else None) or {}
        _, info = members_of([{**v, "name": k} for k, v in details.items() if isinstance(v, dict)])
    return Taxon(
        path=path_of(_text(a.get(f["path"]))),
        levels=_list(a.get(f["levels"])) or None,
        name_label=_text(a.get(f["nameLabel"])).strip() or None,
        members=members,
        specs=_with_length(_json_of(a.get(f["specs"]), specs_of), a, f),
        photos=_lines(a.get(f["photos"])) or None,
        activities=_list(a.get(f["activities"])) or None,
        member_info=info,
        plan=plan_of(_text(a.get(f["plan"]))) if f.get("plan") else None,
        id=(_text(a.get(f["id"])).strip() or None) if f.get("id") else None,
        fields=_fields_of(a.get(f["fields"])) if f.get("fields") else None,
        parent_name_levels=(_list(a.get(f["parentNameLevels"])) or None) if f.get("parentNameLevels") else None,
    )


def _fields_of(text: Any) -> Optional[list[SpecField]]:
    """A class's or an individual's own specification fields as kept (SPEC_FIELDS: JSON)."""
    return _json_of(text, lambda v: spec_fields_of(v, [], marks=True))


def _fields_text(fields: Optional[list[SpecField]]) -> str:
    return json.dumps(fields_json(fields), ensure_ascii=False, separators=(",", ":")) if fields else ""


def _seen(row: dict[str, Any], order: str) -> dict[str, Any]:
    """A row's attributes as they compare with those read (`order`: its SORT_ORDER's name, a number; the others their text)."""
    return {k: (_order_of(v) if k == order else _text(v)) for k, v in row.items()}


def _added(layer: "_EsriLayer", rows: dict[str, dict[str, Any]]) -> dict[str, tuple[str, int]]:
    """Who added each row and when, by its tracking fields (editTracking)."""
    fields = tracked_fields(layer.known_types() or {})
    by, at = (fields.get(role, ("", ""))[0] for role in ("createdBy", "createdAt"))
    return {key: (_text(row.get(by)).strip(), _ms_of(row.get(at))) for key, row in rows.items()}


def _ms_of(value: Any) -> int:
    """A date as a row read has it (_seen: its text), in ms (0: none)."""
    text = _text(value).strip()
    return int(text) if text.isdigit() else ms_of(text) or 0


def _edits(rows: dict[str, dict], oids: dict[str, int], read: dict[str, dict], order: str) -> tuple[list[str], dict[str, dict], list[int]]:
    """The rows to add (their keys), what to change of the others (_differing) and the object ids to delete, for a table to have `rows`."""
    differing = {k: _differing(row, read.get(k), order) for k, row in rows.items() if k in oids}
    return [k for k in rows if k not in oids], {k: row for k, row in differing.items() if row}, [i for k, i in oids.items() if k not in rows]


def _reason(result: dict[str, Any]) -> str:
    """Why the server refused a row, in its own words ("": not said)."""
    return (result.get("error") or {}).get("description") or ""


def _forget(oids: dict[str, int], read: dict[str, dict], keys: Iterable[str]) -> None:
    for k in keys:
        del oids[k]
        read.pop(k, None)


def _differing(row: dict[str, Any], seen: Optional[dict[str, Any]], order: str) -> dict[str, Any]:
    """The attributes of a row to write that differ from it as read (`seen`, as _seen; None: not read, all of them)."""
    if seen is None:
        return dict(row)
    now = _seen(row, order)
    return {k: v for k, v in row.items() if now[k] != seen.get(k, None if k == order else "")}


def _row_of_taxon(t: Taxon, i: int, f: dict[str, str]) -> dict[str, Any]:
    out = {
        f["path"]: kind_of(t.path), f["levels"]: ",".join(t.levels or []), f["nameLabel"]: t.name_label or "",
        f["members"]: ",".join(t.members or []), f["specs"]: json.dumps(t.specs, ensure_ascii=False, separators=(",", ":")) if t.specs else "",
        f["photos"]: "\n".join(t.photos or []), f["activities"]: ",".join(t.activities or []), f["order"]: i,
    }
    if f.get("id"):
        out[f["id"]] = t.id or ""
    if f.get("length"):
        out[f["length"]] = _length_of(t.specs)
    if f.get("plan"):
        out[f["plan"]] = plan_json(t.plan)
    if f.get("fields"):
        out[f["fields"]] = _fields_text(t.fields)
    if f.get("parentNameLevels"):
        out[f["parentNameLevels"]] = ",".join(t.parent_name_levels or [])
    if f.get("memberInfo"):
        details = {}
        for m in t.members or []:
            j = t.member(m).to_json(True)
            if isinstance(j, dict):
                j.pop("name", None)
                details[m] = j
        out[f["memberInfo"]] = json.dumps(details, ensure_ascii=False, separators=(",", ":")) if details else ""
    return out


def _member_of_row(a: dict[str, Any], f: dict[str, str], member_id: str, name: str) -> Member:
    """An individual as its row in a table of individuals says (ALIASES back into its 別名)."""
    specs = dict(_with_length(_json_of(a.get(f["specs"]), specs_of), a, f) or {}) if f.get("specs") else {}
    aliases = split_list(_text(a.get(f["aliases"]))) if f.get("aliases") else []
    if aliases:
        specs[ALIAS_FIELD] = "、".join(aliases)
    photos = _lines(a.get(f["photos"])) if f.get("photos") else []
    note = _text(a.get(f["note"])).strip() if f.get("note") else ""
    return Member(name, specs or None, photos or None, note or None, member_id, _fields_of(a.get(f["fields"])) if f.get("fields") else None,
                  plan_of(_text(a.get(f["plan"]))) if f.get("plan") else None)


def _row_of_member(path: list[str], m: Member, i: int, f: dict[str, str]) -> dict[str, Any]:
    """An individual's row in a table of individuals (its 別名 in ALIASES, comma separated; the rest of its specs as JSON)."""
    specs = dict(specs_of(m.specs) or {})
    aliases = split_list(specs.pop(ALIAS_FIELD, ""))
    out = {
        f["id"]: m.id, f["path"]: kind_of(path), f["name"]: m.name, f["aliases"]: ",".join(aliases),
        f["specs"]: json.dumps(specs, ensure_ascii=False, separators=(",", ":")) if specs else "",
        f["photos"]: "\n".join(m.photos or []), f["note"]: (m.note or "").strip(), f["order"]: i,
    }
    if f.get("length"):
        out[f["length"]] = _length_of(specs)
    if f.get("fields"):
        out[f["fields"]] = _fields_text(m.fields)
    if f.get("plan"):
        out[f["plan"]] = plan_json(m.plan)
    return out


class EsriTaxonomyStore:
    """
    A classification in an Esri table (one row per class, shared by everyone using the store); `changes`: the tables of
    what was changed of it (`dataChanges`), for the former names of its classes.
    """

    def __init__(self, config: TaxonomyTableConfig, client: EsriClient, label: str, token: Optional[str] = None,
                 changes: Optional[DataChanges] = None):
        self.config = config
        self.changes = changes
        self.client = client
        self.label = label
        self.token = token
        #: The object id of each class's row (by its kind).
        self.oids: dict[str, int] = {}
        #: Each class's row as read (or last saved here): only rows changed here are sent (#74).
        self.rows: dict[str, dict[str, Any]] = {}
        #: The 分類 ID of the classes renamed or moved, until the server took it.
        self._sending: dict[str, str] = {}
        self._fields_row: tuple[Optional[int], Optional[list[SpecField]]] = (None, None)
        self._loaded = False
        self._layer = _EsriLayer(client, config.url, token, "分類の表", [config.fields["path"]])
        m = config.members
        self._members = _EsriLayer(client, m.url, token, "個体の表", [m.fields["id"], m.fields["path"], m.fields["name"]]) if m else None
        #: The table of individuals: each row's object id and attributes as read (or last saved here) by MEMBER_ID, and
        #: the id of each individual by (its class's kind, its name).
        self.member_oids: dict[str, int] = {}
        self.member_rows: dict[str, dict[str, Any]] = {}
        self.member_ids: dict[tuple[str, str], str] = {}
        #: The classes and individuals someone else had deleted, found by the last save (to be read again), and those of
        #: them it had something to change of besides their place.
        self.gone: list[str] = []
        self._lost: list[str] = []

    #: The same classification for everyone using the store (its records' 分類 ID are everyone's).
    shared = True

    @property
    def keeps_members(self) -> bool:
        return self._members is not None

    @property
    def keeps_class_ids(self) -> bool:
        """
        Whether the table keeps 分類 ID (CLASS_ID, 2026-12-01), as read
        (nothing is asked here: False before it was read): without it the
        ids are the paths' (not kept across a rename).
        """
        types = self._layer.known_types()
        return types is not None and self.config.fields.get("id") in types

    def load(self) -> Optional[list[Taxon]]:
        """
        The classification in the table (None: no class row). The rows known
        here (oids, rows, member_*) are replaced only once every table is read:
        a read that fails half way leaves those of the last one, so a save
        after it does not delete the rows it did not get to.
        """
        _, oid = self._layer.ready()
        f = self.config.fields
        rows: list[tuple[Taxon, float]] = []
        oids: dict[str, int] = {}
        kept: dict[str, dict[str, Any]] = {}
        fields_row = self._fields_row
        for feature in self.client.query_all(self.config.url, "1=1", self.token, geometry=False, limit=100_000):
            a = feature.get("attributes") or {}
            if _text(a.get(f["path"])) == FIELDS_ROW:
                fields_row = (int(a[oid]) if is_number(a.get(oid)) else None, _json_of(a.get(f["specs"]), lambda v: spec_fields_of(v, [])))
                continue
            path = path_of(_text(a.get(f["path"])))
            if not path:
                continue
            if is_number(a.get(oid)):
                oids[kind_of(path)] = int(a[oid])
            order = _order_of(a.get(f["order"]))
            taxon = _taxon_of_row(a, f)
            kept[kind_of(path)] = _seen({k: v for k, v in a.items() if k != oid}, f["order"])
            # The first class is saved as 0: only a missing order goes after the rest.
            rows.append((taxon, order if order is not None else len(rows)))
        taxa: Optional[list[Taxon]] = None
        members = None
        if rows:
            rows.sort(key=lambda r: r[1])
            taxa = with_ids(normalize(t for t, _ in rows))
            # A class kept before ids (CLASS_ID empty) has its path's id: not a change to send on its own.
            keeps_ids = self.keeps_class_ids
            for t in taxa:
                seen = kept.get(kind_of(t.path))
                if seen is not None and keeps_ids and not seen.get(f["id"]):
                    seen[f["id"]] = t.id
            if self._members is not None:
                taxa, members = self._load_members(taxa)
        _replace(self.oids, oids)
        _replace(self.rows, kept)
        self._sending = {}
        self._fields_row = fields_row
        if members is not None:
            for mine, read in zip((self.member_oids, self.member_rows, self.member_ids), members):
                _replace(mine, read)
        self._loaded = True
        return taxa

    def former(self) -> FormerNames:
        """What its classes were called before (merged, renamed, moved); none without the tables of the changes."""
        return self.changes.former() if self.changes is not None else NO_NAMES

    def keep_former(self, path: Sequence[str], to: Sequence[str], rows: int) -> None:
        """A class was renamed or moved (saved already), with this many records: kept as its former name."""
        if self.changes is not None:
            self.changes.renamed(path, to, rows)

    def added(self) -> tuple[dict[str, tuple[str, int]], dict[str, tuple[str, int]]]:
        """Who added each class (by its kind) and individual (by its 個体 ID) and when (ms; 0: not said), as the rows last read say."""
        return _added(self._layer, self.rows), _added(self._members, self.member_rows) if self._members is not None else {}

    def _load_members(self, taxa: list[Taxon]) -> tuple[list[Taxon], tuple[dict, dict, dict]]:
        """The classification with what the table of individuals says: each individual's details and id; one it has
        and MEMBERS has not (added there by this version, removed by an older one) comes after the class's others.
        With the individuals' rows as read (member_oids, member_rows, member_ids: taken by load)."""
        mc = self.config.members
        _, oid = self._members.ready()
        f = mc.fields
        member_oids: dict[str, int] = {}
        member_rows: dict[str, dict[str, Any]] = {}
        member_ids: dict[tuple[str, str], str] = {}
        found: list[tuple[str, str, Member, float]] = []
        for feature in self.client.query_all(mc.url, "1=1", self.token, geometry=False, limit=100_000):
            a = feature.get("attributes") or {}
            member_id = _text(a.get(f["id"])).strip()
            path = path_of(_text(a.get(f["path"])))
            name = segment_name(_text(a.get(f["name"])))
            if not member_id or not path or not name or not is_number(a.get(oid)) or member_id in member_oids:
                continue
            member_oids[member_id] = int(a[oid])
            member_rows[member_id] = _seen({k: v for k, v in a.items() if k != oid}, f["order"])
            key = (kind_of(path), name)
            # The same individual twice (added by two people at once): the first is kept, the other deleted at the next save.
            if key in member_ids:
                continue
            member_ids[key] = member_id
            order = _order_of(a.get(f["order"]))
            found.append((key[0], name, _member_of_row(a, f, member_id, name), order if order is not None else 1e12))
        by_kind = {kind_of(t.path): t for t in taxa}
        for kind, name, member, _ in sorted(found, key=lambda r: r[3]):
            t = by_kind.get(kind)
            if t is None:
                continue  # A class no longer there: its individuals' rows go with the next save.
            if name not in (t.members or []):
                t.members = [*(t.members or []), name]
            t.member_info = {**(t.member_info or {}), name: member}
        # Those with no row yet (MEMBERS only) get their id now: a rename before their first save keeps it.
        for t in taxa:
            for name in t.members or []:
                if not t.member(name).id:
                    member_id = member_ids.setdefault((kind_of(t.path), name), new_member_id())
                    t.member_info = {**(t.member_info or {}), name: Member(name, id=member_id)}
        return taxa, (member_oids, member_rows, member_ids)

    def save(self, taxa: list[Taxon]) -> None:
        """
        The table as `taxa` say. Of a class only the attributes changed here are sent: what someone else changed of it
        since stays (2026-12-28: a class added moved the ones after it, and each went back to what it was when read).
        """
        types, oid = self._layer.ready()
        f = self.config.fields
        everything = normalize(taxa)
        self.gone, self._lost = [], []
        # Rows added by an earlier save whose answer was lost (or by someone else, the same class): changed, not added (#73).
        new = [kind_of(t.path) for t in everything if kind_of(t.path) not in self.oids]
        known = {i: kind for kind, i in self.oids.items()}
        if new:
            for kind, a in self.client.find(self.config.url, f["path"], new, self.token, out_fields=f"{f['path']},{oid}").items():
                if is_number(a.get(oid)):
                    if int(a[oid]) in known:
                        self._rekey(known[int(a[oid])], kind)
                    else:
                        self.oids[kind] = int(a[oid])
        moved = self._keep_rows(everything)
        rows = {kind_of(t.path): {k: v for k, v in _row_of_taxon(t, i, f).items() if k in types} for i, t in enumerate(everything)}
        failed: list[str] = []
        lost = self._apply(self.config.url, oid, f["order"], rows, self.oids, self.rows, "", failed)
        for kind in lost:
            # Only the class above was renamed or moved: its new path is nothing changed of this one.
            above, _, name = kind.rpartition(SEPARATOR)
            if above in moved and moved.get(kind) == SEPARATOR.join((moved[above], name)):
                lost[kind].pop(f["path"], None)
                lost[kind].pop(f["id"], None)
        self._changed_since(lost, f["order"])
        if self._members is not None:
            self._save_members(everything, failed)
        if self._lost:
            raise EsriError(f"「{'」「'.join(self._lost[:3])}」は他の人が削除済み", code="E302", detail=failed[0] if failed else "")
        if failed:
            raise EsriError(f"分類 {len(failed)} 件をサーバーが拒否", code="E305", detail=failed[0])

    def _keep_rows(self, taxa: list[Taxon]) -> dict[str, str]:
        """
        The classes renamed or moved keep their rows, found by their 分類 ID: deleted and added again (as before 2026-12-31)
        they, and every class below, had whoever renamed them as 作成者 and that day as 作成日時. Their kinds before, by
        those now. Without 分類 ID in the table, or with a row there already at the new path, they go the old way.
        """
        id_field = self.config.fields.get("id")
        ids = {kind: row.get(id_field) or self._sending.get(kind) for kind, row in self.rows.items() if kind in self.oids}
        was = {i: kind for kind, i in ids.items() if i}
        moved = {}
        for t in taxa:
            kind = kind_of(t.path)
            if t.id in was and kind not in self.oids:
                moved[kind] = was.pop(t.id)
        for kind, before in moved.items():
            self._rekey(before, kind)
        return moved

    def _rekey(self, before: str, kind: str) -> None:
        """
        A class's row is now that of `kind`. Its path is sent until the server took it (an answer lost, a rename given up), and its 分類 ID with
        it: a row kept before ids has none, and the id read for it is that of the path it had.
        """
        f, row = self.config.fields, self.rows.pop(before, {})
        self.oids[kind] = self.oids.pop(before)
        self._sending[kind] = row.get(f.get("id")) or self._sending.pop(before, "")
        self.rows[kind] = {k: v for k, v in row.items() if k not in (f["path"], f.get("id"))}

    def _apply(self, url: str, oid: str, order: str, rows: dict[str, dict], oids: dict[str, int], read: dict[str, dict], what: str,
               failed: list[str]) -> dict[str, dict]:
        """
        A table's rows as wanted (`rows` by key): those without an object id added, the others' attributes that differ
        from them as `read` changed, those not wanted deleted. `oids` and `read` are as the server took it; what it
        refused goes to `failed` (`what`: 「個体の」). The rows to change that someone had deleted, with what was to change.
        """
        adds, updates, deletes = _edits(rows, oids, read, order)
        if not (adds or updates or deletes):
            return {}
        result = self.client.apply_edits(url, [{"attributes": rows[k]} for k in adds],
                                         [{"attributes": {**row, oid: oids[k]}} for k, row in updates.items()], deletes, token=self.token)
        for k, r in zip(adds, result.add_results):
            if r.get("success") and is_number(r.get("objectId")):
                oids[k] = int(r["objectId"])
                read[k] = _seen(rows[k], order)
            elif not r.get("success"):
                failed.append(_reason(r) or f"{what}追加失敗")
        refused = {}
        for k, r in zip(updates, result.update_results):
            if r.get("success"):
                read[k] = _seen(rows[k], order)
            else:
                refused[k] = _reason(r) or f"{what}更新失敗"
        kept = {int(r["objectId"]) for r in result.delete_results if not r.get("success") and is_number(r.get("objectId"))}
        there = self._there(url, oid, [*kept, *(oids[k] for k in refused)])
        if kept & there:
            failed.append(f"{what}削除失敗")
        lost = {k: updates[k] for k in refused if oids[k] not in there}
        failed += [why for k, why in refused.items() if k not in lost]
        # Rows the server did not delete stay known (deleted again with the next save), but for those already gone.
        _forget(oids, read, {*lost, *(k for k, i in oids.items() if i in set(deletes) - (kept & there))})
        return lost

    def _there(self, url: str, oid: str, ids: list[int]) -> set[int]:
        """Those of the rows the server refused to change that are still in the table (the others someone deleted)."""
        found: set[int] = set()
        for i in range(0, len(ids), DELETE_BATCH):
            where = f"{oid} IN ({','.join(str(n) for n in ids[i:i + DELETE_BATCH])})"
            for feature in self.client.query_all(url, where, self.token, out_fields=oid, geometry=False):
                found.add(int(feature["attributes"][oid]))
        return found

    def _changed_since(self, lost: dict[str, dict], order: str) -> None:
        """Classes (or individuals) to change that someone had deleted: E302 only for those changed in more than their
        place among the others (what was changed of them has nowhere to go)."""
        self.gone += lost
        self._lost += [name for name, row in lost.items() if set(row) - {order}]

    def _save_members(self, taxa: list[Taxon], failed: list[str]) -> None:
        """The table of individuals as the classification says: rows added, changed and deleted (only those changed
        here are sent; an individual someone else just added is found and changed, not added twice)."""
        mc = self.config.members
        types, oid = self._members.ready()
        f = mc.fields
        wanted: dict[str, dict[str, Any]] = {}
        for t in taxa:
            kind = kind_of(t.path)
            for i, name in enumerate(t.members or []):
                m = t.member(name)
                member_id = m.id or self.member_ids.get((kind, name)) or new_member_id()
                if member_id in wanted:  # The same id twice (a copied class): the second is another individual.
                    member_id = new_member_id()
                self.member_ids[(kind, name)] = member_id
                row = _row_of_member(t.path, replace(m, name=name, id=member_id), i, f)
                wanted[member_id] = {k: v for k, v in row.items() if k in types}
        new = [k for k in wanted if k not in self.member_oids]
        if new:
            names = [wanted[k][f["name"]] for k in new]
            have = self.client.find(mc.url, f["name"], names, self.token, out_fields="*")
            for k in new:
                a = have.get(wanted[k][f["name"]])
                other = _text((a or {}).get(f["id"])).strip()
                if (a and is_number(a.get(oid)) and other and other not in self.member_oids and other not in wanted
                        and _text(a.get(f["path"])) == wanted[k][f["path"]]):
                    row = wanted.pop(k)
                    row[f["id"]] = other
                    wanted[other] = row
                    self.member_oids[other] = int(a[oid])
                    self.member_rows[other] = _seen({x: v for x, v in a.items() if x != oid}, f["order"])
                    self.member_ids[(row[f["path"]], row[f["name"]])] = other

        lost = self._apply(mc.url, oid, f["order"], wanted, self.member_oids, self.member_rows, "個体の", failed)
        for key in [key for key, k in self.member_ids.items() if k not in self.member_oids and k not in wanted]:
            del self.member_ids[key]
        self._changed_since({f"{wanted[k][f['path']]} / {wanted[k][f['name']]}": row for k, row in lost.items()}, f["order"])

    def lacks(self, role: str) -> Optional[str]:
        """The attribute of a role the table does not have (its classes' values for it are not saved), else None."""
        types, _ = self._layer.ready()
        name = self.config.fields.get(role)
        return name if name and name not in types else None

    def lacks_member(self, role: str) -> Optional[str]:
        """The attribute of a role the table of individuals does not have (not saved), else None (also with no such table)."""
        if self._members is None:
            return None
        types, _ = self._members.ready()
        name = self.config.members.fields.get(role)
        return name if name and name not in types else None

    def load_fields(self) -> Optional[list[SpecField]]:
        # Read with the classes.
        if not self._loaded:
            self.load()
        return self._fields_row[1]

    def save_fields(self, fields: list[SpecField]) -> None:
        types, oid = self._layer.ready()
        f = self.config.fields
        if f["specs"] not in types:
            raise EsriError(f"分類の表に必要な項目なし（管理者に連絡: {f['specs']}）", code="E704")
        row_oid = self._fields_row[0]
        row = {"attributes": {f["path"]: FIELDS_ROW, f["specs"]: json.dumps([x.to_json() for x in fields], ensure_ascii=False, separators=(",", ":")),
                              **({oid: row_oid} if row_oid is not None else {})}}
        if row_oid is not None:
            result = self.client.apply_edits(self.config.url, updates=[row], token=self.token)
            first = (result.update_results or [None])[0]
        else:
            result = self.client.apply_edits(self.config.url, adds=[row], token=self.token)
            first = (result.add_results or [None])[0]
        if not first or not first.get("success"):
            raise EsriError(code="E305", detail="諸元の項目: " + (((first or {}).get("error") or {}).get("description") or "応答なし"))
        new_oid = row_oid if row_oid is not None else (int(first["objectId"]) if is_number(first.get("objectId")) else None)
        self._fields_row = (new_oid, list(fields))


def taxonomy_json(taxa: list[Taxon]) -> list[dict[str, Any]]:
    """A classification as the viewer writes a flat list."""
    return [t.to_json() for t in normalize(taxa)]


__all__ = [
    "LOCAL_LABEL", "LocalObservationStore", "LocalAreaStore", "LocalTaxonomyStore", "LocalPhotoStore", "EsriObservationStore",
    "EsriAreaStore", "EsriTaxonomyStore", "is_local_photo", "photo_url", "taxa_from_json", "taxonomy_json",
]
