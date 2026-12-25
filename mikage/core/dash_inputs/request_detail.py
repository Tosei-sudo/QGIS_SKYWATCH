"""
手元用ダッシュボードの部品「撮像依頼の詳細」 (tsudo 2026-12-19: 「選択したら詳細が別コンポーネントでも見れる
といいね」): ほかのパネル（撮像依頼の有効・無効のボード・表・地図）で選んだ依頼の中身を、MIKAGE のフォーム・
「依頼の承認…」と同じ言葉で。見るだけ（書かない）。

* 状態（承認の言葉: 「有効（承認: suzuki 12/10 09:12）」「差し戻し（…）: 理由」）と、申請の中身（新規・承認後の変更…）
* 項目（承認制の ITEMS の順と言葉。空の項目は出さない）
* まとめ役が変えたところ（調整）、重なる依頼（期間が重なり範囲が重なる有効・申請中）、承認の記録（新しい順）
"""
from __future__ import annotations

import math
from typing import Any

from ..request.api import (
    APPROVAL_ITEMS as ITEMS, REQUEST_ACTIVE as ACTIVE, REQUEST_PENDING as PENDING, RequestRepository, approval_adjusted as adjusted,
    approval_item_text as item_text, changes_text, overlapping,
)
from ..esri import quote
from .approval import _text, request_value
from .common import Ask, InputError

LABEL = "撮像依頼の詳細"
#: None of its tables says 機密区分 one row at a time (one over the 表示の上限 as a whole: the page hides the part).
CAPPED = True
#: 項目の文字の上限（範囲の角の座標など）。
ITEM_MOST = 160
#: 出す重なる依頼・承認の記録の上限。
OVERLAPS_MOST, RECORDS_MOST = 20, 50


def _stores(ask: Ask) -> list:
    return list(getattr(ask.config(), "request_stores", None) or [])


def state(ask: Ask) -> dict[str, Any]:
    stores = _stores(ask)
    if not stores:
        raise InputError("撮像依頼の保存先なし（設定ファイルの requestStores）")
    return {"stores": [st.label for st in stores]}


def _clip(text: str) -> str:
    return text if len(text) <= ITEM_MOST else text[:ITEM_MOST - 1] + "…"


def _num(v: Any):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def detail(ask: Ask, body: Any) -> dict[str, Any]:
    """選んだ依頼（body = {id, store（任意）}）の中身。見つからなければ found: False。"""
    body = body if isinstance(body, dict) else {}
    rid = _text(body.get("id"), 100)
    if not rid:
        raise InputError("依頼を選択")
    key = _text(body.get("store"))
    stores = [st for st in _stores(ask) if not key or st.label == key]
    for st in stores:
        repo = RequestRepository(ask.client(), st, None)
        r = repo.requests_of([rid]).get(rid)
        if r is None:
            continue
        records = repo.load_records([rid]) if st.approvals else []
        f = st.fields
        near = repo.load_requests(where=f"{f['status']} IN ({quote(ACTIVE)},{quote(PENDING)})")
        over = overlapping(r, near)
        items = [[label, _clip(item_text(r, k))] for k, label in ITEMS if k != "name" and item_text(r, k).strip()]
        log = sorted((x for x in records if x.request_id == rid), key=lambda x: -(x.at or 0))[:RECORDS_MOST]
        return {
            "found": True, "request": request_value(r, st.label, records, len(over)), "items": items,
            "adjusted": changes_text(adjusted(r, records)),
            "overlaps": [{"id": x.id, "name": x.name or x.id, "group": x.group, "status": x.status} for x in over[:OVERLAPS_MOST]],
            "records": [{"action": x.action, "by": x.actor, "at": _num(x.at), "note": x.note, "changes": changes_text(x.changes)} for x in log],
            "approvals": bool(st.approvals),
        }
    return {"found": False, "id": rid}


ROUTES = {
    ("POST", "/detail"): detail,
}
