"""
確認の流れ (tsudo 2026-12-05, 観測記録の品質保証): someone other than the
recorder looks over the records before they count as sure. The table
TBL_OBS_REVIEW (`observationStores[].reviews`) is both the queue and the
record of every review; TBL_OBSERVATION keeps only each record's state
(REVIEW_STATE, its 判読's) to pick records by.

A record's state (REVIEW_STATE):

- 作業中: saved, its 担当 not 完了 yet (a new record, one changed again
  while it waited, one sent back being put right, a sure one put right on
  an image one holds).
- 確認待ち: its recorder's 担当 完了 (点検 passed), waiting for a reviewer.
- 差し戻し: sent back by the reviewer, to be put right.
- 確認済み: looked over (or left out of reviewing: `skipKinds`, a recorder
  whose teams do not double-check, the records from before: empty).

Who is reviewed (tsudo 2026-12-07, opt-in): the people of a team (チーム,
TBL_REQUEST_GROUP) with 二重確認 (DOUBLE_CHECK) on, or under one with it on.
Everyone else's records are 確認済み at their 完了 (DoubleCheck,
double_check_of). Without the teams table, without its column, or when it
cannot be read: everyone is reviewed, as before. 外部判読 always is.

A review (one row) is an image × 地域 once everyone who recorded there is
完了: only the image at hand is reviewed (tsudo 2026-12-05). The 地域 is the
smallest named area of `areaWhere` holding the record; records out of all
of them are put together by distance (`clusterMeters`) into a virtual area
(its box widened by `bufferMeters`). A sure record put right by hand on
an image one holds the 担当 of is 作業中 again, in the queue at that 完了
(「担当中の画像の分は回す」). What comes from elsewhere is not reviewed: a
sure record stays sure when it is changed otherwise (merged into another
thing, its kind found out by 同定, put right without the image's 担当,
deleted); the audit log keeps who did it. 外部判読 (external_import.py) is
reviewed by system × image.

The reviewer may be the person reviewed (tsudo 2026-12-05: 注意付きで):
the row then says so (SELF_REVIEW). A review sent back and sent again is a
new row pointing at the one before (PREVIOUS_ID).

States are written alone (REVIEW_STATE, never 更新者名 or 修正日時): a
review is not a change of what was seen.
"""
from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Protocol, Sequence

from ..util import is_number, is_record
from .geo import get_distance
from .model import Observation, read_kind_of
from .parts import values_json
from .taxonomy import path_of

#: A review's state (STATE).
WAITING, REVIEWING, DONE, RETURNED = "確認待ち", "確認中", "確認済み", "差し戻し"
REVIEW_STATES = (WAITING, REVIEWING, DONE, RETURNED)
#: Still to be looked at (the queue).
OPEN_STATES = (WAITING, REVIEWING)
#: A record's state (REVIEW_STATE): 作業中 and those of the reviews (not 確認中: the review is).
WORKING = "作業中"
RECORD_STATES = (WORKING, WAITING, RETURNED, DONE)
#: Not looked over yet (通報: 未確認). Empty (kept before the reviews) is sure.
UNSURE_STATES = (WORKING, WAITING, RETURNED)
#: Which records an export (or a dashboard) takes by their state (ExportFilter.review).
REVIEW_FILTERS = {"submitted": "確認待ち以降（作業中を除く）", "sure": "確認済みのみ", "all": "すべて（作業中も）"}


def unconfirmed(o: Observation) -> bool:
    """Whether a record is not looked over yet (作業中・確認待ち・差し戻し)."""
    return o.review_state in UNSURE_STATES


def taken_by(review_filter: str, o: Observation) -> bool:
    """Whether a record goes out by `review_filter` (REVIEW_FILTERS; submitted: all but 作業中)."""
    if review_filter == "sure":
        return o.review_state in (DONE, "")
    if review_filter == "all":
        return True
    return o.review_state != WORKING

def looked_over(records: Iterable[Observation]) -> dict[str, set[str]]:
    """
    By image: the 大分類 looked over as a whole there — those it has living
    records of (any: 継続・消失・不可), none of them 作業中 or 差し戻し (their
    担当 is 完了). With its 不可範囲 left out, the image is background for
    their classes (AI 学習; it took the place of 確認範囲, tsudo 2026-12-05).
    """
    roots: dict[str, set[str]] = {}
    open_: dict[str, set[str]] = {}
    for o in records:
        if o.deleted_at is not None or not o.image_id:
            continue
        root = (path_of(read_kind_of(o)) or [""])[0]
        if not root:
            continue
        roots.setdefault(o.image_id, set()).add(root)
        if o.review_state in (WORKING, RETURNED):
            open_.setdefault(o.image_id, set()).add(root)
    return {image: done - open_.get(image, set()) for image, done in roots.items()}


#: The table's attributes by role.
DEFAULT_REVIEW_FIELDS = {
    "id": "REVIEW_ID", "imageId": "IMAGE_ID", "imageName": "IMAGE_NAME", "areaId": "AREA_ID", "areaName": "AREA_NAME",
    "areaShape": "AREA_SHAPE", "subject": "SUBJECT_USER", "state": "STATE", "submittedAt": "SUBMITTED_AT", "reviewer": "REVIEWER",
    "takenAt": "TAKEN_AT", "doneAt": "DONE_AT", "records": "RECORD_IDS", "findings": "FINDINGS", "checkNotes": "CHECK_NOTES",
    "note": "NOTE", "previous": "PREVIOUS_ID", "selfReview": "SELF_REVIEW",
}
#: How far apart records out of the named areas may be and still be one virtual area (m), and how much its box is widened.
CLUSTER_M = 3000.0
BUFFER_M = 500.0
#: A virtual area's id (AREA_ID): this and a short code.
VIRTUAL_PREFIX = "VA-"

#: What a record says (the 判読: what was seen in the image): a 確認待ち one changed in them is 作業中 again.
READ_FIELDS = ("object_id", "object_name", "kind", "read_kind", "activity", "present", "unseen", "quantity", "confidence", "note",
               "lon", "lat", "length", "heading", "width", "parts", "candidates", "deleted_at")


@dataclass(frozen=True)
class ReviewConfig:
    """`observationStores[].reviews`."""
    url: str
    fields: dict = field(default_factory=lambda: dict(DEFAULT_REVIEW_FIELDS))
    #: The named areas that are 地域 (a where on the named area layer, as `CATEGORY_ID IN ('C01')`); '' every one.
    area_where: str = ""
    cluster_m: float = CLUSTER_M
    buffer_m: float = BUFFER_M
    #: Records left out of reviewing (sure at 完了): of these 大分類. (Who is reviewed: the teams' 二重確認, DoubleCheck;
    #: `skipRecorders` is no longer used, 2026-12-07.)
    skip_kinds: tuple[str, ...] = ()

    def skips(self, o: Observation) -> bool:
        p = path_of(o.kind)
        return bool(p and p[0] in self.skip_kinds)


_KEYS = ("url", "fields", "areaWhere", "clusterMeters", "bufferMeters", "skipKinds")
#: Keys no longer used: told, not refused.
_GONE = {"skipRecorders": "使わなくなった（2026-12-07 から、二重確認はチームごと: 撮像依頼 ▸ チーム… の「観測記録を二重確認する」）"}


class Reviewing(Protocol):
    """
    Whose records are reviewed at their 完了 (観測記録の二重確認, tsudo
    2026-12-07): core/request/groups.DoubleCheck, read from the teams table.
    """

    def reviews(self, recorder: str) -> bool: ...


def review_table_of(value: Any, problems: list[str], at: str) -> Optional[ReviewConfig]:
    """A store's `reviews` (`URL` or `{url, fields, areaWhere, clusterMeters, bufferMeters, skipKinds}`)."""
    from .taxonomy import _table_of

    table = _table_of(value, DEFAULT_REVIEW_FIELDS, problems, at)
    if table is None:
        return None
    v = value if is_record(value) else {}
    for k in v:
        if k in _GONE:
            problems.append(f"{at}.{k} は{_GONE[k]}")
        elif k not in _KEYS:
            problems.append(f"{at}.{k} は使用できないキー（{'・'.join(_KEYS)}）")
    where = v.get("areaWhere", "")
    if not isinstance(where, str):
        problems.append(f"{at}.areaWhere は地名のレイヤーへの SQL の条件（文字列）で指定")
        where = ""

    def metres(key: str, default: float) -> float:
        x = v.get(key, default)
        if isinstance(x, bool) or not is_number(x) or not 0 <= x <= 100_000:
            problems.append(f"{at}.{key} は 0〜100000 の数（m）で指定")
            return default
        return float(x)

    def names(key: str) -> tuple[str, ...]:
        x = v.get(key, [])
        if not isinstance(x, list) or not all(isinstance(s, str) for s in x):
            problems.append(f"{at}.{key} は文字列の配列で指定")
            return ()
        return tuple(s.strip() for s in x if s.strip())

    return ReviewConfig(url=table[0], fields=table[1], area_where=where.strip(), cluster_m=metres("clusterMeters", CLUSTER_M),
                        buffer_m=metres("bufferMeters", BUFFER_M), skip_kinds=names("skipKinds"))


@dataclass
class Review:
    """One row of TBL_OBS_REVIEW."""
    id: str
    state: str = WAITING
    image_id: str = ""
    image_name: str = ""
    #: The 地域: a named area's 管理番号 (or its name when it has none), or a virtual area's VA-…
    area_id: str = ""
    area_name: str = ""
    #: A virtual area's box (WGS 84 ring); None for a named area.
    area_ring: Optional[list] = None
    #: Those reviewed (who recorded there), in order.
    subjects: tuple[str, ...] = ()
    submitted_at: Optional[float] = None
    reviewer: str = ""
    taken_at: Optional[float] = None
    done_at: Optional[float] = None
    record_ids: tuple[str, ...] = ()
    #: The reviewer's word on each record: {record id: text}.
    findings: dict = field(default_factory=dict)
    #: What 点検 said (and why it went on), per 完了.
    check_notes: str = ""
    note: str = ""
    previous: str = ""
    self_review: bool = False

    @property
    def label(self) -> str:
        where = self.area_name or self.area_id
        return f"{self.image_name or self.image_id}{f' × {where}' if where else ''}"

    def reviewed_by_self(self, me: Iterable[str]) -> bool:
        """Whether someone of `me` (one's names) is among those reviewed."""
        names = {n.strip() for n in me if n and n.strip()}
        return any(s in names for s in self.subjects)


def new_review(**values: Any) -> Review:
    return Review(id=str(uuid.uuid4()), **values)


def read_changed(before: Observation, after: Observation) -> bool:
    """Whether a change changed what a record says (READ_FIELDS), not only who or when."""
    for name in READ_FIELDS:
        a, b = getattr(before, name), getattr(after, name)
        if name == "read_kind":
            a, b = read_kind_of(before), read_kind_of(after)
        if name in ("lon", "lat") and is_number(a) and is_number(b) and abs(a - b) < 1e-9:
            continue
        if name == "parts":
            a, b = values_json(a) if a else "", values_json(b) if b else ""
        if name == "candidates":
            # 候補の種別: which classes (individuals), not the ids they were given when saved.
            a, b = tuple(c.key() for c in a), tuple(c.key() for c in b)
        if a != b:
            return True
    return False


def is_sure(o: Observation) -> bool:
    """Whether a record is sure (確認済み, or kept before the reviews: empty): a change of it later is not reviewed."""
    return o.review_state in (DONE, "")


# ---- 地域 ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class UnitArea:
    """A review's 地域."""
    id: str
    name: str
    ring: Optional[tuple] = None

    def contains(self, lon: float, lat: float) -> bool:
        if not self.ring:
            return False
        xs = [p[0] for p in self.ring]
        ys = [p[1] for p in self.ring]
        return min(xs) <= lon <= max(xs) and min(ys) <= lat <= max(ys)


def area_key(a: Any) -> str:
    """A named area's id in a review (管理番号, its name when it has none)."""
    roles = getattr(a, "roles", {}) or {}
    attributes = getattr(a, "attributes", {}) or {}
    value = attributes.get(roles.get("id", ""), "") if roles.get("id") else ""
    return str(value).strip() if value not in (None, "") else a.name


def _box(points: Sequence[tuple[float, float]], buffer_m: float) -> tuple:
    lons = [p[0] for p in points]
    lats = [p[1] for p in points]
    lat0 = sum(lats) / len(lats)
    dy = buffer_m / 111_320.0
    dx = buffer_m / (111_320.0 * max(0.01, math.cos(math.radians(lat0))))
    w, s, e, n = min(lons) - dx, min(lats) - dy, max(lons) + dx, max(lats) + dy
    return ((w, s), (e, s), (e, n), (w, n), (w, s))


def unit_areas(records: Sequence[Observation], named: Sequence[Any], virtual: Sequence[UnitArea] = (),
               cluster_m: float = CLUSTER_M, buffer_m: float = BUFFER_M) -> dict[str, UnitArea]:
    """
    Each record's 地域 ({record id: area}): the smallest of the named areas
    (those of `areaWhere`, read around the records) holding it; else a virtual
    area of the image already in a review holding it (`virtual`); else one
    made now of the others close together (`cluster_m` apart at most).
    """
    out: dict[str, UnitArea] = {}
    loose: list[Observation] = []
    for o in records:
        holding = sorted((a for a in named if a.contains(o.lon, o.lat)), key=lambda a: a.size)
        if holding:
            a = holding[0]
            out[o.id] = UnitArea(area_key(a), a.name)
            continue
        kept = next((v for v in virtual if v.contains(o.lon, o.lat)), None)
        if kept is not None:
            out[o.id] = kept
        else:
            loose.append(o)
    # Close ones together (each joins every group it is near: one chain).
    groups: list[list[Observation]] = []
    for o in sorted(loose, key=lambda o: o.id):
        near = [g for g in groups if any(get_distance((o.lon, o.lat), (x.lon, x.lat)) <= cluster_m for x in g)]
        merged = [o] + [x for g in near for x in g]
        groups = [g for g in groups if g not in near] + [merged]
    for i, g in enumerate(sorted(groups, key=lambda g: min(x.id for x in g))):
        first = min(g, key=lambda x: x.id)
        code = uuid.uuid5(uuid.NAMESPACE_URL, f"{first.image_id}\x1f{first.id}").hex[:8].upper()
        name = first.object_name or first.kind or ""
        area = UnitArea(VIRTUAL_PREFIX + code, f"仮想地域（{name} 付近）" if name else "仮想地域", _box([(x.lon, x.lat) for x in g], buffer_m))
        for x in g:
            out[x.id] = area
    return out


def virtual_areas(reviews: Iterable[Review]) -> list[UnitArea]:
    """The virtual areas of an image's reviews (the newest first)."""
    seen: dict[str, UnitArea] = {}
    for r in sorted(reviews, key=lambda r: -(r.submitted_at or 0)):
        if r.area_ring and r.area_id not in seen:
            seen[r.area_id] = UnitArea(r.area_id, r.area_name, tuple(tuple(p) for p in r.area_ring))
    return list(seen.values())


# ---- rows ----------------------------------------------------------------------------------------


def _json(value: Any) -> Optional[str]:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) if value else None


def _loads(text: Any, default: Any) -> Any:
    if not isinstance(text, str) or not text.strip():
        return default
    try:
        value = json.loads(text)
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def _names(text: Any) -> tuple[str, ...]:
    return tuple(s.strip() for s in str(text or "").split(",") if s.strip())


def attributes_of(r: Review, f: dict[str, str]) -> dict[str, Any]:
    """A review as the table's attributes (by their names)."""
    return {
        f["id"]: r.id, f["imageId"]: r.image_id or None, f["imageName"]: r.image_name or None,
        f["areaId"]: r.area_id or None, f["areaName"]: r.area_name or None,
        f["areaShape"]: _json([list(p) for p in r.area_ring]) if r.area_ring else None,
        f["subject"]: ",".join(r.subjects) or None, f["state"]: r.state, f["submittedAt"]: r.submitted_at,
        f["reviewer"]: r.reviewer or None, f["takenAt"]: r.taken_at, f["doneAt"]: r.done_at,
        f["records"]: _json(list(r.record_ids)), f["findings"]: _json(r.findings), f["checkNotes"]: r.check_notes or None,
        f["note"]: r.note or None, f["previous"]: r.previous or None, f["selfReview"]: 1 if r.self_review else 0,
    }


def review_of(a: dict[str, Any], f: dict[str, str]) -> Optional[Review]:
    """A row of the table as a review (None without its id)."""
    def text(role: str) -> str:
        v = a.get(f[role])
        return "" if v is None else str(v).strip()

    def time(role: str) -> Optional[float]:
        v = a.get(f[role])
        return float(v) if is_number(v) else None

    rid = text("id")
    if not rid:
        return None
    ring = _loads(a.get(f["areaShape"]), [])
    return Review(
        id=rid, state=text("state") or WAITING, image_id=text("imageId"), image_name=text("imageName"),
        area_id=text("areaId"), area_name=text("areaName"), area_ring=[tuple(p) for p in ring] if ring else None,
        subjects=_names(a.get(f["subject"])), submitted_at=time("submittedAt"),
        reviewer=text("reviewer"), taken_at=time("takenAt"), done_at=time("doneAt"),
        record_ids=tuple(str(x) for x in _loads(a.get(f["records"]), [])),
        findings=_loads(a.get(f["findings"]), {}), check_notes=text("checkNotes"), note=text("note"), previous=text("previous"), self_review=text("selfReview") in ("1", "1.0", "true", "True"),
    )


def joined_note(*parts: str) -> str:
    return "\n".join(p for p in (x.strip() for x in parts) if p)


__all__ = [
    "WAITING", "REVIEWING", "DONE", "RETURNED", "REVIEW_STATES",
    "OPEN_STATES", "WORKING", "RECORD_STATES", "DEFAULT_REVIEW_FIELDS", "READ_FIELDS", "ReviewConfig",
    "review_table_of", "Review", "new_review", "read_changed", "is_sure", "UnitArea", "unit_areas",
    "virtual_areas", "attributes_of", "review_of", "area_key", "joined_note", "UNSURE_STATES", "REVIEW_FILTERS", "unconfirmed", "taken_by", "looked_over",
]
