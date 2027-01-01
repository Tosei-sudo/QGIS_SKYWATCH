"""
The observations for scripts (the viewer's script/observations.ts), as
`plugin.api` gives them to the Python console and Processing scripts: the
records, things (with their flows), images and 不可範囲 read; records
and 不可範囲 added, changed and deleted; the candidates of the same
thing at a place; the report. Records come out as dicts with ISO times, as
the viewer's scripts see them.

`run(description, work)` runs what asks the store (the QGIS side: at once
for the local GeoPackage, in a task for an Esri store, waiting for it). The
viewer asks once a run before a script writes; here the person runs the
code in their own console, so it does not.

A shared (Esri) store is not read whole (scope.py, 2026-11-18): what a
function needs is asked of it (the records of an image, a thing, a class or
a period); `observations()` with nothing to limit it is refused there.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence

from .areas import ObsArea, box_ring, is_box, ring_km2
from .book import ObservationBook
from .candidates import candidate_state
from .flows import ObjectFlow, living, time_key
from .geo import js_round
from .. import classification
from ..time_text import parse_time
from .model import Observation, quantity_of, read_kind_of
from .report import ReportOptions
from .scope import RecordQuery
from .taxonomy import ALIAS_FIELD as _ALIAS, Taxon as _Taxon, find as _find, find_member as _find_member, kind_of, path_of, split_list as _split_list, within
from ..door import lazy

# What the rest of the plugin imports of 観測記録 (its door, docs/architecture.md R2).
if TYPE_CHECKING:  # the door (core/door.py): each name is imported from its module when first taken
    from . import place_cache, record_import, taxonomy_import
    from .ai_origin import (
        AI_DETECTED, AI_EXTERNAL, AI_REJECTED, AiOrigin, CONTINUED_AT_CHECK, EXTERNAL_READING, of_layer_run, origin_label, origin_text,
        score_text, unlooked,
    )
    from . import external_import
    from .import_target import import_file, ImportTarget, read_data, result_path, store_config, write_result
    from .alert_mail import build_mail
    from .alerts import (
        AlertSettings, AREA_USES, area_use_of, DEFAULT_COUNTRY_FIELDS, DEFAULT_PLACE_FIELDS, load_geofences, load_named_areas, LogRow,
        Moment, NamedArea, poll_log, rings_box, USE_BOTH, USE_INTEREST, USE_PLACE,
    )
    from .areas import area_label, covering_areas
    from .activity_merge import ActivityShift, merged_later, plan_words, word_refusal
    from .class_ids import ClassIndex, ClassMark, MarkQuery, MemberIds, candidates_fix, class_fix, member_fix, plain_kind
    from .class_merge import BOTH, CLASS as CLASS_ROW, MEMBER as MEMBER_ROW, MergePlan, RecordReturn, RecordShift, plan_merge, rows_of, shifted, taxa_of, without
    from .data_changes import (
        ACTIVITY_MERGE, ACTIVITY_RELABEL, CLASS_MERGE, CLASS_RELABEL, CLASS_RENAME, DATA_FIX, DATA_NUMBER, MEMBER_MERGE, DONE as CHANGE_DONE, DataChanges, RUNNING as CHANGE_RUNNING, UNDOING as CHANGE_UNDOING, UNDONE as CHANGE_UNDONE,
        REVIEW_KEEP, REVIEW_START, VALUES_MAX, former_or_none,
    )
    from .former_names import FormerNames, MemberPair, NamePair, NO_NAMES, ThingPair, WordPair, renamed as renamed_kind
    from .relabel import Into, MadeClass, Relabel, RelabelPlan, ThingsOf, made_class, members_query, moved_members, name_taken, new_path, own_names, plan_relabel
    from .member_merge import Individual, MemberShift, individuals_of, plan_members, plan_things
    from .shift import Shift
    from .assignments import Assignment, progress_of, progress_text, same_person, STATUSES, update, with_status, work_text
    from .book import FormValues, joined_image, NO_BUILDING, ObservedImage
    from .candidates import (
        CANDIDATES_MAX, KindCandidate, OUTSIDE as CANDIDATE_OUTSIDE, SETTLED as CANDIDATE_SETTLED, UNSETTLED as CANDIDATE_UNSETTLED,
        candidates_json, candidates_of, common_kind, full_text as candidates_full_text, kept_candidates, kind_label,
        names_text as candidate_names, open_candidates, same_root as same_candidate_root, settled_by, toggled as toggled_candidates,
    )
    from .csv import csv_file_name, local_time, observations_csv
    from .activities import ActivityRow, activity_entries, activity_names, activity_text
    from .drafts import KIND, OutboxDrafts
    from .export import (
        BASES, ExportContext, ExportFilter, ExportSettings, FENCE_SOURCES, items_of, PLACE_SOURCES, render, select_records,
        settings_for,
    )
    from .flows import (
        absent_word_of, CarryOver, carried_places, ends_of, flow_of, flows, heading_text, MatchCandidate, Measure, away_ids, now_ms, outline_of,
        side_points, two_point,
    )
    from .gaps import GapsUnread
    from .geo import bearing, get_distance, km_text
    from .glossary import Glossary, load_glossary, NO_GLOSSARY, Suggestion, Variant
    from .image_time import image_time
    from .mine import is_mine, my_names
    from .model import absent_word, GONE, AWAY, NO_PIXEL, quantity_mark, quantity_of, read_quantity, state_text, UNSEEN, unseen_label
    from ..listed_image import ListedImage
    from .offline_stores import OfflineAreaStore, OfflineObservationStore, upload_drafts
    from .org_scope import classes_up, OrgScope, org_scope, orgs_with_classes
    from .outline import (
        aligned as plan_aligned, area as plan_area, box as plan_box, circle as plan_circle, corners_of as plan_corners, tidy as plan_tidy,
    )
    from .output import observation_layers, ObservationLayer
    from .parts import (
        angle_text, BACKS, change_text as part_change_text, changed as part_changed, copied_part, DEFAULT_STATE_COLORS, front_of,
        end_names, on_rail as parts_on_rail, pos_note, pos_text, read_pos, stops_of,
        match as match_parts, new_part_id, OTHER_STATE_COLOR, PartDef, PartValue, Plan, PLAN_LIMIT, plan_at, plan_diff, PlanDiff, plan_json, PlanOf,
        read_angle, SHAPES as PART_SHAPES,
        same_state as same_part_state, state_sets, TEMPLATES as PLAN_TEMPLATES, template_of, turned, value_text as part_text,
        values_json as parts_values_json, values_of as parts_values_of, values_text as parts_text, definitions_at,
    )
    from .part_stats import (
        NowRow, now_table, PartBoard, part_changes, UNITS as PART_UNITS, classes_with_parts, part_board,
    )
    from .repository import AlertLogRepository, AssignmentRepository
    from .place_cache import areas_at, points_of
    from .record_import import SourceRow
    from .report import marked_page as marked_report, report_file_name, report_level, ReportSelection
    from .satellites import clean, load_satellite_choices, NO_CHOICES, satellite_in_metadata, SatelliteChoices
    from .scope import IN_CHUNK, envelope, inside, kind_condition, merged, time_condition, written_condition
    from .setup import LOCAL_LABEL, managed_table, store_sets, store_vocabulary, StoreSet
    from .similar import ANGLES_ALL, ANGLES_NEAR, Cancelled, find_similar
    from .size_match import candidate_text as size_candidate_text, SizeCandidate
    from .stamps import default_count, entry_of, Layout, MOST, Sample, sample_of, sample_text, StampEntry
    from .stores import EsriObservationStore, EsriTaxonomyStore, is_local_photo, LocalAreaStore, LocalObservationStore, LocalPhotoStore, photo_url
    from .taxonomy import (
        activities_at, ALIAS_FIELD, children_of, class_by_name, default_class_id, FieldAt, FIELDS_ROW, fields_at, find, find_member, inherited_fields, level_name, Member,
        member_index, member_names, member_photos_at, member_specs_at, MemberHit, name_label_of, nest, photos_at, same_name, spec_text,
        SpecField, specs_at, split_list, Taxon,
    )
    from .unmeasured import count_by as unmeasured_by, find_unmeasured, measured_before, points_of as outline_points, Unmeasured
    from .alerts import (
        AlertItem, OBJECT_LAYERS, select as alert_select, write_file as alert_write_file, build_lines, earlier_query, history_query,
        layer_key_problems, load_rules, manual_items, name_places, near_countries_in, near_in, new_batch as new_alert_batch, object_keys, report_text,
        reported_ids, reported_times, corrected as alert_corrected, score_note, uses_source, ITEM_BUILDING_CHANGE, ranked as alert_ranked,
        item_level as alert_item_level,
    )
    from .alert_buildings import change_items as alert_change_items, pick_changes as alert_pick_changes
    from .alert_sensors import (
        forget_satellite_rows, load_satellite_rows as alert_load_satellite_rows, needs as alert_sensor_needs,
        read_sensors as alert_read_sensors, sensor_note as alert_sensor_note, sensor_of as alert_sensor_of,
    )
    from .assignments import (
        DONE, UNWORKED, roots_text as assignment_roots_text, holder_of, holders_of, is_shared, is_stale, open_elsewhere, own_row,
        roots_by_person, TakenError, work_state,
    )
    from .self_check import AiMatch, CHECK_LABELS, IMPOSSIBLE_MOVE, UNHANDLED, CheckResult, CheckSettings, Finding as CheckFinding, check_image, conflicts_with
    from . import reviews
    from .review_flow import superseded as reviews_superseded
    from .stores import ReviewTaken
    from .continuation import AUTO, CANDIDATE, SAME_IMAGE_RULES, Continuation, Found as ContinuationFound, class_relation, continuations
    from . import lineup
    from .unclassed import UnclassedThing
    from .thing_title import OWN_NAMES, ClassNames
    from .same_thing import Across as ThingAcross, Identified, SAID, SPLIT, WHOLE, name_key as spellings_key, root_of as large_class, same_writing
    from .thing_removal import deleted_together, question as thing_removal_question, summarize as thing_removal_summary
    from .export import file_name_of
    from .first_confidence import check_first_confidences
    from .handover import (
        HOUR_MS, HandoverData, handover_text, level_of as handover_level, write_file as handover_write_file, keep_memo, last_memo, open_requests,
    )
    from .image_time import ORIGINS as IMAGE_TIME_ORIGINS
    from .mine import (
        DEFAULT_DAYS, ImageRow, MineFilter, by_image, changed_by_other, roots_text as mine_roots_text,
        select as mine_select, observer_names, root_of, since_of,
    )
    from .satellites import ORIGINS as SATELLITE_ORIGINS
    from .similar import Found as SimilarFound, gray_of, half_sizes

__getattr__, __dir__ = lazy(__name__)


def _iso(t: Optional[float]) -> Optional[str]:
    if t is None or not math.isfinite(t):
        return None
    return datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(t) % 1000:03d}Z"


def _num(v: Any, name: str, low: float = -math.inf, high: float = math.inf) -> float:
    try:
        n = float(v) if isinstance(v, (int, float, str)) and not isinstance(v, bool) and str(v).strip() != "" else None
    except ValueError:
        n = None
    if n is None or not math.isfinite(n):
        raise TypeError(f"{name} は数値で指定")
    if n < low or n > high:
        raise ValueError(f"{name} は {low:g}〜{high:g} の範囲で指定")
    return n


def _maybe_num(v: Any, name: str, low: float = -math.inf, high: float = math.inf) -> Optional[float]:
    return None if v is None or v == "" else _num(v, name, low, high)


def _quantity(v: Any) -> Optional[int]:
    """数量 as a script gives it: a whole number of 1 or more, or None (one thing)."""
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or v < 1:
        raise ValueError("quantity は 1 以上の整数で指定")
    return int(v)


def _str(v: Any, name: str) -> Optional[str]:
    if v is None:
        return None
    if not isinstance(v, str):
        raise TypeError(f"{name} は文字列で指定")
    return v


def _time(v: Any, name: str) -> int:
    if isinstance(v, datetime):
        return int((v if v.tzinfo else v.astimezone()).timestamp() * 1000)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return int(v)
    t = parse_time(v) if isinstance(v, str) else None
    if t is None:
        raise TypeError(f"{name} は日時（datetime、ミリ秒、または \"2026-10-20T09:00\" のような文字列）で指定")
    return t


def record_out(o: Observation) -> dict[str, Any]:
    """A record as a script sees it (times as ISO text)."""
    return {
        "id": o.id, "imageId": o.image_id, "imageName": o.image_name, "imageTime": _iso(o.image_time), "objectId": o.object_id,
        "objectName": o.object_name, "kind": o.kind, "activity": o.activity, "present": o.present, "unseen": o.unseen,
        "confidence": o.confidence or "", "note": o.note, "lon": o.lon, "lat": o.lat, "length": o.length, "heading": o.heading, "width": o.width, "recordedBy": o.recorded_by or "",
        "pixelX": o.pixel_x, "pixelY": o.pixel_y, "imageFile": o.image_file or "", "satellite": o.satellite or "",
        "quantity": quantity_of(o) or None, "buildingId": o.building_id or "",
        # 分類 ID and 個体 ID (core/obs/class_ids.py, 2026-12-01): empty when not kept.
        "classId": o.class_id or "", "memberId": o.member_id or "",
        # 判読の種別 (2026-12-05): the kind as read in that image (`kind` is the thing's, 同定).
        "readKind": read_kind_of(o),
        # 可動部 (core/obs/parts.py, 2026-12-01): [{id, name, state, angle, value}], those said (angle: from the thing's front).
        "parts": [p.to_json() for p in o.parts],
        # 候補の種別 (core/obs/candidates.py, 2026-12-10): [{kind, classId, member, memberId}] and what became of them.
        "candidates": [c.to_json() for c in o.candidates], "candidateState": candidate_state(o),
        # 機密区分 (2026-12-23) and its kinds of information (2026-12-24): their names kept on the record ('' none: its table's).
        "securityLevel": classification.label(o.level, "level"), "securityCategory": classification.label(o.level, "category"),
        "updatedBy": o.updated_by or "", "createdAt": _iso(o.created_at), "updatedAt": _iso(o.updated_at), "deletedAt": _iso(o.deleted_at),
        # The AI result it was made from (2026-11-27); all empty for a record a person made.
        "aiSource": o.ai.source if o.ai else "", "aiLayer": o.ai.layer if o.ai else "", "aiResultId": o.ai.result_id if o.ai else "",
        "aiScore": o.ai.score if o.ai else None, "aiModel": o.ai.model if o.ai else "",
        "aiDetectedAt": _iso(o.ai.detected_at) if o.ai else None, "aiContinuation": o.ai.continuation if o.ai else "",
    }


def member_out(t: "_Taxon", name: str) -> dict[str, Any]:
    """A known individual as a script sees it: its class, name, other names, its own specifications (別名 aside)."""
    m = t.member(name)
    specs = {k: v for k, v in (m.specs or {}).items() if k != _ALIAS}
    return {"kind": kind_of(t.path), "name": name, "aliases": m.aliases(), "specs": specs, "photos": list(m.photos or []),
            "note": m.note or "", "id": m.id or ""}


def flow_out(f: ObjectFlow) -> dict[str, Any]:
    last = f.observations[-1]
    return {
        "objectId": f.object_id, "name": f.name, "kind": f.kind, "first": _iso(f.first), "last": _iso(f.last), "seen": f.seen,
        "present": f.present, "activity": f.activity, "unseen": f.unseen, "confidence": last.confidence or "", "distance": js_round(f.distance),
        "lon": last.lon, "lat": last.lat,
        "steps": [{"from": _iso(s.start), "to": _iso(s.end), "present": s.present, "activity": s.activity, "unseen": s.unseen, "images": s.count,
                   "moved": None if s.moved is None else js_round(s.moved)} for s in f.steps],
    }


def area_out(a: ObsArea) -> dict[str, Any]:
    return {
        "id": a.id, "imageId": a.image_id, "imageName": a.image_name, "imageTime": _iso(a.image_time), "note": a.note,
        "unseen": a.unseen, "satellite": a.satellite or "", "securityLevel": classification.label(a.level, "level"),
        "securityCategory": classification.label(a.level, "category"), "recordedBy": a.recorded_by or "", "polygon": {"type": "Polygon", "coordinates": [a.ring]}, "createdAt": _iso(a.created_at),
        "deletedAt": _iso(a.deleted_at),
    }


def ring_of(bbox: Any = None, polygon: Any = None) -> list[list[float]]:
    """An outline: `bbox` [西, 南, 東, 北], or `polygon` (a GeoJSON Polygon or Feature, or one ring of [経度, 緯度])."""
    if bbox is not None:
        ok = isinstance(bbox, (list, tuple)) and len(bbox) == 4 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in bbox)
        if not ok or bbox[0] > bbox[2] or bbox[1] > bbox[3]:
            raise TypeError("bbox は [西, 南, 東, 北]（経緯度）で指定")
        return box_ring(list(bbox))
    ring = polygon
    if isinstance(ring, dict) and ring.get("type") == "Feature":
        ring = ring.get("geometry")
    if isinstance(ring, dict) and ring.get("type") == "Polygon" and isinstance(ring.get("coordinates"), list):
        ring = ring["coordinates"][0] if ring["coordinates"] else None
    ok = isinstance(ring, (list, tuple)) and len(ring) >= 3 and all(
        isinstance(p, (list, tuple)) and len(p) >= 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p) for p in ring)
    if not ok:
        raise TypeError("範囲は bbox: [西, 南, 東, 北] か polygon（GeoJSON の Polygon、または [[経度, 緯度], …]）で指定")
    if len(ring) > 10_000:
        raise ValueError("polygon の点は 10000 個まで")
    return [[float(p[0]), float(p[1])] for p in ring]


class ObservationApi:
    """The functions (`book()` the chosen store's book; `run(description, work)` → work(book)'s result, raising what it raised)."""

    def __init__(self, book: Callable[[], Optional[ObservationBook]], run: Callable[[str, Callable[[ObservationBook], Any]], Any],
                 report: Optional[Callable[[ReportOptions], str]] = None):
        self._book = book
        self._run = run
        self._report = report

    def _b(self) -> ObservationBook:
        b = self._book()
        if b is None:
            raise RuntimeError("観測記録は使用不可")
        if not b.loaded:
            self._run("観測記録の取得", lambda x: x.reload())
        if b.needs_around():
            self._run("観測記録の取得", lambda x: x.read_around())
        return b

    def _fetch(self, b: ObservationBook, query: RecordQuery) -> list[Observation]:
        """The records of a query: asked of a shared store (raising what it raised), among those read for a local one."""
        return self._run("観測記録の取得", lambda x: x.fetch(query))

    def _record(self, b: ObservationBook, record_id: Any) -> Observation:
        if b.scoped and not any(o.id == record_id for o in b.records):
            self._fetch(b, RecordQuery(ids=(str(record_id),)))
        found = next((o for o in b.records if o.id == record_id and o.deleted_at is None), None)
        if found is None:
            raise LookupError(f"観測記録「{record_id}」なし")
        return found

    def _image(self, b: ObservationBook, image: Optional[str]) -> None:
        if image is not None:
            if not any(i.id == image for i in b.images):
                raise LookupError(f"画像「{image}」なし")
        elif b.current is None:
            raise LookupError("記録する画像なし（画像を開くか image で指定）")

    def _said(self, b: ObservationBook, result: Any, what: str) -> Any:
        if result is None or result is False:
            raise RuntimeError(b.status or f"{what}の保存失敗")
        return result

    # ---- reading -------------------------------------------------------

    def observations(self, image: Optional[str] = None, object: Optional[str] = None, kind: Optional[str] = None,
                     start: Any = None, end: Any = None, deleted: bool = False) -> list[dict[str, Any]]:
        """The records (of an image, a thing by id or name, a class and below, a period; a shared store: at least one of them)."""
        b = self._b()
        path = path_of(kind) if kind is not None else None
        t0 = _time(start, "start") if start is not None else None
        t1 = _time(end, "end") if end is not None else None
        if b.scoped:
            query = RecordQuery(image_ids=(str(image),) if image is not None else (),
                                object_ids=(str(object),) if object is not None else (), names=(str(object),) if object is not None else (),
                                kinds=(kind_of(path),) if path else (), start=t0, end=t1, living=not deleted)
            if query.everything():
                raise ValueError(f"{b.label} の記録の全件取得は不可（image・object・kind・start・end のいずれかを指定）")
            rows = self._fetch(b, query)
        else:
            rows = b.records
        rows = rows if deleted else living(rows)
        return [record_out(o) for o in rows
                if (image is None or o.image_id == image) and (object is None or object in (o.object_id, o.object_name))
                and (not path or within(o.kind, path)) and (t0 is None or time_key(o) >= t0) and (t1 is None or time_key(o) <= t1)]

    def observed_things(self, kind: Optional[str] = None) -> list[dict[str, Any]]:
        """
        The things and their flows (first, last, how their activity went, how far they moved). A shared store:
        those of a class (`kind`, every one asked of it), else those of the records read (around the images opened).
        """
        b = self._b()
        path = path_of(kind) if kind is not None else None
        if b.scoped and path:
            of_kind = self._fetch(b, RecordQuery(kinds=(kind_of(path),), living=True))
            self._run("観測記録の取得", lambda x: x.fetch_things(o.object_id for o in of_kind))
        return [flow_out(f) for f in b.flows() if not path or within(f.kind, path)]

    def known_individuals(self, kind: Optional[str] = None, name: Optional[str] = None) -> list[dict[str, Any]]:
        """
        The classification's known individuals (既知の個体): class, name, other names (別名), their own
        specifications, photos, note and id. `kind`: those of a class and below; `name`: the one that name (or
        one of its other names, width and case aside) stands for.
        """
        taxa = self._b().taxonomy()
        path = path_of(_str(kind, "kind") or "")
        if name is not None:
            hit = _find_member(taxa, _str(name, "name") or "")
            found = [(hit.path, hit.name)] if hit else []
        else:
            found = [(t.path, m) for t in taxa for m in t.members or []]
        return [member_out(_find(taxa, p), m) for p, m in found if not path or within(kind_of(p), path)]

    def set_individual(self, kind: str, name: str, aliases: Any = None, specs: Optional[dict[str, Any]] = None, note: Optional[str] = None,
                       new_name: Optional[str] = None) -> dict[str, Any]:
        """
        Adds a known individual to a class (when the class has no individual of that name) and sets what it
        says: `aliases` (a list, or text with 、 between) replace its other names, `specs` are merged into its
        own ({項目: 値}; None or "" removes one), `note` replaces its note; `new_name` renames it (when records
        use the old name, it is kept as an other name). The individual after.
        """
        b = self._b()
        path = path_of(_str(kind, "kind") or "")
        name = (_str(name, "name") or "").strip()
        if not name:
            raise ValueError("name が空")
        if specs is not None and not isinstance(specs, dict):
            raise TypeError("specs は {項目: 値} で指定")
        t = _find(b.taxonomy(), path)
        if t is None:
            raise LookupError(f"分類「{kind}」なし")
        if name not in (t.members or []):
            if not self._run("個体の追加", lambda x: x.add_members(path, [name])):
                raise RuntimeError(b.status or "個体は追加不可")
            t = _find(b.taxonomy(), path)
            name = (t.members or [name])[-1] if name not in (t.members or []) else name
        own = dict(t.member(name).specs or {})
        for k, v in (specs or {}).items():
            text = "" if v is None else str(v).strip()
            if text:
                own[str(k)] = text
            else:
                own.pop(str(k), None)
        if aliases is not None:
            words = _split_list(aliases) if isinstance(aliases, str) else [str(a).strip() for a in aliases if str(a).strip()]
            if words:
                own[_ALIAS] = "、".join(words)
            else:
                own.pop(_ALIAS, None)
        changed = own if specs is not None or aliases is not None else None
        if changed is not None or note is not None or new_name is not None:
            done = self._run("個体の変更", lambda x: x.update_member(path, name, new_name=new_name, specs=changed, note=note))
            if done is None:
                raise RuntimeError(b.status or "個体は変更不可")
            name = done
        return member_out(_find(b.taxonomy(), path), name)

    def observation_images(self) -> list[dict[str, Any]]:
        b = self._b()
        return [{"id": i.id, "name": i.name, "time": _iso(i.time), "file": i.file, "current": i is b.current, "bbox": i.box} for i in b.images]

    def observe_image(self, image_id: str) -> bool:
        """Records on this image from now on."""
        if not self._b().go_to(str(image_id)):
            raise LookupError(f"画像「{image_id}」なし（observation_images() で一覧可能）")
        return True

    def confidences(self) -> list[dict[str, Any]]:
        return [{"label": c.label, "color": c.color, "note": c.note} for c in self._b().confidences()]

    def observation_candidates(self, lon: float, lat: float, kind: Optional[str] = None, length: Optional[float] = None,
                               heading: Optional[float] = None, image: Optional[str] = None) -> list[dict[str, Any]]:
        """The things of other images that may be the one at a place (同一候補), likeliest first."""
        b = self._b()
        x, y = _num(lon, "lon", -180, 180), _num(lat, "lat", -90, 90)
        if image is not None:
            self._image(b, image)
            if b.needs_around(image):
                self._run("観測記録の取得", lambda x: x.read_around(image))
        found = b.candidates(x, y, _str(kind, "kind") or "", _maybe_num(length, "length", 0), _maybe_num(heading, "heading", -360, 360), image)
        return [{"objectId": c.object_id, "name": c.name, "kind": c.kind, "distance": js_round(c.distance),
                 "score": js_round(c.score * 1000) / 1000, "reasons": list(c.reasons), "record": record_out(c.source)} for c in found]

    def unseen_areas(self, image: Optional[str] = None, deleted: bool = False) -> list[dict[str, Any]]:
        """The 不可範囲 (of an image; a shared store without one: those read, of the images opened)."""
        b = self._b()
        if b.scoped and image is not None:
            self._run("不可範囲の取得", lambda x: x.fetch_areas(image_ids=[str(image)]))
        return [area_out(a) for a in b.areas if a.unseen and (deleted or a.deleted_at is None) and (image is None or a.image_id == image)]

    # ---- writing -------------------------------------------------------

    def add_observation(self, lon: float, lat: float, image: Optional[str] = None, object: Optional[str] = None,
                        kind: Optional[str] = None, activity: Optional[str] = None, confidence: Optional[str] = None,
                        note: Optional[str] = None, present: bool = True, length: Optional[float] = None,
                        heading: Optional[float] = None, width: Optional[float] = None, quantity: Optional[int] = None) -> dict[str, Any]:
        """
        Records a thing at a place on this image (or `image`); the kind, activity and 確度 not given are the last ones;
        `quantity`: 数量, how many things of the kind the record stands for (None: one).
        """
        b = self._b()
        self._image(b, _str(image, "image"))
        levels = [c.label for c in b.confidences()]
        if confidence and confidence not in levels:
            raise ValueError(f"確度「{confidence}」なし（{'・'.join(levels)}）")
        x, y = _num(lon, "lon", -180, 180), _num(lat, "lat", -90, 90)
        size, turn, across = _maybe_num(length, "length", 0), _maybe_num(heading, "heading", -360, 360), _maybe_num(width, "width", 0)
        many = _quantity(quantity)
        record = self._run("観測記録の追加", lambda bk: bk.add(
            x, y, image=image, object=_str(object, "object") or "", kind=_str(kind, "kind"), activity=_str(activity, "activity"),
            confidence=confidence, note=_str(note, "note") or "", present=bool(present), length=size, heading=turn,
            width=across, quantity=many))
        return record_out(self._said(b, record, "観測記録"))

    def update_observation(self, record_id: str, **changes: Any) -> dict[str, Any]:
        """
        Changes a record: kind, activity, confidence, note, present, lon, lat, length, heading, width, quantity (数量; None or 1:
        one thing) (a thing's name: rename_observed_thing). A kind of another 大分類 than the thing's other records is
        refused unless `across` says "whole" (theirs too) or "split" (this record a thing of its own).
        """
        across = _str(changes.pop("across", ""), "across") or ""
        if across not in ("", "whole", "split"):
            raise ValueError('across は "whole"（対象物のすべての記録）か "split"（別の対象物に分ける）')
        b = self._b()
        self._record(b, record_id)
        allowed = {"kind", "activity", "confidence", "note", "present", "lon", "lat", "length", "heading", "width", "quantity"}
        unknown = [k for k in changes if k not in allowed]
        if unknown:
            raise ValueError(f"変更不可の項目: {', '.join(unknown)}（対象物の名前は rename_observed_thing で）")
        out: dict[str, Any] = {}
        for key in ("kind", "activity", "confidence", "note"):
            if key in changes:
                out[key] = _str(changes[key], key) or ""
        if "present" in changes:
            out["present"] = bool(changes["present"])
        if "lon" in changes:
            out["lon"] = _num(changes["lon"], "lon", -180, 180)
        if "lat" in changes:
            out["lat"] = _num(changes["lat"], "lat", -90, 90)
        if "length" in changes:
            out["length"] = _maybe_num(changes["length"], "length", 0)
        if "width" in changes:
            out["width"] = _maybe_num(changes["width"], "width", 0)
        if "quantity" in changes:
            out["quantity"] = _quantity(changes["quantity"])
        if "heading" in changes:
            h = _maybe_num(changes["heading"], "heading", -360, 360)
            out["heading"] = None if h is None else (h % 360 + 360) % 360
        record = self._run("観測記録の変更", lambda bk: bk.update(record_id, across, **out))
        return record_out(self._said(b, record, "観測記録"))

    def rename_observed_thing(self, object_id: str, name: str, apart: bool = False) -> bool:
        """Renames a thing in all its records; a name another thing has is refused unless `apart` (two things of that name)."""
        b = self._b()
        n = (_str(name, "name") or "").strip()
        if not n:
            raise TypeError("name を指定")
        if b.scoped and not any(o.object_id == object_id for o in b.records):
            self._run("観測記録の取得", lambda x: x.fetch_things([str(object_id)]))
        if not any(o.object_id == object_id for o in b.records):
            raise LookupError(f"対象物「{object_id}」なし")
        return self._said(b, self._run("対象物の名前の変更", lambda bk: bk.rename(object_id, n, apart=bool(apart))), "名前")

    def delete_observations(self, ids: Any) -> int:
        b = self._b()
        wanted = list(ids if isinstance(ids, (list, tuple)) else [ids])
        known = {o.id for o in b.records}
        if b.scoped and any(i not in known for i in wanted):
            self._fetch(b, RecordQuery(ids=tuple(str(i) for i in wanted if i not in known)))
        rows = [self._record(b, i) for i in wanted]
        self._said(b, self._run("観測記録の削除", lambda bk: bk.remove(rows)), "削除")
        return len(rows)

    def clear_observations(self, deleted_only: bool = False) -> dict[str, int]:
        """Removes the local store's records and areas (不可範囲・誤検出) for good (only the deleted ones when asked)."""
        b = self._b()
        if not b.can_clear():
            raise RuntimeError(f"{b.label} の記録は消去不可（この PC の記録のみ可能）")
        records, areas = self._said(b, self._run("観測記録の消去", lambda bk: bk.clear(bool(deleted_only))), "消去")
        return {"observations": records, "areas": areas}

    def add_unseen_area(self, bbox: Any = None, polygon: Any = None, reason: Optional[str] = None, note: Optional[str] = None,
                        image: Optional[str] = None) -> dict[str, Any]:
        """
        Records a 不可範囲 on this image (or `image`): `bbox` or `polygon`, why it could not be looked at (雲・霞…; None
        不可); the things carried over into it there are recorded 不可.
        """
        b = self._b()
        self._image(b, _str(image, "image"))
        ring = ring_of(bbox, polygon)
        area = self._run("不可範囲の記録", lambda bk: bk.add_area(ring, _str(reason, "reason") or "", _str(note, "note") or "", image))
        return area_out(self._said(b, area, "不可範囲"))

    def delete_unseen_areas(self, ids: Any) -> int:
        """Deletes 不可範囲, with their 不可 records (a shared store: of those read, unseen_areas(image) first for an image not opened)."""
        b = self._b()
        want = {str(i) for i in (ids if isinstance(ids, (list, tuple)) else [ids])}
        rows = [a for a in b.areas if a.id in want and a.unseen and a.deleted_at is None]
        if len(rows) != len(want):
            raise LookupError("不可範囲の ID に該当なし")
        self._said(b, self._run("不可範囲の削除", lambda bk: bk.remove_areas(rows)), "削除")
        return len(rows)

    def import_taxonomy(self, columns: Sequence[str], rows: Sequence[Any], uses: Any = None, mode: str = "add", save: bool = False,
                        fill_down: bool = True, level_names: bool = True, source: str = "",
                        backup: Optional[Callable[[str], str]] = None) -> dict[str, Any]:
        """
        「分類体系の取り込み」: a table (its column names, its rows as lists or
        dicts) into the classification. `uses`: each column's use (a list, or
        {column: use}; 階層 1・既知の個体・諸元: 全長・使わない…), else guessed
        from the names; `mode` "add" (追加・更新) or "replace" (置き換え).
        Tried only (nothing saved) unless `save`. What it does (or did).
        """
        from . import taxonomy_import as ti

        if mode not in (ti.ADD, ti.REPLACE):
            raise ValueError('mode は "add"（追加・更新）か "replace"（置き換え）')
        b = self._b()
        columns = [str(c) for c in columns]
        table: list[ti.TableRow] = []
        for n, r in enumerate(rows, start=2):
            if isinstance(r, ti.TableRow):
                table.append(r)
            elif isinstance(r, dict):
                table.append(ti.TableRow(n, {c: r.get(c) for c in columns}))
            else:
                table.append(ti.TableRow(n, dict(zip(columns, list(r)))))
        if uses is None:
            chosen = ti.guess_uses(columns, b.taxonomy(), b.known_fields())
        elif isinstance(uses, dict):
            unknown = set(uses) - set(columns)
            if unknown:
                raise ValueError(f"表にない列: {', '.join(sorted(map(str, unknown)))}")
            chosen = [ti.parse_use(uses.get(c), b.known_fields()) for c in columns]
        else:
            uses = list(uses)
            if len(uses) != len(columns):
                raise ValueError(f"uses は列の数（{len(columns)}）と同数")
            chosen = [ti.parse_use(u, b.known_fields()) for u in uses]
        problem = ti.check_uses(chosen)
        if problem:
            raise ValueError(problem)
        request = ti.ImportRequest(columns, table, chosen, mode, fill_down, level_names, source)
        if save:
            plan = self._run("分類体系の取り込み", lambda x: x.import_taxonomy(request, None, backup))
            if plan is None:
                raise RuntimeError(b.status or "分類体系の取り込みに失敗")
        else:
            plan = self._run("分類体系の取り込みの試行", lambda x: x.plan_taxonomy_import(request))
        return {
            "saved": bool(save and plan.changed),
            "summary": plan.summary(),
            "counts": plan.counts(),
            "uses": [u.label for u in chosen],
            "classes": [{"kind": c.kind, "status": c.status, "text": c.text()} for c in plan.classes],
            "errors": [{"row": n, "reason": e} for n, e in plan.errors],
            "message": b.status if save else "",
        }

    def observation_report(self, title: Optional[str] = None, start: Any = None, end: Any = None, kind: Optional[str] = None,
                           confidence: Optional[str] = None, map: bool = True, flows: bool = True, areas: bool = True,
                           records: bool = False, save: Optional[str] = None) -> dict[str, Any]:
        """The report: its HTML (and its counts), saved to `save` (a path) when given."""
        b = self._b()
        options = ReportOptions(
            title=(_str(title, "title") or ReportOptions().title)[:200],
            start=_time(start, "start") if start is not None else None, end=_time(end, "end") if end is not None else None,
            kind=str(kind or ""), confidence=str(confidence or ""), map=bool(map), flows=bool(flows), areas=bool(areas), records=bool(records),
        )
        self._run("報告書の記録の取得", lambda x: x.read_for_report(options))
        selection = b.report_selection(options)
        # The QGIS side draws the map; without it, none.
        html = self._report(options) if self._report is not None else b.report(options)
        if save:
            with open(save, "w", encoding="utf-8") as f:
                f.write(html)
        return {"html": html, "things": len(selection.flows), "records": len(selection.records), **({"path": save} if save else {})}


__all__ = [
    "Unmeasured", "find_unmeasured", "unmeasured_by", "measured_before",
    "AI_DETECTED", "AI_EXTERNAL", "AI_REJECTED", "AiOrigin", "EXTERNAL_READING", "of_layer_run", "origin_label", "origin_text",
    "score_text", "external_import", "import_file", "ImportTarget", "read_data", "result_path", "store_config", "write_result",
    "AlertLogRepository", "AssignmentRepository", "AREA_USES", "area_use_of", "DEFAULT_COUNTRY_FIELDS", "DEFAULT_PLACE_FIELDS",
    "USE_BOTH", "USE_INTEREST", "USE_PLACE",
    "activities_at", "ActivityRow", "activity_entries", "activity_text", "ALIAS_FIELD", "AlertSettings", "ANGLES_ALL", "ANGLES_NEAR", "area_label", "area_out", "areas_at", "covering_areas", "Assignment", "BASES",
    "bearing", "box_ring", "is_box", "inside", "ring_km2", "build_mail", "Cancelled", "carried_places", "CarryOver", "ObsArea", "children_of", "class_by_name", "UnclassedThing", "ThingAcross", "Identified", "SAID", "SPLIT", "WHOLE", "large_class", "same_writing", "clean",
    "csv_file_name", "default_class_id", "default_count", "ends_of", "entry_of", "EsriTaxonomyStore", "ExportContext", "ExportFilter", "ExportSettings",
    "FENCE_SOURCES", "find", "find_member", "find_similar", "flow_of", "flow_out", "flows", "FormValues", "NO_BUILDING", "get_distance", "Glossary",
    "heading_text", "image_time", "is_local_photo", "is_mine", "items_of", "joined_image", "js_round", "KIND", "kind_of",
    "km_text", "Layout", "level_name", "ListedImage", "living", "load_geofences", "load_glossary", "load_named_areas",
    "load_satellite_choices", "LOCAL_LABEL", "local_time", "LocalAreaStore", "LocalObservationStore", "LocalPhotoStore", "LogRow",
    "MatchCandidate", "Measure", "Member", "MemberHit", "member_index", "member_names", "member_photos_at", "member_specs_at", "merged", "Moment", "MOST", "my_names", "name_label_of", "nest", "NO_CHOICES",
    "NO_GLOSSARY", "now_ms", "ObjectFlow", "Observation", "observation_layers", "ObservationApi", "ObservationBook",
    "ObservationLayer", "observations_csv", "ObservedImage", "OfflineAreaStore", "OrgScope", "org_scope", "orgs_with_classes", "classes_up", "OfflineObservationStore", "OutboxDrafts",
    "outline_of", "outline_points", "parse_time", "path_of", "photo_url", "photos_at", "place_cache", "PLACE_SOURCES", "points_of", "poll_log",
    "progress_of", "progress_text", "quantity_mark", "quantity_of", "read_kind_of", "read_quantity", "record_import", "record_out", "taxonomy_import", "RecordQuery", "render", "report_file_name",
    "ReportOptions", "ReportSelection", "ring_of", "same_person", "Sample", "sample_of", "sample_text",
    "same_name", "satellite_in_metadata", "SatelliteChoices", "select_records", "settings_for", "side_points", "SourceRow", "spec_text",
    "SpecField", "specs_at", "split_list", "FieldAt", "fields_at", "inherited_fields", "StampEntry", "state_text", "absent_word", "absent_word_of", "GapsUnread", "GONE", "AWAY", "NO_PIXEL", "away_ids", "STATUSES", "store_sets", "store_vocabulary", "StoreSet", "Suggestion", "Taxon",
    "time_key", "two_point", "UNSEEN", "unseen_label", "update", "upload_drafts", "Variant", "with_status", "within",
    "work_text",
    "AUTO", "AlertItem", "CANDIDATE", "SAME_IMAGE_RULES", "Continuation", "ContinuationFound", "DEFAULT_DAYS", "DONE", "HOUR_MS",
    "HandoverData", "IMAGE_TIME_ORIGINS", "ImageRow", "MineFilter", "OBJECT_LAYERS", "SATELLITE_ORIGINS",
    "SimilarFound", "SizeCandidate", "size_candidate_text", "UNWORKED", "alert_select", "alert_write_file", "assignment_roots_text", "build_lines", "by_image",
    "changed_by_other", "class_relation", "continuations", "lineup", "deleted_together", "thing_removal_question", "thing_removal_summary",
    "file_name_of", "gray_of", "half_sizes", "handover_text",
    "earlier_query", "handover_write_file", "history_query", "holder_of", "holders_of", "is_shared", "keep_memo", "last_memo", "marked_report",
    "layer_key_problems", "load_rules", "manual_items", "mine_roots_text", "mine_select", "name_places", "near_countries_in", "near_in", "new_alert_batch",
    "object_keys",
    "observer_names", "open_requests", "own_row", "is_stale", "open_elsewhere", "TakenError", "AiMatch", "UNHANDLED", "CONTINUED_AT_CHECK", "unlooked", "CHECK_LABELS", "IMPOSSIBLE_MOVE", "CheckResult", "CheckSettings", "CheckFinding", "check_image", "conflicts_with", "reviews", "reviews_superseded", "ReviewTaken", "report_text", "reported_ids", "reported_times", "alert_corrected", "root_of", "roots_by_person",
    "score_note", "since_of", "uses_source", "work_state",
    "ITEM_BUILDING_CHANGE", "alert_change_items", "alert_pick_changes", "alert_ranked", "alert_item_level", "handover_level", "report_level",
    "forget_satellite_rows", "alert_sensor_needs", "alert_read_sensors", "alert_sensor_note", "alert_load_satellite_rows", "alert_sensor_of", "check_first_confidences",
    "angle_text", "BACKS", "part_change_text", "part_changed", "copied_part", "DEFAULT_STATE_COLORS", "front_of", "match_parts",
    "new_part_id", "OTHER_STATE_COLOR", "PartDef", "PartValue", "Plan", "PLAN_LIMIT", "plan_at", "plan_diff", "PlanDiff", "plan_json", "PlanOf",
    "read_angle", "PART_SHAPES", "same_part_state", "state_sets", "PLAN_TEMPLATES", "template_of", "turned", "part_text", "parts_values_json", "parts_values_of",
    "parts_text", "definitions_at", "NowRow", "now_table", "PartBoard", "part_changes", "PART_UNITS", "classes_with_parts",
    "part_board", "end_names", "parts_on_rail", "pos_note", "pos_text", "read_pos", "stops_of",
    "plan_aligned", "plan_area", "plan_box", "plan_circle", "plan_corners", "plan_tidy",
    "CANDIDATES_MAX", "KindCandidate", "CANDIDATE_OUTSIDE", "CANDIDATE_SETTLED", "CANDIDATE_UNSETTLED", "candidate_state",
    "candidates_json", "candidates_of", "common_kind", "candidates_full_text", "kept_candidates", "kind_label", "candidate_names",
    "ClassNames", "OWN_NAMES", "open_candidates", "settled_by", "same_candidate_root", "toggled_candidates",
    "BOTH", "CHANGE_DONE", "CHANGE_RUNNING", "CHANGE_UNDOING", "CHANGE_UNDONE", "CLASS_MERGE", "CLASS_RENAME", "ClassIndex", "ClassMark", "DataChanges",
    "EsriObservationStore", "FormerNames", "MarkQuery", "MergePlan", "NO_NAMES", "NamePair", "RecordReturn", "RecordShift", "VALUES_MAX", "former_or_none",
    "managed_table", "plain_kind", "plan_merge", "renamed_kind", "rows_of", "shifted", "taxa_of", "without",
    "ACTIVITY_MERGE", "ActivityShift", "Individual", "MEMBER_MERGE", "MemberIds", "MemberShift", "Shift", "WordPair", "activity_names", "individuals_of",
    "merged_later", "plan_members", "plan_things", "spellings_key", "plan_words",
    "ACTIVITY_RELABEL", "CLASS_RELABEL", "CLASS_ROW", "IN_CHUNK", "Into", "MEMBER_ROW", "MadeClass", "NamedArea", "Relabel", "RelabelPlan", "ThingsOf", "envelope", "kind_condition", "made_class",
    "members_query", "moved_members", "name_taken", "new_path", "own_names", "plan_relabel", "rings_box", "time_condition", "word_refusal", "written_condition",
    "DATA_FIX", "DATA_NUMBER", "FIELDS_ROW", "MemberPair", "ThingPair", "candidates_fix", "class_fix", "member_fix",
    "DATA_FIX", "DATA_NUMBER", "REVIEW_KEEP", "REVIEW_START", "FIELDS_ROW", "MemberPair", "ThingPair", "candidates_fix", "class_fix", "member_fix",
]
