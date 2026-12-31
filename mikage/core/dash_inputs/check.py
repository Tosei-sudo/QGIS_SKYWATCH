"""
入力「観測記録の確認」 (core/obs/review_flow.py, TBL_OBS_REVIEW; QGIS:
観測記録 ▸ 「記録の確認…」, ui/obs_review_dialog.py): the review queue of the
store 観測記録 records to (確認待ち・確認中, 自分に差し戻し, 確認済み, all),
a review's records with what 点検 said, and 「確認する」 (one's own work
after a warning), 「確認済み」, 「差し戻し」 (why, required) with a word on each
record, 「確認をやめる」 — through 観測記録's book, in its order, as the window
does. Taking and deciding is for those who record (`reviews.decide`).
"""
from __future__ import annotations

from typing import Any

from ..obs.api import ReviewTaken, is_mine, reviews as rv
from .common import Ask, InputError, field_of, text, typed, wrote

LABEL = "観測記録の確認"
FEATURE = "reviews.decide"
#: The lists offered (the window's).
OPEN, RETURNED, DONE, ALL = "open", "returned", "done", "all"
WHICH = [(OPEN, "確認待ち・確認中"), (RETURNED, "自分に差し戻し"), (DONE, "確認済み"), (ALL, "すべて")]
#: The rows' colours by state (the window's).
STATE_COLORS = {rv.WAITING: "#fef3c7", rv.REVIEWING: "#dbeafe", rv.RETURNED: "#fee2e2", rv.DONE: "#dcfce7"}
#: Reviews listed at most.
MOST = 300
SELF_QUESTION = "自分の記録の確認になる。確認者が本人であることは確認の記録に残る。続行しますか？"


def _book(ask: Ask):
    book = ask.book()
    if getattr(book, "reviews", None) is None:
        raise InputError("この保存先は記録の確認の対象外（設定ファイルの observationStores[].reviews）")
    return book


def state(ask: Ask) -> dict[str, Any]:
    _book(ask)
    return {"canDecide": ask.env.allows(FEATURE), "which": [list(w) for w in WHICH], "colors": dict(STATE_COLORS)}


def _value(ask: Ask, r) -> dict[str, Any]:
    names = ask.env.names()
    return {
        "id": r.id, "label": r.label, "imageId": r.image_id, "imageName": r.image_name, "area": r.area_name or r.area_id,
        "subjects": list(r.subjects), "state": r.state, "self": r.self_review, "submittedAt": r.submitted_at, "reviewer": r.reviewer,
        "takenAt": r.taken_at, "doneAt": r.done_at, "records": len(r.record_ids), "previous": bool(r.previous),
        "holding": r.state == rv.REVIEWING and bool(r.reviewer) and is_mine(r.reviewer, names), "own": r.reviewed_by_self(names),
    }


def listed(ask: Ask, body: Any) -> dict[str, Any]:
    """The list ({which}: open, returned, done or all), the newest first."""
    book = _book(ask)
    which = text(field_of(body, "which"), 20)
    which = which if which in dict(WHICH) else OPEN
    f = book.reviews.config.fields
    where = {OPEN: f"{f['state']} IN ('{rv.WAITING}','{rv.REVIEWING}')", DONE: f"{f['state']} = '{rv.DONE}'"}.get(which, "1=1")
    rows = ask.env.run("確認の記録の取得", lambda b: b.reviews.find(where))
    if which == RETURNED:
        rows = book.returned_to(rows, ask.env.names())
    return {"which": which, "items": [_value(ask, r) for r in rows[:MOST]], "more": len(rows) > MOST}


def _review(ask: Ask, body: Any):
    book = _book(ask)
    review_id = text(field_of(body, "id"), 200)
    if not review_id:
        raise InputError("確認の記録の ID なし")
    r = ask.env.run("確認の記録の取得", lambda b: b.reviews.get(review_id))
    if r is None:
        raise InputError("確認の記録が見つからない（削除済みの可能性。最新を取得）")
    return book, r


def _detail(ask: Ask, r) -> list[str]:
    lines = []
    if r.check_notes:
        notes = r.check_notes.replace("\n", " / ")
        lines.append(notes if notes.startswith("点検") else f"点検: {notes}")
    if r.note:
        lines.append("メモ: " + r.note.replace("\n", " / "))
    if r.previous:
        lines.append("差し戻し後の再提出")
    if r.self_review or (r.state == rv.REVIEWING and r.reviewed_by_self(ask.env.names())):
        lines.append("注意: 確認される本人による確認")
    return lines


def records(ask: Ask, body: Any) -> dict[str, Any]:
    """A review's records ({id}) with the word on each, and what 点検 said and why it was sent back."""
    _book_, r = _review(ask, body)
    ids = list(r.record_ids)
    found = ask.env.run("確認する記録の取得", lambda b: b.read_ids(ids)) if ids else []
    return {
        "review": _value(ask, r), "detail": _detail(ask, r),
        "records": [{"id": o.id, "name": o.object_name, "kind": o.kind, "readKind": o.read_kind if o.read_kind != o.kind else "",
                     "activity": o.activity, "by": o.recorded_by or "", "finding": r.findings.get(o.id, ""), "imageId": o.image_id,
                     "imageName": o.image_name} for o in found],
        "missing": len(ids) - len(found),
    }


def act(ask: Ask, body: Any) -> dict[str, Any]:
    """
    {id, act: take | done | return | release, note, findings {record id: text},
    self: true (one's own work, after the warning)}: the review as it is now.
    """
    book, r = _review(ask, body)
    what = text(field_of(body, "act"), 20)
    note = typed(field_of(body, "note"), "メモ", 2000)
    given = field_of(body, "findings")
    findings = {k: typed(v, "指摘", 2000) for k, v in (given.items() if isinstance(given, dict) else []) if k in r.record_ids and text(v)}
    names = ask.env.names()
    holding = r.state == rv.REVIEWING and bool(r.reviewer) and is_mine(r.reviewer, names)
    if what == "take":
        ask.need(FEATURE, "記録の確認")
        if r.state != rv.WAITING:
            raise InputError(f"{r.reviewer + ' さんが' if r.reviewer else ''}{r.state}にしている（最新を取得）")
        own = r.reviewed_by_self(names)
        if own and field_of(body, "self") is not True:
            return {"ok": False, "confirm": SELF_QUESTION, "review": _value(ask, r)}
        label, work, said = "確認の開始", (lambda b: b.take_review(r, own)), f"確認中: {r.label}"
    elif what in ("done", "return", "release"):
        ask.need(FEATURE, "記録の確認")
        if not holding:
            raise InputError("自分が確認中の記録ではない（最新を取得）")
        if what == "done":
            label, work, said = "確認済み", (lambda b: b.finish_review(r, findings, note)), f"確認済み: {r.label}"
        elif what == "return":
            if not note:
                raise InputError("差し戻しの理由を入力")
            label, work, said = "差し戻し", (lambda b: b.return_review(r, note, findings)), f"差し戻し: {r.label}"
        else:
            label, work, said = "確認を中止", (lambda b: b.release_review(r)), f"確認待ちに戻した: {r.label}"
    else:
        raise InputError("操作が不明（take・done・return・release）")
    try:
        after = ask.env.run(label, work)
    except ReviewTaken as error:
        raise InputError(str(error)) from None
    ask.env.changed("check", [r.image_id] if r.image_id else [])
    store_url = getattr(getattr(book.store, "config", None), "url", None)
    return {"ok": True, "message": said, "review": _value(ask, after if after is not None else r),
            "wrote": wrote(book.reviews.config.url, store_url if what != "take" and what != "release" else None)}


def open_image(ask: Ask, body: Any) -> dict[str, Any]:
    """「画像を開く」 ({id, record?}): MIKAGE goes to the review's image (opened when not open), on the record when given."""
    _book_, r = _review(ask, body)
    if not r.image_id:
        raise InputError("画像のない確認の記録")
    record = text(field_of(body, "record"), 200)
    return ask.env.command("review", {"imageId": r.image_id, "imageName": r.image_name,
                                      "recordId": record if record in r.record_ids else ""})


ROUTES = {("POST", "/list"): listed, ("POST", "/records"): records, ("POST", "/act"): act, ("POST", "/open"): open_image}
