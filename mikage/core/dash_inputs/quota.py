"""
手元用ダッシュボードの入力の部品「年間撮像上限」 (tsudo 2026-12-19: 案 7 「年間上限の調整: チームごとの
残りを見ながら配分を移す」に「3と7いいかも」、確認カード「この方針で作る」): 上限ごとの撮像済み・見込み・
残り・ペースと、チームの配分・使用・残り。チームの残りを別のチームへドラッグして移す。

* 一覧（`list`）: 年（去年・今年・来年）の上限ごとに、上限の帯（撮像済み・見込み・残り）・ペースと、
  チームの行（配分のあるチーム、配分のないチームはどの配分から使うか、未配分）。数え方は MIKAGE の
  「年間撮像上限…」・撮像計画の計算と同じ（core/request/quota.py の read_quota_data・Usage・TeamUse）。
  下に配分の記録（その年）。
* 移す（`move`）: あるチーム（か未配分）の残りから別のチーム（か未配分）へ枚数と理由。決まりは
  quota.plan_move（移せるのは残りまで）。設定（`set`）: その年のチームの配分をまとめて（合計は上限 −
  当初の消費枚数まで。空はそのチームの配分をなくす）。どちらも表を読み直してから決めて、配分の表
  （shares.save_shares）と配分の記録に書く。去年の配分は変えない。

機能の決まり: 年間撮像上限…（撮像計画の担当。見るのも同じ）。チームの配分の表（requestStores[].quotaShares）
がなければ見るだけ。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from ..plan.api import plain
from ..request.api import (
    JST, SHARE_MOVE, SHARE_SET, UNSHARED_WORD, RequestRepository, ShareError, ShareLog, add_share_log, group_tree,
    load_share_log, plan_share_move, plan_share_set, read_quota_data, save_shares, shares_text, team_key,
)
from .common import Ask, InputError, field_of, text, typed, whole, wrote

LABEL = "年間撮像上限"
FEATURE = "年間撮像上限…"
#: None of its tables says 機密区分 one row at a time (one over the 表示の上限 as a whole: the page hides the part).
CAPPED = True
#: The years offered: last year, this year, next year (offset from today's).
YEARS = (-1, 0, 1)
#: The log rows shown at most.
LOG_MOST = 50
#: A reason kept this long at most.
REASON_MAX = 1000


def _stores(ask: Ask) -> list:
    """The request stores with a quotas table."""
    return [st for st in (getattr(ask.config(), "request_stores", None) or []) if st.quotas]


def _store(ask: Ask, key: str):
    stores = _stores(ask)
    found = next((st for st in stores if st.label == key), None) if key else (stores[0] if stores else None)
    if found is None:
        raise InputError("年間撮像上限の保存先が不明（最新を取得）")
    return found


def _today(now: float) -> date:
    return datetime.fromtimestamp(now / 1000, tz=JST).date()


def _day(now: float, offset: int) -> date:
    """Today (JST) `offset` years on (28 February for a 29th)."""
    t = _today(now)
    return date(t.year + offset, t.month, min(t.day, 28) if t.month == 2 else t.day)


def _year(body: Any) -> int:
    y = whole(field_of(body, "year"))
    return y if y in YEARS else 0


def state(ask: Ask) -> dict[str, Any]:
    """保存先（チームの配分の表があるか）と、移せるか（担当）。"""
    stores = _stores(ask)
    if not stores:
        raise InputError("年間撮像上限は未使用（設定ファイルの requestStores に quotas なし）")
    return {"canMove": ask.env.allows(FEATURE), "years": list(YEARS),
            "stores": [{"label": st.label, "shares": bool(st.quota_shares), "log": bool(st.quota_log)} for st in stores]}


def _teams(repo) -> tuple[list[dict], list[str], str]:
    """The teams in the tree's order ({name, depth, active}), their names, and why the table could not be read."""
    groups, note = repo.read_groups()
    rows = [{"name": g.name, "depth": depth, "active": g.active} for g, depth in group_tree(groups or [])]
    return rows, [r["name"] for r in rows], note


def _quota_value(u, day: date, teams: list[dict], editable: bool) -> dict[str, Any]:
    """上限 1 つ（帯・ペース・チームの行）。"""
    q = u.quota
    at = min(day, u.window.last)
    pace = u.pace(at) if day >= u.window.first else None
    out: dict[str, Any] = {
        "sensor": q.sensor, "mode": q.mode, "label": q.label, "limit": q.limit, "period": u.window.text,
        "first": u.window.first.isoformat(), "last": u.window.last.isoformat(), "initial": u.initial, "used": u.used,
        "pending": u.pending, "uncounted": u.uncounted, "consumed": u.consumed, "remaining": u.remaining,
        "pace": None if pace is None else round(pace, 3), "ahead": bool(pace is not None and u.ahead(at)),
        "paceText": u.pace_text(at) if day >= u.window.first else "", "note": q.note, "shots": len(u.shots),
        "shared": bool(u.shares), "teams": [], "pools": [],
    }
    if q.limit is None:
        return out
    # What each team itself used (its pool may be a team above, or 未配分).
    own: dict[str, list] = {}
    for s in u.shots:
        if s.replanned:
            continue
        mine = own.setdefault(team_key(s.team), [s.team, 0, 0])
        if s.state == "撮像済み":
            mine[1] += s.counted
        elif s.state == "見込み":
            mine[2] += s.counted
    pools = u.teams
    if pools:
        out["pools"] = [{"team": p.team, "word": p.word, "share": p.share, "used": p.used, "pending": p.pending,
                         "remaining": p.remaining} for p in pools]
    else:
        # No shares yet: everything is 未配分 (what is left of the limit).
        out["pools"] = [{"team": "", "word": UNSHARED_WORD, "share": q.limit - u.initial, "used": u.used, "pending": u.pending,
                         "remaining": u.remaining}]
    names = [t["name"] for t in teams if t["active"]]
    for t in list(u.shares) + [v[0] for v in own.values() if v[0]]:
        if not any(team_key(t) == team_key(n) for n in names):
            names.append(t)
    depth = {team_key(t["name"]): t["depth"] for t in teams}
    for name in names:
        key = team_key(name)
        share = next((n for t, n in u.shares.items() if team_key(t) == key), None)
        used = own.get(key, [name, 0, 0])
        pool = u.pool_name(name) if pools else ""
        row = {"team": name, "depth": depth.get(key, 0), "share": share, "ownUsed": used[1], "ownPending": used[2], "pool": pool}
        if share is not None:
            p = u.pool_of(name)
            row.update(used=p.used, pending=p.pending, remaining=p.remaining)
        out["teams"].append(row)
    nobody = own.get("", ["", 0, 0])
    out["noTeam"] = {"used": nobody[1], "pending": nobody[2]}
    out["editable"] = editable
    return out


def listed(ask: Ask, body: Any) -> dict[str, Any]:
    """年の上限ごとの帯とチームの行、配分の記録。"""
    ask.need(FEATURE, "年間撮像上限")
    store = _store(ask, text(field_of(body, "store"), 200))
    offset = _year(body)
    sensor = text(field_of(body, "sensor"), 255)
    day = _day(ask.now, offset)
    repo = RequestRepository(ask.client(), store, None)
    data = read_quota_data(ask.client(), store, None, [day])
    teams, _names, note = _teams(repo) if store.groups else ([], [], "")
    editable = bool(store.quota_shares) and offset >= 0 and ask.env.allows(FEATURE)
    usages = [u for u in data.usages(day) if not sensor or plain(u.quota.sensor) == plain(sensor)]
    log = []
    if store.quota_log:
        firsts = {u.window.first for u in usages}
        try:
            for first in sorted(firsts):
                log += [e for e in load_share_log(ask.client(), store, None, first, most=LOG_MOST)
                        if any(e.of(u.quota.sensor, u.quota.mode, u.window.first) for u in usages)]
        except Exception as error:  # noqa: BLE001 (the quotas are shown without the log)
            data.problems.append(f"配分の記録の取得に失敗: {error}")
    log.sort(key=lambda e: -(e.at or 0))
    return {
        "store": store.label, "year": offset, "day": day.isoformat(), "sensors": sorted({q.sensor for q in data.quotas}, key=str.casefold),
        "quotas": [_quota_value(u, day, teams, editable) for u in usages],
        "teams": teams, "shares": bool(store.quota_shares), "editable": editable,
        "log": [{"at": e.at, "actor": e.actor, "action": e.action, "text": e.text(), "sensor": e.sensor, "mode": e.mode,
                 "from": e.from_team, "to": e.to_team, "scenes": e.scenes, "reason": e.reason} for e in log[:LOG_MOST]],
        "problems": [p for p in [*data.problems, note] if p],
    }


def _usage(ask: Ask, store, body: Any):
    """The quota the page names (sensor, mode) on its year, read again; with the teams' names."""
    offset = _year(body)
    if offset < 0:
        raise InputError("去年の配分は変更不可")
    if not store.quota_shares:
        raise InputError("チームの配分の表なし（管理者に連絡: requestStores[].quotaShares）")
    sensor, mode = text(field_of(body, "sensor"), 255), text(field_of(body, "mode"), 255)
    day = _day(ask.now, offset)
    data = read_quota_data(ask.client(), store, None, [day])
    u = next((u for u in data.usages(day) if plain(u.quota.sensor) == plain(sensor) and plain(u.quota.mode) == plain(mode)), None)
    if u is None:
        raise InputError(f"年間撮像上限「{sensor}（{mode or '全モード'}）」なし（最新を取得）")
    _rows, names, _note = _teams(RequestRepository(ask.client(), store, None)) if store.groups else ([], [], "")
    return u, names


def _write(ask: Ask, store, u, changes: dict, entry: ShareLog, said: str) -> dict[str, Any]:
    try:
        save_shares(ask.client(), store, None, u.quota.sensor, u.quota.mode, u.window.first, changes)
    except ShareError as error:
        raise InputError(str(error)) from error
    problem = ""
    if store.quota_log:
        try:
            add_share_log(ask.client(), store, None, [entry])
        except Exception as error:  # noqa: BLE001 (the shares are saved; the log told missing)
            problem = f"配分の記録は保存不可（{error}）"
    return {"ok": not problem, "text": said + (f"。{problem}" if problem else ""), "shares": changes,
            "wrote": wrote(store.quota_shares, store.quota_log if not problem else None)}


def move(ask: Ask, body: Any) -> dict[str, Any]:
    """あるチーム（"" は未配分）の残りから別のチームへ（body = {store, year, sensor, mode, from, to, scenes, reason}）。"""
    ask.need(FEATURE, "配分を移すの")
    store = _store(ask, text(field_of(body, "store"), 200))
    user = ask.user()
    u, names = _usage(ask, store, body)
    source, target = text(field_of(body, "from"), 255), text(field_of(body, "to"), 255)
    scenes = field_of(body, "scenes")
    reason = typed(field_of(body, "reason"), "理由", REASON_MAX)
    # 移したのに答えが届かず、もう一度押したとき: 配分がもう移したあとの枚数なら、2 回移さない（記録だけ足す）
    moved = ask.made(dict)
    if ask.again and moved and all((u.shares.get(t) or 0) == n for t, n in moved.items()):
        changes = dict(moved)
    else:
        try:
            changes = plan_share_move(u, source, target, scenes, names)
        except ShareError as error:
            raise InputError(str(error)) from error
        moved.clear()
        moved.update(changes)
    n = whole(scenes) or 0
    names_of = {team_key(t): t for t in changes}
    src = names_of.get(team_key(source), source)
    dst = names_of.get(team_key(target), target)
    entry = ShareLog(SHARE_MOVE, u.quota.sensor, u.quota.mode, u.window.first, src, dst, n, reason=reason, actor=user, at=float(ask.now))
    out = _write(ask, store, u, changes, entry, f"{src or UNSHARED_WORD} → {dst or UNSHARED_WORD} {n} 枚（{u.quota.label}）")
    ask.env.changed("quota", [u.quota.label])
    return out


def set_shares(ask: Ask, body: Any) -> dict[str, Any]:
    """その年のチームの配分をまとめて（body = {store, year, sensor, mode, shares: {チーム: 枚数か null}, reason}）。"""
    ask.need(FEATURE, "配分の設定")
    store = _store(ask, text(field_of(body, "store"), 200))
    user = ask.user()
    u, names = _usage(ask, store, body)
    given = field_of(body, "shares")
    if not isinstance(given, dict) or not given:
        raise InputError("チームの配分なし")
    if len(given) > 200:
        raise InputError("チームは 200 まで")
    wanted = {text(k, 255): v for k, v in given.items() if text(k, 255)}
    try:
        changes = plan_share_set(u, wanted, names)
    except ShareError as error:
        raise InputError(str(error)) from error
    if not changes:
        return {"ok": True, "text": "変更なし", "shares": {}, "wrote": []}
    after = dict(u.shares)
    for t, n in changes.items():
        if n is None:
            after.pop(t, None)
        else:
            after[t] = n
    order = {team_key(t): i for i, t in enumerate(names)}
    after = dict(sorted(after.items(), key=lambda x: (order.get(team_key(x[0]), len(order)), x[0])))
    reason = typed(field_of(body, "reason"), "理由", REASON_MAX)
    entry = ShareLog(SHARE_SET, u.quota.sensor, u.quota.mode, u.window.first, shares=shares_text(after), reason=reason, actor=user,
                     at=float(ask.now))
    out = _write(ask, store, u, changes, entry, f"年の配分を設定（{u.quota.label} {shares_text(after)}）")
    ask.env.changed("quota", [u.quota.label])
    return out


ROUTES = {
    ("POST", "/list"): listed,
    ("POST", "/move"): move,
    ("POST", "/set"): set_shares,
}
