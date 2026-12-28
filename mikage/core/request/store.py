"""
The request ledger (撮像依頼台帳) and its history (出力履歴) in Esri feature
services (`requestStores`): one polygon feature per request, one table row
per request handed out (or held back) on a day.
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Optional, Sequence

from ..esri import EDIT_BATCH, ConflictError, EsriClient, EsriError, UnreachableError, deleted_count, quote
from ..offline import OfflineWork, Pending, UploadReport, offline_of, tried_of
from ..shapes import esri_rings
from ..util import is_number, is_record, layer_url, time_of
from .groups import DEFAULT_GROUP_FIELDS
from .model import (
    ACHIEVES, CATEGORIES, KINDS, LOOK_SIDES, ORBIT_DIRS, SHAPE_KINDS, STATUSES, TIMES_OF_DAY, ImagingRequest, clamp_priority,
    clock_minutes, clock_text, day_bounds,
)

#: The attribute names used when the settings do not map a role.
DEFAULT_REQUEST_FIELDS: dict[str, str] = {
    "id": "REQ_ID", "name": "REQ_NAME", "managementNo": "MANAGEMENT_NO", "identificationNo": "IDENTIFICATION_NO",
    "group": "REQUEST_GROUP", "category": "CATEGORY", "achieve": "ACHIEVE",
    "start": "START_AT", "end": "END_AT", "repeat": "REPEAT", "status": "STATUS",
    "priority": "PRIORITY", "boost": "BOOST", "kind": "KIND", "series": "SERIES", "satellites": "SATELLITES",
    "modes": "SENSOR_MODES", "offNadirMin": "OFF_NADIR_MIN", "offNadirMax": "OFF_NADIR_MAX",
    "incidenceMin": "INCIDENCE_MIN", "incidenceMax": "INCIDENCE_MAX", "lookSide": "LOOK_SIDE", "orbitDir": "ORBIT_DIR",
    "resolution": "RESOLUTION_MAX", "timeOfDay": "TIME_OF_DAY", "timeFrom": "TIME_FROM", "timeTo": "TIME_TO",
    "cloudNoGo": "CLOUD_NO_GO", "timesMin": "TIMES_MIN", "timesMax": "TIMES_MAX", "timesGap": "TIMES_GAP", "systems": "SYSTEMS",
    "shapeKind": "SHAPE_KIND", "namedAreaId": "NAMED_AREA_ID", "areaFollow": "AREA_FOLLOW",
    "requester": "REQUESTER", "note": "NOTE", "created": "CREATED_AT", "updated": "UPDATED_AT",
    "approvedBy": "APPROVED_BY", "approvedAt": "APPROVED_AT", "groupId": "TEAM_ID",
}
DEFAULT_HISTORY_FIELDS: dict[str, str] = {
    "runId": "RUN_ID", "runDate": "RUN_DATE", "day": "TARGET_DAY", "targetDate": "TARGET_DATE", "requestId": "REQ_ID",
    "name": "REQ_NAME", "managementNo": "MANAGEMENT_NO", "requester": "REQUESTER", "group": "REQUEST_GROUP", "system": "SYSTEM",
    "satellite": "SATELLITE", "priority": "PRIORITY_OUT", "cloud": "CLOUD", "scenes": "SCENES", "result": "RESULT",
    "reason": "REASON", "file": "OUTPUT_FILE", "captured": "CAPTURED", "imageId": "IMAGE_ID", "boostDone": "BOOST_DONE",
    "adoption": "ADOPTION", "adoptionReason": "ADOPTION_REASON", "plannedAt": "PLANNED_AT", "externalId": "EXTERNAL_ID",
    "adoptionSource": "ADOPTION_SOURCE", "mergedInto": "MERGED_INTO", "shotId": "SHOT_ID", "occurrence": "OCCURRENCE",
    "linkId": "LINK_ID", "part": "PART_NO", "namedAreaId": "NAMED_AREA_ID", "groupId": "TEAM_ID",
}
#: The shot layer's names (TBL_REQUEST_SHOT: one row a row of a file, its polygon the outline of the scenes taken).
DEFAULT_SHOT_FIELDS: dict[str, str] = {
    "shotId": "SHOT_ID", "runId": "RUN_ID", "runDate": "RUN_DATE", "day": "TARGET_DAY", "targetDate": "TARGET_DATE",
    "system": "SYSTEM", "satellite": "SATELLITE", "passTime": "PASS_TIME", "offNadir": "OFF_NADIR", "incidence": "INCIDENCE",
    "orbitDir": "ORBIT_DIR", "lookSide": "LOOK_SIDE", "scenes": "SCENES", "shots": "SHOT_COUNT", "coverage": "COVERAGE",
    "requestId": "REQ_ID", "requestIds": "REQ_IDS", "names": "REQ_NAMES", "count": "REQ_COUNT", "file": "OUTPUT_FILE",
    "sensor": "SENSOR", "mode": "SENSOR_MODE", "captured": "CAPTURED", "imageId": "IMAGE_ID",
    "uncounted": "UNCOUNTED_SCENES", "uncountedReason": "UNCOUNTED_REASON",
    "useStart": "USE_START", "useEnd": "USE_END", "passId": "PASS_ID", "team": "REQUEST_GROUP", "teamId": "TEAM_ID",
}
#: The yearly quotas' names (TBL_IMAGING_QUOTA: one row a sensor, or a mode of it; core/request/quota.py).
DEFAULT_QUOTA_FIELDS: dict[str, str] = {
    "sensor": "SENSOR", "mode": "SENSOR_MODE", "limit": "ANNUAL_LIMIT", "startMonth": "YEAR_START_MONTH",
    "initialUsed": "INITIAL_USED", "countFrom": "COUNT_FROM", "note": "NOTE", "id": "QUOTA_ID",
}
#: The teams' shares of a quota's year (TBL_QUOTA_SHARE: one row a quota × year × team; core/request/quota.py, 2026-12-19).
DEFAULT_QUOTA_SHARE_FIELDS: dict[str, str] = {
    "sensor": "SENSOR", "mode": "SENSOR_MODE", "yearStart": "YEAR_START", "team": "REQUEST_GROUP", "share": "SHARE_SCENES", "note": "NOTE",
    "teamId": "TEAM_ID", "quotaId": "QUOTA_ID",
}
#: The log of the shares set and moved (TBL_QUOTA_SHARE_LOG: one row an action, only added).
DEFAULT_QUOTA_LOG_FIELDS: dict[str, str] = {
    "id": "LOG_ID", "sensor": "SENSOR", "mode": "SENSOR_MODE", "yearStart": "YEAR_START", "action": "ACTION", "fromTeam": "FROM_GROUP",
    "toTeam": "TO_GROUP", "scenes": "SCENES", "shares": "SHARES", "reason": "REASON", "actor": "ACTOR", "at": "ACTED_AT",
    "fromTeamId": "FROM_TEAM_ID", "toTeamId": "TO_TEAM_ID", "quotaId": "QUOTA_ID",
}
#: The changes of the requests' areas made to follow their areas (TBL_REQUEST_AREA_CHANGE, core/request/area_follow.py;
#: the row's shape is the request's area before the change).
DEFAULT_AREA_CHANGE_FIELDS: dict[str, str] = {
    "id": "CHANGE_ID", "areaId": "NAMED_AREA_ID", "requestId": "REQ_ID", "name": "REQ_NAME", "action": "CHANGE_ACTION", "reason": "REASON",
}
#: The log of 申請・承認 (TBL_REQUEST_APPROVAL, core/request/approval.py): one row an action on a request.
DEFAULT_APPROVAL_FIELDS: dict[str, str] = {
    "id": "APPROVAL_ID", "requestId": "REQ_ID", "name": "REQ_NAME", "group": "REQUEST_GROUP", "action": "ACTION",
    "actor": "ACTOR", "at": "ACTED_AT", "note": "NOTE", "changes": "CHANGES", "groupId": "TEAM_ID",
}
#: The history's 採否 (the system's own answer to what was handed out; core/request/adoption.py).
ADOPTION_ROLES = ("adoption", "adoptionReason", "plannedAt", "externalId", "adoptionSource")
#: The RESULT of a row the system planned without being asked (要求外, e.g. its routine tasks; no REQ_ID).
UNREQUESTED = "要求外"
#: ADOPTION_SOURCE of an answer given by hand.
MANUAL = "手入力"
#: ADOPTION_SOURCE of a row found taken (an image of it came in): it was in the system's plan after all
#: (tsudo, 2026-11-09: 「採否がわからないやつもある。入ってきたら、採用されてたんだなとなる」).
IMAGE_ARRIVED = "画像の入着"
#: What a history row says about whether the request was taken.
CAPTURED = ("未判定", "撮像済み", "未撮像")
_FEATURE_LAYER = re.compile(r"/FeatureServer/\d+/?$", re.IGNORECASE)
#: A table only read (the groups): a feature service's or a map service's.
_READ_TABLE = re.compile(r"/(FeatureServer|MapServer)/\d+/?$", re.IGNORECASE)
_NAME = re.compile(r"^[\w.]+$", re.ASCII)


@dataclass
class RequestStoreConfig:
    """One entry of `requestStores`."""
    label: str
    url: str
    #: The history table (None: nothing is kept, and nothing is followed up or raised).
    history: Optional[str] = None
    fields: dict = field(default_factory=lambda: dict(DEFAULT_REQUEST_FIELDS))
    history_fields: dict = field(default_factory=lambda: dict(DEFAULT_HISTORY_FIELDS))
    #: The image catalog (its label) asked whether requests were taken; the first one when absent.
    catalog: Optional[str] = None
    #: Days after its day a request handed out and not found in the catalog is 「未撮像」.
    miss_after_days: float = 3
    authcfg: Optional[str] = None
    #: The 依頼グループ table (core/request/groups.py; None: groups are typed freely).
    groups: Optional[str] = None
    group_fields: dict = field(default_factory=lambda: dict(DEFAULT_GROUP_FIELDS))
    #: The shot layer (撮像の範囲; None: the shots are not kept, the history alone tells what was put together).
    shots: Optional[str] = None
    shot_fields: dict = field(default_factory=lambda: dict(DEFAULT_SHOT_FIELDS))
    #: The yearly quotas table (年間撮像上限, core/request/quota.py; None: no quota is kept).
    quotas: Optional[str] = None
    quota_fields: dict = field(default_factory=lambda: dict(DEFAULT_QUOTA_FIELDS))
    #: The teams' shares of the quotas' years (チームの配分, quota.py; None: no shares, the quotas are the teams' together).
    quota_shares: Optional[str] = None
    quota_share_fields: dict = field(default_factory=lambda: dict(DEFAULT_QUOTA_SHARE_FIELDS))
    #: The log of the shares set and moved (配分の記録; None: not kept).
    quota_log: Optional[str] = None
    quota_log_fields: dict = field(default_factory=lambda: dict(DEFAULT_QUOTA_LOG_FIELDS))
    #: The log of the requests' areas changed to follow their areas (地域の形に合わせる, area_follow.py; None: not kept,
    #: the changes still made but not undone later).
    area_changes: Optional[str] = None
    area_change_fields: dict = field(default_factory=lambda: dict(DEFAULT_AREA_CHANGE_FIELDS))
    #: The log of 申請・承認・差し戻し… (撮像依頼の承認制, approval.py; None: not kept, and no 差し戻し・却下 without a reason kept).
    approvals: Optional[str] = None
    approval_fields: dict = field(default_factory=lambda: dict(DEFAULT_APPROVAL_FIELDS))
    #: Days after the day planned whose passes tell a 期間内1回 request's chances left (chances.py; 0: not looked at).
    look_ahead_days: int = 7
    #: Whether a 定点 request prefers the way its last image was taken (satellite, direction, side, incidence; geometry.py).
    same_geometry: bool = True


def _fields(value: Any, defaults: dict, at: str, problems: list[str]) -> dict:
    mapped = dict(defaults)
    if is_record(value):
        for key in defaults:
            v = value.get(key)
            if isinstance(v, str) and _NAME.match(v):
                mapped[key] = v
            elif key in value:
                problems.append(f"{at}.{key} は属性名で指定")
    return mapped


def request_store_of(value: Any, problems: list[str], index: int) -> Optional[RequestStoreConfig]:
    """The ledger of one `requestStores` entry; None (the reason in `problems`) when it cannot be used."""
    at = f"requestStores[{index}]"
    if not is_record(value):
        problems.append(f"{at} はオブジェクトで指定")
        return None
    url = value.get("url")
    if not isinstance(url, str) or not _FEATURE_LAYER.search(url.split("?", 1)[0]):
        problems.append(f"{at} の url は編集可能 …/FeatureServer/0 のようなレイヤーの URL で指定")
        return None
    history = value.get("history")
    if history is not None and (not isinstance(history, str) or not _FEATURE_LAYER.search(history.split("?", 1)[0])):
        problems.append(f"{at} の history は …/FeatureServer/1 のようなテーブルの URL で指定")
        history = None
    groups = value.get("groups")
    if groups is not None and (not isinstance(groups, str) or not _READ_TABLE.search(groups.split("?", 1)[0])):
        problems.append(f"{at} の groups はチームのテーブルの URL（…/FeatureServer/2 など）で指定")
        groups = None
    shots = value.get("shots")
    if shots is not None and (not isinstance(shots, str) or not _FEATURE_LAYER.search(shots.split("?", 1)[0])):
        problems.append(f"{at} の shots は撮像の範囲のポリゴンレイヤーの URL（…/FeatureServer/22 など）で指定")
        shots = None
    quotas = value.get("quotas")
    if quotas is not None and (not isinstance(quotas, str) or not _READ_TABLE.search(quotas.split("?", 1)[0])):
        problems.append(f"{at} の quotas は年間撮像上限のテーブルの URL（…/FeatureServer/23 など）で指定")
        quotas = None
    if quotas and not shots:
        problems.append(f"{at} の quotas（年間撮像上限）は撮像ごとに数えるので shots（撮像の範囲）も指定")
    shares = value.get("quotaShares")
    if shares is not None and (not isinstance(shares, str) or not _FEATURE_LAYER.search(shares.split("?", 1)[0])):
        problems.append(f"{at} の quotaShares はチームの配分のテーブルの URL（…/FeatureServer/58 など）で指定")
        shares = None
    if shares and not quotas:
        problems.append(f"{at} の quotaShares（チームの配分）は quotas（年間撮像上限）も指定")
    share_log = value.get("quotaShareLog")
    if share_log is not None and (not isinstance(share_log, str) or not _FEATURE_LAYER.search(share_log.split("?", 1)[0])):
        problems.append(f"{at} の quotaShareLog は配分の記録のテーブルの URL（…/FeatureServer/59 など）で指定")
        share_log = None
    changes = value.get("areaChanges")
    if changes is not None and (not isinstance(changes, str) or not _FEATURE_LAYER.search(changes.split("?", 1)[0])):
        problems.append(f"{at} の areaChanges は依頼の範囲の変更記録のポリゴンレイヤーの URL（…/FeatureServer/34 など）で指定")
        changes = None
    approvals = value.get("approvals")
    if approvals is not None and (not isinstance(approvals, str) or not _FEATURE_LAYER.search(approvals.split("?", 1)[0])):
        problems.append(f"{at} の approvals は承認の記録のテーブルの URL（…/FeatureServer/52 など）で指定")
        approvals = None
    label, catalog = value.get("label"), value.get("catalog")
    miss = value.get("missAfterDays")
    from .chances import MOST_DAYS, look_ahead_days

    ahead = value.get("lookAheadDays")
    if ahead is not None and (isinstance(ahead, bool) or not is_number(ahead) or not 0 <= ahead <= MOST_DAYS):
        problems.append(f"{at} の lookAheadDays は 0〜{MOST_DAYS} の日数で指定（既定 7）")
    same = value.get("sameGeometry")
    if same is not None and not isinstance(same, bool):
        problems.append(f"{at} の sameGeometry は true か false で指定（既定 true）")
    return RequestStoreConfig(
        label=label if isinstance(label, str) and label else f"撮像依頼 {index + 1}",
        url=layer_url(url),
        history=layer_url(history) if history else None,
        fields=_fields(value.get("fields"), DEFAULT_REQUEST_FIELDS, f"{at}.fields", problems),
        history_fields=_fields(value.get("historyFields"), DEFAULT_HISTORY_FIELDS, f"{at}.historyFields", problems),
        catalog=catalog if isinstance(catalog, str) and catalog else None,
        miss_after_days=float(miss) if is_number(miss) and miss > 0 else 3,
        groups=layer_url(groups) if groups else None,
        group_fields=_fields(value.get("groupFields"), DEFAULT_GROUP_FIELDS, f"{at}.groupFields", problems),
        shots=layer_url(shots) if shots else None,
        shot_fields=_fields(value.get("shotFields"), DEFAULT_SHOT_FIELDS, f"{at}.shotFields", problems),
        quotas=layer_url(quotas) if quotas else None,
        quota_fields=_fields(value.get("quotaFields"), DEFAULT_QUOTA_FIELDS, f"{at}.quotaFields", problems),
        quota_shares=layer_url(shares) if shares else None,
        quota_share_fields=_fields(value.get("quotaShareFields"), DEFAULT_QUOTA_SHARE_FIELDS, f"{at}.quotaShareFields", problems),
        quota_log=layer_url(share_log) if share_log else None,
        quota_log_fields=_fields(value.get("quotaShareLogFields"), DEFAULT_QUOTA_LOG_FIELDS, f"{at}.quotaShareLogFields", problems),
        area_changes=layer_url(changes) if changes else None,
        area_change_fields=_fields(value.get("areaChangeFields"), DEFAULT_AREA_CHANGE_FIELDS, f"{at}.areaChangeFields", problems),
        approvals=layer_url(approvals) if approvals else None,
        approval_fields=_fields(value.get("approvalFields"), DEFAULT_APPROVAL_FIELDS, f"{at}.approvalFields", problems),
        look_ahead_days=look_ahead_days(ahead),
        same_geometry=same if isinstance(same, bool) else True,
    )


def new_request_id() -> str:
    return str(uuid.uuid4()).upper()


# --- Attributes ------------------------------------------------------------------------------

def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _code(v: Any) -> str:
    """A number kept as text (管理番号・識別番号): a whole number from a numeric field without its 「.0」."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return _text(v)


def _number(v: Any) -> Optional[float]:
    if is_number(v):
        return float(v)
    if isinstance(v, str) and v.strip():
        try:
            n = float(v)
        except ValueError:
            return None
        return n if math.isfinite(n) else None
    return None


def day_start_ms(day: str) -> Optional[float]:
    """The first moment (ms) of a JST day `2026-11-10`; None when not a day."""
    try:
        return day_bounds(date.fromisoformat(day[:10]))[0]
    except (TypeError, ValueError):
        return None


def _choice(v: Any, choices: Sequence[str], fallback: str) -> str:
    t = _text(v)
    return t if t in choices else fallback


def _list(v: Any) -> list:
    return [s.strip() for s in re.split(r"[,、]", _text(v)) if s.strip()]


def attributes_of(req: ImagingRequest, f: dict) -> dict[str, Any]:
    """A request's attributes by the layer's names."""
    def join(items):
        return ",".join(items) or None

    return {
        f["id"]: req.id, f["name"]: req.name[:250], f["managementNo"]: req.management_no[:250] or None,
        f["identificationNo"]: req.identification_no[:250] or None, f["group"]: req.group[:250] or None,
        f["category"]: req.category, f["achieve"]: req.achieve,
        f["start"]: req.start if math.isfinite(req.start) else None, f["end"]: req.end if math.isfinite(req.end) else None,
        f["repeat"]: req.repeat, f["status"]: req.status, f["priority"]: clamp_priority(req.priority), f["boost"]: int(req.boost),
        f["kind"]: req.kind, f["series"]: join(req.series), f["satellites"]: join(req.satellites), f["modes"]: join(req.modes),
        f["offNadirMin"]: req.off_nadir_min, f["offNadirMax"]: req.off_nadir_max,
        f["incidenceMin"]: req.incidence_min, f["incidenceMax"]: req.incidence_max,
        f["lookSide"]: req.look_side, f["orbitDir"]: req.orbit_dir, f["resolution"]: req.resolution,
        f["timeOfDay"]: req.time_of_day, f["timeFrom"]: clock_text(req.window[0]) if req.window else None,
        f["timeTo"]: clock_text(req.window[1]) if req.window else None, f["cloudNoGo"]: req.cloud_no_go,
        f["timesMin"]: req.times_min if req.times_min and req.times_min > 1 else None, f["timesMax"]: req.times_max,
        f["timesGap"]: req.times_gap, f["systems"]: join(req.systems),
        f["shapeKind"]: req.shape_kind, f["namedAreaId"]: req.named_area_id[:255] or None,
        f["areaFollow"]: 1 if req.area_follow and req.named_area_id else 0,
        f["requester"]: req.requester[:250], f["note"]: req.note[:1000],
        f["created"]: req.created, f["updated"]: req.updated,
        f["approvedBy"]: req.approved_by[:255] or None, f["approvedAt"]: req.approved_at,
    }


def _times(v: Any) -> Optional[int]:
    """A count of shots a day (1 or more); None when not given or not a count."""
    n = _number(v)
    return int(n) if n is not None and n >= 1 else None


def _hours(v: Any) -> Optional[float]:
    n = _number(v)
    return float(n) if n is not None and n >= 0 else None


def request_of(a: dict, geometry: Any, f: dict, oid: str) -> Optional[ImagingRequest]:
    """The request of a feature; None without an id."""
    rid = _text(a.get(f["id"]))
    if not rid:
        return None
    rings = geometry.get("rings") if isinstance(geometry, dict) else None
    p = _number(a.get(f["priority"]))
    boost = _number(a.get(f["boost"]))
    return ImagingRequest(
        id=rid, name=_text(a.get(f["name"])) or rid,
        management_no=_code(a.get(f["managementNo"])), identification_no=_code(a.get(f["identificationNo"])),
        group=_text(a.get(f["group"])),
        category=_choice(a.get(f["category"]), CATEGORIES, "臨時"),
        achieve=_choice(a.get(f["achieve"]), ACHIEVES, "期間内1回"),
        start=time_of(a.get(f["start"])), end=time_of(a.get(f["end"])),
        repeat=_text(a.get(f["repeat"])) or "毎日",
        status=_choice(a.get(f["status"]), STATUSES, "有効"),
        priority=clamp_priority(p if p is not None else 500), boost=max(0, int(boost or 0)),
        kind=_choice(a.get(f["kind"]), KINDS, "任意"),
        series=_list(a.get(f["series"])), satellites=_list(a.get(f["satellites"])), modes=_list(a.get(f["modes"])),
        off_nadir_min=_number(a.get(f["offNadirMin"])), off_nadir_max=_number(a.get(f["offNadirMax"])),
        incidence_min=_number(a.get(f["incidenceMin"])), incidence_max=_number(a.get(f["incidenceMax"])),
        look_side=_choice(a.get(f["lookSide"]), LOOK_SIDES, "任意"),
        orbit_dir=_choice(a.get(f["orbitDir"]), ORBIT_DIRS, "任意"),
        resolution=_number(a.get(f["resolution"])),
        time_of_day=_choice(a.get(f["timeOfDay"]), TIMES_OF_DAY, "任意"),
        time_from=clock_text(clock_minutes(a.get(f["timeFrom"]))), time_to=clock_text(clock_minutes(a.get(f["timeTo"]))),
        cloud_no_go=_number(a.get(f["cloudNoGo"])), systems=_list(a.get(f["systems"])),
        times_min=_times(a.get(f["timesMin"])) or 1, times_max=_times(a.get(f["timesMax"])),
        times_gap=_hours(a.get(f["timesGap"])),
        shape_kind=_choice(a.get(f["shapeKind"]), SHAPE_KINDS, "範囲"),
        named_area_id=_text(a.get(f["namedAreaId"])), area_follow=bool(_number(a.get(f["areaFollow"]))) and bool(_text(a.get(f["namedAreaId"]))),
        requester=_text(a.get(f["requester"])), note=_text(a.get(f["note"])),
        created=_number(a.get(f["created"])), updated=_number(a.get(f["updated"])),
        approved_by=_text(a.get(f["approvedBy"])), approved_at=_number(a.get(f["approvedAt"])),
        rings=[[list(p[:2]) for p in r] for r in rings] if isinstance(rings, list) else [],
        object_id=int(a[oid]) if is_number(a.get(oid)) else None,
    )


# --- The ledger ------------------------------------------------------------------------------

def _layer(client: EsriClient, url: str, token: Optional[str], label: str, needed: Sequence[str]) -> tuple[set, str]:
    info = client.layer_with(url, token, needed)
    names = set(info.field_types)
    missing = [n for n in needed if n not in names]
    if missing:
        raise EsriError(f"{label}に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return names, info.object_id_field


def _only(attributes: dict, names: set) -> dict:
    return {k: v for k, v in attributes.items() if k in names}


def load_requests(client: EsriClient, store: RequestStoreConfig, token: Optional[str],
                  cancelled: Optional[Callable[[], bool]] = None, where: str = "1=1") -> list[ImagingRequest]:
    """
    Every request of the ledger, by name; only those matching `where` (by
    the layer's names; then without the requests waiting to be sent).
    """
    f = store.fields
    _, oid = _layer(client, store.url, token, store.label, (f["id"],))
    rows = client.query_all(store.url, where or "1=1", token, limit=50000, cancelled=cancelled)
    out = [r for r in (request_of(row.get("attributes") or {}, row.get("geometry"), f, oid) for row in rows) if r]
    work = offline_of(client)
    if work is not None and (where or "1=1") == "1=1":
        out = _with_waiting(work, store, out)
    return sorted(out, key=lambda r: (r.name, r.id))


# --- While the ledger cannot be reached (core/offline.py) --------------------------------------

KIND = "request"
_REQUEST_FIELDS = set(ImagingRequest.__dataclass_fields__)


def waiting_request(p: Pending) -> Optional[ImagingRequest]:
    value = p.data.get("request") or {}
    try:
        req = ImagingRequest(**{k: v for k, v in value.items() if k in _REQUEST_FIELDS and k != "pending_update"})
    except TypeError:
        return None
    req.start = math.nan if req.start is None else req.start
    req.end = math.nan if req.end is None else req.end
    return req


def waiting_ids(client: EsriClient, store: RequestStoreConfig) -> set[str]:
    """The requests of this ledger changed while it could not be reached, waiting to be sent."""
    work = offline_of(client)
    return work.ids(KIND, store.label) if work is not None else set()


def _with_waiting(work: OfflineWork, store: RequestStoreConfig, requests: list[ImagingRequest]) -> list[ImagingRequest]:
    out = {r.id: r for r in requests}
    for p in work.pending(KIND, store.label):
        if p.op == "remove":
            out.pop(p.item_id, None)
            continue
        req = waiting_request(p)
        if req is not None:
            out[req.id] = req
    return list(out.values())


def _keep_request(work: OfflineWork, store: RequestStoreConfig, req: ImagingRequest, now: float) -> ImagingRequest:
    """Keeps a request saved while the ledger cannot be reached; it is sent when it answers again."""
    if req.created is None:
        req.created = now
    # What it was on the server before (its 更新日時): the first change made offline keeps it (OfflineWork.keep).
    base = req.updated if req.object_id is not None else None
    req.updated = now
    data = {k: getattr(req, k) for k in _REQUEST_FIELDS if k != "pending_update"}
    kept = {"request": data}
    before = work.item(KIND, store.label, req.id)
    if before is not None and before.data.get("records"):
        kept["records"] = before.data["records"]
    if req.pending_update is not None:
        # The save that found the ledger down timed out: it may be there (not someone else's change when sent).
        kept["tried"] = [req.pending_update]
    work.keep(KIND, store.label, req.id, "save", kept, base, req.object_id is not None, req.name)
    req.pending_update = None
    return req


def _let_go(client: EsriClient, work: OfflineWork, store: RequestStoreConfig, token: Optional[str],
            saved: Sequence[ImagingRequest]) -> str:
    """
    What waited for requests now on the ledger is let go, the 承認の記録 that
    waited with them logged first (approval.add_records: a 差し戻し without
    its reason tells its 申請者 nothing). When the log cannot be written,
    those requests stay waiting as saved, to be sent again with it; why ("" when all went).
    """
    waiting = {r.id: (r, p.data["records"]) for r in saved
               if (p := work.item(KIND, store.label, r.id)) is not None and p.data.get("records")}
    problem = ""
    if waiting:
        from .approval import send_records

        try:
            send_records(client, store, token, [x for _r, records in waiting.values() for x in records])
            waiting = {}
        except EsriError as error:
            problem = str(error)
    for req, records in waiting.values():
        data = {k: getattr(req, k) for k in _REQUEST_FIELDS if k != "pending_update"}
        kept = work.keep(KIND, store.label, req.id, "save", {"request": data, "records": records, "tried": [req.updated]}, title=req.name)
        work.note(kept, problem)
    work.drop(KIND, store.label, [r.id for r in saved if r.id not in waiting])
    return problem


def upload_requests(client: EsriClient, store: RequestStoreConfig, token: Optional[str], report: UploadReport,
                    now: float, only: Optional[set] = None) -> None:
    """
    Sends the requests of this ledger kept while it could not be reached (all,
    or those in `only`: (kind, store, item id)); the saves together, as
    `save_requests` sends them. One someone else changed (or deleted)
    meanwhile is not saved over: it stays waiting, with why (to be thrown
    away, or changed again after a read).
    """
    work = offline_of(client)
    if work is None:
        return
    saves: list = []
    for p in work.pending(KIND, store.label):
        if only is not None and (p.kind, p.store, p.item_id) not in only:
            continue
        req = waiting_request(p)
        if req is None:
            work.drop(KIND, store.label, [p.item_id])
            continue
        if p.op != "remove":
            # Checked against what it was before the change made offline (#74).
            req.updated = p.base if p.known else None
            req.pending_update = None
            saves.append((p, req))
            continue
        try:
            _send_removal(client, store, token, req, p)
        except UnreachableError as error:
            report.kept.append(f"撮像依頼（{store.label}）: {error}")
            return
        except EsriError as error:
            work.note(p, str(error))
            report.kept.append(f"撮像依頼「{req.name}」: {error}")
            continue
        work.drop(KIND, store.label, [p.item_id])
        report.add(KIND)
    if not saves:
        return
    waiting = {req.id: p for p, req in saves}
    sent = _send_requests(client, store, token, [req for _p, req in saves], now, {req.id: tried_of(p) for p, req in saves},
                          lambda: work.down(store.url), lambda: False, lambda _p: None)
    if sent.saved:
        problem = _let_go(client, work, store, token, sent.saved)
        report.add(KIND, len(sent.saved))
        if problem:
            report.kept.append(f"撮像依頼（{store.label}）の承認の記録: {problem}")
    for req, error in sent.failed:
        work.add_tried(KIND, store.label, req.id, [req.pending_update])
        work.note(waiting[req.id], str(error))
        report.kept.append(f"撮像依頼「{req.name}」: {error}")
    if sent.left:
        for req in sent.left:
            work.add_tried(KIND, store.label, req.id, [req.pending_update])
        report.kept.append(f"撮像依頼（{store.label}）: {sent.stop}")


def _send_removal(client: EsriClient, store: RequestStoreConfig, token: Optional[str], req: ImagingRequest, p: Pending) -> None:
    f = store.fields
    names, oid = _layer(client, store.url, token, store.label, (f["id"],))
    found = client.find(store.url, f["id"], [req.id], token).get(req.id)
    if found is None:
        return  # already gone
    stamp = _number(found.get(f["updated"])) if f["updated"] in names else None
    if p.base is not None and stamp is not None and not _same_stamp(stamp, p.base):
        raise ConflictError(f"「{req.name}」はオフライン中にほかの人が先に変更。削除は中止")
    _online_delete(client, store, token, req)


#: How far apart two 更新日時 may be and still be the same save (services that keep whole seconds).
STAMP_SLACK_MS = 1000


def _same_stamp(a: Optional[float], b: Optional[float]) -> bool:
    return a is not None and b is not None and abs(a - b) <= STAMP_SLACK_MS


def save_request(client: EsriClient, store: RequestStoreConfig, token: Optional[str], req: ImagingRequest, now: float) -> ImagingRequest:
    """
    Saves a request (`_save_online`); while the ledger cannot be reached it is
    kept to be sent once it answers (core/offline.py), and returned as saved.
    """
    work = offline_of(client)
    if work is not None and work.down(store.url):
        return _keep_request(work, store, req, now)
    waiting = work.item(KIND, store.label, req.id) if work is not None else None
    tried: list[float] = []
    if waiting is not None:
        # Changed offline and not sent yet (the ledger answers again): checked against the ledger as it was
        # before that change (#74), as sending it would be; what waited is then superseded by this save.
        req.updated = waiting.base if waiting.known else None
        req.pending_update = None
        tried = tried_of(waiting)
    try:
        saved = _save_online(client, store, token, req, now, tried)
    except EsriError:
        # Cut off on the way (its reads may then have come from the cache): kept to send later.
        if work is None or not work.down(store.url):
            raise
        return _keep_request(work, store, req, now)
    if waiting is not None:
        _let_go(client, work, store, token, [saved])
    return saved


def _clock_names_missing(store: RequestStoreConfig, names: set) -> list[str]:
    """The ledger's names of a request by the clock (時間帯 「時刻」: from, to) that its layer lacks."""
    f = store.fields
    return [f[k] for k in ("timeFrom", "timeTo") if f[k] not in names]


def clock_missing(client: EsriClient, store: RequestStoreConfig, token: Optional[str]) -> list[str]:
    """
    The names of the 時刻 that the ledger lacks ([] with both): the form
    does not offer 「時刻」 then (it could not be saved, _clock_missing).
    """
    names, _oid = _layer(client, store.url, token, store.label, (store.fields["id"],))
    return _clock_names_missing(store, names)


def _clock_missing(store: RequestStoreConfig, req: ImagingRequest, names: set) -> Optional[EsriError]:
    """
    A request by the clock (時間帯 「時刻」) for a ledger without its two
    attributes: not saved, rather than kept as any time (the 時刻 lost).
    """
    missing = _clock_names_missing(store, names)
    if req.window is None or not missing:
        return None
    return EsriError(f"{store.label}に時間帯の時刻の項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")


def _save_online(client: EsriClient, store: RequestStoreConfig, token: Optional[str], req: ImagingRequest, now: float,
                 tried: Sequence[float] = ()) -> ImagingRequest:
    """
    Adds a new request (no object id) or changes one; the request as saved
    (its object id set). The ledger is asked first: a request whose id is
    already there (an earlier save whose answer was lost, #73) is changed,
    not added again; one that someone else saved (or deleted) since it was
    read is not overwritten (ConflictError, #74). `tried`: the 更新日時 of
    earlier saves of it whose answer was lost while offline (not a conflict).
    """
    f = store.fields
    names, oid = _layer(client, store.url, token, store.label, (f["id"],))
    found = client.find(store.url, f["id"], [req.id], token).get(req.id)
    tracked = f["updated"] in names
    if found is not None:
        server_oid = int(found[oid]) if is_number(found.get(oid)) else None
        server_stamp = _number(found.get(f["updated"])) if tracked else None
        if req.object_id is None:
            # Already there: an earlier save went through (or the same id came in again from a layer).
            req.object_id = server_oid
            if req.pending_update is None and req.updated is None:
                req.updated = server_stamp
        elif server_oid is not None and server_oid != req.object_id:
            req.object_id = server_oid
        if tracked and req.updated is not None and server_stamp is not None and not _same_stamp(server_stamp, req.updated):
            if not any(_same_stamp(server_stamp, s) for s in (req.pending_update, *tried)):
                raise ConflictError(f"「{req.name}」はほかの人が先に変更。「最新を取得」を押してから変更")
            # An earlier save of ours whose answer was lost went through: the ledger is as it left it (a save failing
            # now goes back to that, not to what was read before it: taken for someone else's change next time).
            req.updated = server_stamp
    elif req.object_id is not None:
        raise ConflictError(f"「{req.name}」はほかの人が削除済み。「最新を取得」を押して確認", code="E302")
    missing = _clock_missing(store, req, names)
    if missing is not None:
        raise missing
    baseline = req.updated
    if req.created is None:
        req.created = now
    req.updated = now
    feature = {"attributes": _only(attributes_of(req, f), names),
               "geometry": {"rings": esri_rings(req.rings), "spatialReference": {"wkid": 4326}}}
    try:
        if req.object_id is None:
            result = client.apply_edits(store.url, adds=[feature], token=token, key=f["id"])
            r = (result.add_results or [{}])[0]
            if not r.get("success"):
                raise EsriError(code="E305", detail=(r.get("error") or {}).get("description") or "")
            req.object_id = int(r.get("objectId"))
        else:
            feature["attributes"][oid] = req.object_id
            result = client.apply_edits(store.url, updates=[feature], token=token)
            r = (result.update_results or [{}])[0]
            if not r.get("success"):
                raise EsriError(code="E305", detail=(r.get("error") or {}).get("description") or "")
    except EsriError:
        # Kept as read: saving again checks the ledger, which may or may not hold this attempt.
        req.updated, req.pending_update = baseline, now
        raise
    req.pending_update = None
    return req


# --- Several requests at once (一括編集, 取り込み, 送信待ち) ------------------------------------------

@dataclass
class SavedRequests:
    """What became of saving several requests (`save_requests`)."""
    #: As saved (their object ids set); those kept to send later while the ledger cannot be reached among them.
    saved: list = field(default_factory=list)
    #: (request, error) of those not saved: a ConflictError when someone else changed (or deleted) it first.
    failed: list = field(default_factory=list)
    #: Stopped by `canceled` (the rest neither saved nor failed).
    canceled: bool = False

    @property
    def conflicts(self) -> int:
        return sum(1 for _r, error in self.failed if isinstance(error, ConflictError))


@dataclass
class _Sent:
    saved: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    #: Not sent: the ledger could not be reached on the way (`stop`), or `canceled`.
    left: list = field(default_factory=list)
    stop: Optional[EsriError] = None
    canceled: bool = False


def _chunks(reqs: Sequence[ImagingRequest], size: int):
    """`size` at a time in order; a request whose id is already in the chunk starts the next (saved after the first)."""
    chunk: list = []
    ids: set = set()
    for r in reqs:
        if len(chunk) >= size or r.id in ids:
            yield chunk
            chunk, ids = [], set()
        chunk.append(r)
        ids.add(r.id)
    if chunk:
        yield chunk


def _send_requests(client: EsriClient, store: RequestStoreConfig, token: Optional[str], reqs: Sequence[ImagingRequest],
                   now: float, tried: dict, down: Callable[[], bool], canceled: Callable[[], bool],
                   progress: Callable[[float], None]) -> _Sent:
    """
    `_save_online` for several requests, EDIT_BATCH to a round: the ledger
    asked once for all of a round's ids, then one applyEdits for them. Each
    request is still checked on its own (an id already there is changed, not
    added again, #73; one someone else changed or deleted since it was read
    is not overwritten, #74) and goes through or not on its own
    (rollbackOnFailure=false). A round that cannot be sent fails alone; one
    cut off from the ledger (`down`, or no answer) leaves it and the rest
    unsent (`left`).
    """
    sent = _Sent()
    reqs = list(reqs)
    f = store.fields
    try:
        names, oid = _layer(client, store.url, token, store.label, (f["id"],))
    except EsriError as error:
        sent.left, sent.stop = reqs, error
        return sent
    tracked = f["updated"] in names
    out_fields = ",".join(dict.fromkeys(n for n in (f["id"], oid, f["updated"] if tracked else "") if n))
    chunks = list(_chunks(reqs, EDIT_BATCH))
    done = 0
    for k, chunk in enumerate(chunks):
        rest = [r for c in chunks[k + 1:] for r in c]
        if canceled():
            sent.left, sent.canceled = chunk + rest, True
            break
        if down():
            sent.left, sent.stop = chunk + rest, UnreachableError(f"{store.label} に接続不可")
            break
        try:
            found = client.find(store.url, f["id"], [r.id for r in chunk], token, out_fields=out_fields)
        except EsriError as error:
            if isinstance(error, UnreachableError) or down():
                sent.left, sent.stop = chunk + rest, error
                break
            sent.failed += [(r, error) for r in chunk]
            done += len(chunk)
            progress(100 * done / len(reqs))
            continue
        if down():
            # Read from the cache: kept to send later (as save_request keeps one).
            sent.left, sent.stop = chunk + rest, UnreachableError(f"{store.label} に接続不可")
            break
        ready: list = []
        for req in chunk:
            a = found.get(req.id)
            if a is not None:
                server_oid = int(a[oid]) if is_number(a.get(oid)) else None
                server_stamp = _number(a.get(f["updated"])) if tracked else None
                if req.object_id is None:
                    req.object_id = server_oid
                    if req.pending_update is None and req.updated is None:
                        req.updated = server_stamp
                elif server_oid is not None and server_oid != req.object_id:
                    req.object_id = server_oid
                if tracked and req.updated is not None and server_stamp is not None and not _same_stamp(server_stamp, req.updated):
                    if not any(_same_stamp(server_stamp, s) for s in (req.pending_update, *tried.get(req.id, ()))):
                        sent.failed.append((req, ConflictError(f"「{req.name}」はほかの人が先に変更。保存は中止（「最新を取得」を押してから変更）")))
                        continue
                    req.updated = server_stamp  # (an earlier save of ours went through: as save_request does)
            elif req.object_id is not None:
                sent.failed.append((req, ConflictError(f"「{req.name}」はほかの人が削除済み（「最新を取得」で確認）")))
                continue
            missing = _clock_missing(store, req, names)
            if missing is not None:
                sent.failed.append((req, missing))
                continue
            baseline = req.updated
            if req.created is None:
                req.created = now
            req.updated = now
            feature = {"attributes": _only(attributes_of(req, f), names),
                       "geometry": {"rings": esri_rings(req.rings), "spatialReference": {"wkid": 4326}}}
            if req.object_id is not None:
                feature["attributes"][oid] = req.object_id
            ready.append((req, feature, baseline))
        adds = [x for x in ready if x[0].object_id is None]
        updates = [x for x in ready if x[0].object_id is not None]

        def unsure(items) -> None:
            # Kept as read: saving again checks the ledger, which may or may not hold this attempt.
            for req, _feature, baseline in items:
                req.updated, req.pending_update = baseline, now

        if ready:
            try:
                result = client.apply_edits(store.url, adds=[x[1] for x in adds], updates=[x[1] for x in updates], token=token,
                                            key=f["id"])
            except EsriError as error:
                unsure(ready)
                if isinstance(error, UnreachableError) or down():
                    sent.left, sent.stop = [x[0] for x in ready] + rest, error
                    break
                sent.failed += [(x[0], error) for x in ready]
                done += len(chunk)
                progress(100 * done / len(reqs))
                continue
            for items, results in ((adds, result.add_results), (updates, result.update_results)):
                for i, item in enumerate(items):
                    req = item[0]
                    r = results[i] if i < len(results) else {}
                    if r.get("success") and (req.object_id is not None or is_number(r.get("objectId"))):
                        if req.object_id is None:
                            req.object_id = int(r["objectId"])
                        req.pending_update = None
                        sent.saved.append(req)
                    else:
                        unsure([item])
                        sent.failed.append((req, EsriError(code="E305", detail=(r.get("error") or {}).get("description") or ("" if r else "保存の結果なし"))))
        done += len(chunk)
        progress(100 * done / len(reqs))
    return sent


def save_requests(client: EsriClient, store: RequestStoreConfig, token: Optional[str], reqs: Sequence[ImagingRequest], now: float,
                  canceled: Callable[[], bool] = lambda: False, progress: Callable[[float], None] = lambda _p: None) -> SavedRequests:
    """
    Saves several requests as `save_request` saves each, in a few requests
    to the ledger (EDIT_BATCH to an applyEdits, not three requests each):
    the same checks per request, each saved or failed on its own (with
    why). While the ledger cannot be reached (from the start, or cut off on
    the way) the rest are kept to send once it answers (core/offline.py).
    """
    out = SavedRequests()
    reqs = list(reqs)
    if not reqs:
        return out
    work = offline_of(client)

    def down() -> bool:
        return work is not None and work.down(store.url)

    if down():
        out.saved = [_keep_request(work, store, r, now) for r in reqs]
        return out
    waiting: set = set()
    tried: dict = {}
    if work is not None:
        for r in reqs:
            w = work.item(KIND, store.label, r.id)
            if w is not None:
                # Changed offline and not sent yet: checked against the ledger as it was before that change (#74).
                r.updated = w.base if w.known else None
                r.pending_update = None
                tried[r.id] = tried_of(w)
                waiting.add(r.id)
    sent = _send_requests(client, store, token, reqs, now, tried, down, canceled, progress)
    out.saved, out.failed, out.canceled = sent.saved, sent.failed, sent.canceled
    if sent.left and not sent.canceled:
        if down():
            out.saved += [_keep_request(work, store, r, now) for r in sent.left]
        else:
            out.failed += [(r, sent.stop) for r in sent.left]
    gone = [r for r in sent.saved if r.id in waiting]
    if gone:
        _let_go(client, work, store, token, gone)
    return out


class Saved(int):
    """
    How many edits were saved (an int, as before), with why the others were
    not (`problems`) and the object ids saved (`ok`, for updates).
    """
    problems: list
    ok: set

    def __new__(cls, done: int = 0, problems: Optional[list] = None, ok: Optional[set] = None):
        value = super().__new__(cls, done)
        value.problems = list(problems or [])
        value.ok = set(ok or ())
        return value

    @property
    def failed(self) -> bool:
        return bool(self.problems)


def _batches(send: Callable[[list], Any], items: Sequence, results: Callable[[Any], list], label: str) -> Saved:
    """
    Sends `items` 200 at a time; a batch that cannot be sent stops the rest
    (the rows not sent are told in `problems`, not lost silently).
    """
    done, problems, ok = 0, [], set()
    for i in range(0, len(items), 200):
        batch = list(items[i:i + 200])
        try:
            answer = send(batch)
        except EsriError as error:
            problems.append(f"{label} {len(items) - i} 件の保存に失敗: {error}")
            break
        got = results(answer)
        for r in got:
            if r.get("success"):
                done += 1
                if is_number(r.get("objectId")):
                    ok.add(int(r["objectId"]))
            else:
                problems.append(f"{label}: {(r.get('error') or {}).get('description') or '保存失敗'}")
        if len(got) < len(batch):
            problems.append(f"{label} {len(batch) - len(got)} 件の結果なし")
    return Saved(done, problems, ok)


def update_requests(client: EsriClient, store: RequestStoreConfig, token: Optional[str], changes: Sequence[tuple[int, dict]],
                    now: Optional[float] = None) -> Saved:
    """Changes some attributes (by role) of requests (object id, {role: value}); how many were changed (and why not)."""
    if not changes:
        return Saved()
    names, oid = _layer(client, store.url, token, store.label, (store.fields["id"],))
    f = store.fields
    updates = []
    for object_id, values in changes:
        attributes = {oid: object_id, **{f[k]: v for k, v in values.items()}}
        if now is not None:
            attributes[f["updated"]] = now
        updates.append({"attributes": _only(attributes, names | {oid})})
    return _batches(lambda batch: client.apply_edits(store.url, updates=batch, token=token), updates,
                    lambda r: r.update_results, "台帳の更新")


def delete_request(client: EsriClient, store: RequestStoreConfig, token: Optional[str], req: ImagingRequest) -> int:
    """
    Deletes a request from the ledger; how many features went (EsriError when
    the server kept any, #81). While the ledger cannot be reached the deletion
    waits to be sent (a request made offline and never sent is just
    forgotten: not one whose save went without an answer, which may be on
    the server). What waited for it is let go once the deletion went
    through (kept, it still says what the request was before).
    """
    work = offline_of(client)

    def never_sent(before) -> bool:
        if before is None:
            return req.object_id is None and req.pending_update is None
        return not before.known and not tried_of(before)

    def keep() -> int:
        if never_sent(work.item(KIND, store.label, req.id)):
            work.drop(KIND, store.label, [req.id])
            return 1
        data = {k: getattr(req, k) for k in _REQUEST_FIELDS if k != "pending_update"}
        work.keep(KIND, store.label, req.id, "remove", {"request": data}, req.updated, True, req.name)
        return 1

    before = None
    if work is not None:
        before = work.item(KIND, store.label, req.id)
        if before is not None and never_sent(before):
            work.drop(KIND, store.label, [req.id])
            return 1
        if work.down(store.url):
            return keep()
    try:
        count = _online_delete(client, store, token, req)
    except EsriError:
        if work is None or not work.down(store.url):
            raise
        return keep()
    if before is not None:
        work.drop(KIND, store.label, [req.id])
    return count


def _online_delete(client: EsriClient, store: RequestStoreConfig, token: Optional[str], req: ImagingRequest) -> int:
    value = client.ask(f"{store.url}/deleteFeatures", {"where": f"{store.fields['id']} = {quote(req.id)}"}, token)
    return deleted_count(value, "依頼の削除")


# --- History ---------------------------------------------------------------------------------

@dataclass
class HistoryRow:
    """One request handed out (or held back) on a day."""
    run_id: str
    run_date: float
    #: The JST day, `2026-11-08`.
    day: str
    request_id: str
    system: str = ""
    satellite: str = ""
    priority: str = ""
    cloud: Optional[float] = None
    scenes: Optional[int] = None
    result: str = "採用"
    reason: str = ""
    file: str = ""
    captured: str = "未判定"
    image_id: str = ""
    boost_done: int = 0
    object_id: Optional[int] = None
    #: The request's 名称・管理番号・依頼者・依頼グループ when written (so a dashboard lists and filters them without
    #: joining the ledger).
    name: str = ""
    management_no: str = ""
    requester: str = ""
    group: str = ""
    #: The system's answer (採否): 不明 / 採用 / 不採用 for one handed out ("" for one held back); 採用 for 要求外.
    adoption: str = ""
    adoption_reason: str = ""
    #: When the system plans to take it (ms), as its answer says.
    planned_at: Optional[float] = None
    #: The system's own id of it, and where the answer came from (the result file's name, or 手入力).
    external_id: str = ""
    adoption_source: str = ""
    #: The area (longitude / latitude rings), kept when the table has polygons (the request's, or the file's for 要求外).
    rings: list = field(default_factory=list)
    #: The request whose row in the file carried this one, put into its shot (まとめ); "" for its own row.
    merged_into: str = ""
    #: The shot it is taken in (the shot layer's SHOT_ID; "" when fitted without the orbits).
    shot_id: str = ""
    #: Which of the request's shots of the day (1 …), for a request taken several times a day (1 日の回数).
    occurrence: int = 1
    #: The 外部連携ID its system's file names it by (`linkId`, core/request/link_id.py); "" for one not handed out.
    link_id: str = ""
    #: For an area too big for one shot (分担): which of the time's shots this row hands out (1 …), its area that
    #: shot's part (`rings`); 0 for a row handing out the request's whole area.
    part: int = 0
    #: The organisation's area the request was made from when handed out (NAMED_AREA_ID; "" for none): where its area came
    #: from, for dashboards by area, category and country.
    named_area_id: str = ""

    @property
    def key(self) -> tuple:
        """(request id, occurrence): one time of a request on a day (each of its shots a row, `part`, when shared out)."""
        return self.request_id, self.occurrence

    @property
    def place(self) -> tuple:
        """(request id, occurrence, part, system): the row of the day's file it is."""
        return self.request_id, self.occurrence, self.part, self.system


def history_attributes(row: HistoryRow, f: dict) -> dict:
    return {
        f["runId"]: row.run_id, f["runDate"]: row.run_date, f["day"]: row.day, f["targetDate"]: day_start_ms(row.day),
        f["requestId"]: row.request_id, f["name"]: row.name[:250] or None, f["managementNo"]: row.management_no[:250] or None,
        f["requester"]: row.requester[:250] or None, f["group"]: row.group[:250] or None, f["system"]: row.system, f["satellite"]: row.satellite,
        f["priority"]: row.priority, f["cloud"]: row.cloud, f["scenes"]: row.scenes, f["result"]: row.result,
        f["reason"]: row.reason[:250], f["file"]: row.file[:250], f["captured"]: row.captured, f["imageId"]: row.image_id,
        f["boostDone"]: row.boost_done, f["adoption"]: row.adoption or None, f["adoptionReason"]: row.adoption_reason[:1000] or None,
        f["plannedAt"]: row.planned_at, f["externalId"]: row.external_id[:250] or None,
        f["adoptionSource"]: row.adoption_source[:1000] or None, f["mergedInto"]: row.merged_into[:250] or None,
        f["shotId"]: row.shot_id[:64] or None, f["occurrence"]: row.occurrence, f["linkId"]: row.link_id[:32] or None,
        f["part"]: row.part or None, f["namedAreaId"]: row.named_area_id[:255] or None,
    }


def _polygons(client: EsriClient, url: str, token: Optional[str]) -> bool:
    """Whether a history table keeps areas (a polygon layer; a table without shapes does not)."""
    return client.layer(url, token).geometry_type == "esriGeometryPolygon"


def add_history(client: EsriClient, store: RequestStoreConfig, token: Optional[str], rows: Sequence[HistoryRow]) -> Saved:
    """Adds history rows; how many were saved, and why the others were not (none when the store keeps no history)."""
    if not store.history or not rows:
        return Saved()
    hf = store.history_fields
    names, _ = _layer(client, store.history, token, f"{store.label} の出力履歴", (hf["requestId"], hf["day"]))
    shapes = _polygons(client, store.history, token)
    adds = []
    for r in rows:
        feature: dict = {"attributes": _only(history_attributes(r, hf), names)}
        if shapes and r.rings:
            feature["geometry"] = {"rings": esri_rings(r.rings), "spatialReference": {"wkid": 4326}}
        adds.append(feature)
    # What says which row it is: the rows have no ID of their own (a table made before one of these: not looked for).
    key = tuple(hf[k] for k in ("runId", "system", "requestId", "name", "occurrence", "part", "externalId", "plannedAt"))
    return _batches(lambda batch: client.apply_edits(store.history, adds=batch, token=token, key=key if names.issuperset(key) else None), adds,
                    lambda r: r.add_results, "出力履歴の追加")


def history_where(store: RequestStoreConfig, *, open_rows: bool = False, first: Optional[str] = None,
                  last: Optional[str] = None, request_ids: Sequence[str] = ()) -> str:
    """
    A condition on the history table (its names) so that only the rows a
    use needs are read, not the whole table: `open_rows` those still to be
    followed up (採用・未判定) or raised for (未撮像, not yet offered); `first`
    / `last` the target days (`2026-11-08`); `request_ids` some requests.
    The parts given are joined by AND.
    """
    hf = store.history_fields
    parts = []
    if open_rows:
        captured, result, done = hf["captured"], hf["result"], hf["boostDone"]
        parts.append(f"(({result} = '採用' AND ({captured} = '未判定' OR {captured} IS NULL)) OR "
                     f"({captured} = '未撮像' AND ({done} = 0 OR {done} IS NULL)))")
    if first:
        parts.append(f"{hf['day']} >= {quote(first)}")
    if last:
        parts.append(f"{hf['day']} <= {quote(last)}")
    if request_ids:
        parts.append(f"{hf['requestId']} IN ({','.join(quote(i) for i in dict.fromkeys(request_ids))})")
    return " AND ".join(parts) or "1=1"


def count_history(client: EsriClient, store: RequestStoreConfig, token: Optional[str], where: str) -> int:
    """How many history rows match `where` (0 without a history)."""
    if not store.history:
        return 0
    value = client.ask(f"{store.history}/query", {"where": where, "returnCountOnly": "true"}, token)
    n = value.get("count")
    return int(n) if is_number(n) else 0


def replaced_where(store: RequestStoreConfig, day: str, system: Optional[str] = None) -> str:
    """
    The rows of a target day that writing the day again replaces: all but
    those already followed up and the systems' own plans (要求外); only those
    of `system` when one system is written (the others are another person's,
    2026-11-09). The systems' answers among them are carried over or kept
    (workflow.keep_answers).
    """
    hf = store.history_fields
    captured = hf["captured"]
    where = (f"{hf['day']} = {quote(day)} AND ({captured} IS NULL OR {captured} = '' OR {captured} = '未判定')"
             f" AND ({hf['result']} IS NULL OR {hf['result']} <> {quote(UNREQUESTED)})")
    return where + (f" AND {hf['system']} = {quote(system)}" if system else "")


def followed_where(store: RequestStoreConfig, day: str, system: Optional[str] = None) -> str:
    """
    The rows of a target day already followed up (撮像済み・未撮像), of
    `system` when given: writing the day again keeps them, and their shots.
    """
    hf = store.history_fields
    where = f"{hf['day']} = {quote(day)} AND {hf['captured']} IN ('撮像済み', '未撮像')"
    return where + (f" AND {hf['system']} = {quote(system)}" if system else "")


def handed_where(store: RequestStoreConfig, day: str) -> str:
    """The rows of a target day handed out (採用) and not yet followed up: what each system's file holds."""
    hf = store.history_fields
    return f"{replaced_where(store, day)} AND {hf['result']} = '採用'"


def delete_history(client: EsriClient, store: RequestStoreConfig, token: Optional[str], where: str) -> Saved:
    """Deletes the history rows matching `where`; how many were deleted (and why not)."""
    if not store.history:
        return Saved()
    value = client.ask(f"{store.history}/deleteFeatures", {"where": where}, token)
    results = value.get("deleteResults")
    if results is None:
        return Saved(1 if value.get("success") else 0, [] if value.get("success", True) else ["出力履歴の削除失敗"])
    ok = [r for r in results if r.get("success")]
    return Saved(len(ok), [f"出力履歴の削除: {(r.get('error') or {}).get('description') or '削除失敗'}" for r in results if not r.get("success")])


def history_row_of(a: dict, geometry: Any, hf: dict, oid: str) -> HistoryRow:
    """A history row of a feature's attributes (by the table's names)."""
    cloud, scenes, done = _number(a.get(hf["cloud"])), _number(a.get(hf["scenes"])), _number(a.get(hf["boostDone"]))
    rings = geometry.get("rings") if isinstance(geometry, dict) else None
    return HistoryRow(
        run_id=_text(a.get(hf["runId"])), run_date=time_of(a.get(hf["runDate"])), day=_text(a.get(hf["day"]))[:10],
        request_id=_text(a.get(hf["requestId"])), name=_text(a.get(hf["name"])), management_no=_code(a.get(hf["managementNo"])),
        requester=_text(a.get(hf["requester"])), group=_text(a.get(hf["group"])), system=_text(a.get(hf["system"])), satellite=_text(a.get(hf["satellite"])),
        priority=_text(a.get(hf["priority"])), cloud=cloud, scenes=int(scenes) if scenes is not None else None,
        result=_text(a.get(hf["result"])) or "採用", reason=_text(a.get(hf["reason"])), file=_text(a.get(hf["file"])),
        captured=_choice(a.get(hf["captured"]), CAPTURED, "未判定"), image_id=_text(a.get(hf["imageId"])),
        boost_done=int(done or 0), object_id=int(a[oid]) if is_number(a.get(oid)) else None,
        adoption=_text(a.get(hf["adoption"])), adoption_reason=_text(a.get(hf["adoptionReason"])),
        planned_at=_number(a.get(hf["plannedAt"])), external_id=_code(a.get(hf["externalId"])),
        adoption_source=_text(a.get(hf["adoptionSource"])), merged_into=_text(a.get(hf["mergedInto"])),
        shot_id=_text(a.get(hf["shotId"])), occurrence=_times(a.get(hf["occurrence"])) or 1, link_id=_code(a.get(hf["linkId"])),
        part=_times(a.get(hf["part"])) or 0, named_area_id=_text(a.get(hf["namedAreaId"])),
        rings=[[list(p[:2]) for p in r] for r in rings] if isinstance(rings, list) else [])


def load_history(client: EsriClient, store: RequestStoreConfig, token: Optional[str], where: str = "1=1",
                 cancelled: Optional[Callable[[], bool]] = None, shapes: bool = False) -> list[HistoryRow]:
    """
    History rows of requests (a condition by the table's names; 要求外 rows
    left out), oldest day first. With `shapes`, their areas too when the
    table keeps them (the part of an area each shot of it takes, 分担: for
    照合, which asks the catalog about that part; only for the few rows still
    open, not the whole table).
    """
    if not store.history:
        return []
    hf = store.history_fields
    _, oid = _layer(client, store.history, token, f"{store.label} の出力履歴", (hf["requestId"], hf["day"]))
    shapes = shapes and _polygons(client, store.history, token)
    rows = client.query_all(store.history, where, token, geometry=shapes, limit=100000, cancelled=cancelled)
    out = []
    for row in rows:
        a = row.get("attributes") or {}
        # 要求外 rows are the systems' own plans, not requests handed out: never followed up or raised.
        if not _text(a.get(hf["requestId"])) or _text(a.get(hf["result"])) == UNREQUESTED:
            continue
        out.append(history_row_of(a, row.get("geometry") if shapes else None, hf, oid))
    return sorted(out, key=lambda r: (r.day, r.run_date if math.isfinite(r.run_date) else 0))


def _load_rows(client: EsriClient, store: RequestStoreConfig, token: Optional[str], where: str,
               cancelled: Optional[Callable[[], bool]] = None) -> list[HistoryRow]:
    """Every row matching `where` (by the table's names), 要求外 too, with their areas when the table keeps them."""
    if not store.history:
        return []
    hf = store.history_fields
    _, oid = _layer(client, store.history, token, f"{store.label} の出力履歴", (hf["requestId"], hf["day"]))
    shapes = _polygons(client, store.history, token)
    rows = client.query_all(store.history, where, token, geometry=shapes, limit=100000, cancelled=cancelled)
    out = [history_row_of(row.get("attributes") or {}, row.get("geometry"), hf, oid) for row in rows]
    return sorted(out, key=lambda r: (r.system, r.planned_at or 0, r.name, r.run_date if math.isfinite(r.run_date) else 0))


def load_day(client: EsriClient, store: RequestStoreConfig, token: Optional[str], day: str,
             cancelled: Optional[Callable[[], bool]] = None) -> list[HistoryRow]:
    """Every row of a target day (`2026-11-10`): requests handed out or held back and 要求外, with their areas."""
    if not store.history:
        return []
    return _load_rows(client, store, token, f"{store.history_fields['day']} = {quote(day)}", cancelled)


def load_days(client: EsriClient, store: RequestStoreConfig, token: Optional[str], first: str, last: str,
              cancelled: Optional[Callable[[], bool]] = None) -> list[HistoryRow]:
    """
    Every row of the target days `first` … `last` (`2026-11-14`, both
    included), as load_day: the plans ahead of 「地点ごとの撮像予定」.
    """
    if not store.history:
        return []
    return _load_rows(client, store, token, history_where(store, first=first, last=last), cancelled)


def system_rows_where(store: RequestStoreConfig, system: str, first: str, last: str) -> str:
    """The rows of `system` for the target days `first` … `last` that a result file answers or replaces: handed out (採用) and 要求外."""
    hf = store.history_fields
    return (f"{hf['day']} >= {quote(first)} AND {hf['day']} <= {quote(last)} AND {hf['system']} = {quote(system)}"
            f" AND {hf['result']} IN ('採用', {quote(UNREQUESTED)})")


def load_system_rows(client: EsriClient, store: RequestStoreConfig, token: Optional[str], system: str, first: str, last: str,
                     cancelled: Optional[Callable[[], bool]] = None) -> list[HistoryRow]:
    """
    The rows handed out to `system` and its 要求外 for the target days
    `first` … `last` (`2026-11-14`, both included), without their areas:
    what a result file is matched against, whatever day the dock shows
    (adoption.match_answers over adoption.read_window).
    """
    if not store.history:
        return []
    hf = store.history_fields
    _, oid = _layer(client, store.history, token, f"{store.label} の出力履歴", (hf["requestId"], hf["day"]))
    rows = client.query_all(store.history, system_rows_where(store, system, first, last), token, geometry=False, limit=100000,
                            cancelled=cancelled)
    out = [history_row_of(row.get("attributes") or {}, None, hf, oid) for row in rows]
    return sorted(out, key=lambda r: (r.day, r.planned_at or 0, r.name, r.run_date if math.isfinite(r.run_date) else 0))


def day_counts(client: EsriClient, store: RequestStoreConfig, token: Optional[str], first: str, last: str) -> dict[str, dict]:
    """
    How many rows each target day from `first` to `last` has, by what they
    are (採用 = in the system's plan, 要求外 included; 不採用; 不明;
    見送り): for marking the calendar.
    """
    if not store.history:
        return {}
    hf = store.history_fields
    names, _ = _layer(client, store.history, token, f"{store.label} の出力履歴", (hf["requestId"], hf["day"]))
    fields = ",".join(n for n in (hf["day"], hf["result"], hf["adoption"], hf["captured"]) if n in names)
    rows = client.query_all(store.history, f"{hf['day']} >= {quote(first)} AND {hf['day']} <= {quote(last)}", token,
                            out_fields=fields, geometry=False, limit=200000)
    out: dict[str, dict] = {}
    for row in rows:
        a = row.get("attributes") or {}
        day = _text(a.get(hf["day"]))[:10]
        state = state_of(_text(a.get(hf["result"])) or "採用", _text(a.get(hf["adoption"])), _text(a.get(hf["captured"])))
        tally = out.setdefault(day, {})
        tally[state] = tally.get(state, 0) + 1
    return out


#: What a row is in the day's plan.
PLANNED, DECLINED, AWAITING, HELD_BACK = "採用", "不採用", "不明", "見送り"
STATES = (PLANNED, AWAITING, DECLINED, HELD_BACK, UNREQUESTED)


def state_of(result: str, adoption: str, captured: str = "") -> str:
    """
    A row's place in the day's plan: 要求外 (planned by the system itself),
    or for a request handed out its answer (採用 / 不採用), 不明 while none is
    known (some systems never say), and 採用 once its image came in
    (撮像済み: it was planned after all); or 見送り.
    """
    if result == UNREQUESTED:
        return UNREQUESTED
    if result != "採用":
        return HELD_BACK
    if captured == "撮像済み":
        return PLANNED
    return adoption if adoption in (PLANNED, DECLINED) else AWAITING


def unrequested_where(store: RequestStoreConfig, day: str, system: str, by_hand: bool) -> str:
    """The 要求外 rows of a day and system read from a file (`by_hand`: those added by hand)."""
    hf = store.history_fields
    source = hf["adoptionSource"]
    which = f"{source} = {quote(MANUAL)}" if by_hand else f"({source} IS NULL OR {source} <> {quote(MANUAL)})"
    return (f"{hf['day']} = {quote(day)} AND {hf['system']} = {quote(system)} AND {hf['result']} = {quote(UNREQUESTED)}"
            f" AND {which}")


def delete_history_rows(client: EsriClient, store: RequestStoreConfig, token: Optional[str], object_ids: Sequence[int]) -> Saved:
    """Deletes history rows by object id (要求外 rows taken off the day's plan); how many went (and why not)."""
    if not store.history or not object_ids:
        return Saved()
    results = client.delete_features(store.history, object_ids, token)
    ok = [r for r in results if r.get("success")]
    return Saved(len(ok), [f"出力履歴の削除: {(r.get('error') or {}).get('description') or '削除失敗'}" for r in results if not r.get("success")])


def history_has(client: EsriClient, store: RequestStoreConfig, token: Optional[str], roles: Sequence[str]) -> list[str]:
    """The roles' fields the history table lacks (their names; [] when it has them all, or keeps no history)."""
    if not store.history:
        return []
    names = {n.lower() for n in client.layer(store.history, token, refresh=True).field_types}
    return [store.history_fields[r] for r in roles if store.history_fields[r].lower() not in names]


def update_history(client: EsriClient, store: RequestStoreConfig, token: Optional[str], changes: Sequence[tuple[int, dict]]) -> Saved:
    """Changes history rows (object id, {role: value}); how many were changed, which (`ok`), and why the others were not."""
    if not store.history or not changes:
        return Saved()
    hf = store.history_fields
    names, oid = _layer(client, store.history, token, f"{store.label} の出力履歴", (hf["requestId"],))
    updates = [{"attributes": _only({oid: o, **{hf[k]: v for k, v in values.items()}}, names | {oid})} for o, values in changes]
    return _batches(lambda batch: client.apply_edits(store.history, updates=batch, token=token), updates,
                    lambda r: r.update_results, "出力履歴の更新")


# --- Shots (撮像の範囲) ---------------------------------------------------------------------------

@dataclass
class ShotRow:
    """
    One row of a system's file as the satellite takes it (tsudo, 2026-11-11:
    「マージした結果、どの範囲になったかも見たい」): its shots' outline, when,
    how, and the requests in it (the first is the one whose row it is). The
    history keeps each request's own row and area; its SHOT_ID says which
    shot takes it.
    """
    shot_id: str
    run_id: str
    run_date: float
    #: The JST day, `2026-11-08`.
    day: str
    system: str = ""
    satellite: str = ""
    #: The middle of its (first) shot (ms).
    pass_time: Optional[float] = None
    off_nadir: Optional[float] = None
    incidence: Optional[float] = None
    #: 昇交 / 降交, 右 / 左.
    orbit_dir: str = ""
    look_side: str = ""
    scenes: Optional[int] = None
    #: How many shots (passes): more than 1 only for an area too big for one.
    shots: int = 1
    #: The share of the request's area its shots take (an area too big for one shot); None when whole.
    coverage: Optional[float] = None
    request_id: str = ""
    request_ids: list = field(default_factory=list)
    names: list = field(default_factory=list)
    file: str = ""
    #: The outlines (longitude / latitude rings), one a shot.
    rings: list = field(default_factory=list)
    object_id: Optional[int] = None
    #: The sensor and mode it is taken with (the satellite's, after its modes; core/plan/modes.py): what its scenes
    #: count against (年間撮像上限, core/request/quota.py).
    sensor: str = ""
    mode: str = ""
    #: Whether it was taken, from the history rows of its requests (sync_shots): 未判定 / 撮像済み / 未撮像, and the image.
    captured: str = "未判定"
    image_id: str = ""
    #: Scenes taken that the system does not count against the yearly quota (noise, jamming …), and why
    #: (tsudo, 2026-11-11: 「撮ってもノイズとかジャミングでカウントされない場合もある」).
    uncounted: Optional[int] = None
    uncounted_reason: str = ""
    #: When it uses its satellite (ms; 軌道の使用時間, core/request/use_time.py): from its start less the system's
    #: setup seconds to its end; and its pass, 「45123昇」 (the revolution number and direction).
    use_start: Optional[float] = None
    use_end: Optional[float] = None
    pass_id: str = ""
    #: The team of the request whose row it is (the first; まとめ counts to it): whose share of the yearly quota it uses
    #: (チームの配分, quota.py; 2026-12-19). "" for none, or a shot written before (its request's team in the ledger then).
    team: str = ""

    @property
    def count(self) -> int:
        return len(self.request_ids) or 1


def shot_attributes(row: ShotRow, f: dict) -> dict:
    return {
        f["shotId"]: row.shot_id, f["runId"]: row.run_id, f["runDate"]: row.run_date, f["day"]: row.day,
        f["targetDate"]: day_start_ms(row.day), f["system"]: row.system[:250] or None, f["satellite"]: row.satellite[:250] or None,
        f["passTime"]: row.pass_time, f["offNadir"]: row.off_nadir, f["incidence"]: row.incidence, f["orbitDir"]: row.orbit_dir or None,
        f["lookSide"]: row.look_side or None, f["scenes"]: row.scenes, f["shots"]: row.shots,
        f["coverage"]: None if row.coverage is None else round(row.coverage * 100, 1), f["requestId"]: row.request_id,
        f["requestIds"]: ",".join(row.request_ids)[:4000] or None, f["names"]: "、".join(row.names)[:4000] or None,
        f["count"]: row.count, f["file"]: row.file[:1000] or None, f["sensor"]: row.sensor[:250] or None,
        f["mode"]: row.mode[:250] or None, f["captured"]: row.captured or None, f["imageId"]: row.image_id[:250] or None,
        f["uncounted"]: row.uncounted, f["uncountedReason"]: row.uncounted_reason[:1000] or None,
        f["useStart"]: row.use_start, f["useEnd"]: row.use_end, f["passId"]: row.pass_id[:20] or None,
        f["team"]: row.team[:255] or None,
    }


def _moment(value: Any) -> Optional[float]:
    """ms of a date value; None when empty or not one."""
    t = time_of(value) if value is not None else math.nan
    return t if math.isfinite(t) else None


def shot_row_of(a: dict, geometry: Any, f: dict, oid: str) -> ShotRow:
    """A shot row of a feature's attributes (by the layer's names)."""
    rings = geometry.get("rings") if isinstance(geometry, dict) else None
    scenes, shots, coverage = _number(a.get(f["scenes"])), _number(a.get(f["shots"])), _number(a.get(f["coverage"]))
    uncounted = _number(a.get(f["uncounted"]))
    names = _text(a.get(f["names"]))
    return ShotRow(
        shot_id=_text(a.get(f["shotId"])), run_id=_text(a.get(f["runId"])), run_date=time_of(a.get(f["runDate"])),
        day=_text(a.get(f["day"]))[:10], system=_text(a.get(f["system"])), satellite=_text(a.get(f["satellite"])),
        pass_time=time_of(a.get(f["passTime"])) if a.get(f["passTime"]) is not None else None,
        off_nadir=_number(a.get(f["offNadir"])), incidence=_number(a.get(f["incidence"])),
        orbit_dir=_text(a.get(f["orbitDir"])), look_side=_text(a.get(f["lookSide"])),
        scenes=int(scenes) if scenes is not None else None, shots=int(shots) if shots else 1,
        coverage=None if coverage is None else coverage / 100, request_id=_text(a.get(f["requestId"])),
        request_ids=[i.strip() for i in _text(a.get(f["requestIds"])).split(",") if i.strip()],
        names=[n for n in names.split("、") if n] if names else [], file=_text(a.get(f["file"])),
        rings=[[list(p[:2]) for p in r] for r in rings] if isinstance(rings, list) else [],
        object_id=int(a[oid]) if is_number(a.get(oid)) else None,
        sensor=_text(a.get(f["sensor"])), mode=_text(a.get(f["mode"])), captured=_choice(a.get(f["captured"]), CAPTURED, "未判定"),
        image_id=_code(a.get(f["imageId"])), uncounted=max(0, int(uncounted)) if uncounted is not None else None,
        uncounted_reason=_text(a.get(f["uncountedReason"])),
        use_start=_moment(a.get(f["useStart"])), use_end=_moment(a.get(f["useEnd"])), pass_id=_text(a.get(f["passId"]))[:20],
        team=_text(a.get(f["team"])))


def _shot_layer(client: EsriClient, store: RequestStoreConfig, token: Optional[str]) -> tuple[set, str]:
    sf = store.shot_fields
    return _layer(client, store.shots, token, f"{store.label} の撮像の範囲", (sf["shotId"], sf["day"]))


def add_shots(client: EsriClient, store: RequestStoreConfig, token: Optional[str], rows: Sequence[ShotRow]) -> Saved:
    """Adds shot rows with their outlines; how many were saved, and why the others were not (none without a shot layer)."""
    if not store.shots or not rows:
        return Saved()
    names, _ = _shot_layer(client, store, token)
    adds = []
    for r in rows:
        feature: dict = {"attributes": _only(shot_attributes(r, store.shot_fields), names)}
        if r.rings:
            feature["geometry"] = {"rings": esri_rings(r.rings), "spatialReference": {"wkid": 4326}}
        adds.append(feature)
    return _batches(lambda batch: client.apply_edits(store.shots, adds=batch, token=token, key=store.shot_fields["shotId"]), adds,
                    lambda r: r.add_results, "撮像の範囲の追加")


def load_shots(client: EsriClient, store: RequestStoreConfig, token: Optional[str], day: str,
               cancelled: Optional[Callable[[], bool]] = None) -> list[ShotRow]:
    """The shots of a target day (`2026-11-10`), with their outlines ([] without a shot layer)."""
    if not store.shots:
        return []
    sf = store.shot_fields
    _, oid = _shot_layer(client, store, token)
    rows = client.query_all(store.shots, f"{sf['day']} = {quote(day)}", token, geometry=True, limit=100000, cancelled=cancelled)
    out = [shot_row_of(row.get("attributes") or {}, row.get("geometry"), sf, oid) for row in rows]
    return sorted(out, key=lambda r: (r.system, r.pass_time or 0, r.shot_id))


def load_shots_where(client: EsriClient, store: RequestStoreConfig, token: Optional[str], where: str, geometry: bool = False,
                     cancelled: Optional[Callable[[], bool]] = None) -> list[ShotRow]:
    """The shots matching a condition (by the layer's names), without their outlines unless `geometry` ([] without a shot layer)."""
    if not store.shots:
        return []
    _, oid = _shot_layer(client, store, token)
    rows = client.query_all(store.shots, where, token, geometry=geometry, limit=200000, cancelled=cancelled)
    return [shot_row_of(row.get("attributes") or {}, row.get("geometry"), store.shot_fields, oid) for row in rows]


def shot_days_where(store: RequestStoreConfig, first: str, last: str) -> str:
    """The shots of the target days from `first` to `last` (`2026-09-01`, both included)."""
    sf = store.shot_fields
    return f"{sf['day']} >= {quote(first)} AND {sf['day']} <= {quote(last)}"


def update_shots(client: EsriClient, store: RequestStoreConfig, token: Optional[str], changes: Sequence[tuple[int, dict]]) -> Saved:
    """Changes shot rows (object id, {role: value}); how many were changed, which (`ok`), and why the others were not."""
    if not store.shots or not changes:
        return Saved()
    sf = store.shot_fields
    names, oid = _shot_layer(client, store, token)
    missing = sorted({sf[k] for _, values in changes for k in values if sf[k] not in names})
    if missing:
        raise EsriError(f"{store.label}の撮像の範囲に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    updates = [{"attributes": {oid: o, **{sf[k]: v for k, v in values.items()}}} for o, values in changes]
    return _batches(lambda batch: client.apply_edits(store.shots, updates=batch, token=token), updates,
                    lambda r: r.update_results, "撮像の範囲の更新")


def shot_outcome(rows: Sequence[HistoryRow]) -> tuple[str, str]:
    """
    Whether a shot was taken, from the history rows of the requests in it
    (tsudo, 2026-11-11: 「撮像済みは、ショット側にも持たせたら」): 撮像済み
    when any of them is (the image: the row's of the file first), 未撮像
    when all of them are, else 未判定.
    """
    taken = [r for r in rows if r.result == "採用"]
    done = sorted((r for r in taken if r.captured == "撮像済み"), key=lambda r: bool(r.merged_into))
    if done:
        return "撮像済み", next((r.image_id for r in done if r.image_id), "")
    if taken and all(r.captured == "未撮像" for r in taken):
        return "未撮像", ""
    return "未判定", ""


def _in(name: str, values: Sequence[str]) -> str:
    return f"{name} IN ({','.join(quote(v) for v in values)})"


def sync_shots(client: EsriClient, store: RequestStoreConfig, token: Optional[str], shot_ids: Sequence[str]) -> Saved:
    """
    Puts on the shots (SHOT_ID) whether they were taken (CAPTURED, IMAGE_ID),
    from the history rows that name them as they are now (shot_outcome):
    called once rows were followed up or marked by hand (follow.py), so the
    shot layer tells per shot what the history tells per request. Shots no
    history row names are left as they are; nothing is done without a shot
    layer, or one without those attributes.
    """
    ids = sorted({i for i in shot_ids if i})
    if not store.shots or not store.history or not ids:
        return Saved()
    sf, hf = store.shot_fields, store.history_fields
    names, oid = _shot_layer(client, store, token)
    roles = [r for r in ("captured", "imageId") if sf[r] in names]
    if not roles:
        return Saved()
    rows: dict = {}
    features: list = []
    for i in range(0, len(ids), 200):
        batch = ids[i:i + 200]
        for r in load_history(client, store, token, _in(hf["shotId"], batch)):
            rows.setdefault(r.shot_id, []).append(r)
        features += client.query_all(store.shots, _in(sf["shotId"], batch), token, geometry=False, limit=100000)
    changes = []
    for feature in features:
        a = feature.get("attributes") or {}
        shot_id = _text(a.get(sf["shotId"]))
        if shot_id not in rows or not is_number(a.get(oid)):
            continue
        captured, image = shot_outcome(rows[shot_id])
        values = {}
        if "captured" in roles and _choice(a.get(sf["captured"]), CAPTURED, "") != captured:
            values["captured"] = captured
        if "imageId" in roles and _code(a.get(sf["imageId"])) != image:
            values["imageId"] = image or None
        if values:
            changes.append((int(a[oid]), values))
    return update_shots(client, store, token, changes)


def shots_replaced_where(store: RequestStoreConfig, day: str, system: Optional[str] = None, keep: Sequence[str] = ()) -> str:
    """
    The shots that writing a day again replaces: the day's (of `system` when
    one system is written), but those that history rows kept as they were
    (answered by the system, workflow.keep_answers) still name.
    """
    sf = store.shot_fields
    where = f"{sf['day']} = {quote(day)}"
    if system:
        where += f" AND {sf['system']} = {quote(system)}"
    kept = [k for k in dict.fromkeys(keep) if k]
    if kept:
        where += f" AND {sf['shotId']} NOT IN ({','.join(quote(k) for k in kept)})"
    return where


def delete_shots(client: EsriClient, store: RequestStoreConfig, token: Optional[str], where: str) -> Saved:
    """Deletes the shot rows matching `where`; how many were deleted (and why not)."""
    if not store.shots:
        return Saved()
    value = client.ask(f"{store.shots}/deleteFeatures", {"where": where}, token)
    results = value.get("deleteResults")
    if results is None:
        return Saved(1 if value.get("success") else 0, [] if value.get("success", True) else ["撮像の範囲の削除失敗"])
    ok = [r for r in results if r.get("success")]
    return Saved(len(ok), [f"撮像の範囲の削除: {(r.get('error') or {}).get('description') or '削除失敗'}"
                           for r in results if not r.get("success")])
