"""
手元用ダッシュボードの入力の部品「撮像依頼の承認」 (2026-12-19; 設計方針案の 7、2 段目):
まとめ役が、申請中の撮像依頼を手元で承認・差し戻し・却下する（core/request/approval.py の
承認制。調整（中身を変えてから承認）は QGIS の撮像依頼のフォームで）。

* 承認待ち（`state`）: 撮像依頼の保存先ごとに、この人がまとめ役のチーム（下のチームも）の
  申請中の依頼（古い順）と、申請の中身（新規・承認後の変更・出し直し）、重なる依頼の数。
  まとめ役でない人には承認待ちを出さない（部品は選んだ依頼の状態だけ見せる）。
* 決める（`decide`）: 「依頼の承認…」と同じ。表から読み直した依頼ごとに settle（まとめ役か、
  差し戻し・却下の理由）→ save_requests（ほかの人が先に直した依頼は保存しない）→ 承認の記録。
* 選んだ依頼の状態（`of`）: 「申請中（申請: 佐藤・12/05 10:00）」「有効（承認: …）」と、決められるか。

機能の決まり: 依頼の承認…（撮像依頼・撮像計画の担当）。まとめ役かどうかはチームの表の決まり。
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Optional

from ..esri import quote
from ..request.api import (
    DECISIONS, NEEDS_REASON, REQUEST_ACTIVE as ACTIVE, REQUEST_PENDING as PENDING, ImagingRequest, NotAllowed, RequestRepository,
    approval_text as state_text, asked_text, coordinated, coordinates, overlapping, priority_text, settle, waiting_approval as waiting,
)
from ..util import js_string
from .. import time_display
from .common import Ask, InputError, typed, wrote

LABEL = "撮像依頼の承認"
#: None of its tables says 機密区分 one row at a time (one over the 表示の上限 as a whole: the page hides the part).
CAPPED = True
#: 機能の決まり（core/roles.FEATURES）。
FEATURE = "依頼の承認…"
MAX_IDS = 200
NOTE_MAX = 1000


def _text(v: Any, most: int = 255) -> str:
    return "" if v is None or isinstance(v, (dict, list, bool)) else js_string(v).strip()[:most]


def _body(body: Any) -> dict:
    return body if isinstance(body, dict) else {}


def _stores(ask: Ask) -> list:
    """承認制を使える保存先（チームの表があるもの）。"""
    return [st for st in (getattr(ask.config(), "request_stores", None) or []) if st.groups]


def _store(ask: Ask, key: str):
    stores = _stores(ask)
    found = next((st for st in stores if st.label == key), None) if key else (stores[0] if len(stores) == 1 else None)
    if found is None:
        raise InputError("撮像依頼の保存先が不明（最新を取得）")
    return found


def _day(ms: float) -> str:
    return time_display.text(ms, "%Y/%m/%d") if isinstance(ms, (int, float)) and math.isfinite(ms) else ""


def request_value(r: ImagingRequest, store_label: str, records=(), overlaps: Optional[int] = None, may: bool = False) -> dict[str, Any]:
    """ページに渡す 1 件（言葉はフォーム・「依頼の承認…」と同じ）。"""
    return {
        "store": store_label, "id": r.id, "name": r.name or r.id, "group": r.group, "status": r.status,
        "period": f"{_day(r.start)}〜{_day(r.end)}", "priority": priority_text(r.priority), "requester": r.requester,
        "asked": asked_text(records, r.id), "state": state_text(r, records) or r.status, "updated": r.updated,
        **({"overlaps": overlaps} if overlaps is not None else {}), "mayDecide": may,
    }


def _status_where(store, statuses) -> str:
    f = store.fields
    return f"{f['status']} IN ({','.join(quote(s) for s in statuses)})"


def state(ask: Ask) -> dict[str, Any]:
    """保存先と、決められるか（担当）・決め方。承認待ちは `waiting`。"""
    stores = _stores(ask)
    if not stores:
        raise InputError("撮像依頼の承認制は未使用（設定ファイルの requestStores にチームの表 groups なし）")
    return {"canDecide": ask.env.allows(FEATURE), "stores": [{"label": st.label, "approvals": bool(st.approvals)} for st in stores],
            "decisions": list(DECISIONS), "needsReason": list(NEEDS_REASON)}


def waiting_list(ask: Ask, _body: Any) -> dict[str, Any]:
    """この人がまとめ役のチーム（下のチームも）の申請中の依頼（古い順）と、重なる依頼の数。まとめ役でなければ空。"""
    user = ask.user()
    allowed = bool(ask.env.allows(FEATURE))
    coordinator, rows, notes = [], [], []
    for st in _stores(ask):
        repo = RequestRepository(ask.client(), st, None)
        groups, note = repo.read_groups()
        if note:
            notes.append(f"{st.label}: {note}")
        mine = coordinated(groups or [], user) if allowed else []
        coordinator += [g for g in mine if g not in coordinator]
        if not mine:
            continue
        requests = repo.load_requests(where=_status_where(st, (PENDING, ACTIVE)))
        todo = waiting(requests, groups or [], user)
        records = repo.load_records([r.id for r in todo]) if todo and st.approvals else []
        rows += [request_value(r, st.label, records, len(overlapping(r, requests)), True) for r in todo]
    return {"allowed": allowed, "groups": coordinator, "waiting": rows, "notes": notes}


def _ids(value: Any) -> list[str]:
    ids = [i for i in (_text(x, 100) for x in (value if isinstance(value, list) else [])) if i]
    if len(ids) > MAX_IDS:
        raise InputError(f"1 回に {MAX_IDS} 件まで")
    return list(dict.fromkeys(ids))


def save_sure(repo: Any, requests: list, now: float) -> Any:
    """
    repo.save_requests; those whose answer was lost sent once more (the ledger may hold them already: `pending_update`).
    A 差し戻し in the ledger without its 承認の記録 would leave the reason nowhere (2026-12-28).
    """
    out = repo.save_requests(requests, now)
    unsure = [r for r, _e in out.failed if r.pending_update is not None]
    if unsure:
        refused = [(r, e) for r, e in out.failed if r.pending_update is None]
        again = repo.save_requests(unsure, now)
        out.saved, out.failed = [*out.saved, *again.saved], [*refused, *again.failed]
    return out


def decide(ask: Ask, body: Any) -> dict[str, Any]:
    """承認・差し戻し・却下（body = {store, ids, decision, note}）。表から読み直した依頼ごとに決め、まとめて保存して記録する。"""
    body = _body(body)
    ask.need(FEATURE, "依頼の承認")
    store = _store(ask, _text(body.get("store")))
    decision, note = _text(body.get("decision"), 20), typed(body.get("note"), "理由・コメント", NOTE_MAX)
    if decision not in DECISIONS:
        raise InputError(f"操作は {'・'.join(DECISIONS)} のいずれか")
    if decision in NEEDS_REASON and not note:
        raise InputError(f"{decision}の理由を入力")
    ids = _ids(body.get("ids"))
    if not ids:
        raise InputError("依頼を選択")
    repo = RequestRepository(ask.client(), store, None)
    groups = repo.load_groups()
    found = repo.requests_of(ids)
    user, now = ask.user(), ask.now
    todo, records, refused = [], {}, []
    for i in ids:
        r = found.get(i)
        if r is None:
            refused.append(f"{i}: もうない（削除済みか）")
            continue
        if r.status != PENDING:
            refused.append(f"{r.name or i}: {r.status}（申請中以外）")
            continue
        try:
            s = settle(replace(r), r, groups, user, now, decision, note)
        except NotAllowed as error:
            refused.append(f"{r.name or i}: {error}")
            continue
        todo.append(s.request)
        records[r.id] = s.record
    saved, failed, problem = [], [], ""
    if todo:
        out = save_sure(repo, todo, now)
        saved = list(out.saved)
        failed = [f"{x.name or x.id}: {e}" for x, e in out.failed]
        logged = [records.get(x.id) for x in saved]
        if store.approvals and any(logged):
            try:
                repo.add_records([x for x in logged if x is not None])
            except Exception as error:  # noqa: BLE001 (the requests are saved; the log told missing)
                problem = f"承認の記録は保存不可（{error}）"
    text = f"{decision}: {len(saved)} 件"
    if failed or refused:
        text += f"（できなかったもの {len(failed) + len(refused)} 件: {'、'.join((failed + refused)[:3])}）"
    if problem:
        text += "。" + problem
    if saved:
        ask.env.changed("approval", [x.id for x in saved])
    return {"ok": bool(saved) and not failed and not refused, "saved": [x.id for x in saved], "failed": failed + refused, "text": text,
            "wrote": wrote(store.url, store.approvals) if saved else []}


def of_ids(ask: Ask, body: Any) -> dict[str, Any]:
    """選んだ依頼（ids、保存先 store は任意）の状態と、この人が決められるか。"""
    body = _body(body)
    ids = _ids(body.get("ids"))
    if not ids:
        return {"requests": []}
    key = _text(body.get("store"))
    stores = [_store(ask, key)] if key else _stores(ask)
    user, allowed = ask.user(), bool(ask.env.allows(FEATURE))
    out, left = [], set(ids)
    for st in stores:
        if not left:
            break
        repo = RequestRepository(ask.client(), st, None)
        found = repo.requests_of(sorted(left))
        if not found:
            continue
        groups, _note = repo.read_groups()
        records = repo.load_records(list(found)) if st.approvals else []
        for r in found.values():
            may = allowed and r.status == PENDING and coordinates(groups or [], r.group, user)
            out.append(request_value(r, st.label, records, None, may))
        left -= set(found)
    return {"requests": out, "missing": sorted(left)}


ROUTES = {
    ("POST", "/waiting"): waiting_list,
    ("POST", "/decide"): decide,
    ("POST", "/of"): of_ids,
}
