"""
撮像依頼の承認制 (2026-12-05, core/request/approval.py): who approves (まとめ役 of a group or of one above), what a
save makes of a request's status, and the log (TBL_REQUEST_APPROVAL).
"""
import json
from dataclasses import replace

import pytest

from mikage.core import portal_groups
from mikage.core.request import approval
from mikage.core.request.approval import (
    ADJUST, APPLY, APPROVE, NotAllowed, OWN, REAPPLY, REJECT, RESUME, RETURN, STOP, WITHDRAW, settle,
)
from mikage.core.request.groups import (
    RequestGroup, approvers, coordinated, coordinates, needs_approval, own_choices,
)
from mikage.core.request.model import PENDING, REJECTED, RETURNED, ImagingRequest
from mikage.core.request.store import RequestStoreConfig, attributes_of, DEFAULT_REQUEST_FIELDS, request_of, request_store_of

NOW = 1_790_000_000_000.0
BOX = [[[139.0, 35.0], [139.1, 35.0], [139.1, 35.1], [139.0, 35.1], [139.0, 35.0]]]

GROUPS = [
    RequestGroup("企画部", users=("bucho",), coordinators=("bucho",)),
    RequestGroup("第1課", users=("ta", "tb"), parent="企画部", coordinators=("kacho",)),
    RequestGroup("第2課", users=("tc",), parent="企画部"),
    RequestGroup("総務", users=("td",)),
]


def _req(**kw) -> ImagingRequest:
    base = dict(id="R1", name="港", group="第1課", start=NOW, end=NOW + 7 * 86400000, rings=BOX, object_id=None)
    base.update(kw)
    return ImagingRequest(**base)


def test_who_approves_and_who_must_ask():
    assert approvers(GROUPS, "第1課") == ["第1課", "企画部"]
    assert approvers(GROUPS, "第2課") == ["企画部"]  # none of its own: the nearest above
    assert approvers(GROUPS, "総務") == [] and not needs_approval(GROUPS, "総務")
    assert not needs_approval(GROUPS, "") and not needs_approval(GROUPS, "一覧にない")
    assert coordinates(GROUPS, "第1課", "kacho") and coordinates(GROUPS, "第1課", "bucho")
    assert not coordinates(GROUPS, "第2課", "kacho")  # a 課's まとめ役 does not approve the other 課
    assert coordinated(GROUPS, "bucho") == ["企画部", "第1課", "第2課"]
    assert coordinated(GROUPS, "kacho") == ["第1課"]
    # Choices: a member of a group with approving puts requests only in their own groups (and those they approve).
    assert own_choices(GROUPS, "ta") == ["企画部", "第1課"]
    assert own_choices(GROUPS, "td") is None
    assert own_choices(GROUPS, "kacho") is None  # in no group: any


def test_a_coordinator_group_of_the_portal(monkeypatch):
    groups = [RequestGroup("班", portal_group="p-members", coordinator_group="p-leads")]
    monkeypatch.setattr(portal_groups, "is_member", lambda gid: gid == "p-leads")
    assert coordinates(groups, "班", "anyone") and needs_approval(groups, "班")
    monkeypatch.setattr(portal_groups, "is_member", lambda gid: gid == "p-members")
    assert not coordinates(groups, "班", "anyone")


def test_an_applicants_new_request_waits_and_a_coordinators_goes_at_once():
    s = settle(_req(), None, GROUPS, "ta", NOW)
    assert s.request.status == PENDING and s.record.action == APPLY and not s.request.approved_by
    s = settle(_req(), None, GROUPS, "kacho", NOW)
    assert s.request.status == "有効" and s.record.action == OWN
    assert (s.request.approved_by, s.request.approved_at) == ("kacho", NOW)
    # A group without まとめ役: as always (nothing logged).
    s = settle(_req(group="総務"), None, GROUPS, "td", NOW)
    assert s.request.status == "有効" and s.record is None


def test_decisions_need_a_coordinator_and_a_reason():
    pending = _req(status=PENDING, object_id=3)
    with pytest.raises(NotAllowed):
        settle(pending, pending, GROUPS, "ta", NOW, APPROVE)
    with pytest.raises(NotAllowed):
        settle(pending, pending, GROUPS, "kacho", NOW, RETURN, "")
    s = settle(replace(pending, priority=300), pending, GROUPS, "kacho", NOW, APPROVE)
    assert s.request.status == "有効" and s.request.approved_by == "kacho" and s.record.action == APPROVE
    assert s.record.changes == {"優先度": ["中（500）", "高（300）"]}  # 調整 in the same go
    s = settle(pending, pending, GROUPS, "bucho", NOW, RETURN, "範囲が広い")
    assert s.request.status == RETURNED and s.record.note == "範囲が広い"
    s = settle(pending, pending, GROUPS, "kacho", NOW, REJECT, "重複")
    assert s.request.status == REJECTED


def test_a_coordinator_changing_a_pending_request_adjusts_it():
    pending = _req(status=PENDING, object_id=3)
    s = settle(replace(pending, status="有効", priority=100), pending, GROUPS, "kacho", NOW)
    assert s.request.status == PENDING and s.record.action == ADJUST  # approved only with 承認
    assert settle(pending, pending, GROUPS, "kacho", NOW).record is None
    s = settle(replace(pending, status="停止"), pending, GROUPS, "kacho", NOW)
    assert s.request.status == "停止" and s.record.action == STOP


def test_an_applicant_asks_again_and_takes_back():
    returned = _req(status=RETURNED, object_id=3)
    s = settle(replace(returned, status="有効", priority=300), returned, GROUPS, "ta", NOW)
    assert s.request.status == PENDING and s.record.action == REAPPLY
    s = settle(replace(returned, status="停止"), returned, GROUPS, "ta", NOW)
    assert s.request.status == "停止" and s.record.action == WITHDRAW
    # 差し戻し・却下 are not theirs to choose.
    pending = _req(status=PENDING, object_id=3)
    assert settle(replace(pending, status=REJECTED), pending, GROUPS, "ta", NOW).request.status == PENDING
    rejected = _req(status=REJECTED, object_id=3)
    with pytest.raises(NotAllowed):
        settle(replace(rejected, note="もう一度"), rejected, GROUPS, "ta", NOW)


def test_an_approved_request_changed_in_its_conditions_goes_back_to_pending():
    approved = _req(status="有効", object_id=3, approved_by="kacho", approved_at=NOW - 1)
    s = settle(replace(approved, name="港（北）", note="メモ", management_no="A-1"), approved, GROUPS, "ta", NOW)
    assert s.request.status == "有効" and s.request.approved_by == "kacho" and s.record is None and not s.back_to_pending
    s = settle(replace(approved, end=approved.end + 86400000), approved, GROUPS, "ta", NOW)
    assert s.request.status == PENDING and s.back_to_pending and not s.request.approved_by
    assert s.record.action == APPLY and s.record.note == "承認後の変更" and "期間" in s.record.changes
    moved = [[[x + 0.01, y] for x, y in BOX[0]]]
    assert settle(replace(approved, rings=moved), approved, GROUPS, "ta", NOW).back_to_pending
    # 停止 by its 申請者 keeps the approval; 再開 asks again.
    s = settle(replace(approved, status="停止"), approved, GROUPS, "ta", NOW)
    assert s.request.status == "停止" and s.record.action == STOP and s.request.approved_by == "kacho"
    stopped = s.request
    s = settle(replace(stopped, status="有効"), stopped, GROUPS, "ta", NOW)
    assert s.request.status == PENDING and s.record.note == "再開の申請"
    # The まとめ役's own change stays approved (調整 logged); their 再開 is approved at once.
    s = settle(replace(approved, priority=100), approved, GROUPS, "kacho", NOW)
    assert s.request.status == "有効" and s.record.action == ADJUST
    s = settle(replace(stopped, status="有効"), stopped, GROUPS, "kacho", NOW)
    assert s.request.status == "有効" and s.record.action == RESUME and s.request.approved_by == "kacho"


def test_a_request_moved_to_a_group_without_approving_goes():
    pending = _req(status=PENDING, object_id=3)
    s = settle(replace(pending, group="総務"), pending, GROUPS, "td", NOW)
    assert s.request.status == "有効" and s.record is None


def test_waiting_and_overlapping():
    a = _req(id="A", status=PENDING, updated=2)
    b = _req(id="B", status=PENDING, group="第2課", updated=1)
    c = _req(id="C", status="有効", group="総務")
    far = _req(id="D", status="有効", rings=[[[140, 36], [140.1, 36], [140.1, 36.1], [140, 36]]])
    later = _req(id="E", status="有効", start=NOW + 30 * 86400000, end=NOW + 40 * 86400000)
    assert [r.id for r in approval.waiting([a, b, c], GROUPS, "bucho")] == ["B", "A"]
    assert [r.id for r in approval.waiting([a, b, c], GROUPS, "kacho")] == ["A"]
    assert [r.id for r in approval.overlapping(a, [a, b, c, far, later])] == ["B", "C"]


def test_the_ledger_keeps_who_approved():
    f = DEFAULT_REQUEST_FIELDS
    r = _req(status="有効", approved_by="kacho", approved_at=NOW)
    a = attributes_of(r, f)
    assert a["APPROVED_BY"] == "kacho" and a["APPROVED_AT"] == NOW and a["STATUS"] == "有効"
    back = request_of({**a, "OBJECTID": 1, "STATUS": PENDING}, {"rings": BOX}, f, "OBJECTID")
    assert back.status == PENDING and back.approved_by == "kacho"


def test_the_store_names_its_log():
    problems = []
    store = request_store_of({"url": "https://h/arcgis/rest/services/M/FeatureServer/0",
                              "approvals": "https://h/arcgis/rest/services/M/FeatureServer/52"}, problems, 0)
    assert not problems and store.approvals.endswith("/52") and store.approval_fields["action"] == "ACTION"
    request_store_of({"url": "https://h/arcgis/rest/services/M/FeatureServer/0", "approvals": 3}, problems, 0)
    assert problems and "approvals" in problems[0]


class _Log:
    """A TBL_REQUEST_APPROVAL of the fake server."""

    def __init__(self):
        self.rows = []

    def layer_with(self, url, token, needed):
        names = {"APPROVAL_ID", "REQ_ID", "REQ_NAME", "REQUEST_GROUP", "ACTION", "ACTOR", "ACTED_AT", "NOTE", "CHANGES"}
        return type("I", (), {"field_types": {n: "esriFieldTypeString" for n in names}, "object_id_field": "OBJECTID"})()

    def apply_edits(self, url, adds=(), token=None, **_kw):
        self.rows += [a["attributes"] for a in adds]
        return type("R", (), {"add_results": [{"success": True} for _ in adds]})()

    def query_all(self, url, where, token, **_kw):
        return [{"attributes": r} for r in self.rows if r["REQ_ID"] in where]


def test_the_log_is_written_and_read_back():
    log = _Log()
    store = RequestStoreConfig("台帳", "https://h/arcgis/rest/services/M/FeatureServer/0",
                               approvals="https://h/arcgis/rest/services/M/FeatureServer/52")
    pending = _req(status=PENDING, object_id=3)
    first = settle(_req(), None, GROUPS, "ta", NOW - 10).record
    adjusted = settle(replace(pending, priority=300), pending, GROUPS, "kacho", NOW - 5).record
    sent_back = settle(pending, pending, GROUPS, "kacho", NOW, RETURN, "範囲が広い").record
    assert approval.add_records(log, store, None, [first, adjusted, sent_back]) == 3
    assert json.loads(log.rows[1]["CHANGES"]) == {"優先度": ["中（500）", "高（300）"]}
    records = approval.load_records(log, store, None, ["R1"])
    assert [r.action for r in records] == [RETURN, ADJUST, APPLY]
    returned = replace(pending, status=RETURNED)
    assert approval.state_text(returned, records).endswith(": 範囲が広い")
    assert approval.adjusted(returned, records) == {"優先度": ["中（500）", "高（300）"]}
    assert approval.add_records(log, RequestStoreConfig("台帳", "u"), None, [first]) == 0  # no log: nothing
    assert approval.changes_text({"優先度": ["中（500）", "高（300）"], "範囲": ["矩形", "矩形（形を変更）"]}) == "優先度 中（500）→高（300）、範囲"


def test_who_is_told_of_what():
    """通知 ▸ 依頼: a 申請者 of what まとめ役 did on their requests, a まとめ役 of the 申請 in their groups; not of one's own."""
    from mikage.core.request.approval import AS_APPLICANT, AS_COORDINATOR, notices, unknown_applicants

    pending = _req(status=PENDING, object_id=3)
    asked = settle(_req(), None, GROUPS, "ta", NOW - 30).record
    adjusted = settle(replace(pending, priority=300), pending, GROUPS, "kacho", NOW - 20).record
    approved = settle(pending, pending, GROUPS, "kacho", NOW - 10, APPROVE).record
    other = settle(_req(id="R2", name="空港", group="第2課"), None, GROUPS, "tc", NOW - 5).record
    records = [asked, adjusted, approved, other]

    told = notices(records, GROUPS, "ta")
    assert [(n.record.action, n.told_as, n.now) for n in told] == [(APPROVE, AS_APPLICANT, "承認済み"),
                                                                    (ADJUST, AS_APPLICANT, "承認済み")]
    # 第1課's まとめ役: the 申請 in their group (their own 承認 not told); 第2課's is not theirs.
    assert [(n.record.action, n.told_as) for n in notices(records, GROUPS, "kacho")] == [(APPLY, AS_COORDINATOR)]
    # 企画部's まとめ役 approves both 課 below.
    assert [n.record.request_id for n in notices(records, GROUPS, "bucho")] == ["R2", "R1"]
    assert notices(records, GROUPS, "tb") == [] and notices(records, GROUPS, "") == []
    # The 申請 older than the days read: its log read to know who asked.
    assert unknown_applicants([approved], "ta") == ["R1"] and unknown_applicants(records, "ta") == []
    assert notices([approved], GROUPS, "ta") == []
    assert [n.record.action for n in notices([approved], GROUPS, "ta", earlier=[asked, approved])] == [APPROVE]
    # The days read: those at `since` or later.
    log = _Log()
    store = RequestStoreConfig("台帳", "https://h/arcgis/rest/services/M/FeatureServer/0",
                               approvals="https://h/arcgis/rest/services/M/FeatureServer/52")
    asked_where = []
    log.query_all = lambda url, where, token, **_kw: asked_where.append(where) or []
    approval.load_records(log, store, None, since=NOW)
    approval.load_records(log, store, None, ["R1"], since=NOW)
    assert asked_where[0].startswith("ACTED_AT >= TIMESTAMP '") and " AND (REQ_ID IN ('R1'))" in asked_where[1]
