"""
手元用ダッシュボードの入力部品「撮像依頼（簡易）」 (tsudo 2026-12-19, 3 段目): a new 臨時 request
(期間内 1 回) made on the page, saved as 撮像依頼's 「新規」 saves one (approval.settle: 申請中 in
a team with まとめ役, 有効 at once for their own; the action logged), into a ledger of the settings
file (`requestStores`, the first unless another is chosen) and its teams; MIKAGE's 撮像依頼 dock
reads it again once saved.

* The area: one drawn on a map panel (WGS 84 rings), or a 共有の関心地域 chosen (its name, shape,
  担当グループ and 重要度 as 「地域から…」 takes them, the request following the area's shape).
* The satellites: checks in the tree of 撮像計画 (kind → series → satellite → mode), written as the
  form writes them (core/request/pick.picked).
* Only what the page shows is set: 名前・チーム・種別・期間・重要度・衛星・範囲・管理番号・備考; the
  rest stays as a new request has it (any angle, any time). Changing a request stays in QGIS.
* For those who ask for pictures or plan (`requests.edit`), as in QGIS.
"""
from __future__ import annotations

import dataclasses
import math
import re
from datetime import date
from typing import Any, Optional, Sequence

from ..plan.api import SatelliteChoice
from ..request.api import (
    PRIORITY_LEVELS, REQUEST_KINDS as KINDS, REQUEST_PENDING as PENDING, TEXT_MAX, ImagingRequest, NotAllowed, Picked, RequestRepository, day_bounds, direct, first_group,
    from_area, jst_day, needs_approval, new_request_id, offered, own_choices, picked, same, settle, summary,
)
from ..named_areas import areas_by_id, settings_for as named_areas_of
from ..users import load_user
from .common import Ask, InputError, field_of, text, typed, wrote
from .sats import satellites

LABEL = "撮像依頼（簡易）"
#: Without the satellites over the 表示の上限 (sats.satellites).
CAPPED = True
FEATURE = "requests.edit"
#: The most vertices an area drawn may have, and the longest period (days).
MOST_POINTS, MOST_DAYS = 20_000, 3660
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def level_value(name: str) -> int:
    """The value a 重要度 stands for (中 → 500), as the form's."""
    return next((v for n, _, _, v in PRIORITY_LEVELS if n == name), 500)


class RequestInputError(InputError):
    """What the page sent cannot be saved (told as it is)."""


def _text(value: Any, limit: int = 500) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _day(value: Any, what: str) -> date:
    text = _text(value, 10)
    if not _DAY.match(text):
        raise RequestInputError(f"{what}を日付（年-月-日）で入力")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise RequestInputError(f"{what}が日付でない") from None


def rings_of(value: Any) -> list:
    """WGS 84 rings the page sent ([[[lon, lat], …], …]), each closed; RequestInputError when not a shape."""
    if not isinstance(value, list) or not value:
        raise RequestInputError("範囲を地図のパネルで描くか、共有の関心地域を選択")
    out, total = [], 0
    for ring in value:
        if not isinstance(ring, list):
            raise RequestInputError("範囲の形が不正")
        pts = []
        for p in ring:
            if not (isinstance(p, list) and len(p) >= 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                                    and math.isfinite(x) for x in p[:2])):
                raise RequestInputError("範囲の頂点が経度・緯度でない")
            lon, lat = float(p[0]), float(p[1])
            if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                raise RequestInputError("範囲の頂点が経度・緯度の範囲外")
            pts.append([lon, lat])
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) < 3:
            raise RequestInputError("範囲は 3 点以上で描く")
        total += len(pts)
        out.append(pts + [pts[0]])
    if total > MOST_POINTS:
        raise RequestInputError(f"範囲の頂点が多すぎ（{total:,} 点、{MOST_POINTS:,} 点まで）")
    return out


def tree_of(sats: Sequence) -> list[dict]:
    """The satellites as 撮像計画's tree (kind → series → satellite → mode): nodes {name, children} and leaves {key, name}."""
    choice = SatelliteChoice(whole_satellites=True)
    choice.set(list(sats), lambda _s, _first: False)

    def node(item) -> dict:
        children = getattr(item, "children", None)
        if children is not None:
            return {"key": item.key, "name": item.name, "children": [node(c) for c in children]}
        s = item.sat
        # A mode under its satellite's group: the mode's name; a satellite of one mode: its name (and mode).
        if item.mode_only and s.mode:
            return {"key": item.key, "name": s.mode}
        return {"key": item.key, "name": f"{s.name}（{s.mode}）" if s.mode else s.name}

    return [node(g) for g in choice.tree()]


def satellites_picked(sats: Sequence, keys: Sequence[str]):
    """The request's three lists (series, satellites, modes) for the leaves checked."""
    choice = SatelliteChoice(whole_satellites=True)
    choice.set(list(sats), lambda _s, _first: False)
    wanted = set(keys)
    for l in choice.listed:
        l.checked = l.key in wanted
    return picked(choice.listed)


def request_of(body: Any, base: ImagingRequest, sats: Sequence, area: Any = None, today: Optional[date] = None) -> ImagingRequest:
    """
    The new request the page's form sent, on `base` (a new request of the dock: its id, team…). `area`:
    the 共有の関心地域 chosen (its name, shape, team and priority taken, as 「地域から…」), else the rings sent.
    """
    v = body if isinstance(body, dict) else {}
    first, last = _day(v.get("start"), "期間の始め"), _day(v.get("end"), "期間の終わり")
    if last < first:
        raise RequestInputError("期間の終わりは始めより後に")
    if (last - first).days > MOST_DAYS:
        raise RequestInputError("期間が長すぎ（10 年まで）")
    if today is not None and last < today:
        raise RequestInputError("期間がすでに終わっている")
    kind = _text(v.get("kind"), 50) or "任意"
    if kind not in KINDS:
        raise RequestInputError(f"種別は {'・'.join(KINDS)} のいずれか")
    level = _text(v.get("level"), 20) or "中"
    if level not in {name for name, *_ in PRIORITY_LEVELS}:
        raise RequestInputError(f"重要度は {'・'.join(name for name, *_ in PRIORITY_LEVELS)} のいずれか")
    start, _ = day_bounds(first)
    _, end = day_bounds(last)
    keys = [k for k in v.get("satellites") or [] if isinstance(k, str)] if isinstance(v.get("satellites"), list) else []
    p = satellites_picked(sats, keys) if keys else None
    req = dataclasses.replace(
        base, category="臨時", achieve="期間内1回", repeat="毎日", start=start, end=end, kind=kind, priority=level_value(level),
        series=list(p.series) if p else [], satellites=list(p.satellites) if p else [], modes=list(p.modes) if p else [],
        note=typed(v.get("note"), "備考", TEXT_MAX["note"][1]), shape_kind="範囲",
        management_no=typed(v.get("managementNo"), "管理番号", TEXT_MAX["management_no"][1]),
    )
    group = v.get("group")
    if isinstance(group, str):
        req.group = group.strip()[:200]
    if area is not None:
        req = from_area(req, area)
        if "level" in v:
            req.priority = level_value(level)
        if isinstance(group, str) and group.strip():
            req.group = group.strip()[:200]
    else:
        req.rings = rings_of((v.get("area") or {}).get("rings") if isinstance(v.get("area"), dict) else None)
    name = typed(v.get("name"), "名前", TEXT_MAX["name"][1])
    if name:
        req.name = name
    if not req.name:
        raise RequestInputError("依頼の名前を入力")
    return req


# ---- what the page asks (the 入力の窓口, core/dash_inputs) ------------------------------------------------


def _stores(ask: Ask) -> list:
    stores = list(getattr(ask.config(), "request_stores", None) or [])
    if not stores:
        raise RequestInputError("撮像依頼の保存先が未設定（管理者に連絡: requestStores）")
    return stores


def _store(ask: Ask, label: Any):
    """The ledger chosen (by its name; the first one when none is sent)."""
    stores = _stores(ask)
    name = text(label, 200)
    found = next((st for st in stores if st.label == name), None) if name else stores[0]
    if found is None:
        raise RequestInputError(f"撮像依頼の保存先「{name}」が設定ファイルにない（最新を取得）")
    return found


def _groups(ask: Ask, store) -> tuple[list, bool]:
    """The 依頼グループ (チーム) of the ledger's table, and whether it has one (read each time: a まとめ役 just named counts)."""
    if store.groups is None:
        return [], False
    groups, _note = RequestRepository(ask.client(), store, None).read_groups()
    return (list(groups), True) if groups is not None else ([], False)


def _primary(ask: Ask) -> str:
    """The person's 主たるチーム (the people's table, `users`), '' without."""
    source = getattr(ask.config(), "users", None)
    if source is None:
        return ""
    try:
        return load_user(ask.client(), source, ask.user()).team
    except Exception:  # noqa: BLE001 (only the team the form starts in)
        return ""


def _choices(ask: Ask, groups: list, table: bool) -> dict:
    """The teams the form offers (as 撮像依頼's form: one's own when they need approving), the first, and which need approving."""
    user = (ask.env.user() or "").strip()
    if not table:
        return {"groups": [], "group": "", "noGroup": True, "approval": {}, "table": False}
    own = own_choices(groups, user)
    names = own if own is not None else offered(groups)
    first = first_group(groups, user, "", True, _primary(ask))
    if own is not None and not any(same(first, n) for n in own):
        first = next((n for n in direct(groups, user) if any(same(n, o) for o in own)), own[0] if own else "")
    return {"groups": names, "group": first, "noGroup": own is None, "approval": {g: needs_approval(groups, g) for g in names},
            "table": True}


def state(ask: Ask) -> dict:
    ask.need(FEATURE, "撮像依頼")
    stores = _stores(ask)
    store = stores[0]
    return {
        "stores": [st.label for st in stores], "store": store.label, **_choices(ask, *_groups(ask, store)),
        "areas": named_areas_of(ask.config()) is not None,
        "kinds": list(KINDS), "levels": [name for name, *_ in PRIORITY_LEVELS], "level": "中",
        "satellites": tree_of(satellites(ask)), "today": jst_day(ask.now).isoformat(),
    }


def _teams(ask: Ask, body: Any) -> dict:
    """The teams of another ledger (the form's 保存先 changed)."""
    ask.need(FEATURE, "撮像依頼")
    store = _store(ask, field_of(body, "store"))
    return {"store": store.label, **_choices(ask, *_groups(ask, store))}


def _area(ask: Ask, value: Any):
    """The 共有の関心地域 chosen (by its 管理番号), read with its shape; None when none is chosen."""
    area_id = text(field_of(value, "namedAreaId"), 100)
    if not area_id:
        return None
    settings = named_areas_of(ask.config())
    if settings is None:
        raise RequestInputError("共有の関心地域の表が未設定（管理者に連絡: namedAreas）")
    found = areas_by_id(ask.client(), settings, [area_id]).get(area_id.upper()) or []
    if not found:
        raise RequestInputError(f"共有の関心地域「{area_id}」が見つからない（地域の一覧を更新）")
    if len(found) > 1:
        raise RequestInputError(f"共有の関心地域「{area_id}」が {len(found)} 件ある（管理者に連絡: 管理番号の重複）")
    area = found[0]
    if not area.rings:
        raise RequestInputError(f"共有の関心地域「{area.name or area_id}」に形がない")
    return area


def _save(ask: Ask, body: Any) -> dict:
    ask.need(FEATURE, "撮像依頼")
    user, now = ask.user(), ask.now
    store = _store(ask, field_of(body, "store"))
    groups, table = _groups(ask, store)
    area = _area(ask, field_of(body, "area"))
    base = ImagingRequest(id=ask.made(new_request_id), group=_choices(ask, groups, table)["group"], requester=user)
    req = request_of(body, base, satellites(ask), area, jst_day(now))
    try:
        settled = settle(req, None, groups, user, now)
    except NotAllowed as error:
        raise RequestInputError(str(error)) from None
    repo = RequestRepository(ask.client(), store, None)
    saved = repo.save_request(settled.request, now)
    problem = ""
    logged = settled.record is not None and bool(store.approvals)
    if logged:
        try:
            repo.add_records([settled.record])
        except Exception as error:  # noqa: BLE001 (the request is saved; the log told missing)
            problem = f"承認の記録は保存不可（{error}）"
            logged = False
    ask.env.changed("request", [saved.id])
    said = (f"「{saved.name}」を申請（まとめ役の承認待ち）" if saved.status == PENDING else f"「{saved.name}」を保存（{saved.status}）")
    return {"said": said + (f"。{problem}" if problem else ""), "id": saved.id, "status": saved.status,
            "satellites": _sat_text(saved), "wrote": wrote(store.url, store.approvals if logged else None)}


def _sat_text(r: ImagingRequest) -> str:
    return summary(Picked(list(r.series), list(r.satellites), list(r.modes)))


ROUTES = {
    ("POST", "/teams"): _teams,
    ("POST", "/save"): _save,
}
