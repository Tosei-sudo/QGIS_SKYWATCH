"""
手元用ダッシュボードの入力の部品「撮像依頼の有効・無効」 (tsudo 2026-12-19: 「ドラッグアンドドロップで、撮像依頼の
有効無効を切り替えるコンポーネント…使うのは撮像依頼の承認者で、２列２行あって、ドラフト、有効、下に無効が
２列にまたがる」; 無効は「全部出すと大変そうだから工夫」; 差し戻しは「申請中の下に差し戻しの帯」): まとめ役のボード。

* 枠（`board`）: この人がまとめ役のチーム（下のチームも）の依頼を、申請中・差し戻し（申請中の下の帯）・有効・無効に。
  無効は再開できる停止（期間が今日以降）だけ。期間の終わった停止と完了は出さず、却下は直近 30 日の一覧（数と見るだけ）。
* 動かす（`move`）: カードを落とした枠へ。決まりは core/request/approval.py の承認制そのまま（settle）:
  申請中 → 有効 = 承認、申請中 → 差し戻し = 差し戻し（理由）、申請中 → 無効 = 却下（理由）、有効 → 無効 = 停止、
  停止 → 有効 = 再開。ほかの動き（承認済みを申請中・差し戻しへ、差し戻し中・却下済みのもの）は理由つきで断る。
  ページが読んだときの更新日時（`seen`）と表の今が違えば、ほかの人が先に変えたので保存しない。

機能の決まり: 依頼の承認…（撮像依頼の承認と同じ）。まとめ役かどうかはチームの表の決まり。
"""
from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime
from typing import Any, Optional

from ..esri import quote
from ..request.api import (
    APPROVAL_STOP as STOP, APPROVE, JST, REJECT, REQUEST_ACTIVE as ACTIVE, REQUEST_PENDING as PENDING, REQUEST_REJECTED as REJECTED,
    REQUEST_RETURNED as RETURNED, REQUEST_STOPPED as STOPPED, SEND_BACK as RETURN, NotAllowed, RequestRepository, below, coordinated,
    coordinates, latest_approval as latest, overlapping, same, save_sure, settle,
)
from ..sql import timestamp
from .approval import FEATURE, MAX_IDS, NOTE_MAX, _store, _stores, _text, request_value
from .common import Ask, InputError, typed, wrote

LABEL = "撮像依頼の有効・無効"
#: None of its tables says 機密区分 one row at a time (one over the 表示の上限 as a whole: the page hides the part).
CAPPED = True
#: 却下を出す日数（数と一覧だけ。却下は変えられない）。
REJECTED_DAYS = 30
#: 枠ごとの上限（多すぎるときは古いものを出さない）。
MOST = 1000
#: 枠（ページの名前）と、その枠の状態。
LANES = {"draft": PENDING, "returned": RETURNED, "active": ACTIVE, "off": STOPPED}
LANE_WORDS = {"draft": "申請中", "returned": "差し戻し", "active": "有効", "off": "無効"}
#: (今の状態, 落とした枠) → (承認の決定, なる状態)。決定が None は状態の保存（停止・再開）。
MOVES = {
    (PENDING, "active"): (APPROVE, ACTIVE),
    (PENDING, "returned"): (RETURN, RETURNED),
    (PENDING, "off"): (REJECT, REJECTED),
    (ACTIVE, "off"): (None, STOPPED),
    (STOPPED, "active"): (None, ACTIVE),
}
#: 動かせない理由（今の状態ごと。ないものは「<状態>から<枠>へは不可」）。
REFUSALS = {
    (ACTIVE, "draft"): "承認済みは申請中への変更不可（停止する場合は無効へ）",
    (ACTIVE, "returned"): "承認済みは差し戻し不可（停止する場合は無効へ）",
    (STOPPED, "draft"): "停止中は申請中への変更不可（再開は有効へ）",
    (STOPPED, "returned"): "停止中は差し戻し不可（再開は有効へ）",
}


def _body(body: Any) -> dict:
    return body if isinstance(body, dict) else {}


def _ids(value: Any) -> list[str]:
    ids = [i for i in (_text(x, 100) for x in (value if isinstance(value, list) else [])) if i]
    if len(ids) > MAX_IDS:
        raise InputError(f"1 回に {MAX_IDS} 件まで")
    return list(dict.fromkeys(ids))


def _today(now: float) -> float:
    """今日（日本時間）の始まり（ms）。"""
    d = datetime.fromtimestamp(now / 1000, tz=JST)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def state(ask: Ask) -> dict[str, Any]:
    """保存先と、動かせるか（担当）。"""
    stores = _stores(ask)
    if not stores:
        raise InputError("撮像依頼の承認制は未使用（設定ファイルの requestStores にチームの表 groups なし）")
    return {"canMove": ask.env.allows(FEATURE), "stores": [{"label": st.label, "approvals": bool(st.approvals)} for st in stores],
            "lanes": dict(LANE_WORDS), "rejectedDays": REJECTED_DAYS}


def _card(r, label: str, lane: str, records, overlaps: Optional[int] = None) -> dict[str, Any]:
    """カード 1 枚（承認の部品と同じ値に、枠・終わり・承認・停止・差し戻しの理由を足す）。"""
    out = request_value(r, label, records, overlaps, True)
    out.update({"lane": lane, "end": _num(r.end), "approvedBy": r.approved_by or "", "approvedAt": _num(r.approved_at)})
    if lane == "returned":
        x = latest(records, r.id, (RETURN,))
        out.update({"reason": x.note if x else "", "by": x.actor if x else "", "at": _num(x.at) if x else None})
    elif lane == "off":
        x = latest(records, r.id, (STOP,))
        out.update({"by": x.actor if x else "", "at": _num(x.at) if x else _num(r.updated)})
    return out


def board(ask: Ask, _body_: Any) -> dict[str, Any]:
    """この人がまとめ役のチーム（下のチームも）の依頼を枠ごとに。まとめ役でなければ空。"""
    user = ask.user()
    allowed = bool(ask.env.allows(FEATURE))
    today = _today(ask.now)
    since = ask.now - REJECTED_DAYS * 86400000
    lanes: dict[str, list] = {k: [] for k in LANES}
    more = {k: False for k in LANES}
    teams: list[dict] = []
    rejected: list[dict] = []
    notes: list[str] = []
    for st in _stores(ask):
        repo = RequestRepository(ask.client(), st, None)
        groups, note = repo.read_groups()
        if note:
            notes.append(f"{st.label}: {note}")
        groups = groups or []
        mine = coordinated(groups, user) if allowed else []
        for name in mine:
            if not any(same(t["name"], name) for t in teams):
                teams.append({"name": name, "under": [name, *below(groups, name)]})
        if not mine:
            continue
        f = st.fields
        requests = repo.load_requests(where=f"{f['status']} IN ({','.join(quote(s) for s in LANES.values())})")
        ours = [r for r in requests if coordinates(groups, r.group, user)]
        shown = {k: [r for r in ours if r.status == s] for k, s in LANES.items()}
        # 無効: 再開できる停止だけ（期間が今日以降。終わりなしも）
        shown["off"] = [r for r in shown["off"] if not math.isfinite(r.end) or r.end >= today]
        shown["draft"].sort(key=lambda r: (r.updated or 0, r.name))
        shown["returned"].sort(key=lambda r: -(r.updated or 0))
        shown["active"].sort(key=lambda r: (r.end if math.isfinite(r.end) else math.inf, r.name))
        shown["off"].sort(key=lambda r: -(r.updated or 0))
        for k in LANES:
            more[k] = more[k] or len(shown[k]) > MOST
            shown[k] = shown[k][:MOST]
        back = [x for x in repo.load_requests(where=f"{f['status']} = {quote(REJECTED)} AND {f['updated']} >= {timestamp(since)}")
                if coordinates(groups, x.group, user)]
        logged = [r.id for k in ("draft", "returned", "off") for r in shown[k]] + [x.id for x in back]
        records = repo.load_records(logged) if logged and st.approvals else []
        for k in LANES:
            lanes[k] += [_card(r, st.label, k, records, len(overlapping(r, requests)) if k == "draft" else None) for r in shown[k]]
        for x in sorted(back, key=lambda x: -(x.updated or 0)):
            why = latest(records, x.id, (REJECT,))
            rejected.append({"store": st.label, "id": x.id, "name": x.name or x.id, "group": x.group, "requester": x.requester,
                             "reason": why.note if why else "", "by": why.actor if why else "", "at": _num(why.at) if why else _num(x.updated)})
    return {"allowed": allowed, "groups": [t["name"] for t in teams], "teams": teams, "lanes": lanes, "more": more,
            "rejected": rejected[:MOST], "rejectedDays": REJECTED_DAYS, "notes": notes}


def move(ask: Ask, body: Any) -> dict[str, Any]:
    """
    カードを枠へ（body = {store, ids, to, note, seen: {id: 読んだときの更新日時}}）。表から読み直した依頼ごとに、
    承認制の決まり（settle）で決めて、まとめて保存し、承認の記録を残す。
    """
    body = _body(body)
    ask.need(FEATURE, "撮像依頼の有効・無効")
    store = _store(ask, _text(body.get("store")))
    to = _text(body.get("to"), 20)
    if to not in LANES:
        raise InputError(f"枠は {'・'.join(LANE_WORDS.values())} のいずれか")
    ids = _ids(body.get("ids"))
    if not ids:
        raise InputError("依頼を選択")
    note = typed(body.get("note"), "理由", NOTE_MAX)
    seen = body.get("seen") if isinstance(body.get("seen"), dict) else {}
    repo = RequestRepository(ask.client(), store, None)
    groups = repo.load_groups()
    found = repo.requests_of(ids)
    user, now = ask.user(), ask.now
    asks_reason = [found[i] for i in ids if i in found and MOVES.get((found[i].status, to), (None,))[0] in (RETURN, REJECT)]
    if asks_reason and not note:
        decision = MOVES[(asks_reason[0].status, to)][0]
        raise InputError(f"{decision}の理由を入力")
    todo, records, refused = [], {}, []
    for i in ids:
        r = found.get(i)
        if r is None:
            refused.append(f"{i}: なし（削除済みの可能性）")
            continue
        name = r.name or i
        if r.status == LANES[to]:
            continue
        was = _num(seen.get(i))
        if was is not None and r.updated is not None and abs(was - r.updated) >= 1:
            refused.append(f"{name}: 他の人が先に変更（最新を取得）")
            continue
        if not coordinates(groups, r.group, user):
            refused.append(f"{name}: 「{r.group or 'チームなし'}」のまとめ役以外")
            continue
        how = MOVES.get((r.status, to))
        if how is None:
            why = (REFUSALS.get((r.status, to)) or ("却下済みは変更不可" if r.status == REJECTED else "")
                   or ("差し戻し中（申請者の再申請待ち）" if r.status == RETURNED else "") or f"{r.status}から{LANE_WORDS[to]}へは不可")
            refused.append(f"{name}: {why}")
            continue
        decision, becomes = how
        try:
            s = settle(replace(r), r, groups, user, now, decision, note) if decision else settle(replace(r, status=becomes), r, groups, user, now)
        except NotAllowed as error:
            refused.append(f"{name}: {error}")
            continue
        if s.request.status != becomes:
            refused.append(f"{name}: {LANE_WORDS[to]}へは不可（{s.request.status}のまま）")
            continue
        todo.append(s.request)
        if s.record is not None:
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
    done = {x.id: x.status for x in saved}
    text = f"{LANE_WORDS[to]}へ: {len(saved)} 件"
    if failed or refused:
        text += f"（できなかったもの {len(failed) + len(refused)} 件: {'、'.join((failed + refused)[:3])}）"
    if problem:
        text += "。" + problem
    if saved:
        ask.env.changed("request_board", list(done))
    return {"ok": bool(saved) and not failed and not refused, "saved": list(done), "status": done, "failed": failed + refused, "text": text,
            "wrote": wrote(store.url, store.approvals) if saved else []}


ROUTES = {
    ("POST", "/board"): board,
    ("POST", "/move"): move,
}
