"""
撮像依頼の承認制 (approving imaging requests; tsudo 2026-12-05: 「各組織の現場の
末端の人が依頼を申請して、それぞれのまとめ役が調整承認…エクスポートは一元で
やるからいい」; the design approved the same day).

A request of a 依頼グループ with まとめ役, or under one (groups.needs_approval),
is saved 申請中 by its 申請者 and handed out only once a まとめ役 approves it
(有効): every plan and export already takes only 有効 requests. A まとめ役
may change it first (調整), send it back with a reason (差し戻し: the 申請者
puts it right and asks again, 出し直し) or turn it down with a reason (却下,
for good). The requests of a group without まとめ役 are as they always were.

`settle` is the rule, applied to every save a person makes (the form, the
batches, a layer taken in, 一括編集): what the request's status becomes and
what is logged (`ApprovalRecord`, one row an action in
`requestStores[].approvals`, TBL_REQUEST_APPROVAL):

- a まとめ役's own saves in a group they approve for never make it 申請中
  (tsudo: 「承認役グループの人が、依頼を書いたら、承認無しで通るようにして」):
  a new request is 有効 at once (logged 「まとめ役の依頼」); 停止・完了 and 再開
  are theirs; a 申請中 request they change stays 申請中 (調整) until they
  press 承認;
- a 申請者's new request is 申請中 (申請); a 差し戻し or 申請中 one saved again
  is 申請中 (出し直し); one approved and then changed in its conditions (area,
  period, priority, satellites…; not only its name, numbers or memo) goes
  back to 申請中 (tsudo's card 「承認待ちに戻す」); 停止 takes it back (取り下げ
  while 申請中), 再開 asks again; a 却下 one cannot be changed;
- changes MIKAGE makes on its own (地域の形に合わせる, 撮像済みで完了) keep the
  approval (logged 「自動」 for a request that was approved: `auto_records`).
"""
from __future__ import annotations

import json
import math
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime
from typing import Any, Callable, Optional, Sequence

from ..esri import EsriClient, EsriError
from ..offline import offline_of
from .. import time_display
from ..shapes import rings_overlap
from .groups import RequestGroup, coordinates, needs_approval, same
from .model import JST, PENDING, REJECTED, RETURNED, ImagingRequest, priority_text, shape_text, window_text
from .store import KIND, RequestStoreConfig, _layer, _only

ACTIVE, STOPPED, DONE = "有効", "停止", "完了"
#: The actions logged (ACTION).
APPLY, REAPPLY, ADJUST, APPROVE, RETURN, REJECT, WITHDRAW = "申請", "出し直し", "調整", "承認", "差し戻し", "却下", "取り下げ"
OWN, STOP, RESUME, AUTO = "まとめ役の依頼", "停止", "再開", "自動"
ACTIONS = (APPLY, REAPPLY, ADJUST, APPROVE, RETURN, REJECT, WITHDRAW, OWN, STOP, RESUME, AUTO)
#: What a まとめ役 decides on a request (the form's and 「依頼の承認…」's buttons).
DECISIONS = (APPROVE, RETURN, REJECT)
#: A decision that needs a reason.
NEEDS_REASON = (RETURN, REJECT)
NOTE_MAX, CHANGES_MAX = 1000, 4000

#: The items of a request shown when they change, with their names (the order shown). Those not among CONDITIONS do
#: not take an approved request back to 申請中.
ITEMS = (
    ("name", "名前"), ("management_no", "管理番号"), ("identification_no", "識別番号"), ("group", "チーム"),
    ("category", "区分"), ("achieve", "達成条件"), ("period", "期間"), ("repeat", "繰り返し"), ("priority", "優先度"),
    ("kind", "種別"), ("satellites", "衛星"), ("angles", "角度"), ("look_side", "観測方向"), ("orbit_dir", "軌道方向"),
    ("resolution", "分解能"), ("time", "時間帯"), ("cloud_no_go", "実施しない雲量"), ("times", "1 日の回数"),
    ("systems", "優先システム"), ("area", "範囲"), ("named_area_id", "地域"), ("requester", "依頼者"), ("note", "メモ"),
)
#: Items that are not conditions of the imaging (changed by a 申請者, an approved request stays approved).
NOT_CONDITIONS = ("name", "management_no", "identification_no", "requester", "note")


def _day(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=JST).strftime("%Y-%m-%d") if math.isfinite(ms) else ""


def _num(v) -> str:
    return "" if v is None else f"{v:g}"


def _range(low, high) -> str:
    return "" if low is None and high is None else f"{_num(low)}〜{_num(high)}"


def item_text(r: ImagingRequest, key: str) -> str:
    """An item of a request in words (as the form shows it; "" for none)."""
    if key == "period":
        return f"{_day(r.start)}〜{_day(r.end)}"
    if key == "priority":
        return priority_text(r.priority)
    if key == "satellites":
        return " / ".join(x for x in (",".join(r.series), ",".join(r.satellites), ",".join(r.modes)) if x)
    if key == "angles":
        parts = [f"オフナディア角 {_range(r.off_nadir_min, r.off_nadir_max)}" if _range(r.off_nadir_min, r.off_nadir_max) else "",
                 f"入射角 {_range(r.incidence_min, r.incidence_max)}" if _range(r.incidence_min, r.incidence_max) else ""]
        return "・".join(p for p in parts if p)
    if key == "time":
        return window_text(r)
    if key == "times":
        n, m = r.times
        gap = f"（間隔 {_num(r.times_gap)} 時間）" if r.times_gap is not None else ""
        return (f"{n} 回" if n == m else f"{n}〜{m} 回") + gap
    if key == "systems":
        return ",".join(r.systems)
    if key == "area":
        # The shape in words, and its corners (two areas of the same kind still differ).
        return shape_text(r.rings, r.shape_kind)
    if key in ("resolution", "cloud_no_go"):
        return _num(getattr(r, key))
    return str(getattr(r, key) or "")


def _eq(a: float, b: float) -> bool:
    return a == b or (not math.isfinite(a) and not math.isfinite(b))


def _same(a: ImagingRequest, b: ImagingRequest, key: str) -> bool:
    if key == "area":
        return a.rings == b.rings and a.shape_kind == b.shape_kind
    if key == "period":
        # By the JST days (the form keeps a day's first and last moment).
        return (_eq(a.start, b.start) or _day(a.start) == _day(b.start)) and (_eq(a.end, b.end) or _day(a.end) == _day(b.end))
    if key == "satellites":
        return (a.series, a.satellites, a.modes) == (b.series, b.satellites, b.modes)
    if key == "angles":
        return (a.off_nadir_min, a.off_nadir_max, a.incidence_min, a.incidence_max) == (
            b.off_nadir_min, b.off_nadir_max, b.incidence_min, b.incidence_max)
    if key == "time":
        return (a.time_of_day, a.window) == (b.time_of_day, b.window)
    if key == "times":
        return (a.times, a.times_gap) == (b.times, b.times_gap)
    if key == "group":
        return (a.group or "").strip().casefold() == (b.group or "").strip().casefold()
    return getattr(a, key) == getattr(b, key)


def changes_of(before: Optional[ImagingRequest], after: ImagingRequest) -> dict:
    """The items changed from `before` to `after`: {name: [before, after]} in words (none for a new request)."""
    if before is None:
        return {}
    out = {}
    for key, label in ITEMS:
        if not _same(before, after, key):
            old, new = item_text(before, key), item_text(after, key)
            out[label] = [old, new] if old != new or key != "area" else [old, f"{new}（形を変更）"]
    return out


def conditions_changed(before: Optional[ImagingRequest], after: ImagingRequest) -> bool:
    """Whether a condition of the imaging changed (not only the name, the numbers, the requester or the memo)."""
    return before is not None and any(not _same(before, after, key) for key, _label in ITEMS if key not in NOT_CONDITIONS)


def changes_text(changes: dict, most: int = 6) -> str:
    """「優先度 中（500）→高（300）、範囲」 (the first `most` items)."""
    parts = []
    for label, pair in list(changes.items())[:most]:
        old, new = (list(pair) + ["", ""])[:2] if isinstance(pair, (list, tuple)) else ("", str(pair))
        parts.append(f"{label} {old or '（なし）'}→{new or '（なし）'}" if label != "範囲" else label)
    more = len(changes) - most
    return "、".join(parts) + (f" ほか {more} 項目" if more > 0 else "")


@dataclass
class ApprovalRecord:
    """One action on a request (a row of TBL_REQUEST_APPROVAL)."""
    request_id: str
    action: str
    name: str = ""
    group: str = ""
    actor: str = ""
    at: Optional[float] = None
    #: The reason (差し戻し・却下) or a note.
    note: str = ""
    #: The items changed: {name: [before, after]} (`changes_of`).
    changes: dict = field(default_factory=dict)
    record_id: str = ""

    def text(self) -> str:
        """「差し戻し（tsudo 12/05 10:00）: 範囲が広すぎる」."""
        when = time_display.text(self.at, "%m/%d %H:%M") if self.at else ""
        who = "・".join(x for x in (self.actor, when) if x)
        out = self.action + (f"（{who}）" if who else "")
        if self.note:
            out += f": {self.note}"
        return out


@dataclass
class Settled:
    """What a save makes of a request (`settle`)."""
    request: ImagingRequest
    #: What is logged (None: nothing).
    record: Optional[ApprovalRecord] = None
    #: An approved request taken back to 申請中 by a change of its conditions (the form asks first).
    back_to_pending: bool = False


class NotAllowed(ValueError):
    """A save the approving does not allow (a 却下 request changed by its 申請者, a decision by someone not まとめ役)."""


def _record(req: ImagingRequest, action: str, user: str, now: float, note: str = "", changes: Optional[dict] = None) -> ApprovalRecord:
    return ApprovalRecord(request_id=req.id, action=action, name=req.name, group=req.group, actor=user, at=now,
                          note=(note or "").strip()[:NOTE_MAX], changes=dict(changes or {}), record_id=str(uuid.uuid4()).upper())


def settle(req: ImagingRequest, before: Optional[ImagingRequest], groups: Sequence[RequestGroup], user: str, now: float,
           decision: Optional[str] = None, note: str = "") -> Settled:
    """
    The request as a save by `user` leaves it (its status, who approved it
    and when) and what is logged. `req`: as the person left it (its status
    the one chosen); `before`: as it is on the ledger (None: new);
    `decision`: 承認・差し戻し・却下 pressed by a まとめ役 (`note` its reason).
    NotAllowed when the save may not be made.
    """
    out = replace(req)
    changes = changes_of(before, req)
    was = before.status if before is not None else None
    want = req.status
    if decision is not None:
        if decision not in DECISIONS:
            raise NotAllowed(f"操作は {'・'.join(DECISIONS)} のいずれか")
        if not coordinates(groups, req.group, user):
            raise NotAllowed(f"「{req.name}」のチームのまとめ役以外")
        if decision in NEEDS_REASON and not (note or "").strip():
            raise NotAllowed(f"{decision}の理由を入力")
        if decision == APPROVE:
            out.status, out.approved_by, out.approved_at = ACTIVE, user, now
        else:
            out.status, out.approved_by, out.approved_at = (RETURNED if decision == RETURN else REJECTED), "", None
        return Settled(out, _record(out, decision, user, now, note, changes))
    if not needs_approval(groups, req.group):
        # No まとめ役 (any more): as always (a request still waiting goes now).
        if want in (PENDING, RETURNED):
            out.status = ACTIVE
        elif want == REJECTED and was != REJECTED:
            out.status = was or ACTIVE
        return Settled(out)
    if coordinates(groups, req.group, user):
        if before is None:
            out.status = want if want in (STOPPED, DONE) else ACTIVE
            if out.status == ACTIVE:
                out.approved_by, out.approved_at = user, now
            return Settled(out, _record(out, OWN, user, now))
        if was in (PENDING, RETURNED):
            if want in (STOPPED, DONE):
                out.status = want
                return Settled(out, _record(out, STOP, user, now, changes=changes))
            out.status = was
            return Settled(out, _record(out, ADJUST, user, now, changes=changes) if changes else None)
        if want in (PENDING, RETURNED, REJECTED):
            # (decided only with a decision)
            out.status = was
            want = was
        if want == ACTIVE and was != ACTIVE:
            out.approved_by, out.approved_at = user, now
            return Settled(out, _record(out, RESUME, user, now, changes=changes))
        if want == STOPPED and was != STOPPED:
            return Settled(out, _record(out, STOP, user, now, changes=changes))
        if want == ACTIVE and conditions_changed(before, req):
            return Settled(out, _record(out, ADJUST, user, now, changes=changes))
        return Settled(out)
    # A 申請者 (anyone not まとめ役 of the group).
    if before is None:
        out.status = STOPPED if want == STOPPED else PENDING
        out.approved_by, out.approved_at = "", None
        return Settled(out, _record(out, APPLY, user, now) if out.status == PENDING else None)
    if was == REJECTED:
        raise NotAllowed(f"「{req.name}」は却下済み（編集不可。新しく依頼する）")
    if was in (PENDING, RETURNED):
        if want in (STOPPED, DONE):
            out.status = want
            return Settled(out, _record(out, WITHDRAW, user, now, changes=changes))
        out.status = PENDING
        if was == RETURNED or changes:
            return Settled(out, _record(out, REAPPLY, user, now, changes=changes))
        return Settled(out)
    if want in (STOPPED, DONE):
        out.status = want
        return Settled(out, _record(out, STOP, user, now, changes=changes) if want == STOPPED and was != STOPPED else None)
    # 有効 (or 申請中, 差し戻し, 却下 chosen: asked for as 有効).
    if was == ACTIVE and not conditions_changed(before, req):
        out.status = ACTIVE
        return Settled(out)
    out.status, out.approved_by, out.approved_at = PENDING, "", None
    note = "承認後の変更" if was == ACTIVE else "再開の申請"
    return Settled(out, _record(out, APPLY, user, now, note, changes), back_to_pending=was == ACTIVE)


def waiting(requests: Sequence[ImagingRequest], groups: Sequence[RequestGroup], user: str,
            statuses: Sequence[str] = (PENDING,)) -> list[ImagingRequest]:
    """The requests a user approves that wait for it (申請中; `statuses`), oldest first."""
    return sorted((r for r in requests if r.status in statuses and coordinates(groups, r.group, user)),
                  key=lambda r: (r.updated or 0, r.name))


def overlapping(req: ImagingRequest, requests: Sequence[ImagingRequest],
                statuses: Sequence[str] = (ACTIVE, PENDING)) -> list[ImagingRequest]:
    """
    The other requests (any group) whose period meets `req`'s and whose area
    overlaps it, of `statuses` (有効・申請中): those to look at before
    approving (重なる依頼をまとめる).
    """
    out = []
    for r in requests:
        if r.id == req.id or r.status not in statuses or not r.rings or not req.rings:
            continue
        if math.isfinite(req.start) and math.isfinite(r.end) and r.end < req.start:
            continue
        if math.isfinite(req.end) and math.isfinite(r.start) and r.start > req.end:
            continue
        if rings_overlap(req.rings, r.rings):
            out.append(r)
    return out


# --- The log (TBL_REQUEST_APPROVAL) -------------------------------------------------------------

def _label(store: RequestStoreConfig) -> str:
    return f"{store.label} の承認の記録"


def save_sure(repo: Any, requests: Sequence[ImagingRequest], now: float, canceled: Callable[[], bool] = lambda: False,
              progress: Callable[[float], None] = lambda _p: None) -> Any:
    """
    repo.save_requests for requests whose action is then logged; those whose answer was lost sent once more (the ledger
    may hold them already: `pending_update`). A 差し戻し in the ledger without its 承認の記録 would leave the reason
    nowhere (2026-12-28).
    """
    out = repo.save_requests(requests, now, canceled, progress)
    unsure = [r for r, _e in out.failed if r.pending_update is not None]
    if unsure and not canceled():
        refused = [(r, e) for r, e in out.failed if r.pending_update is None]
        again = repo.save_requests(unsure, now, canceled, progress)
        out.saved, out.failed = [*out.saved, *again.saved], [*refused, *again.failed]
    return out


def add_records(client: EsriClient, store: RequestStoreConfig, token: Optional[str], records: Sequence[ApprovalRecord]) -> int:
    """
    The actions added to the log (`requestStores[].approvals`; none without it); how many went in. That of a request
    waiting to be sent (saved while the ledger cannot be reached) waits with it, and goes in once the request does.
    """
    records = [r for r in records if r is not None]
    if not store.approvals or not records:
        return 0
    work = offline_of(client)
    now = [r for r in records if work is None or not work.attach(KIND, store.label, r.request_id, asdict(r))]
    return len(records) - len(now) + _add(client, store, token, now)


def send_records(client: EsriClient, store: RequestStoreConfig, token: Optional[str], waiting: Sequence[dict]) -> int:
    """The actions that waited with their requests (`add_records`), now that those are on the ledger."""
    names = {f.name for f in fields(ApprovalRecord)}
    return _add(client, store, token, [ApprovalRecord(**{k: v for k, v in r.items() if k in names}) for r in waiting])


def _add(client: EsriClient, store: RequestStoreConfig, token: Optional[str], records: Sequence[ApprovalRecord]) -> int:
    if not store.approvals or not records:
        return 0
    f = store.approval_fields
    names, _oid = _layer(client, store.approvals, token, _label(store), (f["requestId"],))
    adds = []
    for r in records:
        changes = json.dumps(r.changes, ensure_ascii=False) if r.changes else None
        if changes and len(changes) > CHANGES_MAX:
            changes = json.dumps({k: v for k, v in list(r.changes.items())[:8]}, ensure_ascii=False)[:CHANGES_MAX]
        attributes = {f["id"]: r.record_id or str(uuid.uuid4()).upper(), f["requestId"]: r.request_id, f["name"]: r.name[:255] or None,
                      f["group"]: r.group[:255] or None, f["action"]: r.action, f["actor"]: r.actor[:255] or None,
                      f["at"]: r.at, f["note"]: r.note[:NOTE_MAX] or None, f["changes"]: changes}
        adds.append({"attributes": _only(attributes, names)})
    result = client.apply_edits(store.approvals, adds=adds, token=token, key=f["id"])
    done = sum(1 for r in result.add_results if r.get("success"))
    if done < len(adds):
        raise EsriError(f"{len(adds) - done} 件は保存不可", code="E305")
    return done


def load_records(client: EsriClient, store: RequestStoreConfig, token: Optional[str], request_ids: Optional[Sequence[str]] = None,
                 cancelled: Optional[Callable[[], bool]] = None, most: int = 5000, since: Optional[float] = None) -> list[ApprovalRecord]:
    """The log (of `request_ids` only, when given; those at `since` (ms) or later, when given), the newest first ([] without a log)."""
    from ..esri import quote
    from ..sql import timestamp

    if not store.approvals:
        return []
    f = store.approval_fields
    _layer(client, store.approvals, token, _label(store), (f["requestId"],))
    where = "1=1"
    if request_ids is not None:
        ids = sorted(set(request_ids))
        if not ids:
            return []
        where = " OR ".join(f"{f['requestId']} IN ({','.join(quote(i) for i in ids[k:k + 500])})" for k in range(0, len(ids), 500))
    if since is not None:
        where = f"{f['at']} >= {timestamp(since)}" + ("" if where == "1=1" else f" AND ({where})")
    rows = client.query_all(store.approvals, where, token, geometry=False, limit=most, cancelled=cancelled)
    out = []
    for row in rows:
        a = row.get("attributes") or {}

        def text(role: str) -> str:
            v = a.get(f[role])
            return "" if v is None else str(v).strip()

        try:
            changes = json.loads(text("changes")) if text("changes") else {}
        except ValueError:
            changes = {"変更": ["", text("changes")]}
        at = a.get(f["at"])
        out.append(ApprovalRecord(request_id=text("requestId"), action=text("action"), name=text("name"), group=text("group"),
                                  actor=text("actor"), at=float(at) if isinstance(at, (int, float)) and math.isfinite(at) else None,
                                  note=text("note"), changes=changes if isinstance(changes, dict) else {}, record_id=text("id")))
    out.sort(key=lambda r: r.at or 0, reverse=True)
    return out


def latest(records: Sequence[ApprovalRecord], request_id: str, actions: Sequence[str] = ACTIONS) -> Optional[ApprovalRecord]:
    """The newest record of a request among `actions`."""
    return max((r for r in records if r.request_id == request_id and r.action in actions), key=lambda r: r.at or 0, default=None)


def state_text(req: ImagingRequest, records: Sequence[ApprovalRecord] = ()) -> str:
    """
    What the form shows under 状態: 「申請中（12/05 10:00 申請）」「差し戻し:
    理由…」「却下: 理由…」「有効（承認: tsudo 12/05 10:00）」 ("" for a request
    with nothing to tell).
    """
    def when(ms: Optional[float]) -> str:
        return time_display.text(ms, "%m/%d %H:%M") if ms else ""

    if req.status == PENDING:
        r = latest(records, req.id, (APPLY, REAPPLY, ADJUST))
        return f"申請中（{r.action}: {'・'.join(x for x in (r.actor, when(r.at)) if x)}）" if r else "申請中（まとめ役の承認待ち）"
    if req.status in (RETURNED, REJECTED):
        r = latest(records, req.id, (RETURN, REJECT))
        return f"{req.status}（{'・'.join(x for x in (r.actor, when(r.at)) if x)}）: {r.note}" if r else req.status
    if req.status == ACTIVE and req.approved_by:
        return f"有効（承認: {req.approved_by} {when(req.approved_at)}）".replace(" ）", "）")
    return ""


def asked_text(records: Sequence[ApprovalRecord], request_id: str) -> str:
    """What the 申請者 last asked for (「依頼の承認」's 変更): 「新規」, 「承認後の変更: 優先度…」, 「出し直し: 期間…」."""
    r = latest(records, request_id, (APPLY, REAPPLY))
    if r is None:
        return ""
    head = r.note or (r.action if r.action == REAPPLY else "新規")
    return f"{head}: {changes_text(r.changes)}" if r.changes else head


def adjusted(req: ImagingRequest, records: Sequence[ApprovalRecord]) -> dict:
    """
    The items まとめ役 changed since its 申請者 last asked (調整, and the
    changes saved with 承認・差し戻し): shown to the 申請者 on the form.
    """
    mine = sorted((r for r in records if r.request_id == req.id), key=lambda r: r.at or 0)
    out: dict = {}
    for r in mine:
        if r.action in (APPLY, REAPPLY):
            out = {}
        elif r.action in (ADJUST, APPROVE, RETURN, REJECT) and r.changes:
            for label, pair in r.changes.items():
                first = out.get(label, pair)
                out[label] = [first[0] if isinstance(first, (list, tuple)) else "", pair[1] if isinstance(pair, (list, tuple)) and len(pair) > 1 else ""]
    return out


def auto_records(requests: Sequence[ImagingRequest], now: float, note: str) -> list[ApprovalRecord]:
    """「自動」 records for the changes MIKAGE made on its own to requests that were approved (the approval kept)."""
    return [_record(r, AUTO, "", now, note) for r in requests if r.approved_by]


# --- 通知 ▸ 依頼 (ui/request_feed.py) ---------------------------------------------------------------

#: What a 申請者 is told of on their requests (by a まとめ役), and what a まとめ役 is told of in the groups they approve.
TO_APPLICANT = (ADJUST, APPROVE, RETURN, REJECT)
TO_COORDINATOR = (APPLY, REAPPLY, WITHDRAW)
#: Why a notice is told.
AS_APPLICANT, AS_COORDINATOR = "あなたの申請", "まとめ役"
#: How a request stands after each action (the 「現在の状態」 column); 自動 tells nothing.
STANDING = {APPLY: "承認待ち", REAPPLY: "承認待ち", ADJUST: "承認待ち", APPROVE: "承認済み", OWN: "有効", RESUME: "有効",
            RETURN: "差し戻し中", REJECT: "却下", WITHDRAW: "取り下げ", STOP: "停止"}


@dataclass
class ApprovalNotice:
    """An action of the log told to a user (通知 ▸ 依頼)."""
    record: ApprovalRecord
    #: Why: AS_APPLICANT (on a request they asked for) or AS_COORDINATOR (in a group they approve).
    told_as: str
    #: How the request stands now, by its newest record known (`STANDING`; "" not known).
    now: str = ""

    @property
    def key(self) -> str:
        r = self.record
        return r.record_id or f"{r.request_id}|{r.action}|{r.at}"


def _applicant(records: Sequence[ApprovalRecord], request_id: str, before: Optional[float]) -> Optional[str]:
    """Who last asked for a request (申請・出し直し) before a time (None: not in these records)."""
    asked = [r for r in records if r.request_id == request_id and r.action in (APPLY, REAPPLY)
             and (before is None or r.at is None or r.at <= before)]
    return max(asked, key=lambda r: r.at or 0).actor if asked else None


def unknown_applicants(records: Sequence[ApprovalRecord], user: str) -> list[str]:
    """
    The requests a まとめ役 acted on (not `user`) whose 申請 is not among
    `records` (asked before the days read): their whole log is read to know
    whether `user` asked for them.
    """
    return sorted({r.request_id for r in records if r.action in TO_APPLICANT and not same(r.actor, user)
                   and _applicant(records, r.request_id, r.at) is None})


def notices(records: Sequence[ApprovalRecord], groups: Sequence[RequestGroup], user: str,
            earlier: Sequence[ApprovalRecord] = ()) -> list[ApprovalNotice]:
    """
    What `user` is told of, newest first: on the requests they asked for,
    what a まとめ役 did (調整・承認・差し戻し・却下); in the groups they approve
    (`coordinates`), what a 申請者 did (申請・出し直し・取り下げ). Their own
    actions are not told. `earlier`: the older log of requests whose 申請 is
    not among `records` (`unknown_applicants`).
    """
    if not user.strip():
        return []
    known = list(records) + [r for r in earlier if r.record_id not in {x.record_id for x in records}]
    out = []
    for r in sorted(records, key=lambda x: x.at or 0, reverse=True):
        if same(r.actor, user):
            continue
        told = ""
        if r.action in TO_APPLICANT:
            who = _applicant(known, r.request_id, r.at)
            if who is not None and same(who, user):
                told = AS_APPLICANT
        elif r.action in TO_COORDINATOR and coordinates(groups, r.group, user):
            told = AS_COORDINATOR
        if told:
            last = latest(known, r.request_id, tuple(STANDING))
            out.append(ApprovalNotice(r, told, STANDING.get(last.action, "") if last else ""))
    return out


def notice_text(n: ApprovalNotice) -> str:
    """The reason or the items changed (「理由・変更」)."""
    r = n.record
    parts = [r.note] if r.note else []
    if r.changes:
        parts.append(changes_text(r.changes))
    return "。".join(parts)
