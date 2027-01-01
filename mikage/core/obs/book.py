"""
The observations of one store as the viewer's panel works them
(observation-panel.ts), without the screen: the records, the areas (不可範囲,
誤検出) and the classification read from the stores, the images stepped
through in time order, and every change — a new record, carried over, gone,
changed, deleted, brought back, renamed, merged; a 不可範囲 drawn; a class added,
renamed, moved or removed (the records under it follow) — written to the
store and then to the lists here.

The dock draws and asks; the Python API (`plugin.api.observations`) and the
tests call the same methods. Store calls may block (an Esri service): the
dock runs them in a QgsTask.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .ai_origin import AiOrigin, found_by, looked_at, of_layer_run, unlooked
from .areas import ObsArea, area_contains, area_label, covering_areas, new_area_id
from .candidates import CANDIDATES_MAX, KindCandidate, candidates_json, candidates_of, common_kind, kept_candidates, open_candidates
from .candidates import names_text as candidate_names
from .candidates import moved as moved_candidates, removed as removed_candidates
from .candidates import with_ids as candidates_with_ids
from .activities import ActivityRow, activity_names, activity_rows, joined_words
from .class_ids import ClassIndex, ClassMark, ClassSync, MemberIds, MemberPlans, plan_sync, settled_candidates
from .data_changes import former_or_none
from .drafts import Draft, PrefsDrafts
from .elsewhere import ElsewherePart
from .former_names import NO_NAMES, FormerNames, NamePair
from .gaps import ALL_GAP, GapMemory, GapReader
from .kind_gate import kind_problem, settled_kind
from .flows import (
    CarryOver, ImageRef, MatchCandidate, ObjectFlow, absent_word_of, carried_from, carried_into, carried_places, carry_overs, flow_of, flows,
    living, match_candidates, away_ids, now_ms, time_key,
)
from .model import (
    NO_BUILDING, UNSEEN, ConfidenceLevel, Observation, ObservationVocabulary, absent_word, new_object_id, new_observation_id,
    parse_listed_images, kept_quantity, read_quantity, recorded_images, state_text, unseen_label,
)
from .. import classification, errors
from ..listed_image import ListedImage
from ..shapes import in_rings
from .parts import PartDef, PartValue, Plan, PlanOf, joined_parts, kept_parts, plan_at, values_json, values_of, with_states
from .review_flow import ReviewFlowPart
from .same_thing import SPLIT, WHOLE, SameThingPart, name_key, root_of, same_writing
from .unclassed import UnclassedPart
from .report import ReportContext, ReportOptions, ReportSelection, report_html, select_for_report
from .satellites import clean as clean_satellite
from .scope import RecordQuery, grown, merged
from .move_check import LOOK_DAYS, compared
from .size_match import SizeCandidate, size_candidates
from .stores import (
    AreaStore, ObservationStore, PartsError, STAMP_SLACK_MS, TaxonomyStore, ai_missing, building_supported, candidates_supported, parts_supported, quantity_supported,
    category_supported, level_supported, satellite_supported, unseen_supported,
)
from .taxonomy import (
    FieldAt, MemberHit, SpecField, Taxon, activities_at, fields_at, find, find_member, kind_of, known_fields, move_taxon, name_label_of, normalize, path_of, place_taxon,
    remove_taxon, rewrite, segment_name, taxonomy_of, update_taxon, with_ids, with_kinds, within,
)
from .thing_title import OWN_NAMES, ClassNames
from . import taxonomy as _tx
from ..together import read_together
from ..util import read_number

_UNSET = object()
#: How far back of the last read a refresh asks for (computers' clocks differ; what is read twice merges the same).
REFRESH_SLACK_MS = 10 * 60 * 1000
#: After the records around an image could not be read, how long before they are asked again (a refresh or 再読み込み asks sooner).
AROUND_RETRY_MS = 60 * 1000
#: Where the classification shown comes from (ObservationBook._classes).
CLASSES_UNREAD, CLASSES_READ, CLASSES_FAILED = "unread", "read", "failed"


@dataclass
class ObservedImage:
    """What the book knows of an image."""
    id: str
    name: str
    time: Optional[int] = None
    #: Its footprint [west, south, east, north] (WGS 84), when known.
    box: Optional[list[float]] = None
    #: The project's raster layer (its id), None for an image listed without its file.
    layer_id: Optional[str] = None
    #: Where its time came from (image_time.ORIGINS), '' when unknown.
    origin: str = ""
    #: Every layer of the image when it has several (a catalog record's images in its folder), `layer_id` the first.
    layers: tuple = ()
    #: 衛星名 (core/obs/satellites.py), '' when not known; where it came from (satellites.ORIGINS), '' when unknown.
    satellite: str = ""
    satellite_origin: str = ""
    #: The catalog's footprint (rings, WGS 84) of an image listed without its file, when known (its box is `box`).
    rings: Optional[list] = None
    #: A joined image's scenes (結合画像, core/image_joins.py: their catalog ids, the first its own id); () for one image.
    scenes: tuple = ()
    #: 機密区分: its catalog's level of it by name (core/classification.image_value); '' when not from a catalog.
    level: str = ""

    @property
    def ref(self) -> ImageRef:
        return ImageRef(self.id, self.name, self.time, self.satellite, self.level)

    @property
    def file(self) -> bool:
        return self.layer_id is not None

    @property
    def layer_ids(self) -> tuple:
        """The image's layers (the project's raster layers' ids), () for one listed without its file."""
        return tuple(self.layers) or ((self.layer_id,) if self.layer_id else ())


def joined_image(parts: Sequence[ObservedImage], name: str = "") -> ObservedImage:
    """
    One image to record on of several layers of the same image id (a catalog
    record whose folder has several images): `name` (else the first's), the
    earliest time known, a footprint around them all, every layer (the first
    one's first). The catalog's time (origin "layer") goes first: a duplicate
    of the layer read from its file name did not change it (操作性点検の再検証 R11).
    """
    first = parts[0]
    timed = [p for p in parts if p.time is not None and p.origin == "layer"] or [p for p in parts if p.time is not None]
    earliest = min(timed, key=lambda p: p.time) if timed else None
    boxes = [p.box for p in parts if p.box]
    box = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None
    layers = tuple(dict.fromkeys(i for p in parts for i in p.layer_ids))
    named = next((p for p in parts if p.satellite), None)
    scenes = tuple(dict.fromkeys(s for p in parts for s in p.scenes))
    return ObservedImage(id=first.id, name=name or first.name, time=earliest.time if earliest else None, box=box,
                         layer_id=layers[0] if layers else None, origin=earliest.origin if earliest else "", layers=layers,
                         satellite=named.satellite if named else "", satellite_origin=named.satellite_origin if named else "",
                         scenes=scenes if len(scenes) > 1 else (), level=classification.highest_value(p.level for p in parts))


class Prefs:
    """Small values kept per user (QgsSettings in QGIS): the images listed without their file, per store (in QGIS only while it runs)."""

    def __init__(self):
        self.values: dict[str, str] = {}

    def get(self, key: str) -> Optional[str]:
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value


def _text(n: Optional[float]) -> str:
    return "" if n is None else str(n)


def _seconds(o: Observation) -> Observation:
    def s(t):
        return None if t is None else int(t // 1000)
    return replace(o, image_time=s(o.image_time), created_at=s(o.created_at), updated_at=s(o.updated_at), deleted_at=s(o.deleted_at))


def _same(a: Optional[Observation], b: Observation) -> bool:
    """Whether a record read again is the one known here (services that keep whole seconds aside)."""
    return a is not None and (a == b or _seconds(a) == _seconds(b))


def _width_of(entry: Any) -> Optional[float]:
    """An entry's width, when it has one (entries made before widths have none)."""
    return getattr(entry, "width", None)


def _areas_word(areas: Iterable[ObsArea]) -> str:
    """What some areas are called together: 「不可範囲」, 「誤検出」, or 「不可範囲・誤検出」 when both."""
    kinds = {"不可範囲" if a.unseen else "誤検出" for a in areas}
    return "・".join(k for k in ("不可範囲", "誤検出") if k in kinds) or "不可範囲"


def _error_text(error: Exception) -> str:
    return str(error) or type(error).__name__


def _counted(rows: list[Observation]) -> list[Observation]:
    """
    Records with their 数量 as kept: 2 or more, else none (one thing); none on a 消失 or 不可 record (すべて消失 too).
    Their 可動部 too: none on a 消失 or 不可 record, nor on one of several things.
    """
    out = []
    for o in rows:
        n = kept_quantity(o.quantity, o.present and not o.unseen)
        parts = kept_parts(o.parts, o.present and not o.unseen, n)
        out.append(o if n == o.quantity and parts == o.parts else replace(o, quantity=n, parts=parts))
    return out


@dataclass
class FormValues:
    """What the record form says."""
    object: str = ""
    kind: str = ""
    activity: str = ""
    note: str = ""
    confidence: str = ""
    length: str = ""
    heading: str = ""
    width: str = ""
    #: 数量 as typed ('' or 1: one thing).
    quantity: str = ""
    #: 建物 ID (建物台帳): the building chosen; '' not said (a record changed keeps its own, a thing carried over its
    #: last one's, a new one none); NO_BUILDING taken off.
    building: str = ""
    #: 可動部: what the form says of its class's parts (a JSON list, core/obs/parts.py; "[]" none of them); '' not said
    #: (no parts shown: a record changed keeps its own, a new one has none). A record's values of parts its class no
    #: longer has are kept as they are.
    parts: str = ""
    #: 候補の種別 (core/obs/candidates.py): the candidates the form says (a JSON list; "[]" none: one kind); '' not said (a
    #: record changed keeps its own while its kind stays, a new one has none). Said, the kind is their common class.
    candidates: str = ""
    #: 機密区分 (classification.join) chosen; '' not said (a record changed keeps its own, a new one its image's). Never below
    #: the image's and the table's (ObservationBook.level_floor).
    level: str = ""
    #: What the person answered (core/obs/same_thing.py), '' not asked: SAID, the name typed is another thing's than the
    #: one written alike; WHOLE or SPLIT, the thing given another 大分類; SAID, a second record of the thing on the image.
    apart: str = ""
    across: str = ""
    twice: str = ""



@dataclass
class BulkOutcome:
    """What became of a bulk change of records."""
    saved: list = field(default_factory=list)
    #: Already as asked.
    unchanged: int = 0
    #: 消失 records, whose activity was left empty.
    absent: int = 0
    #: 消失 and 不可 records, left without a 数量.
    uncounted: int = 0
    #: Records whose 可動部 were not set (消失・不可, several things, a class without those parts).
    partless: int = 0
    #: The records were saved but not their parts (the table of parts refused them): why.
    parts_problem: str = ""
    #: Chosen but no longer here (deleted).
    missing: int = 0
    #: Not saved: of them, changed by someone else since read.
    failed: int = 0
    conflicts: int = 0
    error: str = ""
    #: The things that would be of two 大分類 (same_thing.Across): nothing changed until said which.
    across: list = field(default_factory=list)
    #: The other records of those things, changed with them (WHOLE).
    rest: int = 0

    def text(self) -> str:
        parts = [f"{len(self.saved)} 件の記録を一括変更" + (f"（同じ対象物の他の記録 {self.rest} 件も）" if self.rest and self.saved else "")]
        if self.unchanged:
            parts.append(f"変更不要 {self.unchanged} 件")
        if self.absent:
            parts.append(f"消失の {self.absent} 件は活動なしのまま")
        if self.uncounted:
            parts.append(f"消失・不可の {self.uncounted} 件は数量なしのまま")
        if self.partless:
            parts.append(f"可動部を変更しなかった {self.partless} 件（消失・不可・数量 2 以上か、その可動部のない分類）")
        if self.parts_problem:
            parts.append(f"可動部は保存不可（{self.parts_problem}。次に記録を保存するときに再送）")
        if self.failed:
            why = (f"うち {self.conflicts} 件は他の人が先に変更。「最新を取得」を押してから変更" if self.conflicts else self.error)
            parts.append(f"保存不可 {self.failed} 件（{why}）")
        return "・".join(parts)


@dataclass
class RemoveOutcome:
    """What became of deleting several records at once (or some things' records: 対象物ごと削除)."""
    removed: list = field(default_factory=list)
    #: Chosen but no longer here (already deleted).
    missing: int = 0
    #: Not deleted: of them, changed by someone else since read.
    failed: int = 0
    conflicts: int = 0
    error: str = ""
    #: 対象物ごと削除: the things' names (said instead of the count alone).
    things: list = field(default_factory=list)

    def text(self) -> str:
        if self.things:
            from .thing_removal import names_text

            images = len({o.image_id for o in self.removed if o.image_id})
            parts = [f"{names_text(self.things)}の記録 {len(self.removed)} 件（画像 {images} 枚）を削除"]
        else:
            parts = [f"{len(self.removed)} 件の記録を削除"]
        if self.missing:
            parts.append(f"削除済み {self.missing} 件")
        if self.failed:
            why = (f"うち {self.conflicts} 件は他の人が先に変更。「最新を取得」を押してから削除" if self.conflicts else self.error)
            parts.append(f"削除不可 {self.failed} 件（{why}）")
        return "・".join(parts)


def _values_of(o: Observation) -> FormValues:
    """What the form would say of a record (a draft of one not made in the form)."""
    return FormValues(object=o.object_name, kind=o.kind, activity=o.activity, note=o.note, confidence=o.confidence,
                      length=_text(o.length), heading=_text(o.heading), width=_text(o.width), quantity=_text(o.quantity),
                      building=o.building_id, parts=values_json(o.parts) if o.parts else "",
                      candidates=candidates_json(o.candidates) if o.candidates else "")


@dataclass
class Held:
    """
    A record confirmed and shown at once while it is sent behind the screen
    (a shared store; hold_submit, hold_carry: a slow server, tsudo 2026-11-28).
    """
    #: The record as it is saved.
    record: Observation
    #: The record as listed before (a change, a record held again), put back when it is not saved; None for a new one.
    before: Optional[Observation]
    #: What is kept in 「保存できなかった観測記録」 when it is not saved.
    draft: Draft
    #: The draft the form was opened from (it goes once saved).
    replaces: str = ""
    #: The form it came from (lon, lat, editing, source, FormValues), opened again when not saved; None: not from the form.
    form: Optional[tuple] = None
    #: What is said once saved.
    done: str = ""
    #: A typed name of an individual not among the records read (name, kind, the record changed): which thing it
    #: is, looked for in the store when it is sent (send_held), not while the person waits.
    resolve: Optional[tuple] = None


@dataclass
class Sent:
    """What send_held did: the records saved (as kept), and those not, each with why and its draft's id."""
    saved: list[Observation] = field(default_factory=list)
    lost: list[tuple[Held, str, str]] = field(default_factory=list)


class ObservationBook(ReviewFlowPart, SameThingPart, UnclassedPart, ElsewherePart):
    """The records of one store, and what is done with them."""

    def __init__(self, store: ObservationStore, area_store: AreaStore, taxonomy_store: TaxonomyStore,
                 vocabulary: ObservationVocabulary, observer: Callable[[], str] = lambda: "",
                 prefs: Optional[Prefs] = None, say: Callable[[str], None] = lambda message: None,
                 drafts: Any = None):
        self.store = store
        self.area_store = area_store
        self.taxonomy_store = taxonomy_store
        self.vocabulary = vocabulary
        self.observer = observer
        self.prefs = prefs or Prefs()
        #: Where the records not saved wait (core/obs/drafts.py): the 送信待ち outbox in the plugin.
        self.shelf = drafts if drafts is not None else PrefsDrafts(self.prefs)
        self.say = say
        self.lock = threading.RLock()
        #: Every record and area (deleted ones too).
        self.records: list[Observation] = []
        self.areas: list[ObsArea] = []
        self._taxonomy: list[Taxon] = with_ids(vocabulary.taxonomy)
        #: What the classes were called before (merged, renamed, moved: former_names.py), read with them.
        self.former: FormerNames = NO_NAMES
        #: The classes by kind and id, and the individuals' ids by name, of the classification they were made of (_class_index).
        self._classes_index: tuple = (None, None, None)
        #: Why a record may not be of a kind, by kind (kind_problem), with the classification it was looked for in.
        self._kind_problems: tuple[Any, dict[str, str]] = (None, {})
        #: The kinds written out (settled_kind), by kind as said, with the classification they were looked for in.
        self._kinds_settled: tuple[Any, dict[str, str]] = (None, {})
        #: The individuals' own plans and each kind's class's (as asked), with the classification and the fields they were
        #: read from (_plans).
        self._plans_kept: tuple = (None, None, None, {})
        #: Whether `_taxonomy` is the store's: CLASSES_UNREAD (not asked yet), CLASSES_READ (read once at least; a read
        #: that fails after keeps it), CLASSES_FAILED (never read: the configured one is shown, and not saved over the
        #: store's, as a save deletes the rows it does not have).
        self._classes = CLASSES_UNREAD
        self._classes_why = ""
        #: The individuals' words for 備考 (note_words) and the classification they are of.
        self._note_words: tuple[Optional[list[Taxon]], tuple] = (None, ())
        #: known_fields() as made last: (the classification, the whole's fields, the fields).
        self._known_fields: tuple[Any, Any, list[SpecField]] = (None, None, [])
        #: class_names of the classification they were made from.
        self._class_names: tuple[Any, ClassNames] = (None, OWN_NAMES)
        #: taxonomy() as made last: (the classification, its kinds, the records' kinds it does not have, the classes shown).
        self._taxonomy_shown: tuple[Any, frozenset[str], Optional[tuple[str, ...]], list[Taxon]] = (None, frozenset(), None, [])
        self.spec_fields: list[SpecField] = list(vocabulary.spec_fields)
        #: The images in time order: the open ones and those listed without their file.
        self.images: list[ObservedImage] = []
        self.current: Optional[ObservedImage] = None
        self._open: list[ObservedImage] = []
        #: Images recorded on from a dashboard, neither open nor listed (elsewhere.py), by id; the ids given to its forms.
        self.visitors: dict[str, ObservedImage] = {}
        self._given: dict[str, None] = {}
        #: Times typed for images that do not say (by image id).
        self.manual_times: dict[str, int] = {}
        #: 衛星名 typed for images that do not say (by image id).
        self.manual_satellites: dict[str, str] = {}
        self.listed: list[ListedImage] = parse_listed_images(self.prefs.get(self._listed_key))
        #: 機密区分 of images by id, asked of the catalogs (core/catalog image_levels): of those not open, for an import
        #: (the dock sets it; the server is asked).
        self.image_levels: Callable[[Sequence[str]], Mapping[str, str]] = lambda ids: {}
        #: What the last record said (offered first next time; kept per store across sessions).
        self.last = self._read_last()
        self.loaded = False
        self.status = ""
        #: When the records were last read whole or refreshed (ms, this computer's clock; 0: not yet).
        self._read_at = 0
        #: The draft kept last (a save that did not go through).
        self.last_draft_id = ""
        #: Records made here with ids of their own and not sent yet: saved without asking the store about them first
        #: (EsriObservationStore.expect_new; a slow server, 2026-11-28).
        self._made: set[str] = set()
        #: Records confirmed and shown, waiting to be sent (by id), and those being sent (Held; send_held).
        self._held: dict[str, Held] = {}
        self._flight: dict[str, Held] = {}
        #: A send of what is held is asked for already (ask_send).
        self._send_asked = False
        #: Checked areas shown and not taken by the store yet (by id; hold_area, send_area).
        self._areas_sending: dict[str, ObsArea] = {}
        #: The records a refresh found changed (by someone else): a form opened on one before is not saved over it.
        self.changed_by_others: set[str] = set()
        #: Record id → the 更新日時 of its last save from here (changed_since: any other one read is someone else's).
        self._own_stamps: dict[str, Optional[float]] = {}
        #: A shared store (Esri) is read only as needed (scope.py, 2026-11-18): the records around the images recorded on
        #: (`_around`: image id → its footprint and time when read) and what features asked for. A local store is read whole.
        self.scoped = bool(getattr(store, "scoped", False))
        self._around: dict[str, tuple] = {}
        #: Image id → (around key, when it could not be read): not asked again for AROUND_RETRY_MS (the screens ask on every render).
        self._around_failed: dict[str, tuple] = {}
        #: Where a place (lon, lat) is in an image's file as the image lies on the map now: (image id, lon, lat) →
        #: (file, pixel x, pixel y), None when the image is not open (set by the plugin: qgis_io/pixel_place.py).
        self.locate: Optional[Callable[[str, float, float], Optional[tuple[str, float, float]]]] = None
        #: 画像の欠け (core/obs/gaps.py): what is known of the open images' gaps, and how they are read (set by the
        #: plugin: qgis_io/image_gaps.py; None: not read, every thing shown).
        self.gaps = GapMemory()
        self.read_gaps: Optional[GapReader] = None
        #: Where what the screen leaves out of a refused save goes (the server's own words: QGIS's log, set by the plugin; None: nowhere).
        self.log: Optional[Callable[[str], None]] = None

    # ---- what is said --------------------------------------------------

    def _say(self, message: str) -> str:
        self.status = message
        self.say(message)
        return message

    def _why(self, error: Exception) -> str:
        """
        Why a save failed, as the screen says it (「1 件をサーバーが受け付けない［E305］」); with the server's own words in
        the log (tsudo 2026-12-24: a refused save told only how many, nowhere why).
        """
        if self.log is not None and errors.describe(error)[1]:
            self.log(errors.detailed(error))
        return _error_text(error)

    @property
    def label(self) -> str:
        return self.store.label

    def confidences(self) -> list[ConfidenceLevel]:
        """The levels of 確度 offered, the surest first."""
        return self.vocabulary.confidences

    def first_confidence(self, kind: str = "") -> Optional[str]:
        """
        確度の初期値 of a new record's form for an image of a kind of sensor (first_confidence.py; '' : 確度なし). None:
        not given, or a level this store does not have (the vocabulary's, with the store's own levels).
        """
        label = self.vocabulary.first_confidence.of(kind)
        return label if not label or any(c.label == label for c in self.confidences()) else None

    # ---- reading -------------------------------------------------------

    def reload(self) -> str:
        """
        Reads the records, areas and classification again from the stores: a
        shared store's records around the image recorded on now (read_around),
        a local store's every record.
        """
        started = now_ms()
        self._say(f"{self.store.label} から記録を取得中…")
        if self.scoped:
            return self._reload_scoped(started)
        self._read_classes()
        message = ""
        try:
            areas = self.area_store.load()
        except Exception as error:  # noqa: BLE001
            areas = []
            message = f"{self.area_store.label} から不可範囲の取得に失敗: {_error_text(error)}"
        try:
            records = self.store.load()
            text = f"{self.store.label}: {len(living(records))} 件の記録、{len(flows(records))} の対象物"
        except Exception as error:  # noqa: BLE001
            records = []
            text = f"{self.store.label} から記録の取得に失敗: {_error_text(error)}"
        with self.lock:
            self.records = self._with_sending(records)
            if not text.startswith(f"{self.store.label} から記録の取得に失敗"):
                self._read_at = started
            self.areas = self._with_areas_sending(areas)
            self.loaded = True
        self._fill_local_ids(records)
        return self._say(message or text)

    def _fill_local_ids(self, records: list[Observation]) -> None:
        """A store on this computer: its records (as read, before _resolved) given their 分類 ID and 個体 ID (and
        old paths made the classes' now) as soon as read, quietly (「記録の種別の統一」 without asking: the person's own records)."""
        if self.scoped or not self.class_ids_kept or not callable(getattr(self.store, "relabel", None)):
            return
        plan = plan_sync([ClassMark(o.id, o.kind, o.class_id, o.object_name, o.member_id, o.read_kind, candidates_json(o.candidates), o.object_id) for o in records],
                         self._taxonomy, self.known_fields(), self._kept_member_ids(), self.former)
        if plan.changed:
            self.sync_classes(plan, quiet=True)

    def _read_classes(self) -> None:
        """Reads the classification and specification fields (as the viewer: one that fails is not told here)."""
        try:
            self._read_taxonomy()
        except Exception:  # noqa: BLE001 (kept as they were: _read_taxonomy)
            pass

    @property
    def classes_failure(self) -> str:
        """Why the store's classification was never read (the configured one is shown instead); "" once it was, or before it is asked."""
        return self._classes_why if self._classes == CLASSES_FAILED else ""

    def know_classes(self) -> None:
        """
        The classification read when it was not asked for yet: what works on
        records before an image is recorded on (取り込み, 「分類なしの記録」, the
        手元用ダッシュボード) judges their kinds by it, not by the configured one.
        """
        if self._classes == CLASSES_UNREAD:
            self._read_classes()

    def _reload_scoped(self, started: int) -> str:
        image = self.current
        wanted = [image] if image is not None else []

        def caught(read):
            try:
                return read(), None
            except Exception as error:  # noqa: BLE001 (each told as before)
                return None, error

        # The classes, the records around the image and its 不可範囲 do not need each other: read at once.
        _, (records, failed), (areas, areas_failed) = read_together(
            self._read_classes,
            lambda: caught(lambda: self.store.load_around([self._around_key(i) for i in wanted]) if wanted else []),
            lambda: caught(lambda: self._find_areas(image_ids=[i.id for i in wanted]) if wanted else []))
        if failed is not None:
            with self.lock:
                self.records, self._around = self._with_sending([]), {}
                self._around_failed = {i.id: (self._around_key(i), now_ms()) for i in wanted}
                self.loaded = True
            return self._say(f"{self.store.label} から記録の取得に失敗: {_error_text(failed)}")
        message = ""
        if areas_failed is not None:
            areas = []
            message = f"{self.area_store.label} から不可範囲の取得に失敗: {_error_text(areas_failed)}"
        with self.lock:
            self.records = self._with_sending(records)
            self.areas = self._with_areas_sending(areas)
            self._around = {i.id: self._around_key(i) for i in wanted}
            self._read_at = started
            self.loaded = True
        if message:
            return self._say(message)
        if image is None:
            return self._say(f"{self.store.label}: 画像を選択すると、その画像と周辺の記録を取得")
        here = sum(1 for o in records if o.image_id == image.id and o.deleted_at is None)
        return self._say(f"{self.store.label}: この画像 {here} 件、周辺の記録 {len(living(records)) - here} 件")

    def _around_key(self, image: "ObservedImage") -> tuple:
        """What load_around asks for an image: its id, its footprint grown by the 同一候補 radius, its time."""
        box = tuple(grown(image.box, self.vocabulary.match_radius)) if image.box else None
        return (image.id, box, image.time)

    def _find_areas(self, image_ids: Sequence[str] = (), start: Optional[float] = None, end: Optional[float] = None) -> list[ObsArea]:
        find_ = getattr(self.area_store, "find", None)
        if find_ is None:
            from .stores import area_in

            return [a for a in self.area_store.load() if area_in(a, image_ids, start, end)]
        return find_(image_ids, start, end)

    def needs_around(self, image_id: Optional[str] = None) -> bool:
        """Whether the records around the image recorded now (or the open one of `image_id`) are still to be read (read_around)."""
        image = self._image(image_id)
        if not self.scoped or not self.loaded or image is None:
            return False
        key = self._around_key(image)
        failed = self._around_failed.get(image.id)
        if failed is not None and failed[0] == key and now_ms() - failed[1] < AROUND_RETRY_MS:
            return False
        return self._around.get(image.id) != key

    def read_around(self, image_id: Optional[str] = None) -> Optional[str]:
        """
        Reads the records around the image recorded now (or the open one of `image_id`;
        EsriObservationStore.load_around), and its 不可範囲, when not read yet;
        merged into those read before. What is said, None when nothing was read.
        """
        image = self._image(image_id)
        if not self.needs_around(image_id):
            return None
        try:
            records = self._load_around(image)
        except Exception as error:  # noqa: BLE001
            self._around_failed[image.id] = (self._around_key(image), now_ms())
            return self._say(f"{self.store.label} から記録の取得に失敗: {_error_text(error)}")
        here = sum(1 for o in records if o.image_id == image.id and o.deleted_at is None)
        return self._say(f"{self.store.label}: この画像 {here} 件、周辺の記録 {len(living(records)) - here} 件")

    def _load_around(self, image: ObservedImage) -> list[Observation]:
        """The records around an image and its 不可範囲 read from a shared store and merged; the records. Raises what the store raises."""
        key = self._around_key(image)
        records = self.store.load_around([key])
        areas = self._find_areas(image_ids=[image.id])
        self._around_failed.pop(image.id, None)
        with self.lock:
            self.records = self._with_sending(merged(self.records, records))
            self.areas = merged(self.areas, areas)
            self._around[image.id] = key
        return records

    def fetch(self, query: RecordQuery) -> list[Observation]:
        """
        The records of a query (scope.RecordQuery), for what works on more than
        the images recorded on (通報, 書き出し, 報告書, 引き継ぎ…): asked of a
        shared store and kept here too; a local store's are all read already.
        Raises what the store raises.
        """
        if not self.scoped:
            if not self.loaded:
                self.reload()
            with self.lock:
                return [o for o in self.records if query.matches(o)]
        self.know_classes()
        query = self.with_class_ids(query)
        if self.former.members and (query.object_ids or query.member_ids):
            # Those written of an individual (or its 対象物) before it was merged into this one.
            query = replace(query, object_ids=(*query.object_ids, *self.former.things_became(query.object_ids)),
                            member_ids=(*query.member_ids, *self.former.members_became(query.member_ids)))
        found = self._resolved(self.store.find(query))
        with self.lock:
            self.records = self._with_sending(merged(self.records, found))
        return found

    def with_class_ids(self, query: RecordQuery) -> RecordQuery:
        """A query of classes with their 分類 ID too: a record kept with an old path of the class (a rename not written to it) is of it."""
        if not query.kinds or query.class_ids or not self.class_ids_kept:
            return query
        index = self._class_index()[0]
        return replace(query, class_ids=tuple(dict.fromkeys(i for k in query.kinds for i in index.below(k))))

    def fetch_areas(self, image_ids: Sequence[str] = (), start: Optional[float] = None, end: Optional[float] = None) -> list[ObsArea]:
        """The areas (不可範囲・誤検出) of some images or a period (as fetch)."""
        from .stores import area_in

        if not self.scoped:
            if not self.loaded:
                self.reload()
            with self.lock:
                return [a for a in self.areas if area_in(a, image_ids, start, end)]
        found = self._find_areas(image_ids, start, end)
        with self.lock:
            self.areas = merged(self.areas, found)
        return found

    def fetch_things(self, object_ids: Iterable[str]) -> list[Observation]:
        """Every record of some things (their whole flow), as fetch."""
        ids = tuple(dict.fromkeys(i for i in object_ids if i))
        return self.fetch(RecordQuery(object_ids=ids)) if ids else []

    def fetch_individuals(self, image_id: str, days: float = LOOK_DAYS) -> list[Observation]:
        """
        ありえない移動 (点検, core/obs/move_check.py): the records of the known
        individuals recorded on an image, `days` before and after it (as
        fetch; [] when it has none: nothing asked).
        """
        with self.lock:
            here = [o for o in self.records if o.image_id == image_id and compared(o)]
        if not here:
            return []
        span = days * 86_400_000
        times = [o.image_time for o in here]
        return self.fetch(RecordQuery(member_ids=tuple(dict.fromkeys(o.member_id for o in here)),
                                      start=min(times) - span, end=max(times) + span, living=True))

    def _relevant(self, changed: list[Observation]) -> list[Observation]:
        """Of the records someone else changed, those that belong with the ones read here (a shared store)."""
        things = {o.object_id for o in self.records}
        known = {o.id for o in self.records}
        boxes = [key[1] for key in self._around.values() if key[1]]
        return [o for o in changed if o.id in known or o.image_id in self._around or o.object_id in things
                or any(b[0] <= o.lon <= b[2] and b[1] <= o.lat <= b[3] for b in boxes)]

    def refresh(self) -> Optional[str]:
        """
        Reads what others saved since the last read (or this one) and merges
        it into the records here, quietly: the 更新日時 of a few minutes
        before then (computers' clocks differ). Everything is read again when
        the store cannot tell what changed (a local store, a layer without
        更新日時 or that deletes for good). What changed is said; None when
        nothing did (or it could not be read: then the records stay as they
        were and a later refresh or 「最新を取得」 tries again).
        """
        started = now_ms()
        since = self._read_at
        load_changed = getattr(self.store, "load_changed", None)
        try:
            changed = load_changed(since - REFRESH_SLACK_MS) if load_changed is not None and since else None
            if changed is None:
                # A shared store that cannot tell what changed (or is not reached: its cache): the images' surroundings again.
                records = self.store.load_around(list(self._around.values())) if self.scoped else self.store.load()
        except Exception:  # noqa: BLE001 (quiet: the next refresh tries again)
            return None
        with self.lock:
            sending = set(self._held) | set(self._flight)
            if changed is not None:
                changed = self._resolved(changed)
            if changed is not None and self.scoped:
                changed = self._relevant(changed)
            if changed is not None and sending:
                # Being sent from here: the store's older one is not someone else's change.
                changed = [o for o in changed if o.id not in sending]
            if changed is None and self.scoped:
                before = {o.id: o for o in self.records}
                news = [o for o in records if not _same(before.get(o.id), o)]
                fresh = {o.id for o in records}
                gone = {o.id for o in self.records if o.image_id in self._around and o.id not in fresh and o.id not in sending}
                news = [o for o in news if o.id not in sending]
                self.records = self._with_sending(merged([o for o in self.records if o.id not in gone], records))
            elif changed is None:
                before = {o.id: o for o in self.records}
                news = [o for o in records if not _same(before.get(o.id), o)]
                gone = set(before) - {o.id for o in records} - sending
                news = [o for o in news if o.id not in sending]
                self.records = self._with_sending(records)
            else:
                at = {o.id: i for i, o in enumerate(self.records)}
                news = [o for o in changed if o.id not in at or not _same(self.records[at[o.id]], o)]
                gone = set()
                for o in news:
                    if o.id in at:
                        self.records[at[o.id]] = o
                    else:
                        at[o.id] = len(self.records)
                        self.records.append(o)
            self._read_at = started
            self.changed_by_others |= {o.id for o in news}
        if not news and not gone:
            return None
        return self._say(f"{self.store.label}: 他の人の記録 {len(news) + len(gone)} 件を取得")

    def reload_taxonomy(self) -> str:
        """
        Reads the classification and specification fields again (as others may
        have changed them in a shared store); kept as they were when it fails.
        """
        self._say(f"{self.taxonomy_store.label} から分類を取得中…")
        try:
            self._read_taxonomy()
        except Exception as error:  # noqa: BLE001
            return self._say(f"{self.taxonomy_store.label} から分類の取得に失敗: {_error_text(error)}")
        return self._say(f"{self.taxonomy_store.label}: 分類 {len(self._taxonomy)} 件を取得")

    def _taxonomy_again(self) -> None:
        """The classification read again after a save that found others' changes (left as it is when it cannot be read)."""
        try:
            self._read_taxonomy()
        except Exception as error:  # noqa: BLE001
            self._why(error)

    def _read_taxonomy(self) -> None:
        """
        Reads the classification and specification fields again; raises what
        the store raises. Both are kept as they were then: a read failing is
        not the store having none (the configured ones shown are not saved
        over the store's while it was never read: _save_taxonomy).
        """
        try:
            kept = self.taxonomy_store.load()
            fields = self.taxonomy_store.load_fields()
            # (After the classes: one merged in between is then still one, not a former name that leads nowhere.)
            former = former_or_none(self.taxonomy_store, self.former, self.log)
        except Exception as error:
            with self.lock:
                if self._classes != CLASSES_READ:
                    self._classes, self._classes_why = CLASSES_FAILED, _error_text(error)
            raise
        with self.lock:
            self._taxonomy = with_ids(kept if kept is not None else self.vocabulary.taxonomy)
            self.former = former
            self.spec_fields = fields if fields is not None else list(self.vocabulary.spec_fields)
            self._classes = CLASSES_READ
            # Records read before with a path renamed since (by someone else): read as their classes' now.
            self.records = self._resolved(self.records)

    def flows(self) -> list[ObjectFlow]:
        """Every thing's flow."""
        return flows(self.records)

    def living(self) -> list[Observation]:
        return living(self.records)

    def away_ids(self) -> set[str]:
        """The ids of the 不在 records read (flows.away_ids: not come yet, or still away after its 消失)."""
        return away_ids(self.records)

    def away_of(self, records: Iterable[Observation]) -> set[str]:
        """
        Of some records (to be written: 書き出し, 報告書, 引き継ぎ), the ids of the 不在 ones (flows.away_ids), from
        their things' whole records: a shared store is asked for the flows of the things some of them say were not
        there (a period's records alone would make a 消失 whose sighting came before the period read 不在).
        """
        records = list(records)
        absent = {o.object_id for o in records if not o.present and not o.unseen}
        if not absent:
            return set()
        if self.scoped:
            self.fetch_things(absent)
        with self.lock:
            known = {o.id: o for o in self.records if o.object_id in absent}
        known.update((o.id, o) for o in records if o.object_id in absent)
        return away_ids(known.values()) & {o.id for o in records}

    def absent_word(self, object_id: str, at: Optional[int], leaving: str = "") -> str:
        """
        What a record of a thing as not there at a time (an image's) is called, as away_ids: 「消失」 when the record
        of it just before (that looked, but `leaving`'s, the one being changed) says it was there, else 「不在」 (not
        come yet, or still away). 「消失」 without a time.
        """
        if at is None:
            return absent_word(False)
        rows = sorted((o for o in living(self.records) if o.object_id == object_id and o.id != leaving and not o.unseen
                       and time_key(o) <= at), key=lambda o: (time_key(o), o.created_at))
        return absent_word(not rows or not rows[-1].present)

    def _said_absent(self, record: Observation) -> str:
        """「消失」 or 「不在」 for a record saved as not there (as the list will show it)."""
        return state_text(record, self.absent_word(record.object_id, time_key(record), record.id) == absent_word(True))

    def flow(self, object_id: str) -> Optional[ObjectFlow]:
        rows = [o for o in living(self.records) if o.object_id == object_id]
        return flow_of(rows) if rows else None

    def record(self, record_id: str) -> Optional[Observation]:
        return next((o for o in self.records if o.id == record_id), None)

    def here(self, deleted: bool = False) -> list[Observation]:
        """The records of the image recorded now (the deleted ones too when asked), by name."""
        image = self.current
        if image is None:
            return []
        rows = [o for o in self.records if o.image_id == image.id and (deleted or o.deleted_at is None)]
        return sorted(rows, key=lambda o: o.object_name)

    # ---- the images ----------------------------------------------------

    @property
    def _listed_key(self) -> str:
        return f"listed_images/{self.store.label}"

    @property
    def _last_key(self) -> str:
        return f"last_values/{self.store.label}"

    def _read_last(self) -> FormValues:
        try:
            value = json.loads(self.prefs.get(self._last_key) or "{}")
        except ValueError:
            value = {}
        if not isinstance(value, dict):
            value = {}
        return FormValues(**{k: str(value.get(k) or "") for k in ("kind", "activity", "confidence")})

    def remember(self, kind: Optional[str] = None, activity: Optional[str] = None, confidence: Optional[str] = None) -> None:
        """
        What the next new record offers first (None: as it was), kept for the
        next session too. Not in a task: the prefs are QgsSettings in QGIS.
        """
        last = self.last
        self.last = FormValues(kind=last.kind if kind is None else kind_of(path_of(kind)),
                               activity=last.activity if activity is None else activity.strip(),
                               confidence=last.confidence if confidence is None else confidence.strip())
        if self.last != last:
            self.prefs.set(self._last_key, json.dumps({"kind": self.last.kind, "activity": self.last.activity,
                                                       "confidence": self.last.confidence}, ensure_ascii=False))

    def set_open_images(self, images: Sequence[ObservedImage], selected: Optional[str] = None) -> None:
        """The project's images again (call when they change): in order of acquisition time with those listed without their file."""
        with self.lock:
            self._open = list(images)
            self._order(selected)

    def _with_manual(self, info: ObservedImage) -> ObservedImage:
        manual = self.manual_times.get(info.id)
        if info.time is None and manual is not None:
            info = replace(info, time=manual, origin="manual")
        satellite = self.manual_satellites.get(info.id)
        if not info.satellite and satellite:
            info = replace(info, satellite=satellite, satellite_origin="manual")
        return info

    def _order(self, selected: Optional[str] = None) -> None:
        entries = [self._with_manual(i) for i in self._open]
        ids = {e.id for e in entries}
        for listed in self.listed:
            if listed.id not in ids:
                entries.append(self._with_manual(ObservedImage(listed.id, listed.name, listed.time, listed.box, None,
                                                               "manual" if listed.time is not None else "", satellite=listed.satellite,
                                                               rings=listed.rings or None, scenes=tuple(listed.scenes),
                                                               level=listed.level)))
        entries.sort(key=lambda e: (e.time if e.time is not None else float("inf"), e.name))
        was = self.current
        keep = None
        if was is not None:
            # The same image: one of its layers still there (another of a record's images may have closed), or listed without its file.
            had = set(was.layer_ids)
            keep = next((e for e in entries if (had & set(e.layer_ids) if had else (not e.layer_id and e.id == was.id))), None)
        if keep is None and selected:
            keep = next((e for e in entries if selected in e.layer_ids), None)
        self.images = entries
        self.current = keep or (entries[0] if entries else None)

    def go_to(self, image_id: str) -> bool:
        """Records on the image of this id (an open one or one listed without its file) from now on."""
        entry = next((e for e in self.images if e.id == image_id), None)
        if entry is not None:
            self.current = entry
        return entry is not None

    def go_to_layer(self, layer_id: str) -> bool:
        """Records on the image of this layer (any of a record's images) from now on."""
        entry = next((e for e in self.images if layer_id in e.layer_ids), None)
        if entry is not None:
            self.current = entry
        return entry is not None

    def step(self, by: int) -> Optional[ObservedImage]:
        """The next (or previous) image in time."""
        if not self.images:
            return None
        at = self.images.index(self.current) if self.current in self.images else -1
        nxt = self.images[min(len(self.images) - 1, max(0, at + by))]
        self.current = nxt
        return nxt

    def list_image(self, image_id: str, name: str = "", time: Optional[int] = None, box: Optional[list[float]] = None,
                   replacing: Optional[str] = None) -> Optional[ObservedImage]:
        """Lists an image without its file (outside the catalog, or not opened here) and records on it."""
        image_id = image_id.strip()
        if not image_id:
            self._say("画像 ID を入力")
            return None
        info = ListedImage(image_id, name.strip() or image_id, time, box)
        with self.lock:
            self.listed = [i for i in self.listed if i.id not in (image_id, replacing)] + [info]
            self._save_listed()
            self._order()
            self.go_to(image_id)
        entry = self.current
        self._say(f"{info.name} は開いている画像と同じ ID（その画像で記録）" if entry and entry.file else f"ファイルのない画像 {info.name} を追加")
        return entry

    def list_images(self, images: list[ListedImage], replacing: Sequence[str] = ()) -> Optional[ObservedImage]:
        """
        Lists several images without their files at once (the catalog's
        「ファイルなしで記録」: their ids, times and footprints as the catalog
        says), the first one recorded on from now on; one listed before is
        replaced (the catalog's values win). The images of `replacing` listed
        before go off the list with it, in the same save (the catalog's
        「前の画像を閉じる」; their records stay); nothing goes when none is listed.
        """
        wanted: dict[str, ListedImage] = {}
        for i in images:
            image_id = i.id.strip()
            if image_id and image_id not in wanted:
                wanted[image_id] = replace(i, id=image_id, name=i.name.strip() or image_id)
        if not wanted:
            self._say("画像 ID のある画像を選択")
            return None
        first = next(iter(wanted))
        going = set(replacing) - set(wanted)
        with self.lock:
            gone = [i for i in self.listed if i.id in going]
            self.listed = [i for i in self.listed if i.id not in wanted and i.id not in going] + list(wanted.values())
            self._save_listed()
            self._order()
            self.go_to(first)
        entry = self.current
        if len(wanted) == 1:
            info = wanted[first]
            said = f"{info.name} は開いている画像と同じ ID（その画像で記録）" if entry and entry.file else f"ファイルのない画像 {info.name} を追加"
        else:
            opened = sum(1 for e in self.images if e.file and e.id in wanted)
            said = f"ファイルのない画像 {len(wanted)} 件を追加" + (f"。うち {opened} 件は開いている画像で記録" if opened else "")
        if gone:
            said += f"。前の {gone[0].name} は一覧から除外（記録は残る）" if len(gone) == 1 else f"。前の {len(gone)} 件は一覧から除外（記録は残る）"
        self._say(said)
        return entry

    def unlist_image(self, image_id: str) -> bool:
        """Takes an image without its file off the list (its records stay)."""
        return self.unlist_images([image_id]) > 0

    def unlist_images(self, image_ids: Sequence[str]) -> int:
        """
        Takes images without their files off the list at once (their records
        stay; one of them chosen: the first image then): how many were on it.
        Their layers removed from the map do it (ui/observation_dock).
        """
        wanted = set(image_ids)
        gone = [i for i in self.listed if i.id in wanted]
        if not gone:
            return 0
        with self.lock:
            self.listed = [i for i in self.listed if i.id not in wanted]
            self._save_listed()
            if self.current is not None and not self.current.file and self.current.id in wanted:
                self.current = None
            self._order()
        self._say(f"{gone[0].name} を一覧から除外（記録は残る）" if len(gone) == 1 else f"{len(gone)} 件を一覧から除外（記録は残る）")
        return len(gone)

    def _save_listed(self) -> None:
        self.prefs.set(self._listed_key, json.dumps([i.to_json() for i in self.listed], ensure_ascii=False))

    def recorded_images(self) -> list[ListedImage]:
        """The images the records name that are not in the list, newest first."""
        ids = {e.id for e in self.images}
        return [i for i in recorded_images(self.records) if i.id not in ids]

    def set_image_time(self, t: int) -> list[Observation]:
        """The time of the image recorded now, typed (for images that do not say); the records made without a time get it."""
        entry = self.current
        if entry is None:
            return []
        with self.lock:
            self.manual_times[entry.id] = t
            if not entry.file:
                self.listed = [replace(i, time=t) if i.id == entry.id else i for i in self.listed]
                self._save_listed()
            self._order()
        now = now_ms()
        timeless = [replace(o, image_time=t, updated_at=now) for o in self.records if o.image_id == entry.id and o.image_time is None]
        if timeless:
            self._save_records(timeless, f"{len(timeless)} 件の記録に撮像日時を入力")
        return timeless

    def keeps_satellite(self) -> bool:
        """Whether the store keeps 衛星名 (its layer has SATELLITE: a local one does; an Esri one once read)."""
        return satellite_supported(self.store)

    def set_image_satellite(self, name: str) -> list[Observation]:
        """
        衛星名 of the image recorded now, typed (for one that does not say): its
        records and areas (不可範囲・誤検出) made without it get it (as 撮像日時の入力 does).
        """
        entry = self.current
        name = clean_satellite(name)
        if entry is None or not name:
            return []
        with self.lock:
            self.manual_satellites[entry.id] = name
            if not entry.file:
                self.listed = [replace(i, satellite=name) if i.id == entry.id and not i.satellite else i for i in self.listed]
                self._save_listed()
            self._order()
        image = self.current if self.current is not None and self.current.id == entry.id else None
        name = image.satellite if image is not None and image.satellite else name
        now = now_ms()
        unnamed = [replace(o, satellite=name, updated_at=now) for o in self.records if o.image_id == entry.id and not o.satellite]
        areas = [replace(a, satellite=name, updated_at=now) for a in self.areas if a.image_id == entry.id and not a.satellite]
        if areas:
            try:
                self.area_store.save(areas)
            except Exception as error:  # noqa: BLE001 (said; the records still get it)
                self._say(f"{self.area_store.label} への{_areas_word(areas)}の保存に失敗: {self._why(error)}")
            else:
                kept = {a.id: a for a in self._kept_areas(areas)}
                with self.lock:
                    self.areas = [kept.get(a.id, a) for a in self.areas]
        if unnamed:
            self._save_records(unnamed, f"{len(unnamed)} 件の記録に衛星名「{name}」を入力")
        else:
            self._say(f"衛星名「{name}」を入力" + (f"（{_areas_word(areas)} {len(areas)} 件）" if areas else ""))
        return unnamed

    def inside(self) -> Optional[Callable[[float, float], bool]]:
        """The current image's footprint test."""
        return self._footprint(self.current)

    @staticmethod
    def _footprint(info: Optional[ObservedImage]) -> Optional[Callable[[float, float], bool]]:
        """
        An image's footprint test: its box; for one listed without its file, the
        catalog's outline when known (the box of a slanted strip is mostly outside it).
        """
        if info is None:
            return None
        rings = info.rings if not info.file else None
        box = info.box
        if rings:
            return lambda lon, lat: in_rings(rings, lon, lat)
        if not box:
            return None
        w, s, e, n = box
        return lambda lon, lat: w <= lon <= e and s <= lat <= n

    # ---- what may still be there ---------------------------------------

    def _carry_split(self, info: Optional[ObservedImage]) -> tuple[list[CarryOver], list[CarryOver]]:
        """
        (What may still be there in an image (the things of the images before and
        after, within its footprint), those of them in its gap: 画像の欠け, left out).
        """
        if info is None:
            return [], []
        every = carry_overs(self.records, info.ref, self._footprint(info))
        if not every or not self._has_pixels(info):
            return every, []
        gap = [c for c in every if self.gaps.in_gap(info.id, c.source)]
        if not gap:
            return every, []
        left = {id(c) for c in gap}
        return [c for c in every if id(c) not in left], gap

    def _has_pixels(self, info: ObservedImage) -> bool:
        """Whether an image's gap may be known: open as a file, or visited (its file read by the dashboard: elsewhere.py)."""
        return info.file or info.id in self.visitors

    def carried(self) -> list[CarryOver]:
        """What may still be there in this image (the things of the images before and after; not those in its gap)."""
        return self._carry_split(self.current)[0]

    def carried_for(self, image: Optional[str] = None) -> list[CarryOver]:
        """What may still be there in this image or the one of `image` (its id): within its footprint, not in its gap."""
        return self._carry_split(self._image(image))[0]

    def carried_split(self, image: Optional[str] = None) -> tuple[list[CarryOver], list[CarryOver]]:
        """(carried_for, gap_carried) of this image (or `image`), worked out once."""
        return self._carry_split(self._image(image))

    def gap_carried(self, image: Optional[str] = None) -> list[CarryOver]:
        """The things of the images before and after that lie in this image's gap (画像の欠け: not carried into it)."""
        return self._carry_split(self._image(image))[1]

    def unknown_gaps(self, image: Optional[str] = None) -> list:
        """The places of the things that may be in this image (or `image`) whose gap is not read yet ([] for one with no file)."""
        info = self._image(image)
        if info is None or not self._has_pixels(info):
            return []
        return self.gaps.unknown(info.id, [c.source for c in self._carry_split(info)[0]])

    def find_gaps(self, image: Optional[str] = None) -> int:
        """
        Reads (read_gaps: the image's pixels; may be slow, run off the screen's
        thread) whether the things that may be in this image (or `image`) lie
        in its gap, those not read yet; how many were found in it. An image
        that cannot be read has all its things shown (gaps.failed says why).
        """
        reader = self.read_gaps
        info = self._image(image)
        if reader is None or info is None or not info.file:
            return 0
        places = self.unknown_gaps(info.id)
        if not places:
            return 0
        look = self.gaps.look_of(info.id)
        try:
            found = reader(info.id, places)
            if found is None or len(found) != len(places):
                return 0
            return self.note_gaps(info, places, found, lambda more: reader(info.id, more), look)
        except Exception as error:  # noqa: BLE001 (a file that cannot be read: its things are shown)
            self.gaps.fail(info.id, str(error) or repr(error), look)
            return 0

    def note_gaps(self, info: ObservedImage, places: list, found: list, read: Callable[[list], Optional[list]], look: Any = None) -> int:
        """
        What was read of an image's gap kept (one answer per place); how many lie in it. Where nothing read was seen, the
        things recorded in the image are asked about too (`read`): none of them seen either, it is not taken for the gap
        but for a reading gone wrong, and every thing is shown (gaps.ALL_GAP).
        """
        if found and all(found) and not self.gaps.sees(info.id):
            here = [o for o in living(self.records) if o.image_id == info.id and o.present and not o.unseen]
            more = self.gaps.unknown(info.id, here)
            own = (read(more) or []) if more else []
            if all(own):
                self.gaps.fail(info.id, ALL_GAP, look)
                return 0
            self.gaps.note(info.id, more, own, look)
        self.gaps.note(info.id, places, found, look)
        return sum(1 for f in found if f)

    def lineup_things(self) -> tuple[list[tuple[Observation, str]], list[Observation]]:
        """
        自動位置補正 on this image: (the things where they stood in the images
        before, each once with the image it stood there in: the records
        carried into this one (継続・すべて継続, present) and the things that
        may still be here (白抜きの印) but in a 不可範囲; the
        records placed on this image by hand (clicked, moved; not carried):
        they lie on the picture, so they move with it if the person says).
        """
        image = self.current
        if image is None:
            return [], []
        here = [o for o in self.records if o.image_id == image.id and o.deleted_at is None]
        source = carried_from(self.records)
        things: list[tuple[Observation, str]] = []
        seen: set[str] = set()
        for o in here:
            if o.id in source and o.present and o.object_id not in seen:
                things.append((o, source[o.id]))
                seen.add(o.object_id)
        carried = self.carried()
        left = {id(c) for c in self.unseen_carried(carried)}
        for c in carried:
            if id(c) not in left and c.source.present and c.source.object_id not in seen:
                things.append((c.source, c.source.image_id))
                seen.add(c.source.object_id)
        placed = [o for o in here if o.id not in source]
        return things, placed

    def unseen_carried(self, carried: Optional[list[CarryOver]] = None, image: Optional[str] = None) -> list[CarryOver]:
        """The carried-over things that lie in one of the 不可範囲 of this image (or of `image`, its id): could not be seen there."""
        image = self._image(image)
        if image is None or not any(a.unseen and a.deleted_at is None and a.image_id == image.id for a in self.areas):
            return []
        carried = self.carried_for(image.id) if carried is None else carried
        return [c for c in carried if covering_areas(self.areas, image.id, c.source.lon, c.source.lat)]

    def unseen_reason_at(self, lon: float, lat: float, image: Optional[str] = None) -> str:
        """Why a place could not be seen in this image (or `image`): the reason of the latest 不可範囲 over it, '' when none is."""
        info = self._image(image)
        if info is None:
            return ""
        over = covering_areas(self.areas, info.id, lon, lat)
        return max(over, key=lambda a: a.created_at).unseen if over else ""

    def keeps_building(self) -> bool:
        """Whether the store keeps 建物 ID (its layer has BUILDING_ID: a local one does; an Esri one once read)."""
        return building_supported(self.store)

    def keeps_quantity(self) -> bool:
        """Whether the store keeps 数量 (its layer has QUANTITY: a local one does; an Esri one once read, 2026-11-24)."""
        return quantity_supported(self.store)

    def keeps_parts(self) -> bool:
        """Whether the store keeps the records' 可動部 (a local one does; an Esri one with its table of parts set)."""
        return parts_supported(self.store)

    def keeps_candidates(self) -> bool:
        """Whether the store keeps 候補の種別 (its layer has KIND_CANDIDATES: a local one does; an Esri one once read, 2026-12-10)."""
        return candidates_supported(self.store)

    def _plans(self) -> tuple[MemberPlans, dict[str, PlanOf]]:
        """The known individuals' own plans, and those of the classes asked for by kind (the same while the classification is)."""
        taxa, fields = self._taxonomy, self.known_fields()
        if self._plans_kept[0] is not taxa or self._plans_kept[1] is not fields:
            self._plans_kept = (taxa, fields, MemberPlans(taxa, fields), {})
        return self._plans_kept[2], self._plans_kept[3]

    def plan_of(self, kind: str, name: str = "", member_id: str = "") -> PlanOf:
        """
        The plan (平面図) of a thing of a kind and whose it is: the known individual's own (2026-12-23) when its
        対象物の名前 (or 個体 ID) is one's that has one, else its class's or the nearest class's above it; one
        without a plan when none has one.
        """
        if not (kind or "").strip():
            return PlanOf()
        members, classes = self._plans()
        own = members.find(name, kind, member_id) if name or member_id else None
        if own is not None:
            return own
        # The kept classification (the kinds only records use have no plan): asked for every record of a list.
        if kind not in classes:
            plan, path = plan_at(self._taxonomy, path_of(kind))
            classes[kind] = PlanOf(plan, tuple(path))
        return classes[kind]

    def plan_for(self, kind: str, name: str = "", member_id: str = "") -> Optional[Plan]:
        """The plan (平面図) of a thing of a kind (plan_of); None when none has one."""
        return self.plan_of(kind, name, member_id).plan

    def parts_for(self, kind: str, name: str = "", member_id: str = "") -> list[PartDef]:
        """The movable parts (可動部) a thing of a kind has: those recorded on its plan (目印 left out)."""
        plan = self.plan_for(kind, name, member_id)
        return plan.recorded() if plan is not None else []

    def parts_of(self, o: Observation) -> list[PartDef]:
        """The movable parts a record's thing has (parts_for, its individual's own plan first)."""
        return self.parts_for(o.kind, o.object_name, o.member_id)

    def class_parts(self, path: Sequence[str]) -> list[PartDef]:
        """
        The movable parts of a class's things together (可動部の状態): its plan's, then those only the own plans of its
        individuals have (and of the classes below that have its plan: one with its own is counted by itself).
        """
        taxa, path = self.taxonomy(), list(path)
        plan, whose = plan_at(taxa, path)
        own = [t.member(n).plan.recorded() for t in taxa if within(kind_of(t.path), path) for n in t.members or []
               if t.member(n).plan is not None and plan_at(taxa, t.path)[1] == whose]
        return joined_parts([plan.recorded() if plan is not None else [], *own])

    def _form_parts(self, said: str, kind: str, name: str, editing: Optional[Observation]) -> tuple[PartValue, ...]:
        """
        A record's parts as the form says them (FormValues.parts): '' not said (a record changed keeps its own); else
        its thing's parts as said, and the record's values of parts its thing does not have (now) kept as they are.
        """
        if not (said or "").strip():
            return editing.parts if editing is not None else ()
        given = values_of(said)
        if editing is None or not editing.parts:
            return given
        defs = self.parts_for(kind, name, editing.member_id if name == editing.object_name else "")
        shown = {d.id for d in defs} | {d.name for d in defs}
        others = [v for v in editing.parts if v.part_id not in shown and v.name not in shown]
        taken = {(v.part_id, v.name) for v in given}
        return given + tuple(v for v in others if (v.part_id, v.name) not in taken)

    def ai_missing(self, areas: bool = False, ask: bool = False) -> list[str]:
        """
        The AI columns (SOURCE, AI_LAYER…, 2026-11-27) the store's layer (`areas`: the 誤検出') lacks: no AI result
        is recorded there, nor one as wrong. [] for a local store; an Esri layer's as read (`ask`: asked first, as a save
        would, off the screen's thread), else [].
        """
        return ai_missing(self.area_store if areas else self.store, ask)

    def keeps_unseen(self) -> bool:
        """Whether 「不可」 records can be kept (the store's layer has the 不可の理由 attribute)."""
        return unseen_supported(self.store)

    def keeps_unseen_areas(self) -> bool:
        """Whether 不可範囲 can be kept (both layers have the 不可の理由 attribute: the things in one are recorded 不可)."""
        return unseen_supported(self.store) and unseen_supported(self.area_store)

    def candidates(self, lon: float, lat: float, kind: str = "", length: Optional[float] = None, heading: Optional[float] = None,
                   image: Optional[str] = None) -> list[MatchCandidate]:
        """The things of other images that may be the one at a place in this image (同一候補), likeliest first."""
        info = self._image(image)
        if info is None:
            return []
        return match_candidates(self.records, info.ref, lon, lat, kind, length, heading, radius=self.vocabulary.match_radius)

    def size_candidates(self, kind: str, length: Optional[float], width: Optional[float] = None,
                        keep: Optional[Callable[[list[str], str], bool]] = None) -> list[SizeCandidate]:
        """
        長さからの候補: the classes and known individuals whose 全長 is near a
        length measured (size_match.py), under the 大分類 of `kind` when it is
        one of the classification's, likeliest first.
        """
        taxa = self.taxonomy()
        root = (path_of(kind) or [""])[0]
        if root and not any(t.path[0] == root for t in taxa):
            root = ""
        return size_candidates(taxa, length, width, root, self.vocabulary.length_tolerance, keep=keep)

    def _image(self, image: Optional[str]) -> Optional[ObservedImage]:
        return self._known_image(image) if image else self.current

    # ---- writing records -----------------------------------------------

    def _placed(self, rows: list[Observation]) -> list[Observation]:
        """
        The records with where they are in their image's file (pixel_x,
        pixel_y, image_file): found for a new record and one moved (another
        place or image) from the image as it lies on the map now (moved by
        位置ずらし too: the file's own pixels), none when the image is not open
        (an old value is not kept for a new place). A record not moved keeps
        its own (an older one without them stays so); one given them now
        (an AI result found in the file, a place pressed on a dashboard's
        picture of it) keeps those.
        """
        before = {o.id: o for o in self.records}
        out = []
        for o in rows:
            was = before.get(o.id)
            if was is not None and (was.lon, was.lat, was.image_id) == (o.lon, o.lat, o.image_id):
                out.append(o)
                continue
            if o.pixel_x is not None and o.pixel_y is not None and (
                    was is None or (o.image_file, o.pixel_x, o.pixel_y) != (was.image_file, was.pixel_x, was.pixel_y)):
                out.append(o)
                continue
            found = None
            if self.locate is not None:
                try:
                    found = self.locate(o.image_id, o.lon, o.lat)
                except Exception:  # noqa: BLE001 (never stops a record: saved without its pixels)
                    found = None
            out.append(replace(o, image_file=found[0], pixel_x=found[1], pixel_y=found[2]) if found
                       else replace(o, pixel_x=None, pixel_y=None, image_file=""))
        return out

    #: Off by more than this (pixels) from where its place lies now, a carried record's pixel is found again (follow_lineup).
    PIXEL_SLACK = 0.05

    def follow_lineup(self, image_id: str) -> list[Observation]:
        """
        The records of an image whose place was carried from another image
        (継続・すべて継続: carried_places) with their pixel found again where
        that place lies on the image as it lies now, after it was lined up
        (位置ずらし・クイック幾何補正, or either taken back): the person lines
        the image up with the things carried (tsudo 2026-12-04). The records
        stay where they are on the map; only those whose pixel changed are
        saved (quietly but for how many). Those being sent are left as they
        are, and so is everything when the store keeps no pixels.
        """
        if self.locate is None:
            return []
        carried = carried_places(self.records)
        sending = self.sending_ids()
        now = now_ms()
        rows = []
        for o in self.records:
            if o.image_id != image_id or o.id not in carried or o.id in sending:
                continue
            try:
                found = self.locate(o.image_id, o.lon, o.lat)
            except Exception:  # noqa: BLE001 (left as it is)
                found = None
            if found is None:
                continue
            if (o.image_file == found[0] and o.pixel_x is not None and o.pixel_y is not None
                    and abs(o.pixel_x - found[1]) <= self.PIXEL_SLACK and abs(o.pixel_y - found[2]) <= self.PIXEL_SLACK):
                continue
            rows.append(replace(o, image_file=found[0], pixel_x=found[1], pixel_y=found[2], updated_at=now))
        if not rows or self._kept(rows[:1])[0].pixel_x is None:
            return []
        saved = self._save_records(rows, "")
        if saved:
            self._say(f"継続の記録 {len(saved)} 件の画素位置を、位置合わせ後の画像で再計算")
        return saved or []

    def _kept(self, rows: list[Observation]) -> list[Observation]:
        """The records as the store keeps them (an Esri layer without some optional attributes: those left out)."""
        as_kept = getattr(self.store, "as_kept", None)
        try:
            return as_kept(rows) if callable(as_kept) else rows
        except Exception:  # noqa: BLE001 (as they are)
            return rows

    def _kept_areas(self, areas: list[ObsArea]) -> list[ObsArea]:
        """The areas as the store keeps them (an Esri layer without SATELLITE: none)."""
        as_kept = getattr(self.area_store, "as_kept", None)
        try:
            return as_kept(areas) if callable(as_kept) else areas
        except Exception:  # noqa: BLE001 (as they are)
            return areas

    def _satellite_of(self, image_id: str) -> str:
        """衛星名 of an image open or listed now ('' when not known or not there)."""
        entry = self._known_image(image_id)
        return entry.satellite if entry is not None else ""

    def _named(self, rows: list[Observation]) -> list[Observation]:
        """
        The records with their image's 衛星名 (core/obs/satellites.py): a record
        without one gets it when its image is open or listed now and says it
        (a new one, one changed); one that has it keeps it.
        """
        out = []
        for o in rows:
            satellite = "" if o.satellite else self._satellite_of(o.image_id)
            out.append(replace(o, satellite=satellite) if satellite else o)
        return out

    def level_floor(self, image_id: str, editing: Optional[Observation] = None) -> str:
        """
        The lowest 機密区分 (`Marking.value`) a record of an image may have: its table's, its image's when it is open or listed
        now; else (the image's is not known: not open, or a file no catalog told of) never below what the record changed
        has. '' without `classification`.
        """
        known = self._known_image(image_id)
        image = known.level if known is not None else ""
        return classification.kept("TBL_OBSERVATION", "", image or (editing.level if editing is not None else ""))

    def _leveled(self, rows: list[Observation], ask: bool = False) -> list[Observation]:
        """
        The records with their 機密区分 not below their table's and their image's (tsudo 2026-12-23: 観測記録にも):
        of the images open here, and with `ask` (an import) of the others as their catalogs say.
        """
        known = {e.id: e.level for e in (*self.visitors.values(), *self.images) if e.level}
        if ask:
            others = list(dict.fromkeys(o.image_id for o in rows if o.image_id and o.image_id not in known))
            known.update(self.image_levels(others) if others else {})
        out = []
        for o in rows:
            level = classification.kept("TBL_OBSERVATION", o.level, known.get(o.image_id, ""))
            out.append(replace(o, level=level) if level != o.level else o)
        return out

    def keeps_level(self) -> bool:
        """Whether the store keeps the records' 機密区分 (SECURITY_LEVEL)."""
        return level_supported(self.store)

    def keeps_category(self) -> bool:
        """Whether it keeps their kinds of information too (SECURITY_CATEGORY)."""
        return category_supported(self.store)

    def _save_records(self, rows: list[Observation], done: str, by_hand: bool = False) -> Optional[list[Observation]]:
        """
        Saves records in the store and in the list; the records as saved, None
        when the store refused (or one is given no class: _refused). `by_hand`: a person's change of the records
        (the form, 一括編集, moved): one 確認待ち is 作業中 again (review_flow.py).
        """
        if not rows:
            return []
        refused = self._refused(rows)
        if refused:
            self._say(f"保存せず。{refused}")
            return None
        by = self.observer()
        known = {o.id for o in self.records}
        # Who made (a new record) and who changed it: the one recording now.
        rows = [replace(o, updated_by=by) if o.id in known else replace(o, recorded_by=by, updated_by=by) for o in rows]
        rows = self._reviewed(self._classed(self._leveled(self._named(self._placed(_counted(rows))))), by_hand)
        problem = ""
        try:
            self._send(rows)
        except PartsError as error:
            # The records were saved, not (all) their 可動部: they are listed as saved, and why is said.
            problem = f"{self.store.label}: {self._why(error)}"
        except Exception as error:  # noqa: BLE001 (said, as the viewer)
            self._say(f"{self.store.label} への保存に失敗: {self._why(error)}")
            return None
        rows = self._kept(rows)
        with self.lock:
            by_id = {o.id: o for o in rows}
            self.records = [by_id.pop(o.id, o) for o in self.records] + list(by_id.values())
        if done or problem:
            self._say("。".join(x for x in (done, problem) if x))
        return rows

    def _made_now(self, rows: Iterable[Observation]) -> list[Observation]:
        """Records just made here (new ids of their own): their first save does not ask the store about them. Of the class
        their kind means (one carried over may have an older one typed short)."""
        rows = [o if self.settled_kind(o.kind) == o.kind else replace(o, kind=self.settled_kind(o.kind)) for o in rows]
        with self.lock:
            self._made |= {o.id for o in rows}
        return rows

    def _send(self, rows: list[Observation]) -> None:
        """Saves records in the store (those just made here added without asking about them first); raises what it raises."""
        with self.lock:
            fresh = [o.id for o in rows if o.id in self._made]
            self._made -= set(fresh)
        expect_new = getattr(self.store, "expect_new", None)
        if fresh and callable(expect_new):
            expect_new(fresh)
        self._store_save(rows)

    def _store_save(self, rows: list[Observation]) -> None:
        """store.save, the 更新日時 sent known as our own from before it is (an answer lost: the store may have them all the same)."""
        with self.lock:
            self._own_stamps.update((o.id, o.updated_at) for o in rows)
        self.store.save(rows)

    def changed_since(self, opened: Observation) -> Optional[Observation]:
        """
        A record as it is known now, when someone else changed it since it was
        read as `opened` (a form's): found by a refresh, or read again whole
        (「最新を取得」, 「データ管理」 written from the page). None: it was not, or
        only from here.
        """
        now = self.record(opened.id)
        if now is None or now == opened or opened.id in self.sending_ids():
            return None
        if opened.id in self.changed_by_others:
            return now
        at, was, ours = now.updated_at, opened.updated_at, self._own_stamps.get(opened.id)
        if at is None or was is None or abs(at - was) <= STAMP_SLACK_MS or (ours is not None and abs(at - ours) <= STAMP_SLACK_MS):
            return None
        return now

    # ---- 分類の必須化 (core/obs/kind_gate.py) ------------------------------

    @property
    def classes_read(self) -> bool:
        """Whether the classification is known (read from its store once): only then is a kind judged to be none of it."""
        return self._classes == CLASSES_READ

    def offered_taxonomy(self) -> list[Taxon]:
        """
        The classes a record may be given: the kept classification. Not read yet (or it could not be): the configured
        one with the kinds records use, and any kind is taken (kind_problem).
        """
        return list(self._taxonomy) if self.classes_read else self.taxonomy()

    def settled_kind(self, kind: str) -> str:
        """A kind as said, or the class it can only mean when typed short (護衛艦 → 船舶 > 護衛艦) or is the former name of."""
        if self._kinds_settled[0] is not self._taxonomy:
            self._kinds_settled = (self._taxonomy, {})
        known = self._kinds_settled[1]
        if kind not in known:
            known[kind] = settled_kind(kind, self._taxonomy, self.former)
        return known[kind]

    def kind_problem(self, kind: str) -> str:
        """Why a record may not be given a kind ('' when it may): none chosen, or not a class of the classification."""
        judged = self._taxonomy if self.classes_read else None
        if self._kind_problems[0] is not judged:
            self._kind_problems = (judged, {})
        known = self._kind_problems[1]
        if kind not in known:
            known[kind] = kind_problem(self.settled_kind(kind), judged)
        return known[kind]

    def said_kind(self, values: FormValues, editing: Optional[Observation] = None) -> str:
        """The kind of the record the form says: its candidates' common class, else the one chosen or typed."""
        kind = self.settled_kind(values.kind)
        candidates = self._form_candidates(values.candidates, kind, editing)
        return common_kind(candidates) if candidates else kind

    def _refused(self, rows: Iterable[Observation]) -> str:
        """
        Why records are not saved for their kinds ('' when they may be): a new one, or one given another kind, without
        a class of the classification. One kept before without a class is still saved while its kind is left alone
        (moved, its 備考): 「分類なしの記録」 puts it right.
        """
        with self.lock:
            before = {o.id: o.kind for o in self.records}
        for o in rows:
            problem = "" if before.get(o.id) == o.kind else self.kind_problem(o.kind)
            if problem:
                return f"{o.object_name or '対象物'}: {problem}"
        return ""

    def unclassed(self, o: Observation) -> bool:
        """Whether a record's kind is no class of the classification (none, or one typed before 2026-12-24)."""
        return bool(self.kind_problem(o.kind))

    def individual(self, kind: str) -> bool:
        """
        Whether things of a kind are individuals told apart by name: a class
        on its path names what an individual's name is called (`nameLabel`:
        艦名, 機番). Only their names are keys (tsudo 2026-11-18): other
        things may share a name (車両), and are the same thing only by
        「継続」 or 「同一候補」.
        """
        return bool(kind) and bool(name_label_of(self._taxonomy, path_of(kind)))

    def names_a_thing(self, name: str, kind: str) -> bool:
        """Whether a name typed for a kind names one thing: an individual's own name (not its class's name, given when none is typed)."""
        return bool(name) and name not in path_of(kind) and name != "対象物" and self.individual(kind)

    def default_name(self, kind: str) -> str:
        """A new thing's name when none is typed: its class's (車両; 船舶 > 護衛艦 → 護衛艦)."""
        path = path_of(kind)
        return path[-1] if path else "対象物"

    @staticmethod
    def _form_candidates(said: str, kind: str, editing: Optional[Observation]) -> tuple[KindCandidate, ...]:
        """
        A record's 候補の種別 as the form says them (FormValues.candidates): 2 or more under one 大分類 (kept_candidates),
        at most CANDIDATES_MAX; none for one. Not said: a record changed keeps its own while its kind stays (another
        kind chosen is one kind read), a new one has none.
        """
        if not (said or "").strip():
            if editing is None or not editing.candidates or kind != editing.kind:
                return ()
            return editing.candidates
        return kept_candidates(candidates_of(said))[:CANDIDATES_MAX]

    def record_from(self, image: ObservedImage, lon: float, lat: float, editing: Optional[Observation], source: Optional[Observation],
                    values: FormValues, present: bool, unseen: str = "", ask: bool = True) -> Observation:
        """
        The record the form says (`unseen`: 「不可」, why; then neither there nor gone). `ask`: a typed name of an
        individual not among the records read is looked for in the store (else it is looked for when sent: _resolve).
        """
        now = now_ms()
        editing, source = self._of_now(editing), self._of_now(source)
        unseen = unseen.strip()
        if unseen:
            present = False

        def number(v: str) -> Optional[float]:
            # Full-width digits and a unit (１２０．５, 120 m, 30°) too; the dock stops on what can't be read.
            try:
                return read_number(v)
            except ValueError:
                return None

        length = number(values.length)
        heading = number(values.heading)
        width = number(values.width)
        measure = {"length": length if length is not None and length > 0 else None, "heading": None if heading is None else (heading % 360 + 360) % 360,
                   "width": width if width is not None and width > 0 else None}
        try:
            # 数量: the dock stops on what can't be read (0, 2.5); none for 消失 and 不可.
            measure["quantity"] = kept_quantity(read_quantity(values.quantity), present)
        except ValueError:
            measure["quantity"] = editing.quantity if editing is not None else None
        known = editing or source
        name, kind = self._name_now(values.object.strip(), self.settled_kind(values.kind))
        activity = values.activity.strip() if present else ""
        confidence = (values.confidence or "").strip()
        said = (values.building or "").strip()
        building = "" if said == NO_BUILDING else said or (editing.building_id if editing is not None else source.building_id if source else "")
        candidates = self._form_candidates(values.candidates, kind, editing)
        if candidates:
            # 候補の種別: the record is of their common class (counted, trained and offered as that).
            kind = common_kind(candidates)
        measure["candidates"] = candidates
        said_level = (values.level or "").strip()
        measure["level"] = editing.level if editing is not None else image.level
        if said_level:
            floor = self.level_floor(editing.image_id if editing is not None else image.id, editing)
            measure["level"] = classification.kept("TBL_OBSERVATION", said_level, floor)
        measure["parts"] = self._form_parts(values.parts, kind, name or (editing.object_name if editing is not None else ""), editing)
        split = values.across == SPLIT
        if known is not None:
            # Its class chosen again: the name given after the class is after the new one (tsudo 2026-12-28).
            name = self.thing_name(name or ("" if split and editing is None else known.object_name), known.kind, kind)
        if editing is not None:
            # The same thing unless another one's name (an individual's) or id was typed, or it is made one of its own.
            other = self.flow_by_name(name, kind, ask=ask) if name and (split or name != editing.object_name) and not values.apart else None
            other = other if other is None or other.object_id != editing.object_id else None
            object_id = other.object_id if other else new_object_id() if split else editing.object_id
            object_name = other.name if other else name
            return replace(editing, object_id=object_id, object_name=object_name, kind=kind, activity=activity,
                           present=present, unseen=unseen, confidence=confidence, note=values.note, lon=lon, lat=lat, updated_at=now,
                           building_id=building, read_kind=kind if kind != editing.kind else editing.read_kind,
                           ai=looked_at(editing.ai), **measure)
        if source is not None and not split and self._carries_on(values, source, kind, ask=ask):
            # 継続・同一候補: the same thing (another name typed renames it; an individual's written another way does not).
            same = self.names_a_thing(name, kind) and same_writing(name, source.object_name)
            thing = (source.object_id, source.object_name if same else name)
        else:
            flow = self.flow_by_name(name, kind, ask=ask) if not values.apart else None
            thing = (flow.object_id, flow.name) if flow else None
        note = values.note
        if source is not None and not present and note.strip() == source.note.strip():
            # 消失・不可: the note carried over with the form (of the thing seen) is not kept, as its activity; one typed is.
            note = ""
        return self._made_now([Observation(
            id=new_observation_id(), image_id=image.id, image_name=image.name, image_time=image.time, satellite=image.satellite,
            object_id=thing[0] if thing else new_object_id(),
            object_name=thing[1] if thing else (name or self.default_name(kind)),
            kind=kind, activity=activity, present=present, unseen=unseen, confidence=confidence, note=note, lon=lon, lat=lat,
            created_at=now, updated_at=now, deleted_at=None, building_id=building, **measure,
        )])[0]

    def submit(self, lon: float, lat: float, values: FormValues, present: bool = True, editing: Optional[Observation] = None,
               source: Optional[Observation] = None, draft: Optional[str] = None, unseen: str = "",
               image: Optional[ObservedImage] = None, found: Optional[Any] = None) -> Optional[Observation]:
        """
        Records what the form says on the image recorded now, or `image` (the
        one the form was opened on): a new record, a change, or a thing
        carried over. Not saved: kept as a draft (送信待ち,
        「保存できなかった観測記録」); `draft`: the form was opened again from that one
        (its record id is kept, and it goes when saved). `found`: the AI result
        the form was opened with (its `ai`: the AI columns, and `pixel`). Without a
        class (分類の必須化) nothing is made: said, not kept (the form stays open).
        """
        image = image if image is not None else self.current
        if image is None:
            self._say("画像なし。画像を開くか、＋ でファイルのない画像を追加")
            return None
        problem = self.kind_problem(self.said_kind(values, editing))
        if problem:
            self._say(problem)
            return None
        if editing is not None:
            now = self.changed_since(editing)
            if now is not None:
                # Read again since the form opened: someone else's change is not overwritten (#74).
                who = now.updated_by or now.recorded_by
                self._say(f"{editing.object_name} は開いた後に{who + ' さんが' if who else '他の人が'}更新したため未保存。閉じて開き直してから変更")
                kept = self.draft(draft) if draft else None
                self.keep_draft(Draft(self._by(self.record_from(image, lon, lat, editing, source, values, present, unseen)),
                                      {k: getattr(values, k) for k in FormValues.__dataclass_fields__}, present, editing.id,
                                      editing.updated_at, source.id if source else "", now_ms(), self.status, needs_check=True),
                                replaces=kept.id if kept else None)
                return None
        asked = self.not_one_thing(image, values, editing, source)
        if asked:
            self._say(asked)
            return None
        touches = self.touches_rest(values, editing, source)
        record = found_by(self.record_from(image, lon, lat, editing, source, values, present, unseen), found)
        present = record.present
        kept = self.draft(draft) if draft else None
        if kept is not None and editing is None:
            # The same record as the first try: one the server took meanwhile is updated, not added twice (#73).
            record = replace(record, id=kept.record.id, created_at=kept.record.created_at, ai=record.ai or (kept.record.ai if present else None))
        self.last = FormValues(kind=record.kind, activity=record.activity if present else self.last.activity, confidence=record.confidence)
        what = (f"（{record.activity}）" if record.activity else "") if present else f"（{self._said_absent(record)}）"
        saved = self._save_records([record], f"{record.object_name}{what}を{'更新' if editing else '記録'}", by_hand=editing is not None)
        if saved:
            if kept is not None:
                self.drop_draft(kept.id)
            said = self._change_rest(saved[0], editing or source, values.across == WHOLE) if touches else ""
            if said:
                self._say(f"{self.status}。{said}")
            return saved[0]
        # Someone else's change in the way (#74), or the thing's other records to change with it: to be looked at before
        # it is sent again.
        crossed = touches or record.id in (getattr(self.store, "last_conflicts", None) or ())
        self.keep_draft(Draft(self._by(record), {k: getattr(values, k) for k in FormValues.__dataclass_fields__}, present,
                              editing.id if editing else "", editing.updated_at if editing else None,
                              source.id if source else "", now_ms(), self.status, needs_check=crossed),
                        replaces=kept.id if kept else None)
        return None

    # ---- 送信中: confirmed, shown at once, sent behind the screen (a slow server, tsudo 2026-11-28) ----------

    def needs_store(self, values: FormValues, editing: Optional[Observation] = None, source: Optional[Observation] = None) -> bool:
        """
        Whether making the record the form says asks the store first: a name
        typed of an individual (艦名…) or a thing's id not among the records
        read (which thing it is). A held record looks for it as it is sent.
        """
        name = values.object.strip()
        if not name or not self.scoped or values.apart:
            return False
        kind = self.settled_kind(values.kind)
        if editing is not None and name == editing.object_name:
            return False
        if editing is None and source is not None and (name == source.object_name or not self.names_a_thing(name, kind)):
            return False
        if not (name.startswith("OBJ-") or self.names_a_thing(name, kind)):
            return False
        return self.flow_by_name(name, kind) is None

    def hold_submit(self, lon: float, lat: float, values: FormValues, present: bool = True, editing: Optional[Observation] = None,
                    source: Optional[Observation] = None, draft: Optional[str] = None, unseen: str = "",
                    image: Optional[ObservedImage] = None, found: Optional[Any] = None) -> Optional[Held]:
        """
        As submit, but the record is put in the list at once (送信中) and kept
        on this computer, to be sent by send_held (in a task). None: not
        held (no image, no class; someone else changed the record meanwhile:
        kept as a draft, as submit does).
        """
        image = image if image is not None else self.current
        if image is None:
            self._say("画像なし。画像を開くか、＋ でファイルのない画像を追加")
            return None
        problem = self.kind_problem(self.said_kind(values, editing))
        if problem:
            self._say(problem)
            return None
        if editing is not None:
            if self.changed_since(editing) is not None:
                return self.submit(lon, lat, values, present, editing, source, draft, unseen, image)
        asked = self.not_one_thing(image, values, editing, source)
        if asked:
            self._say(asked)
            return None
        # A typed name of an individual not read here is looked for when it is sent (in the task), not now.
        resolve = self.needs_store(values, editing, source)
        record = found_by(self.record_from(image, lon, lat, editing, source, values, present, unseen, ask=False), found)
        present = record.present
        kept = self.draft(draft) if draft else None
        if kept is not None and editing is None:
            # The same record as the first try: one the server took meanwhile is updated, not added twice (#73).
            with self.lock:
                self._made.discard(record.id)
            record = replace(record, id=kept.record.id, created_at=kept.record.created_at, ai=record.ai or (kept.record.ai if present else None))
        self.last = FormValues(kind=record.kind, activity=record.activity if present else self.last.activity, confidence=record.confidence)
        what = (f"（{record.activity}）" if record.activity else "") if present else f"（{self._said_absent(record)}）"
        d = Draft(record, {k: getattr(values, k) for k in FormValues.__dataclass_fields__}, present, editing.id if editing else "",
                  editing.updated_at if editing else None, source.id if source else "", now_ms(), "送信中")
        held = self._hold(record, d, kept.id if kept else "", (lon, lat, editing, source, values),
                          f"{record.object_name}{what}を{'更新' if editing else '記録'}", by_hand=editing is not None)
        if resolve:
            held.resolve = (values.object.strip(), self.settled_kind(values.kind), editing)
        return held

    def typed_over(self, record: Observation, values: FormValues) -> FormValues:
        """A new record's form saved on the record its thing has here already (今の記録を更新): what is typed, else as it was."""
        was = _values_of(record)
        said = FormValues(**{k: getattr(values, k) or getattr(was, k) for k in FormValues.__dataclass_fields__})
        # Its name as it is written, and its class unless one below it is said.
        kind = self.settled_kind(values.kind)
        return replace(said, object=record.object_name, kind=kind if within(kind, path_of(record.kind)) else record.kind,
                       apart="", across="", twice="")

    def not_one_thing(self, image: ObservedImage, values: FormValues, editing: Optional[Observation], source: Optional[Observation]) -> str:
        """Why the form's record is not made before the person says which ('' it is; core/obs/same_thing.py): the form asks first."""
        if not values.across:
            split = self.form_across(values, editing, source)
            if split is not None:
                return self.across_text([split], self.said_kind(values, editing))
        if not values.twice:
            twin = self.form_twice(image.id, values, editing, source)
            if twin is not None:
                return f"{twin.object_name} はこの画像に記録済み"
        return ""

    def _not_carried(self, c: CarryOver, kind: Optional[str] = None) -> bool:
        """Whether a thing carried over is not recorded as it is, for want of a class (said): the form asks for one."""
        problem = self.kind_problem(c.source.kind if kind is None else kind)
        if problem:
            self._say(f"{c.source.object_name}: {problem}")
        return bool(problem)

    def _carried_apart(self, rows: list[CarryOver], found: Optional[dict[str, Any]] = None) -> tuple[list[CarryOver], int]:
        """
        Things carried over that have a class (or get the one of the AI result that is them: `found`, carry_all), and how
        many have none (left out of 「すべて継続」 and the like).
        """
        classed = [c for c in rows if not self.unclassed(c.source)
                   or (c.source.object_id in (found or {}) and not self.kind_problem(found[c.source.object_id].kind))]
        return classed, len(rows) - len(classed)

    @staticmethod
    def _left_out(hidden: int, unclassed: int) -> str:
        """「（不可範囲内の n 件・分類なしの m 件を除く）」 ('' none)."""
        parts = [f"不可範囲内の {hidden} 件" if hidden else "", f"分類なしの {unclassed} 件" if unclassed else ""]
        text = "・".join(p for p in parts if p)
        return f"（{text}を除く）" if text else ""

    def hold_carry(self, object_id: str, present: bool = True) -> Optional[Held]:
        """As carry (the list's 「継続」「消失」), held as hold_submit is; None: nothing to carry."""
        image = self.current
        c = next((x for x in self.carried() if x.source.object_id == object_id), None)
        if image is None or c is None or self._not_carried(c):
            return None
        record = self._made_now([carried_into(c.source, image.ref, now_ms(), present=present, **({} if present else {"activity": ""}))])[0]
        d = Draft(record, {k: getattr(_values_of(record), k) for k in FormValues.__dataclass_fields__}, present, "", None,
                  c.source.id, now_ms(), "送信中")
        return self._hold(record, d, "", None, f"{record.object_name} を{'継続' if present else absent_word_of([c])}として記録")

    def hold_unseen(self, only: Optional[Callable[[CarryOver], bool]] = None, area: Optional[ObsArea] = None) -> list[Held]:
        """
        As mark_unseen, held as hold_carry is: the things carried over into a
        不可範囲 (`area`: that one only, being sent) listed 不可 at once (送信中),
        not when the store has answered (tsudo 2026-12-05 「不可を送信中のとき、
        観測記録の方は結果を待たず不可にしてほしい」).
        """
        image = self.current
        rows = [c for c in self.unseen_carried() if (only is None or only(c)) and (
            area is None or covering_areas([area], image.id, c.source.lon, c.source.lat))] if image is not None else []
        rows, without = self._carried_apart(rows)
        if image is None or not rows:
            return []
        now = now_ms()
        made = self._made_now(carried_into(c.source, image.ref, now, present=False, activity="",
                                           unseen=self.unseen_reason_at(c.source.lon, c.source.lat) or UNSEEN) for c in rows)
        out = []
        for record, c in zip(made, rows):
            d = Draft(record, {k: getattr(_values_of(record), k) for k in FormValues.__dataclass_fields__}, False, "", None,
                      c.source.id, now_ms(), "送信中")
            out.append(self._hold(record, d, "", None, f"{record.object_name} を{unseen_label(record.unseen)}として記録"))
        self._say(f"{len(out)} の対象物を不可として記録（送信中）{self._left_out(0, without)}")
        return out

    def _hold(self, record: Observation, draft: Draft, replaces: str, form: Optional[tuple], done: str,
              by_hand: bool = False) -> Held:
        by = self.observer()
        with self.lock:
            listed = {o.id: o for o in self.records}
            prev = self._held.get(record.id) or self._flight.get(record.id)
        record = replace(record, updated_by=by) if record.id in listed else replace(record, recorded_by=by, updated_by=by)
        record = self._named(self._placed(_counted([record])))[0]
        before = prev.before if prev is not None else listed.get(record.id)
        if self.reviews is not None:
            # 確認の流れ as _save_records has it (a new one 作業中, one 確認待ち changed by a person 作業中 again), against
            # the record as listed before it was held (one being sent again: before the first).
            record = self._review_states([record], by_hand, {record.id: before} if before is not None else {})[0]
        draft = replace(draft, record=record)
        held = Held(record, before, draft, replaces, form, done)
        with self.lock:
            self._held[record.id] = held
            self.records = merged(self.records, [record])
        try:
            # On this computer until the server takes it: QGIS gone meanwhile leaves it a draft (drafts.left_over).
            hold = getattr(self.shelf, "hold", None)
            if callable(hold):
                hold(self.store.label, draft)
        except Exception:  # noqa: BLE001 (sent all the same)
            pass
        self._say(f"{done}（送信中）")
        return held

    def _resolve(self, h: Held) -> None:
        """
        The thing a held record's typed name means, looked for in the store now (send_held, in the task): an
        individual of that name known there makes the record one of its; none found (or the store not reached):
        a new thing of that name, as when record_from finds none.
        """
        name, kind, editing = h.resolve
        name, kind = self._name_now(name, kind)
        h.resolve = None
        flow = self.flow_by_name(name, kind, ask=True, skip=self.sending_ids())
        if flow is None or flow.object_id == h.record.object_id or (editing is not None and flow.object_id == editing.object_id):
            return
        was = h.record.object_id
        # Every record held of the same new thing (the name typed again meanwhile) is of that individual too.
        with self.lock:
            for x in [*self._flight.values(), *self._held.values()]:
                if x.record.object_id == was:
                    record = replace(x.record, object_id=flow.object_id, object_name=flow.name)
                    x.record, x.draft = record, replace(x.draft, record=record)
            by_id = {x.record.id: x.record for x in [*self._flight.values(), *self._held.values()]}
            self.records = [by_id.get(o.id, o) for o in self.records]

    def ask_send(self) -> bool:
        """Whether a send of what is held is to be started now (not asked already, something held)."""
        with self.lock:
            if self._send_asked or not self._held:
                return False
            self._send_asked = True
            return True

    def send_ended(self) -> bool:
        """
        The send asked for (ask_send) did not go through as a whole: it failed,
        or never ran (cancelled while it waited); a send may be asked for
        again. Whether records are still held (to be sent).
        """
        with self.lock:
            self._send_asked = False
            return bool(self._held)

    def sending_ids(self) -> set[str]:
        """The records confirmed and shown, not taken by the server yet (送信中)."""
        with self.lock:
            return set(self._held) | set(self._flight)

    def _with_sending(self, records: list[Observation]) -> list[Observation]:
        """Records read from the store (read as their classes say: _resolved) with those being sent put over them (call with the lock held)."""
        records = self._resolved(records)
        if not self._held and not self._flight:
            return records
        return merged(records, [h.record for h in (*self._flight.values(), *self._held.values())])

    def send_held(self) -> Sent:
        """
        Sends what is held, all at once (in a task): those confirmed while the
        last went are sent together. Those saved stay listed as kept; the
        others are put back as they were (a new one goes) and kept in
        「保存できなかった観測記録」 with why, as submit keeps them.
        """
        with self.lock:
            batch = list(self._held.values())
            self._held.clear()
            self._send_asked = False
            for h in batch:
                self._flight[h.record.id] = h
        out = Sent()
        if not batch:
            return out
        for h in batch:
            if h.resolve is not None:
                self._resolve(h)
            h.record = self._classed([h.record])[0]
        rows = [h.record for h in batch]
        error: Optional[Exception] = None
        try:
            self._send(rows)
            saved = {o.id for o in rows}
        except Exception as e:  # noqa: BLE001 (each record kept, with why)
            error = e
            saved = set(getattr(self.store, "last_saved", None) or ()) & {o.id for o in rows}
        crossed = set(getattr(self.store, "last_conflicts", None) or ()) if error is not None else set()
        as_kept = {o.id: o for o in self._kept([h.record for h in batch if h.record.id in saved])}
        mine = {h.record.id: h for h in batch}
        with self.lock:
            for h in batch:
                self._flight.pop(h.record.id, None)
            again = set(self._held)
            listed = []
            for o in self.records:
                if o.id in again or o.id not in mine:
                    listed.append(o)
                elif o.id in as_kept:
                    listed.append(as_kept[o.id])
                elif mine[o.id].before is not None:
                    listed.append(mine[o.id].before)
            self.records = listed
        why = self._why(error) if error is not None else ""
        for h in batch:
            if h.record.id in saved:
                out.saved.append(as_kept[h.record.id])
                if h.replaces:
                    self.drop_draft(h.replaces)
                continue
            text = (f"{h.record.object_name} は他の人が先に変更したため未保存（送信待ちに保管）" if h.record.id in crossed
                    else f"{self.store.label} への保存に失敗: {why}")
            if h.record.id in again:
                # Changed again meanwhile: that one is sent next (and kept if it is not saved either).
                continue
            draft = replace(h.draft, kept_at=now_ms(), reason=text, needs_check=h.record.id in crossed)
            try:
                self.keep_draft(draft, replaces=h.replaces or None)
            except Exception:  # noqa: BLE001 (still held on this computer: a draft at the next start)
                continue
            out.lost.append((h, text, draft.id))
        try:
            let_go = getattr(self.shelf, "let_go", None)
            if callable(let_go):
                let_go(self.store.label, [h.record.id for h in batch if h.record.id not in again and
                                          (h.record.id in saved or any(x[0] is h for x in out.lost))])
        except Exception:  # noqa: BLE001
            pass
        if out.lost:
            self._say(out.lost[0][1] + (f"（ほか {len(out.lost) - 1} 件も送信待ちに保管）" if len(out.lost) > 1 else ""))
        elif out.saved:
            self._say(batch[0].done if len(out.saved) == 1 else f"{len(out.saved)} 件を記録")
        return out

    def keep_typed(self, image: ObservedImage, lon: float, lat: float, values: FormValues, editing: Optional[Observation] = None,
                   source: Optional[Observation] = None, draft: Optional[str] = None, reason: str = "") -> Draft:
        """
        What a form said and was not recorded yet (its image closed meanwhile, tsudo 2026-11-28: the form closed and
        what was typed was lost): kept as a draft of 「保存できなかった観測記録」, sent only when chosen in its list
        (`needs_check`: it was not recorded by the person). `draft`: the form was one of those, opened again (it
        is replaced).
        """
        kept = self.draft(draft) if draft else None
        record = self.record_from(image, lon, lat, editing, source, values, True)
        if kept is not None and editing is None:
            record = replace(record, id=kept.record.id, created_at=kept.record.created_at)
        d = Draft(self._by(record), {k: getattr(values, k) for k in FormValues.__dataclass_fields__}, True,
                  editing.id if editing else "", editing.updated_at if editing else None, source.id if source else "",
                  now_ms(), reason, needs_check=True)
        self.keep_draft(d, replaces=kept.id if kept else None)
        return self.draft(d.id) or d

    def _by(self, record: Observation) -> Observation:
        """A record as it is saved by the one recording now (as _save_records stamps it), for a draft sent later."""
        by = self.observer()
        if any(o.id == record.id for o in self.records):
            return replace(record, updated_by=by)
        return replace(record, recorded_by=by, updated_by=by)

    # ---- 保存できなかった記録 (core/obs/drafts.py) ------------------------------------
    # Kept in the 送信待ち outbox (self.shelf) and sent from its list (core/obs/offline_stores.upload_drafts).

    def drafts(self) -> list[Draft]:
        """The records of this store not saved, kept on this computer (oldest first)."""
        return self.shelf.all(self.store.label)

    def draft(self, draft_id: str) -> Optional[Draft]:
        return self.shelf.get(self.store.label, draft_id)

    def keep_draft(self, draft: Draft, replaces: Optional[str] = None) -> None:
        # Where it is in its image and its 衛星名, found now (the image may be closed when it is sent).
        draft = replace(draft, record=self._named(self._placed([draft.record]))[0])
        self.shelf.keep(self.store.label, draft, replaces)
        self.last_draft_id = draft.id

    def drop_draft(self, draft_id: str) -> bool:
        return self.shelf.drop(self.store.label, [draft_id]) > 0

    def add(self, lon: float, lat: float, image: Optional[str] = None, object: str = "", kind: Optional[str] = None,
            activity: Optional[str] = None, confidence: Optional[str] = None, note: str = "", present: bool = True,
            length: Optional[float] = None, heading: Optional[float] = None, width: Optional[float] = None,
            quantity: Optional[int] = None, candidates: Sequence[Any] = ()) -> Optional[Observation]:
        """Records a new observation (as the form does) on this image or the one of `image` (its id); `quantity`: 数量 (None: one thing);
        `candidates`: 候補の種別 (kinds, KindCandidates or {kind, member}: the kind is then their common class)."""
        info = self._image(image)
        if info is None:
            return None
        values = FormValues(object=object, kind=self.last.kind if kind is None else kind,
                            activity=self.last.activity if activity is None else activity,
                            confidence=self.last.confidence if confidence is None else confidence, note=note,
                            length="" if length is None else str(length), heading="" if heading is None else str(heading),
                            width="" if width is None else str(width), quantity="" if quantity is None else str(quantity),
                            candidates=candidates_json(candidates_of(list(candidates))) if candidates else "")
        problem = self.kind_problem(self.said_kind(values))
        if problem:
            self._say(problem)
            return None
        asked = self.not_one_thing(info, values, None, None)
        if asked:
            self._say(f"記録せず。{asked}")
            return None
        record = self.record_from(info, lon, lat, None, None, values, present)
        saved = self._save_records([record], f"{record.object_name} を記録")
        return saved[0] if saved else None

    def _continued_as(self, info: ObservedImage, source: Observation, e: Any) -> Observation:
        """
        A thing carried over (its last record `source`) recorded as an entry (add_many's: an AI result) says it is on
        `info`: its class unless the AI says it (or one below it), its activity, 確度, note and size when the AI has none,
        its 数量, 可動部 and 候補の種別 not settled (as the list's 継続, tsudo 2026-12-17). One continued in 「点検して完了」
        (点検で自動継続) has no activity, note or 可動部 of the record before: nobody looked whether they still hold.
        """
        seen = not unlooked(getattr(e, "ai", None))
        kind = e.kind if e.kind and within(e.kind, path_of(source.kind)) and not self.kind_problem(e.kind) else source.kind
        if self.kind_problem(kind):
            # The thing had no class (an older record): the AI's.
            kind = e.kind
        values = FormValues(object="", kind=kind, activity=e.activity or (source.activity if seen else ""),
                            confidence=e.confidence or source.confidence or "",
                            note=e.note or (source.note if seen else ""), quantity=_text(source.quantity),
                            length=_text(e.length if e.length is not None else source.length),
                            heading=_text(e.heading if e.heading is not None else source.heading),
                            width=_text(_width_of(e) if _width_of(e) is not None else source.width),
                            building=getattr(e, "building", "") or "", parts=values_json(source.parts) if source.parts and seen else "")
        record = self.record_from(info, e.lon, e.lat, None, source, values, True)
        # The AI result it was made from (its columns, not the note; 2026-11-27).
        return replace(record, ai=getattr(e, "ai", None), candidates=open_candidates(source) if record.kind == source.kind else ())

    def add_many(self, entries: Sequence[Any], image: Optional[str] = None, keep: bool = False,
                 done: Optional[str] = None, hold: bool = False) -> Optional[list]:
        """
        Records several new observations at once on this image (or `image`), in
        one save: each entry has lon, lat, object, kind, activity, confidence,
        note, length, heading, width (as add takes them). Entries without a name are new
        things named after their class (船舶); an individual's name (艦名) said twice, or of one recorded here already, is
        recorded once (the others left out, said).
        `keep`: not saved, each is kept in 送信待ち (as the form's records are);
        `done`: what is said when saved (else 「n 件を記録」); `hold`: listed now, sent
        behind the screen, as hold_carry does (the Held returned).
        None recorded when one of them has no class (分類の必須化): said.
        """
        info = self._image(image)
        if info is None:
            self._say("画像なし。取り込む画像を開いてから取り込み")
            return None
        missing = self.ai_missing(ask=True) if any(getattr(e, "ai", None) is not None for e in entries) else []
        if missing:
            self._say(f"{self.store.label} には AI の結果は記録不可（管理者に連絡: 列 {'・'.join(missing)} を追加）［E704］")
            return None
        without = [e for e in entries if self.kind_problem(e.kind) and (getattr(e, "carry", None) is None or self.unclassed(e.carry))]
        if without:
            self._say(f"記録せず。{len(without)} 件の分類が未選択: {self.kind_problem(without[0].kind)}")
            return None
        named: set[tuple[str, str]] = set()
        twice = 0
        rows: list[Observation] = []
        # The things already in the image, and those continued in this save: each once.
        here = {o.object_id for o in living(self.records) if o.image_id == info.id}
        carried = 0
        for e in entries:
            source = getattr(e, "carry", None)
            if source is not None and source.object_id in here:
                source = None
            if source is not None:
                record = self._continued_as(info, source, e)
                here.add(record.object_id)
                carried += 1
                rows.append(record)
                continue
            values = FormValues(object=e.object, kind=e.kind, activity=e.activity, confidence=e.confidence, note=e.note,
                                length=_text(e.length), heading=_text(e.heading), width=_text(_width_of(e)),
                                building=getattr(e, "building", "") or "")
            record = replace(self.record_from(info, e.lon, e.lat, None, None, values, True), ai=getattr(e, "ai", None))
            pixel = getattr(e, "pixel", None)
            if pixel:
                # Where the entry is in the file, found before (an AI result of another system: by the file's own place).
                record = replace(record, image_file=pixel[0], pixel_x=pixel[1], pixel_y=pixel[2])
            if self.names_a_thing(e.object.strip(), record.kind):
                # An individual is on the image once: named twice in one save, or recorded here already, the rest are left out.
                key = (name_key(e.object), root_of(record.kind))
                if key in named or record.object_id in here:
                    twice += 1
                    continue
                named.add(key)
            rows.append(record)
        left = f"この画像に記録済みの対象物 {twice} 件は除く" if twice else ""
        if twice and not rows:
            self._say(f"記録せず。{twice} 件ともこの画像に記録済みの対象物")
            return [] if hold else None
        if hold:
            sources = {e.carry.object_id: e.carry.id for e in entries if getattr(e, "carry", None) is not None}
            out = []
            for record in rows:
                d = Draft(record, {k: getattr(_values_of(record), k) for k in FormValues.__dataclass_fields__}, True, "", None,
                          sources.get(record.object_id, ""), now_ms(), "送信中")
                out.append(self._hold(record, d, "", None, done or f"{record.object_name} を{'継続として' if d.source_id else ''}記録"))
            return out
        what = done or (f"{len(rows)} 件を記録" + (f"（継続 {carried} 件）" if carried else ""))
        saved = self._save_records(rows, "。".join(x for x in (what, left) if x))
        if saved is None and keep:
            # Not lost: sent again from 送信待ち (or opened in the form from there).
            for record in rows:
                values = FormValues(object=record.object_name, kind=record.kind, activity=record.activity, note=record.note,
                                    confidence=record.confidence, length=_text(record.length), heading=_text(record.heading),
                                    width=_text(record.width), quantity=_text(record.quantity))
                self.keep_draft(Draft(self._by(record), {k: getattr(values, k) for k in FormValues.__dataclass_fields__}, True,
                                      "", None, "", now_ms(), self.status))
        return saved

    def update(self, record_id: str, across: str = "", **changes: Any) -> Optional[Observation]:
        """
        Changes a record (its id): kind, activity, present, unseen (不可, why), confidence, note, lon, lat, length, heading, width,
        quantity (数量), object_name (its thing's: on every record of it). A kind of another 大分類 than the thing's other records
        is refused unless `across` says WHOLE (theirs too) or SPLIT (this record a thing of its own).
        """
        was = next((o for o in self.records if o.id == record_id and o.deleted_at is None), None)
        if was is None:
            return None
        allowed = {"kind", "activity", "present", "unseen", "confidence", "note", "lon", "lat", "length", "heading", "width", "quantity", "object_name"}
        bad = set(changes) - allowed
        if bad:
            raise ValueError(f"変更不可の項目: {', '.join(sorted(bad))}")
        if "kind" in changes:
            changes["kind"] = self.settled_kind(changes["kind"])
        if "unseen" in changes:
            changes["unseen"] = str(changes["unseen"] or "").strip()
        if changes.get("unseen"):
            # 不可: neither there nor gone.
            changes["present"] = False
        elif "present" in changes:
            changes["unseen"] = ""
        if changes.get("present") is False:
            changes["activity"] = ""
        name = changes.get("object_name", was.object_name)
        rest = name != was.object_name or root_of(changes.get("kind", was.kind)) != root_of(was.kind)
        if rest and not self.read_whole([was.object_id]):
            return None
        split = self.across({record_id: changes["kind"]}) if "kind" in changes and not across else []
        if split:
            self._say(f"変更せず。{self.across_text(split, changes['kind'])}")
            return None
        taken = self.who_has(was.object_id, name, changes.get("kind")) if name != was.object_name else None
        if taken is not None:
            self._say(f"「{taken.name}」は他の対象物（{taken.kind}・記録 {len(taken.observations)} 件）の名前。同じ対象物の場合は統合")
            return None
        if across == SPLIT and "kind" in changes:
            changes["object_id"] = new_object_id()
        changes["object_name"] = self.thing_name(name, was.kind, changes.get("kind", was.kind))
        record = replace(was, **changes, updated_at=now_ms(), ai=looked_at(was.ai))
        saved = self._save_records([record], f"{record.object_name} を更新", by_hand=True)
        said = self._change_rest(saved[0], was, across == WHOLE) if saved and rest else ""
        if said:
            self._say(f"{self.status}。{said}")
        return saved[0] if saved else None

    def update_many(self, record_ids: Sequence[str], kind: Optional[str] = None, activity: Optional[str] = None,
                    confidence: Optional[str] = None, quantity: Optional[int] = None,
                    parts: Optional[Mapping[str, str]] = None, note: Optional[str] = None,
                    level: Optional[str] = None, category: Optional[str] = None, across: str = "") -> "BulkOutcome":
        """
        Sets the kind, the activity, the 確度, the 数量 (1: one thing each) or the states of some 可動部 ({part id: state},
        '' 記録なし) of several records at once (一括編集), in one save; `note` (備考: the 手元用ダッシュボード's
        「観測記録の直し」, 2026-12-19) replaces each record's; `level` (機密区分): never below level_floor, `category` (情報の種類): added to theirs. A 消失 record keeps no activity, and no 数量 (or a
        不可 one); 消失・不可 records and those of several things keep no parts, nor do records whose class has none of
        them. The store's checks hold: records someone else changed since they were read are not overwritten; those that
        went through are kept here, and the rest told. A kind of another 大分類 than the other records of their things have
        changes nothing until `across` says which (BulkOutcome.across): WHOLE, theirs too; SPLIT, those chosen are things of
        their own.
        """
        outcome = BulkOutcome()
        wanted = set(record_ids)
        targets = [o for o in self.records if o.id in wanted and o.deleted_at is None]
        outcome.missing = len(wanted) - len(targets)
        new_kind = self.settled_kind(kind) if kind is not None else None
        if new_kind is not None:
            problem = self.kind_problem(new_kind)
            if problem:
                outcome.failed, outcome.error = len(targets), problem
                self._say(outcome.text())
                return outcome
        moved = {o.object_id for o in targets if new_kind is not None and root_of(o.kind) != root_of(new_kind)}
        if moved:
            if not self.read_whole(moved):
                outcome.failed, outcome.error = len(targets), self.status
                return outcome
            targets = [o for o in self.records if o.id in wanted and o.deleted_at is None]
            outcome.across = self.across({o.id: new_kind for o in targets})
            if outcome.across and not across:
                outcome.failed, outcome.error = len(targets), self.across_text(outcome.across, new_kind)
                self._say(outcome.text())
                return outcome
        apart = {a.object_id: new_object_id() for a in outcome.across} if across == SPLIT else {}
        now = now_ms()
        rows = []
        for o in targets:
            values = self._updated_values(activity, confidence, quantity, parts, note, level, category, outcome, new_kind, apart, o)
            if values:
                rows.append(replace(o, **values, updated_at=now))
            else:
                outcome.unchanged += 1
        if across == WHOLE and outcome.across:
            things, chosen = {a.object_id for a in outcome.across}, {o.id for o in targets}
            rest = [o for o in self.records if o.object_id in things and o.id not in chosen and root_of(o.kind) != root_of(new_kind)]
            outcome.rest = len(rest)
            rows += self._settled([replace(o, kind=new_kind, read_kind=o.read_kind or o.kind, updated_at=now,
                                           object_name=self.thing_name(o.object_name, o.kind, new_kind)) for o in rest])
        if not rows:
            self._say(outcome.text())
            return outcome
        saved = self._save_bulk(outcome, rows)
        with self.lock:
            by_id = {o.id: o for o in saved}
            self.records = [by_id.get(o.id, o) for o in self.records]
        outcome.saved = saved
        self._say(outcome.text())
        return outcome

    def _save_bulk(self, outcome: BulkOutcome, rows: list) -> list:
        """Saves the rows of update_many; those that went through are kept here, and the rest told in `outcome`."""
        by = self.observer()
        rows = self._reviewed(self._classed(self._leveled([replace(o, updated_by=by) for o in rows])), True)
        try:
            self._store_save(rows)
            saved = rows
        except PartsError as error:
            # The records went through; their parts did not (sent again at their next save).
            saved = rows
            outcome.parts_problem = str(error)
        except Exception as error:  # noqa: BLE001 (told; the part that went through is kept)
            done = getattr(self.store, "last_saved", set())
            saved = [o for o in rows if o.id in done]
            outcome.conflicts = len(getattr(self.store, "last_conflicts", set()) & {o.id for o in rows})
            outcome.failed = len(rows) - len(saved)
            outcome.error = self._why(error)
        return saved

    def _updated_values(self, activity: Optional[str], confidence: Optional[str], quantity: Optional[int],
                        parts: Optional[Mapping[str, str]], note: Optional[str], level: Optional[str], category: Optional[str],
                        outcome: BulkOutcome, new_kind, apart, o) -> dict[str, Any]:
        """The fields of one record that change (update_many), what is left out counted in `outcome`."""
        values: dict[str, Any] = {}
        if o.object_id in apart:
            values["object_id"] = apart[o.object_id]
        if new_kind is not None and new_kind != o.kind:
            values["object_name"] = self.thing_name(o.object_name, o.kind, new_kind)
            # As read (the 判読 put right): its 判読の種別 too, and one kind read (候補の種別 taken off).
            values["kind"] = new_kind
            values["read_kind"] = new_kind
            if o.candidates:
                values["candidates"] = ()
        if activity is not None and o.present and activity.strip() != o.activity:
            values["activity"] = activity.strip()
        elif activity is not None and not o.present:
            outcome.absent += 1
        if confidence is not None and confidence.strip() != o.confidence:
            values["confidence"] = confidence.strip()
        if (level is not None or category is not None) and self.keeps_level():
            own, kinds = classification.split(o.level)
            said = classification.join(own if level is None else level, ",".join(x for x in (kinds, category) if x))
            raised = classification.kept("TBL_OBSERVATION", said, self.level_floor(o.image_id, o))
            if raised != o.level:
                values["level"] = raised
        if note is not None and note.strip() != (o.note or ""):
            values["note"] = note.strip()
        if quantity is not None and o.present and not o.unseen and kept_quantity(quantity) != kept_quantity(o.quantity):
            values["quantity"] = kept_quantity(quantity)
            if (kept_quantity(quantity) or 1) >= 2 and o.parts:
                # One record of several things says nothing of a thing's parts.
                values["parts"] = ()
        elif quantity is not None and (not o.present or o.unseen):
            outcome.uncounted += 1
        if parts:
            defs = [d for d in self.parts_for(values.get("kind", o.kind), o.object_name, o.member_id) if d.id in parts]
            many = (values.get("quantity", o.quantity) or 1) >= 2
            if not defs or not o.present or o.unseen or many:
                outcome.partless += 1
            else:
                now_parts = with_states(values.get("parts", o.parts), defs, parts)
                if now_parts != o.parts:
                    values["parts"] = now_parts
        return values

    def move_many(self, moves: Mapping[str, tuple]) -> "BulkOutcome":
        """
        Places several records at once (クイック幾何補正: an image's records put
        where its corrected image shows them), in one save: {record id: (lon, lat)}.
        Their pixels are found again from the image as it lies now (the same
        pixels, the image's correction having moved them). The store's checks
        hold, as 一括編集's.
        """
        outcome = BulkOutcome()
        targets = [o for o in self.records if o.id in moves and o.deleted_at is None]
        outcome.missing = len(moves) - len(targets)
        now = now_ms()
        rows = []
        for o in targets:
            lon, lat = moves[o.id]
            if (o.lon, o.lat) == (lon, lat):
                outcome.unchanged += 1
            else:
                rows.append(replace(o, lon=float(lon), lat=float(lat), updated_at=now))
        if not rows:
            return outcome
        by = self.observer()
        rows = self._leveled(self._named(self._placed([replace(o, updated_by=by) for o in rows])))
        try:
            self._store_save(rows)
            saved = rows
        except Exception as error:  # noqa: BLE001 (told; the part that went through is kept)
            done = getattr(self.store, "last_saved", set())
            saved = [o for o in rows if o.id in done]
            outcome.conflicts = len(getattr(self.store, "last_conflicts", set()) & {o.id for o in rows})
            outcome.failed = len(rows) - len(saved)
            outcome.error = self._why(error)
        saved = self._kept(saved)
        with self.lock:
            by_id = {o.id: o for o in saved}
            self.records = [by_id.get(o.id, o) for o in self.records]
        outcome.saved = saved
        return outcome

    def move(self, record_id: str, lon: float, lat: float) -> Optional[Observation]:
        """A record's mark dragged: its place corrected."""
        was = next((o for o in self.records if o.id == record_id and o.deleted_at is None), None)
        if was is None:
            return None
        record = replace(was, lon=lon, lat=lat, updated_at=now_ms())
        saved = self._save_records([record], f"{record.object_name} の位置を修正", by_hand=True)
        return saved[0] if saved else None

    def turn(self, record_id: str, heading: float) -> Optional[Observation]:
        """A record turned on the map (the right button held, tsudo 2026-12-17): its heading corrected (0.1°)."""
        was = next((o for o in self.records if o.id == record_id and o.deleted_at is None), None)
        if was is None:
            return None
        record = replace(was, heading=round(heading % 360, 1), updated_at=now_ms())
        saved = self._save_records([record], f"{record.object_name} の向きを修正", by_hand=True)
        return saved[0] if saved else None

    def remove(self, rows: Iterable[Observation]) -> bool:
        """Deletes records (kept, marked, where the store does)."""
        rows = list(rows)
        if not rows:
            return True
        try:
            marked = self.store.remove(rows)
        except Exception as error:  # noqa: BLE001
            self._say(f"削除に失敗: {self._why(error)}")
            return False
        with self.lock:
            ids = {o.id for o in rows}
            kept = {o.id: o for o in marked}
            self.records = [kept.get(o.id, o) for o in self.records if o.id not in ids or o.id in kept]
        self._say(f"{len(rows)} 件の記録を削除")
        return True

    def removes_for_good(self) -> bool:
        """Whether deleting removes the records for good (an Esri layer without soft delete), so they can't be restored."""
        check = getattr(self.store, "removes_for_good", None)
        return bool(check()) if callable(check) else False

    def remove_many(self, record_ids: Sequence[str]) -> "RemoveOutcome":
        """
        Deletes several records at once (選んだ記録の削除), in one go. The store's checks
        hold: a record someone else changed since it was read is left; those that went
        through are taken out (or marked) here, and the rest told.
        """
        outcome = RemoveOutcome()
        wanted = set(record_ids)
        targets = [o for o in self.records if o.id in wanted and o.deleted_at is None]
        outcome.missing = len(wanted) - len(targets)
        if not targets:
            self._say(outcome.text())
            return outcome
        self._remove_targets(targets, outcome)
        self._say(outcome.text())
        return outcome

    def _remove_targets(self, targets: list[Observation], outcome: "RemoveOutcome") -> None:
        """Deletes the records in one go (remove_many, remove_things): what went through taken out (or marked) here, the rest in `outcome`."""
        try:
            marked = self.store.remove(targets)
            done = {o.id for o in targets}
        except Exception as error:  # noqa: BLE001 (told; the part that went through is kept)
            done = set(getattr(self.store, "last_removed", set())) & {o.id for o in targets}
            marked = list(getattr(self.store, "last_marked", []))
            outcome.conflicts = len(getattr(self.store, "last_conflicts", set()) & {o.id for o in targets})
            outcome.failed = len(targets) - len(done)
            outcome.error = self._why(error)
        kept = {o.id: o for o in marked if o.id in done}
        with self.lock:
            self.records = [kept.get(o.id, o) for o in self.records if o.id not in done or o.id in kept]
        outcome.removed = [o for o in targets if o.id in done]

    def whole_things(self, object_ids: Iterable[str]) -> Optional[list[Observation]]:
        """
        Every living record of some things (on every image, by everyone; a shared
        store's read first): what 対象物ごと削除 asks about. None when they could
        not be read (said).
        """
        ids = set(i for i in object_ids if i)
        if not self.read_whole(ids):
            return None
        with self.lock:
            return [o for o in self.records if o.object_id in ids and o.deleted_at is None]

    def remove_things(self, object_ids: Sequence[str]) -> Optional["RemoveOutcome"]:
        """
        対象物ごと削除 (tsudo 2026-12-16: 「誤ってつけてたやつを、消失じゃなくて、
        そのまま消したい 過去の含めて」): every record of some things, on every
        image and by everyone, deleted in one go as remove_many deletes (marked
        where the store does, so 復元 brings them back; one someone else
        changed since read is left and told), as if they had never been
        recorded. 消失 says one was there and went. A shared store's records
        of them are read whole first (None when they could not be: said).
        Not reviewed (a delete, tsudo 2026-12-05); said in the audit log.
        """
        ids = list(dict.fromkeys(i for i in object_ids if i))
        targets = self.whole_things(ids)
        if targets is None:
            return None
        from .thing_removal import thing_names

        if not targets:
            self._say("削除する記録なし（削除済み）")
            return RemoveOutcome()
        outcome = RemoveOutcome(things=thing_names(targets, ids))
        self._remove_targets(targets, outcome)
        if outcome.removed:
            from .. import audit

            audit.record("edit", "remove-thing", "・".join(n for n in outcome.things if n), count=len(outcome.removed),
                         ids=[o.id for o in outcome.removed],
                         detail={"objectIds": ids, "images": len({o.image_id for o in outcome.removed if o.image_id}),
                                 "forGood": self.removes_for_good(), "failed": outcome.failed})
        self._say(outcome.text())
        return outcome

    def deleted_with(self, record: Observation) -> list[Observation]:
        """
        A deleted record and the records of its thing deleted with it (対象物ごと
        削除: the same 削除日時), itself first; [record] when deleted on its
        own. A shared store's records of the thing are read first (as they
        are now: someone may have brought some back).
        """
        from .thing_removal import deleted_together

        if record.deleted_at is None or not record.object_id:
            return [record]
        if self.scoped:
            found = self.fetch_things([record.object_id])
            record = next((o for o in found if o.id == record.id), record)
        with self.lock:
            records = list(self.records)
        return deleted_together(record, records)

    def restore(self, rows: Iterable[Observation]) -> bool:
        """Brings deleted records back."""
        now = now_ms()
        rows = list(rows)
        restored = self.restorable(rows)
        left = len(rows) - len(restored)
        why = f"この画像に今の記録がある {left} 件は復元せず（1 つの対象物は 1 画像に 1 件）" if left else ""
        if not restored:
            self._say(why)
            return False
        back = [replace(o, deleted_at=None, updated_at=now) for o in restored]
        return self._save_records(back, "。".join(x for x in (f"{len(back)} 件の記録を復元", why) if x), by_hand=True) is not None

    def can_clear(self) -> bool:
        """Whether the store can remove its records for good (the local GeoPackage)."""
        return callable(getattr(self.store, "clear", None)) and callable(getattr(self.area_store, "clear", None))

    def clear(self, deleted_only: bool = False) -> Optional[tuple[int, int]]:
        """
        Removes the records and areas (不可範囲・誤検出) for good, with the images listed
        without their file (only the deleted records and areas when asked);
        how many records and areas, None when the store cannot.
        """
        if not self.can_clear():
            self._say(f"{self.store.label} の記録は消去不可")
            return None
        try:
            records = self.store.clear(deleted_only)
            areas = self.area_store.clear(deleted_only)
        except Exception as error:  # noqa: BLE001
            self._say(f"消去に失敗: {_error_text(error)}")
            return None
        with self.lock:
            if deleted_only:
                self.records = [o for o in self.records if o.deleted_at is None]
                self.areas = [a for a in self.areas if a.deleted_at is None]
            else:
                self.records = []
                self.areas = []
                self.listed = []
                self._save_listed()
                self._order()
        what = "削除済みの" if deleted_only else ""
        self._say(f"{self.store.label} の{what}記録 {records} 件・不可範囲など {areas} 件を消去")
        return records, areas

    def read_whole(self, object_ids: Iterable[str]) -> bool:
        """Every record of some things read (a shared store holds more than those read here); False when they could not be."""
        if not self.scoped:
            return True
        try:
            self.fetch_things(object_ids)
            return True
        except Exception as error:  # noqa: BLE001
            self._say(f"{self.store.label} から記録の取得に失敗: {_error_text(error)}")
            return False

    def rename(self, object_id: str, name: str, kind: Optional[str] = None, basis: str = "", confidence: str = "",
               apart: bool = False) -> bool:
        """
        Renames a thing in all its records, and changes its kind when given:
        同定 (tsudo 2026-12-05), what it was found out to be, written back on
        every record of it; each record's 判読の種別 stays as it was read.
        `basis` (根拠) and `confidence` (確度) of the 同定 go to the audit
        log. Not reviewed (tsudo 2026-12-05): the records keep their states.
        候補の種別 the 同定 settles (the kind, or the name, is one of them) or
        finds out to be none of them go (tsudo 2026-12-10: 「同定したら候補は
        消すよ」), said in the audit log; kept while the kind is still above them.
        A name another thing has already (who_has) is refused: merged instead (merge), or given knowingly (`apart`).
        """
        if kind is not None:
            kind = self.settled_kind(kind)
            problem = self.kind_problem(kind)
            if problem:
                self._say(problem)
                return False
        if not self.read_whole([object_id]):
            return False
        now = now_ms()
        mine = [o for o in self.records if o.object_id == object_id]
        was = flow_of(living(mine)) if living(mine) else None
        before = was.kind if was is not None else ""
        name = self._kept_name(name, was, kind)
        other = was is not None and (name != was.name or (kind is not None and root_of(kind) != root_of(before)))
        taken = self.who_has(object_id, name, kind) if other and not apart else None
        if taken is not None:
            self._say(f"「{taken.name}」は他の対象物（{taken.kind}・記録 {len(taken.observations)} 件）の名前。同じ対象物の場合は統合")
            return False
        identified = kind is not None and path_of(kind) != path_of(before)
        rows = self._settled([replace(o, object_name=name, **({"kind": kind, "read_kind": o.read_kind or o.kind} if kind is not None else {}),
                                      updated_at=now)
                              for o in mine])
        gone = [c for o, r in zip(mine, rows) if o.candidates and not r.candidates for c in o.candidates]
        gone_text = candidate_names(candidates_of(gone))
        if identified:
            done = f"「{name}」を「{kind}」と同定（記録 {len(rows)} 件）"
        elif gone:
            # An individual of the candidates named (its class already the kind): that one found out.
            done = f"「{name}」と同定（記録 {len(rows)} 件）"
        else:
            done = f"対象物の名前を「{name}」に変更"
        if gone:
            done += f"。候補の種別（{gone_text}）を消去"
        if self._save_records(rows, done) is None:
            return False
        if identified or gone:
            from .. import audit

            detail = {"objectId": object_id, "from": before, "to": kind if kind is not None else before, "basis": basis.strip(),
                      "confidence": confidence.strip()}
            if gone:
                detail["candidates"] = gone_text
            audit.record("edit", "identify", name, count=len(rows), detail=detail)
        return True

    @staticmethod
    def _settled(rows: list[Observation]) -> list[Observation]:
        """The records with their 候補の種別 gone once their kind (and name) settles them or is none of them (同定・統合)."""
        return [replace(o, candidates=open_candidates(o)) if o.candidates and not open_candidates(o) else o for o in rows]

    def merge(self, source: str, into: str) -> bool:
        """Makes `source`'s records `into`'s (the same thing recorded as two)."""
        if source == into:
            return True
        if not self.read_whole([source, into]):
            return False
        target_rows = [o for o in living(self.records) if o.object_id == into]
        if not target_rows:
            return False
        target = flow_of(target_rows)
        kind = target.kind
        said = living(o for o in self.records if o.object_id == source)
        mine = flow_of(said) if said else None
        if mine is not None and root_of(mine.kind) and root_of(kind) and root_of(mine.kind) != root_of(kind):
            self._say(f"大分類が異なる対象物は統合不可（「{mine.name}」は{root_of(mine.kind)}、「{target.name}」は{root_of(kind)}）。先に種別を変更")
            return False
        if self.kind_problem(kind):
            # The thing merged into has no class (分類なし, an older record): the other's, on every record of both.
            other = mine.kind if mine is not None else ""
            kind = other if other and not self.kind_problem(other) else kind
        now = now_ms()
        # The kind is the thing's (同定); what each record read stays its 判読の種別.
        # 候補の種別 the thing merged into settles (or is none of) go, as with 同定.
        rows = self._settled([replace(o, object_id=into, object_name=target.name, kind=kind or o.kind, read_kind=o.read_kind or o.kind,
                                      updated_at=now)
                              for o in self.records if o.object_id == source])
        if kind != target.kind:
            rows += [replace(o, kind=kind, read_kind=o.read_kind or o.kind, updated_at=now) for o in self.records
                     if o.object_id == into and o.kind != kind]
        # Not reviewed (確認の流れ: the records keep their states).
        return self._save_records(rows, f"{len(rows)} 件の記録を「{target.name}」に統合") is not None

    def carry(self, object_id: str, present: bool = True, unseen: str = "", **changes: Any) -> Optional[Observation]:
        """Records a carried-over thing in this image: still there (with changes), gone, or 不可 (`unseen`: why)."""
        image = self.current
        c = next((x for x in self.carried() if x.source.object_id == object_id), None)
        if image is None or c is None:
            return None
        unseen = unseen.strip()
        if unseen:
            present = False
        if "kind" in changes:
            changes["kind"] = self.settled_kind(changes["kind"])
        if self._not_carried(c, changes.get("kind")):
            return None
        apart = self.carried_across(c.source, changes.get("kind", ""))
        if apart is not None:
            self._say(f"継続せず。{self.across_text([apart], changes['kind'])}")
            return None
        if "kind" in changes:
            changes.setdefault("object_name", self.thing_name(c.source.object_name, c.source.kind, changes["kind"]))
        record = self._made_now([carried_into(c.source, image.ref, now_ms(), **{"present": present, **({} if present else {"activity": ""}),
                                                                                "unseen": unseen, **changes})])[0]
        what = unseen_label(unseen) if unseen else "継続" if present else absent_word_of([c])
        saved = self._save_records([record], f"{record.object_name} を{what}として記録")
        return saved[0] if saved else None

    def carry_all(self, only: Optional[Callable[[CarryOver], bool]] = None, found: Optional[dict[str, Any]] = None) -> list[Observation]:
        """
        Records every carried-over thing as still there in this image (but those in a 不可範囲, which could not be
        seen); with `only`, just the ones it keeps (those the list shows). `found`: the AI results that are some of them
        (add_many's entries, by object id): recorded where and as large as those say, with their AI columns.
        """
        image = self.current
        self.find_gaps()
        carried = [c for c in self.carried() if only is None or only(c)]
        hidden = self.unseen_carried(carried)
        found = {} if found is None or self.ai_missing(ask=True) else found
        rows, without = self._carried_apart([c for c in carried if c not in hidden], found)
        if image is None or not rows:
            if without:
                self._say(f"継続・消失は分類なしの {without} 件のみ。フォームで開いて分類を選択")
            return []
        now = now_ms()
        by_ai = [c for c in rows if c.source.object_id in found]
        made = self._made_now([self._continued_as(image, c.source, found[c.source.object_id]) if c in by_ai
                               else carried_into(c.source, image.ref, now) for c in rows])
        note = (f"（うち AI の一致 {len(by_ai)} 件）" if by_ai else "") + self._left_out(len(hidden), without)
        return self._save_records(made, f"{len(made)} の対象物を継続として記録{note}") or []

    def absent_all(self, only: Optional[Callable[[CarryOver], bool]] = None) -> list[Observation]:
        """
        Records every carried-over thing as gone (or not there yet: 不在, a thing of an image after) in this image (but
        those in a 不可範囲: what could not be seen is not 消失); with `only`, just the ones it keeps (those the list shows).
        """
        image = self.current
        self.find_gaps()
        carried = [c for c in self.carried() if only is None or only(c)]
        hidden = self.unseen_carried(carried)
        rows, without = self._carried_apart([c for c in carried if c not in hidden])
        if image is None or not rows:
            if without:
                self._say(f"継続・消失は分類なしの {without} 件のみ。フォームで開いて分類を選択")
            return []
        now = now_ms()
        made = self._made_now(carried_into(c.source, image.ref, now, present=False, activity="") for c in rows)
        note = self._left_out(len(hidden), without)
        # 「不在」 for the things of images after only (not come yet), 「消失・不在」 for both (tsudo 2026-12-18).
        return self._save_records(made, f"{len(made)} の対象物を{absent_word_of(rows)}として記録{note}") or []

    def mark_unseen(self, only: Optional[Callable[[CarryOver], bool]] = None, quiet: bool = False) -> list[Observation]:
        """
        Records the things carried over into a 不可範囲 as 不可 in this image, each with its
        area's reason (with `only`, just the ones it keeps). `quiet`: nothing said when saved.
        """
        image = self.current
        rows, without = self._carried_apart([c for c in self.unseen_carried() if only is None or only(c)])
        if image is None or not rows:
            return []
        now = now_ms()
        made = self._made_now(carried_into(c.source, image.ref, now, present=False, activity="",
                                           unseen=self.unseen_reason_at(c.source.lon, c.source.lat) or UNSEEN) for c in rows)
        saved = self._save_records(made, "" if quiet else f"{len(made)} の対象物を不可として記録（不可範囲内）{self._left_out(0, without)}")
        return saved or []

    # ---- 不可範囲・誤検出 ------------------------------------------------

    def add_area(self, ring: Sequence[Sequence[float]], unseen: str = UNSEEN, note: str = "", image: Optional[str] = None) -> Optional[ObsArea]:
        """
        Records a 不可範囲 on an image (this one unless given): its outline (longitude / latitude) and why it could not
        be looked at (`unseen`: 雲・霞…); the things carried over into it on this image are recorded 不可 at once
        (tsudo 2026-11-19, 案A).
        """
        area = self._new_area(ring, unseen, note, image)
        if area is None:
            return None
        try:
            self._send_areas([area])
        except Exception as error:  # noqa: BLE001
            self._say(f"{self.area_store.label} への不可範囲の保存に失敗: {self._why(error)}")
            return None
        area = self._kept_areas([area])[0]
        with self.lock:
            self.areas = [*self.areas, area]
        return self._area_recorded(area)

    def _new_area(self, ring: Sequence[Sequence[float]], unseen: str, note: str, image: Optional[str]) -> Optional[ObsArea]:
        """A 不可範囲 made (as add_area takes it), not saved; None (said) when it cannot be."""
        unseen = (unseen or "").strip() or UNSEEN
        if not self.keeps_unseen_areas():
            self._say("この保存先では不可範囲は記録不可（管理者に連絡: UNSEEN_REASON）［E704］")
            return None
        info = self._image(image)
        if info is None:
            return None
        points = [[float(p[0]), float(p[1])] for p in ring]
        if len(points) < 3:
            return None
        if points[0] != points[-1]:
            points.append(list(points[0]))
        now = now_ms()
        return ObsArea(id=new_area_id(), image_id=info.id, image_name=info.name, image_time=info.time, ring=points,
                       note=(note or "").strip(), created_at=now, updated_at=now, deleted_at=None,
                       recorded_by=self.observer(), unseen=unseen, satellite=info.satellite,
                       level=classification.kept("TBL_OBSERVATION_AREA", info.level))

    def _send_areas(self, areas: list[ObsArea]) -> None:
        """Areas made just now saved: added without asking the store about them first (one request; a slow server)."""
        expect = getattr(self.area_store, "expect_new", None)
        if expect is not None:
            expect([a.id for a in areas])
        self.area_store.save(areas)

    def _area_recorded(self, area: ObsArea) -> ObsArea:
        """A 不可範囲 saved: its things carried over recorded 不可 in this image; what was recorded said."""
        here = self.current is not None and area.image_id == self.current.id
        # The things that may be there: 不可 in this image (not left waiting as 前後の画像の対象物).
        marked = self.mark_unseen(lambda c: bool(covering_areas([area], area.image_id, c.source.lon, c.source.lat)),
                                  quiet=True) if here else []
        self._say(f"{area_label(area)}を記録{f'（中の前後の画像の対象物 {len(marked)} 件を不可として記録）' if marked else ''}")
        return area

    def hold_area(self, ring: Sequence[Sequence[float]], unseen: str = UNSEEN, note: str = "", image: Optional[str] = None) -> Optional[ObsArea]:
        """
        A 不可範囲 (as add_area takes it) shown now as 送信中 and not saved
        yet: send_area saves it (in a task; a slow server, tsudo 2026-11-28).
        """
        area = self._new_area(ring, unseen, note, image)
        if area is None:
            return None
        with self.lock:
            self._areas_sending[area.id] = area
            self.areas = [*self.areas, area]
        self._say(f"{area_label(area)}を記録（送信中）")
        return area

    def send_area(self, area: ObsArea) -> Optional[ObsArea]:
        """
        Saves a 不可範囲 held (hold_area): kept as the store keeps it (then
        its things are recorded 不可, as add_area); None when it did not save:
        it goes from the list (said why).
        """
        try:
            self._send_areas([area])
        except Exception as error:  # noqa: BLE001
            with self.lock:
                self._areas_sending.pop(area.id, None)
                self.areas = [a for a in self.areas if a.id != area.id]
            self._say(f"{self.area_store.label} への不可範囲の保存に失敗: {self._why(error)}")
            return None
        kept = self._kept_areas([area])[0]
        with self.lock:
            self._areas_sending.pop(area.id, None)
            self.areas = [kept if a.id == area.id else a for a in self.areas]
        return self._area_recorded(kept)

    def drop_held_area(self, area_id: str) -> bool:
        """
        A 不可範囲 held whose send never ran (cancelled while it waited,
        or failed before send_area): off the list (its form is opened again
        with it), not shown 送信中 for good. Whether it was held.
        """
        with self.lock:
            if self._areas_sending.pop(area_id, None) is None:
                return False
            self.areas = [a for a in self.areas if a.id != area_id]
        return True

    def areas_sending(self) -> set[str]:
        """The 不可範囲 shown and not taken by the store yet (送信中)."""
        with self.lock:
            return set(self._areas_sending)

    def _with_areas_sending(self, areas: list[ObsArea]) -> list[ObsArea]:
        """Areas read from the store with those being sent put over them (call with the lock held)."""
        return merged(areas, list(self._areas_sending.values())) if self._areas_sending else areas

    def add_rejections(self, found: Sequence[tuple[Sequence[Sequence[float]], AiOrigin]], image: Optional[str] = None) -> Optional[list[ObsArea]]:
        """
        Records AI results as wrong (誤検出) on an image in one save: each (the
        outline around it, longitude / latitude; the result, AiOrigin with
        SOURCE 「AI誤検出」), a hard negative for training.
        """
        info = self._image(image)
        if info is None:
            return None
        missing = self.ai_missing(areas=True, ask=True)
        if missing:
            self._say(f"{self.area_store.label} には AI の誤検出は記録不可（管理者に連絡: 列 {'・'.join(missing)} を追加）［E704］")
            return None
        now = now_ms()
        made = []
        for ring, ai in found:
            points = [[float(p[0]), float(p[1])] for p in ring]
            if len(points) < 3:
                continue
            if points[0] != points[-1]:
                points.append(list(points[0]))
            made.append(ObsArea(id=new_area_id(), image_id=info.id, image_name=info.name, image_time=info.time, ring=points,
                                note="", created_at=now, updated_at=now, deleted_at=None, recorded_by=self.observer(),
                                satellite=info.satellite, ai=ai, level=classification.kept("TBL_OBSERVATION_AREA", info.level)))
        if not made:
            return []
        try:
            self._send_areas(made)
        except Exception as error:  # noqa: BLE001
            self._say(f"{self.area_store.label} への誤検出の保存に失敗: {self._why(error)}")
            return None
        made = self._kept_areas(made)
        with self.lock:
            self.areas = [*self.areas, *made]
        self._say(f"誤検出 {len(made)} 件を記録")
        return made

    def repoint_ai(self, moves: Sequence[tuple[Optional[int], str, str, str]], tables: Iterable[str] = (), layer: str = "") -> int:
        """
        The records (and 誤検出) made from features of a detection layer before they were sent to a
        `detectionOutputs` table, pointed at the table's rows: each move (検出日時, feature id, the table's label, its
        OBJECTID there). `tables`: the labels of the tables (an origin naming one is a row already); `layer`: the
        detection layer's name (a run without a time). One save each; how many were pointed (2026-11-27).
        """
        tables = set(tables)
        now = now_ms()

        def moved(items: Iterable[Any]) -> list:
            out = []
            for x in items:
                if x.deleted_at is not None or x.ai is None:
                    continue
                to = next(((label, oid) for at, fid, label, oid in moves if of_layer_run(x.ai, fid, at, tables, layer)), None)
                if to is not None:
                    out.append(replace(x, ai=replace(x.ai, layer=to[0], result_id=str(to[1])), updated_at=now))
            return out

        records, areas = moved(self.records), moved(self.areas)
        done = 0
        if records and not self.ai_missing(ask=True):
            saved = self._save_records(records, "")
            done += len(saved or [])
        if areas and not self.ai_missing(areas=True, ask=True):
            try:
                self.area_store.save(areas)
            except Exception as error:  # noqa: BLE001
                self._say(f"{self.area_store.label} への誤検出の保存に失敗: {self._why(error)}")
            else:
                kept = {a.id: a for a in self._kept_areas(areas)}
                with self.lock:
                    self.areas = [kept.get(a.id, a) for a in self.areas]
                done += len(kept)
        if done:
            self._say(f"転記先の ID に付け替え: {done} 件")
        return done

    def remove_areas(self, rows: Iterable[ObsArea]) -> bool:
        """
        Deletes areas (kept, marked, where the store does): a 不可範囲 takes its 不可 records with it (those
        of its image inside it that no other 不可範囲 covers): they were its; a 誤検出 is taken back.
        """
        rows = list(rows)
        if not rows:
            return True
        what = _areas_word(rows)
        try:
            marked = self.area_store.remove(rows)
        except Exception as error:  # noqa: BLE001
            self._say(f"{what}の削除に失敗: {self._why(error)}")
            return False
        with self.lock:
            ids = {a.id for a in rows}
            kept = {a.id: a for a in marked}
            self.areas = [kept.get(a.id, a) for a in self.areas if a.id not in ids or a.id in kept]
        gone = self._unseen_records_of(rows)
        if gone and self.remove(gone):
            self._say(f"{what} {len(rows)} 件を削除（中の不可の記録 {len(gone)} 件も削除）")
        else:
            self._say(f"{what} {len(rows)} 件を削除")
        return True

    def _unseen_records_of(self, areas: list[ObsArea]) -> list[Observation]:
        """The living 不可 records inside deleted 不可範囲 (on their image) that no living one covers."""
        out = []
        for a in areas:
            if not a.unseen:
                continue
            for o in living(self.records):
                if (o.unseen and o.image_id == a.image_id and area_contains(a, o.lon, o.lat)
                        and not covering_areas(self.areas, o.image_id, o.lon, o.lat) and o not in out):
                    out.append(o)
        return out

    def restore_areas(self, rows: Iterable[ObsArea]) -> bool:
        now = now_ms()
        back = [replace(a, deleted_at=None, updated_at=now) for a in rows]
        try:
            self.area_store.save(back)
        except Exception as error:  # noqa: BLE001
            self._say(f"{_areas_word(back)}の復元に失敗: {self._why(error)}")
            return False
        with self.lock:
            by_id = {a.id: a for a in back}
            self.areas = [by_id.get(a.id, a) for a in self.areas]
        image = self.current
        hidden = [a for a in back if a.unseen and image is not None and a.image_id == image.id]
        marked = self.mark_unseen(lambda c: bool(covering_areas(hidden, image.id, c.source.lon, c.source.lat)),
                                  quiet=True) if hidden else []
        self._say(f"{_areas_word(back)} {len(back)} 件を復元" + (f"（中の前後の画像の対象物 {len(marked)} 件を不可として記録）" if marked else ""))
        return True

    def image_areas(self, deleted: bool = False) -> list[ObsArea]:
        image = self.current
        if image is None:
            return []
        return [a for a in self.areas if a.image_id == image.id and (deleted or a.deleted_at is None)]

    # ---- 分類 ID・個体 ID (core/obs/class_ids.py) -------------------------

    @property
    def class_ids_kept(self) -> bool:
        """
        Whether records are saved with 分類 ID and 個体 ID: the classification's
        store keeps the ids (an Esri table with CLASS_ID, the local one) and is
        the records' own (a shared store's records with a classification kept
        on this computer: its ids are this computer's, not written).
        """
        t = self.taxonomy_store
        return bool(getattr(t, "keeps_class_ids", False)) and (bool(getattr(t, "shared", False)) or not self.scoped)

    def _class_index(self) -> tuple[ClassIndex, MemberIds]:
        """The kept classification's classes by kind and id, and its individuals' ids by name (the same while it is the same)."""
        taxa = self._taxonomy
        if self._classes_index[0] is not taxa or self._classes_index[1] is None:
            self._classes_index = (taxa, ClassIndex(taxa, self.former), MemberIds(taxa, self.known_fields(), self._kept_member_ids(), self.former))
        return self._classes_index[1], self._classes_index[2]

    def kind_now(self, kind: str) -> str:
        """What a class written elsewhere (通報の条件, the settings file) is called now: as written when it is none, now or before."""
        return self._class_index()[0].kind(kind, "")

    def rule_now(self, kind: str, activities: Sequence[str]) -> tuple[str, list[str]]:
        """A 通報の条件's class and 活動 as they are called now."""
        return self.kind_now(kind), self._class_index()[0].activities(activities, kind)

    def _kept_member_ids(self) -> Optional[set]:
        """
        The individuals' ids that are kept (MemberIds' `kept`): a shared table
        of individuals' rows; a shared classification without one, those it
        says; None on this computer (one kept without an id has the one its class and name make).
        """
        t = self.taxonomy_store
        if not getattr(t, "shared", False):
            return None
        if getattr(t, "keeps_members", False):
            return set(getattr(t, "member_oids", None) or {})
        return {x.member(n).id for x in self._taxonomy for n in (x.members or []) if x.member(n).id}

    def _resolved(self, records: list[Observation]) -> list[Observation]:
        """
        Records read: one kept with a path no longer any class's read as what that class is now (ClassIndex.kind), its 活動 too; one of an
        individual merged into another since as the kept one's (MemberIds.settled).
        """
        if not self.former and not any(o.class_id or o.candidates for o in records):
            return records
        index, members = self._class_index()
        out = []
        for o in records:
            kind = index.kind(o.kind, o.class_id)
            read = kind if o.read_kind == o.kind else index.kind(o.read_kind, "")
            # 候補の種別: their classes' paths now too (kept with their 分類 IDs).
            candidates = settled_candidates(o.candidates, index, members) if o.candidates else o.candidates
            activity = index.activity(o.activity, kind)
            same = (kind, read, candidates, activity) == (o.kind, o.read_kind, o.candidates, o.activity)
            o = o if same else replace(o, kind=kind, read_kind=read, candidates=candidates, activity=activity)
            out.append(self._as_merged(o) if self.former.members else o)
        return out

    def _as_merged(self, o: Observation) -> Observation:
        """A record of an individual merged into another since, or of its 対象物, as the kept one's (what it was read as stays its 判読の種別)."""
        index, members = self._class_index()
        now = members.settled(o)
        if "kind" in now:
            now |= {"class_id": index.class_id(now["kind"]) if o.class_id else "", "read_kind": o.read_kind or o.kind}
        return replace(o, **now) if now else o

    def _of_now(self, o: Optional[Observation]) -> Optional[Observation]:
        """A record a form was opened with, as it is read now (the classes may have been read again since)."""
        return self._resolved([o])[0] if o is not None and self.former else o

    def _name_now(self, name: str, kind: str) -> tuple[str, str]:
        """A name and class given to a record, those of the individual kept where they are of one merged into it since."""
        now = self._class_index()[1].settled(ClassMark("", kind, object_name=name)) if name and self.former.members else {}
        return now.get("object_name", name), now.get("kind", kind)

    def _classed(self, rows: list[Observation]) -> list[Observation]:
        """
        Records with their 活動 as it is called now (one put with another since: 活動の統合), the 分類 ID of their kind's class and the 個体 ID of the
        individual their 対象物の名前 names (MemberIds.find: kept while the
        name is the one saved before), as they are saved. As they were when
        the store does not keep the ids.
        """
        # 判読の種別 (2026-12-05): a record saved without it was read as its kind (a new one, an older one).
        rows = [replace(o, read_kind=o.kind) if not o.read_kind and o.kind else o for o in rows]
        if self.former.words:
            now = self._class_index()[0].activity
            rows = [replace(o, activity=now(o.activity, o.kind)) if o.activity else o for o in rows]
        if self.former.members:
            rows = [self._as_merged(o) for o in rows]
        if not rows or not self.class_ids_kept:
            return rows
        index, members = self._class_index()
        with self.lock:
            before = {o.id: o.object_name for o in self.records}
        out = []
        for o in rows:
            class_id = index.class_id(o.kind)
            member_id = members.find(o.object_name, o.kind, o.member_id, keep=before.get(o.id) == o.object_name)
            # 候補の種別: each with its class's 分類 ID (and an individual's 個体 ID), as the record's own.
            candidates = candidates_with_ids(o.candidates, index.class_id, lambda c: members.find(c.member, c.kind, c.member_id)) \
                if o.candidates else o.candidates
            if (class_id, member_id, candidates) != (o.class_id, o.member_id, o.candidates):
                o = replace(o, class_id=class_id, member_id=member_id, candidates=candidates)
            out.append(o)
        return out

    def _apply_record_changes(self, changes: dict[str, dict[str, str]]) -> None:
        if not changes:
            return
        with self.lock:
            self.records = [replace(o, **changes[o.id]) if o.id in changes else o for o in self.records]

    def plan_class_sync(self) -> ClassSync:
        """
        「記録の種別の統一」's look (nothing saved): the classification
        read again, every record's kind and ids (a shared store asked for
        those attributes only), and what would change
        (class_ids.plan_sync). Raises ValueError when the store keeps no ids,
        and what the stores raise.
        """
        if not self.class_ids_kept:
            raise ValueError(f"{self.taxonomy_store.label}に分類 ID の列（CLASS_ID）がないため、記録に分類 ID の保存不可")
        self._read_taxonomy()
        if not self.scoped and not self.loaded:
            self.reload()
        return plan_sync(self._class_marks(), self._taxonomy, self.known_fields(), self._kept_member_ids(), self.former)

    def _class_marks(self) -> list[ClassMark]:
        """What every record says of its class, as kept (those read are read by their ids: _resolved)."""
        records_of = getattr(self.store, "class_marks", None)
        if records_of is not None:
            return records_of()
        return [ClassMark(o.id, o.kind, o.class_id, o.object_name, o.member_id, o.read_kind, candidates_json(o.candidates), o.object_id) for o in self.records]

    def sync_classes(self, plan: Optional[ClassSync] = None, quiet: bool = False) -> Optional[ClassSync]:
        """
        「記録の種別の統一」: the records of a plan (planned now
        when not given) given their 分類 ID and 個体 ID, and their kinds the
        classes' paths now; nothing else of them changes (not their 修正日時).
        The plan done, None (said) when it could not be (part may be: said).
        """
        try:
            plan = plan if plan is not None else self.plan_class_sync()
        except ValueError as error:
            self._say(str(error))
            return None
        except Exception as error:  # noqa: BLE001
            self._say(f"{self.store.label} から記録の分類の取得に失敗: {_error_text(error)}")
            return None
        if not plan.changed:
            if not quiet:
                self._say(f"統一する記録なし（{plan.looked} 件を確認）")
            return plan
        failed = ""
        relabel = getattr(self.store, "relabel", None)
        try:
            if relabel is None:
                raise ValueError("種別の書き換え不可の保存先")
            done = relabel(plan.records)
        except Exception as error:  # noqa: BLE001
            done = set(getattr(self.store, "last_saved", set()) or ())
            failed = f"{self.store.label}: {self._why(error)}"
        self._apply_record_changes({k: v for k, v in plan.records.items() if k in done})
        from .. import audit

        audit.record("edit", "class-sync", self.store.label, count=len(plan.records), detail={"summary": plan.summary()})
        if failed:
            self._say(f"記録の種別の統一の途中で失敗（{failed}）。再度実行すると残りを統一")
            return None
        if not quiet:
            self._say(f"記録の種別を統一: {plan.summary()}")
        return plan

    # ---- the classification --------------------------------------------

    def taxonomy(self) -> list[Taxon]:
        """
        The classification shown: the kept one with the kinds records use added. The same classes while neither changes, so
        not to be changed in place: a click in the record form asks for them several times, and a copy of every class and
        individual each time made it slower the more there were (tsudo 2026-12-28: 「分類体系が増えてきて、選択のUIが重い」).
        """
        taxa, shown = self._taxonomy, self._taxonomy_shown
        known = shown[1] if shown[0] is taxa else frozenset(kind_of(t.path) for t in taxa)
        others = tuple(k for k in dict.fromkeys(o.kind for o in self.records) if k not in known)
        if shown[0] is not taxa or shown[2] != others:
            shown = self._taxonomy_shown = (taxa, known, others, with_kinds(taxa, others))
        return list(shown[3])

    def activities_for(self, kind: str) -> tuple[list[str], list[str]]:
        """
        The activities offered for a kind: those of the nearest class on its
        path that names some, with that class; else the vocabulary's, with [].
        The words alone (their headings: activity_rows).
        """
        own, at = self._activities_kept(self.taxonomy(), kind)
        return activity_names(own), at

    def _activities_kept(self, taxa: list[Taxon], kind: str) -> tuple[list[str], list[str]]:
        """activities_for, as kept (with the headings, core/obs/activities.py)."""
        own, at = activities_at(taxa, path_of(kind))
        return (own, at) if own else (self._vocabulary_words(kind), [])

    def _vocabulary_words(self, kind: str) -> list[str]:
        """The settings file's 活動, those put with another since (活動の統合: it writes no settings file) left out for what they became."""
        given = list(self.vocabulary.activities)
        if not self.former.words:
            return given
        now = self._class_index()[0].activity
        for word in activity_names(given):
            if now(word, kind) != word:
                given = joined_words(given, (word,), now(word, kind))
        return given

    def activity_rows(self, kind: str) -> list[ActivityRow]:
        """
        The activities offered for a kind by heading, then a row (`extra`) of the other words its records have used: those
        whose kinds are offered the same activities. Not the ones of a class below with its own list, nor, for a class
        without any, everything recorded of the others.
        """
        taxa = self.taxonomy()
        offered, at = self._activities_kept(taxa, kind)
        rows = activity_rows(offered)
        seen = {w for r in rows for w in r.words}
        places: dict[str, list[str]] = {}
        used: list[str] = []
        for o in self.living():
            if not o.activity or o.activity in seen or (at and not within(o.kind, at)):
                continue
            if o.kind not in places:
                places[o.kind] = self._activities_kept(taxa, o.kind)[1]
            if places[o.kind] == at:
                seen.add(o.activity)
                used.append(o.activity)
        return [*rows, ActivityRow("", used, extra=True)] if used else rows

    def activity_words(self, kind: str) -> list[str]:
        """The activities offered for a kind, then those its records have used (activity_rows, the words alone)."""
        return [w for r in self.activity_rows(kind) for w in r.words]

    def kept_taxonomy(self) -> list[Taxon]:
        return list(self._taxonomy)

    @property
    def class_names(self) -> ClassNames:
        """How its classes are called by themselves (thing_title.ClassNames; the same one while nothing changes)."""
        taxa = self._taxonomy
        if self._class_names[0] is not taxa:
            self._class_names = (taxa, ClassNames(taxa))
        return self._class_names[1]

    def _editable(self, *paths: Sequence[str]) -> list[Taxon]:
        """
        The classification to change and save: the kept one, with only the classes named here (`paths`) that it shows for
        the records using them. Not all it shows: a kind typed once came into it with any other class edited (2026-12-24).
        """
        return with_kinds(self._taxonomy, [kind_of(list(p)) for p in paths if p])

    def _save_taxonomy(self, taxa: list[Taxon], records: list[Observation], done: str,
                       renamed: Optional[tuple[Sequence[str], Sequence[str]]] = None) -> bool:
        """The classification saved, then the records it changes; `renamed`: a class's path before and after, kept as its former name if it is another."""
        if self._classes == CLASSES_FAILED:
            # The configured classification is shown: saved, it would delete the store's classes it has not.
            self._say(f"{self.taxonomy_store.label} から分類が未取得のため保存不可（分類を「更新」で取得してから）")
            return False
        # A class without an id: the one of the class kept at its path (a classification set again from a file without ids),
        # unless another class holds it (renamed from there); else a new one (one kept before ids has its path's: with_ids).
        kept = {kind_of(t.path): t.id for t in self._taxonomy if t.id}
        taxa = normalize(taxa)
        held = {t.id for t in taxa if t.id}
        taxa = with_ids([replace(t, id=kept[kind_of(t.path)]) if not t.id and kept.get(kind_of(t.path)) not in (None, *held) else t
                         for t in taxa], fresh=True)
        try:
            self.taxonomy_store.save(taxa)
        except Exception as error:  # noqa: BLE001
            said = f"{self.taxonomy_store.label} への分類の保存に失敗: {self._why(error)}"
            if errors.code_of(said) in ("E302", "E305"):  # Someone else's changes, or only a part saved: as the store has it now.
                self._taxonomy_again()
            self._say(said)
            return False
        with self.lock:
            self._taxonomy = taxa
        if renamed is not None:
            done += self._keep_former(*renamed, len(records))
        gone = getattr(self.taxonomy_store, "gone", None)
        if gone:
            done += f"（他の人が削除済みの「{'」「'.join(gone[:3])}」を一覧から除外）"
            self._taxonomy_again()
        if records:
            return self._save_records(records, done) is not None
        self._say(done)
        return True

    def _keep_former(self, path: Sequence[str], to: Sequence[str], rows: int) -> str:
        """A class renamed or moved is kept as its former name (データの変更の記録); what to add to what is said ("" nothing)."""
        keep = getattr(self.taxonomy_store, "keep_former", None)
        if kind_of(path) == kind_of(to) or keep is None or getattr(self.taxonomy_store, "changes", None) is None:
            return ""
        with self.lock:
            self.former = self.former.plus(NamePair(kind_of(path), kind_of(to)))
            self._classes_index, self._kinds_settled, self._kind_problems = (None, None, None), (None, {}), (None, {})
        try:
            keep(path, to, rows)
        except Exception as error:  # noqa: BLE001 (the class is renamed: only its former name is not kept)
            return f"（前の名前の記録に失敗: {self._why(error)}）"
        return ""

    def set_taxonomy(self, value: list) -> bool:
        """Replaces the classification (a flat list of Taxon or `{path}` objects, or nested as the settings file writes it)."""
        problems: list[str] = []
        if value and isinstance(value[0], Taxon):
            taxa: Optional[list[Taxon]] = with_kinds(value, [])
        elif value and isinstance(value[0], dict) and isinstance(value[0].get("path"), list):
            from .taxonomy import taxa_from_json

            taxa = taxa_from_json(value)
        else:
            taxa = taxonomy_of(value, problems)
        if not taxa:
            self._say(problems[0] if problems else "分類の形式不正")
            return False
        return self._save_taxonomy(taxa, [], f"分類 {len(taxa)} 件を設定")

    def add_class(self, path: Sequence[str]) -> bool:
        """Adds a class (its parents too)."""
        path = list(path)
        if not path:
            return False
        return self._save_taxonomy(self._editable(path), [], f"分類「{kind_of(path)}」を追加")

    def update_class(self, path: Sequence[str], name: Optional[str] = None, parent: Optional[Sequence[str]] = None,
                     before: Any = _UNSET, **own: Any) -> Optional[list[str]]:
        """
        Changes a class: its name or parent (the records under it follow), its
        place among its siblings (`before`: a sibling's path, None last), the
        names of its branch's levels, what an individual's name is called, its
        known individuals, specifications, photos, activities, plan (平面図と可動部), its own specification fields
        (fields: 諸元の項目 for it and below) and the levels called with the class above (parent_name_levels: 上の分類名も
        表示). Its new path, or None.
        """
        path = list(path)
        if find(self.taxonomy(), path) is None:
            self._say(f"分類「{kind_of(path)}」なし")
            return None
        taxa = self._editable(path, parent or [])
        import re

        new_name = re.sub(r"\s*[>›＞]\s*", " ", (name or "").strip()) or path[-1]
        to = [*(list(parent) if parent is not None else path[:-1]), new_name]
        bad = set(own) - {"levels", "parent_name_levels", "name_label", "members", "specs", "photos", "activities", "plan", "fields"}
        if bad:
            raise ValueError(f"変更不可の項目: {', '.join(sorted(bad))}")
        taxa = update_taxon(taxa, path, **own)
        moved = kind_of(to) != kind_of(path)
        if moved:
            if find(taxa, to) is not None:
                self._say(f"分類「{kind_of(to)}」は既存（別の名前を入力。1 つにまとめる場合は、統合データ分析の「データ管理」▸「分類の統合」）")
                return None
            try:
                taxa = move_taxon(taxa, path, to)
            except ValueError as error:
                self._say(str(error))
                return None
        if before is not _UNSET:
            taxa = place_taxon(taxa, to, [*to[:-1], list(before)[-1]] if before else None)
        reordered = before is not _UNSET and not moved
        if moved and not self._under(path):
            return None
        now = now_ms()
        # A class renamed (moved): its records' 判読の種別 and 候補の種別 too (the same thing read, its class's name now).
        records = [replace(o, kind=rewrite(o.kind, path, to) if within(o.kind, path) else o.kind,
                           read_kind=rewrite(o.read_kind, path, to) if o.read_kind and within(o.read_kind, path) else o.read_kind,
                           candidates=moved_candidates(o.candidates, path, to), updated_at=now)
                   for o in self.records if within(o.kind, path) or (o.read_kind and within(o.read_kind, path))
                   or any(within(c.kind, path) for c in o.candidates)] if moved else []
        if moved:
            done = f"分類「{kind_of(path)}」を「{kind_of(to)}」に変更（記録 {len(records)} 件）"
        elif reordered:
            done = f"分類「{kind_of(path)}」の順序を変更"
        else:
            done = f"分類「{kind_of(path)}」を変更"
        lacks = getattr(self.taxonomy_store, "lacks", None)
        missing = lacks("activities") if own.get("activities") and lacks else None
        if missing:
            done += f"（分類の表に属性 {missing} がなく、活動は未保存）"
        missing = self.fields_lacking() if own.get("fields") else None
        if missing:
            done += f"（{missing}がなく、諸元の項目は未保存）"
        missing = self.parent_names_lacking() if own.get("parent_name_levels") else None
        if missing:
            done += f"（{missing}がなく、「上の分類名も表示」は未保存）"
        if not self._save_taxonomy(taxa, records, done, (path, to)):
            return None
        return to

    def class_records(self, path: Sequence[str]) -> int:
        """How many records (not deleted) are of a class or below it: every one of them read first (a shared store)."""
        path = list(path)
        if not self._under(path):
            raise RuntimeError(self.status)
        return sum(1 for o in self.living() if within(o.kind, path))

    def remove_class(self, path: Sequence[str], into: Optional[Sequence[str]] = None) -> bool:
        """
        Removes a class and its branch; the records under it are of the class above, or of `into` (another class). A
        大分類 with records goes only with `into` (分類の必須化: they would be left without a class).
        """
        path = list(path)
        if not self._under(path):
            return False
        now = now_ms()
        up = list(into) if into else path[:-1]
        if into and (within(kind_of(up), path) or self.kind_problem(kind_of(up))):
            self._say(f"移し先「{kind_of(up)}」は使用不可（残る分類から選択）")
            return False
        if not up and any(within(o.kind, path) for o in self.records):
            self._say(f"大分類「{kind_of(path)}」には記録がある。記録の移し先の分類を選択してから削除")
            return False
        # 候補の種別 under it: the class above (none left when fewer than 2 stay apart: candidates.removed).
        records = [replace(o, kind=kind_of(up) if within(o.kind, path) else o.kind,
                           read_kind=kind_of(up) if o.read_kind and within(o.read_kind, path) else o.read_kind,
                           candidates=removed_candidates(o.candidates, path), updated_at=now)
                   for o in self.records if within(o.kind, path) or (o.read_kind and within(o.read_kind, path))
                   or any(within(c.kind, path) for c in o.candidates)]
        note = f"（記録 {len(records)} 件は「{kind_of(up) or '種別なし'}」に）" if records else ""
        done = f"分類「{kind_of(path)}」を削除{note}"
        return self._save_taxonomy(remove_taxon(self._editable(path[:-1]), path), records, done)

    # ---- known individuals (既知の個体) -----------------------------------

    @property
    def members_kept(self) -> bool:
        """Whether what known individuals say of themselves (別名・諸元・参考写真・備考) is kept by the classification's
        store (else their names only: an Esri store needs `taxonomyTable.members`)."""
        return bool(getattr(self.taxonomy_store, "keeps_members", False))

    # ---- specification fields (諸元の項目) ----------------------------------

    def fields_lacking(self, member: bool = False) -> Optional[str]:
        """
        What the classification's store lacks to keep a class's own (or an
        individual's, `member`) specification fields (「分類の表に属性
        SPEC_FIELDS」), None when it keeps them. The fields of the whole
        classification are kept anyway.
        """
        return self._lacking("fields", member)

    def plan_lacking(self, member: bool = False) -> Optional[str]:
        """What the classification's store lacks to keep a class's (or an individual's own, `member`) plan, as fields_lacking."""
        return self._lacking("plan", member)

    def parent_names_lacking(self) -> Optional[str]:
        """What the classification's store lacks to keep 「上の分類名も表示」 (parent_name_levels), as fields_lacking."""
        return self._lacking("parentNameLevels", False)

    def _lacking(self, role: str, member: bool) -> Optional[str]:
        store = self.taxonomy_store
        if member and not self.members_kept:
            return f"{store.label}に個体の表"
        lacks = getattr(store, "lacks_member" if member else "lacks", None)
        missing = lacks(role) if lacks else None
        return f"{'個体' if member else '分類'}の表に属性 {missing} " if missing else None

    def known_fields(self) -> list[SpecField]:
        """Every specification field set anywhere (taxonomy.known_fields; the same list while nothing changes)."""
        taxa, fields = self._taxonomy, self.spec_fields
        kept = self._known_fields
        if kept[0] is not taxa or kept[1] is not fields:
            kept = self._known_fields = (taxa, fields, known_fields(fields, taxa))
        return kept[2]

    def fields_for(self, path: Sequence[str], member: Optional[str] = None) -> list[FieldAt]:
        """The specification fields of a class (or of its individual): taxonomy.fields_at."""
        return fields_at(self.spec_fields, self.taxonomy(), list(path), member)

    def set_class_fields(self, path: Sequence[str], fields: list[SpecField]) -> bool:
        """Sets a class's own specification fields (for it and below; SpecField.off takes one from above off)."""
        return self.update_class(path, fields=list(fields)) is not None

    def set_member_fields(self, path: Sequence[str], name: str, fields: list[SpecField]) -> bool:
        """Sets an individual's own specification fields."""
        return self.update_member(path, name, fields=list(fields)) is not None

    def note_words(self) -> tuple:
        """The known individuals' names and other names, offered in 備考 besides the glossary's words (glossary.member_terms;
        the same tuple while the classification is the same)."""
        taxa = self._taxonomy
        if self._note_words[0] is not taxa:
            from .glossary import member_terms

            self._note_words = (taxa, member_terms(taxa))
        return self._note_words[1]

    def find_member(self, name: str, kind: str = "") -> Optional[MemberHit]:
        """The known individual a name (its own, or one of its other names) stands for; of the 大分類 of `kind`, when given."""
        taxa, root = self.taxonomy(), root_of(kind)
        return find_member([t for t in taxa if t.path[:1] == [root]] or taxa, name, self.known_fields())

    def _member_edit(self, paths: Sequence[Sequence[str]], change: Callable[[list[Taxon]], list[Taxon]], done: str, action: str,
                     target: str, records: Sequence[Observation] = ()) -> bool:
        try:
            taxa = change(self._editable(*paths))
        except ValueError as error:
            self._say(str(error))
            return False
        if not self._save_taxonomy(taxa, list(records), done):
            return False
        from .. import audit

        audit.record("edit", action, self.taxonomy_store.label, count=1, detail={"member": target})
        return True

    def add_members(self, path: Sequence[str], names: Iterable[str]) -> list[str]:
        """Adds known individuals to a class (names it has already are left); the names added."""
        path = list(path)
        t = find(self.taxonomy(), path)
        if t is None:
            self._say(f"分類「{kind_of(path)}」なし")
            return []
        have = set(t.members or [])
        added = [n for n in dict.fromkeys(segment_name(n) for n in names) if n and n not in have]
        if not added:
            self._say("追加する個体なし（同じ名前の個体はこの分類にある）")
            return []
        elsewhere = [n for n in added if (hit := self.find_member(n)) is not None and kind_of(hit.path) != kind_of(path)]
        note = f"（{'・'.join(elsewhere[:3])} は別の分類にも同じ名前・別名あり）" if elsewhere else ""
        ok = self._member_edit([path], lambda taxa: _tx.add_members(taxa, path, added),
                               f"分類「{kind_of(path)}」に個体 {len(added)} 件を追加{note}", "taxonomy-member-add", "、".join(added))
        return added if ok else []

    def update_member(self, path: Sequence[str], name: str, new_name: Optional[str] = None, specs: Optional[dict[str, str]] = None,
                      photos: Optional[list[str]] = None, note: Optional[str] = None,
                      fields: Optional[list[SpecField]] = None, plan: Optional[Plan] = None) -> Optional[str]:
        """
        Changes a known individual: its name (records written with the old
        name keep it, and it becomes one of the individual's 別名 so they still
        find it), its specifications (別名 among them), photos, note, own
        specification fields and own plan (each given replaces; None keeps;
        `Plan()`: its class's plan again). Its name after, or None.
        """
        path = list(path)
        t = find(self.taxonomy(), path)
        if t is None or name not in (t.members or []):
            self._say(f"個体「{name}」が分類「{kind_of(path)}」になし")
            return None
        to = segment_name(new_name) if new_name is not None else name
        if not to:
            self._say("個体の名前が空")
            return None
        used = to != name and any(o.object_name == name for o in self.records if o.deleted_at is None)

        def change(taxa: list[Taxon]) -> list[Taxon]:
            if specs is not None or photos is not None or note is not None or fields is not None or plan is not None:
                taxa = _tx.update_member(taxa, path, name, specs, photos, note, fields, plan)
            if to != name:
                taxa = _tx.rename_member(taxa, path, name, to, keep_old=used)
            return taxa

        done = (f"個体「{name}」を「{to}」に変更" + ("（記録の古い名前は別名に）" if used else "")) if to != name else f"個体「{name}」を変更"
        own_plan = plan is not None and bool(plan.outline or plan.parts)
        if not self.members_kept and (specs or photos or (note or "").strip() or fields or own_plan):
            done += f"（{self.taxonomy_store.label}には個体の表がなく、別名・諸元・平面図などは未保存）"
        elif fields and self.fields_lacking(member=True):
            done += f"（{self.fields_lacking(member=True)}がなく、諸元の項目は未保存）"
        elif own_plan and self.plan_lacking(member=True):
            done += f"（{self.plan_lacking(member=True)}がなく、平面図は未保存）"
        return to if self._member_edit([path], change, done, "taxonomy-member", to) else None

    def move_member(self, path: Sequence[str], name: str, dst: Sequence[str], before: Optional[str] = None) -> bool:
        """Moves a known individual to another class (or to another place among its class's, `before` one of them; None:
        last). Its records keep their kinds."""
        path, dst = list(path), list(dst)
        where = f"「{kind_of(dst)}」に移動" if kind_of(dst) != kind_of(path) else "の順序を変更"
        return self._member_edit([path, dst], lambda taxa: _tx.move_member(taxa, path, name, dst, before), f"個体「{name}」{where}",
                                 "taxonomy-member-move", name)

    def remove_member(self, path: Sequence[str], name: str) -> bool:
        """Removes a known individual (records written with its name keep it)."""
        path = list(path)
        return self._member_edit([path], lambda taxa: _tx.remove_member(taxa, path, name), f"個体「{name}」を削除", "taxonomy-member-remove", name)

    def _under(self, path: Sequence[str]) -> bool:
        """Every record of a class (and below) read, before they follow it to another (a shared store); False when they could not be."""
        if not self.scoped:
            return True
        try:
            self.fetch(RecordQuery(kinds=(kind_of(list(path)),)))
            return True
        except Exception as error:  # noqa: BLE001
            self._say(f"{self.store.label} から分類「{kind_of(list(path))}」の記録の取得に失敗: {_error_text(error)}")
            return False

    def plan_taxonomy_import(self, request: Any) -> Any:
        """
        「分類体系の取り込み」's dry run (a taxonomy_import.ImportRequest): the
        classification read again (others may have changed it) and, for a
        置き換え, the records of the classes it would remove (a shared store),
        then what the import would do (an ImportPlan; nothing saved). Raises
        what the stores raise, ValueError when the columns make no class.
        """
        from . import taxonomy_import as ti

        if (request.mode == ti.REPLACE or ti.Use(ti.CLASS_ID) in request.uses) and not self.scoped and not self.loaded:
            self.reload()  # a local store's records (the classes they use are kept; those moved by id follow)
        self._read_taxonomy()
        if request.mode != ti.REPLACE:
            plan = ti.plan_request(request, self.kept_taxonomy(), self.spec_fields)
        else:
            plan = ti.plan_request(request, self.kept_taxonomy(), self.spec_fields, [o.kind for o in self.records])
            if plan.removed() and self.scoped:
                self.fetch(RecordQuery(kinds=tuple(plan.removed_tops())))
                plan = ti.plan_request(request, self.kept_taxonomy(), self.spec_fields, [o.kind for o in self.records])
        if plan.kind_moves:
            # The records the classes moved by 分類 ID take with them (a shared store's asked for), counted for the 試行.
            tops = [k for k in plan.kind_moves if kind_of(path_of(k)[:-1]) not in plan.kind_moves]
            if self.scoped:
                self.fetch(RecordQuery(kinds=tuple(tops)))
            plan.records_moved = sum(1 for o in self.records if plan.moved_kind(o.kind) != o.kind)
        return plan

    def import_taxonomy(self, request: Any, tried: Optional[tuple] = None, backup: Optional[Callable[[str], str]] = None) -> Any:
        """
        Takes a table into the classification: planned again as the dry run
        does; nothing saved when `tried` (the dry run's ImportPlan.signature())
        differs (the classification changed in between), or when `backup`
        (given the classification as it was, as JSON; returns where it kept
        it) fails. The plan saved (or found with nothing to change), else None (the reason said).
        """
        from . import taxonomy_import as ti

        try:
            plan = self.plan_taxonomy_import(request)
        except ValueError as error:
            self._say(str(error))
            return None
        except Exception as error:  # noqa: BLE001
            self._say(f"{self.taxonomy_store.label} から分類の取得に失敗: {_error_text(error)}")
            return None
        if tried is not None and plan.signature() != tried:
            self._say("試行の後に分類体系が変化（他の人の編集など）。再度試行")
            return None
        if not plan.changed:
            self._say(f"表から取り込む変更なし（{plan.summary()}）")
            return plan
        kept = ""
        if backup is not None:
            try:
                kept = backup(ti.backup_text(self.taxonomy()))
            except Exception as error:  # noqa: BLE001
                self._say(f"取り込む前の分類体系の控えは保存不可のため、取り込みは中止: {_error_text(error)}")
                return None
        if plan.spec_fields is not None and not self.set_spec_fields(plan.spec_fields):
            return None
        done = f"表から取り込み: {plan.summary()}"
        lacks = getattr(self.taxonomy_store, "lacks", None)
        missing = lacks("activities") if lacks and ti.Use(ti.ACTIVITIES) in request.uses else None
        if missing:
            done += f"（分類の表に属性 {missing} がなく、活動は未保存）"
        if kept:
            done += f"（取り込む前の分類体系の控え: {kept}）"
        now = now_ms()
        # 判読の種別 and 候補の種別 follow their classes' new names too (2026-12-05, 2026-12-10).
        def moved_too(o: Observation) -> tuple:
            return tuple(replace(c, kind=plan.moved_kind(c.kind)) for c in o.candidates)

        records = [replace(o, kind=plan.moved_kind(o.kind), read_kind=plan.moved_kind(o.read_kind) if o.read_kind else "",
                           candidates=moved_too(o), updated_at=now)
                   for o in self.records
                   if plan.moved_kind(o.kind) != o.kind or (o.read_kind and plan.moved_kind(o.read_kind) != o.read_kind)
                   or moved_too(o) != o.candidates]
        if records:
            done += f"（種別が変わった記録 {len(records)} 件）"
        if not self._save_taxonomy(plan.taxa, records, done):
            return None
        from .. import audit

        n = plan.counts()
        audit.record("edit", "taxonomy-import", self.taxonomy_store.label, count=n[ti.NEW] + n[ti.CHANGED] + n[ti.REMOVED],
                     detail={"source": request.source, "mode": request.mode, "summary": plan.summary(), "backup": kept})
        return plan

    def set_spec_fields(self, fields: list[SpecField]) -> bool:
        """Changes the specification fields (the values of a field taken away stay in the classes)."""
        try:
            self.taxonomy_store.save_fields(fields)
        except Exception as error:  # noqa: BLE001
            self._say(f"{self.taxonomy_store.label} への諸元の項目の保存に失敗: {self._why(error)}")
            return False
        self.spec_fields = list(fields)
        self._say(f"諸元の項目 {len(fields)} 件を設定")
        return True

    # ---- the report ----------------------------------------------------

    def report_query(self, options: ReportOptions) -> RecordQuery:
        """What a report reads: the records of its period and class."""
        return RecordQuery(kinds=(options.kind,) if options.kind else (), start=options.start, end=options.end, living=True)

    def read_for_report(self, options: ReportOptions) -> None:
        """Reads what a report holds (a shared store: the records and 不可範囲 of its period; in a task). Raises what the store raises."""
        if self.scoped:
            found = self.fetch(self.report_query(options))
            # 消失・不在 (2026-12-18) by the whole records of the things said not there (a period's alone may lack the sighting).
            self.fetch_things({o.object_id for o in found if not o.present and not o.unseen})
            self.fetch_areas(start=options.start, end=options.end)
        elif not self.loaded:
            self.reload()

    def report_selection(self, options: ReportOptions) -> ReportSelection:
        """The report's records, things and areas among those read (read_for_report first)."""
        return select_for_report(self.records, self.areas, options, self.confidences())

    def report(self, options: ReportOptions, map_url: Optional[str] = None) -> str:
        """The report (observation-report.ts) as one HTML page."""
        selection = self.report_selection(options)
        return report_html(selection, options, ReportContext(self.store.label, self.observer(), now_ms(), self.confidences(), map_url))
