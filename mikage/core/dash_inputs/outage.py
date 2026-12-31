"""
手元用ダッシュボードの入力部品「衛星の障害情報」 (tsudo 2026-12-19, 3 段目): the outages of the
satellites and systems (`satelliteOutages`, core/plan/outages.py) listed, registered, recovered and
deleted from the page, with the same functions as 「衛星・システムの障害情報…」 (ui/outage_dialog.py).

* The list for those who ask for pictures or plan (`衛星・システムの障害情報…`); 新規・編集・復旧・削除
  for those who plan (`outages.edit`), as in QGIS.
* 影響 are chosen (撮像停止, the four directions, the limits), not typed; その他の影響 is the only text.
* After a save the outages are read again and handed to MIKAGE (the plan tree and 撮像予定 show them
  at once, as the dialog's).
"""
from __future__ import annotations

import dataclasses
import math
from typing import Any, Optional, Sequence

from ..plan.api import (
    DIRECTIONS, Outage, check_outage, delete_outages, load_outages, new_id, plain, save_outage, takes_systems,
)
from .common import Ask, InputError, field_of, typed, wrote
from .sats import satellites

LABEL = "衛星の障害情報"
#: Without the satellites over the 表示の上限 (sats.satellites).
CAPPED = True
#: The feature that shows the list, and the one that changes it (core/roles.py).
SEE, EDIT = "衛星・システムの障害情報…", "outages.edit"
#: The outages listed at most (the newest first).
MOST = 500
#: The limits a page may set (value role → the Outage's attribute, whole numbers or not).
LIMITS = (("maxOffNadir", "max_off_nadir", False), ("maxPerDay", "max_per_day", True), ("scenesPerPass", "scenes_per_pass", True),
          ("minInterval", "min_interval", False), ("ordersPerDay", "orders_per_day", True), ("scenesPerDay", "scenes_per_day", True))


class OutageInputError(InputError):
    """What the page sent cannot be saved (told as it is)."""


def _text(value: Any, limit: int = 1000) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _ms(value: Any, what: str, empty: bool = True) -> Optional[float]:
    """A moment the page sent (ms since 1970, whole minutes); None for none when `empty`."""
    if value is None or value == "":
        if empty:
            return None
        raise OutageInputError(f"{what}を入力")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise OutageInputError(f"{what}が日時でない")
    return float(int(value) - int(value) % 60_000)


def _limit(value: Any, what: str, whole: bool) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            raise OutageInputError(f"{what}が数でない") from None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise OutageInputError(f"{what}は 0 以上の数で")
    if whole:
        if float(value) != int(value):
            raise OutageInputError(f"{what}は整数で")
        return int(value)
    return float(value)


def choices_of(sats: Sequence) -> dict:
    """name → {sensor → [modes]} of the satellites known, and each series under its own name (as the dialog offers them)."""
    out: dict = {}
    for s in sats:
        sensors = out.setdefault(s.name, {})
        modes = sensors.setdefault(s.sensor or "", [])
        if s.mode and s.mode not in modes:
            modes.append(s.mode)
    for s in sats:
        if getattr(s, "series", "") and plain(s.series) not in {plain(n) for n in out}:
            out.setdefault(s.series, {})
    return out


def value_of(o: Outage, now: float) -> dict:
    """An outage as the page shows it (moments in ms)."""
    return {
        "id": o.id, "objectId": o.object_id, "target": o.target, "forSystem": o.for_system,
        "satellite": o.satellite, "sensor": o.sensor, "mode": o.mode, "system": o.system, "reason": o.reason,
        "start": o.start, "expected": o.expected, "recovered": o.recovered,
        "stop": o.stop, "closed": [role for role, asc, side, _l in DIRECTIONS if (asc, side) in o.closed],
        "maxOffNadir": o.max_off_nadir, "maxPerDay": o.max_per_day, "scenesPerPass": o.scenes_per_pass,
        "minInterval": o.min_interval, "ordersPerDay": o.orders_per_day, "scenesPerDay": o.scenes_per_day,
        "noNight": o.no_night, "other": o.other, "note": o.note,
        "status": o.status(now), "open": o.open(now), "impacts": o.impact_text(), "short": o.short_text(now),
    }


def outage_of(body: Any, before: Optional[Outage] = None, now: Optional[float] = None) -> Outage:
    """The outage the page's form sent (`before`: the one it changes, its id and object id kept)."""
    v = body if isinstance(body, dict) else {}
    system = _text(v.get("system"), 200) if v.get("forSystem") else ""
    satellite = "" if system else _text(v.get("satellite"), 200)
    roles = set(v.get("closed") or []) if isinstance(v.get("closed"), list) else set()
    limits = {attr: _limit(v.get(role), label, whole)
              for (role, attr, whole), label in zip(LIMITS, ("オフナディア角の上限", "1 日の回数", "1 パスのシーン数", "撮像間隔",
                                                             "1 日の件数", "1 日の枚数"))}
    if not system:
        limits["orders_per_day"] = limits["scenes_per_day"] = None
    o = Outage(
        id=before.id if before else new_id(now), satellite=satellite,
        start=_ms(v.get("start"), "発生日時", empty=False),  # type: ignore[arg-type]
        sensor="" if system else _text(v.get("sensor"), 200), mode="" if system else _text(v.get("mode"), 200),
        reason=typed(v.get("reason"), "理由", 1000), expected=_ms(v.get("expected"), "復旧見込み"), recovered=_ms(v.get("recovered"), "復旧日時"),
        stop=v.get("stop") is True, closed=frozenset((asc, side) for role, asc, side, _l in DIRECTIONS if role in roles),
        no_night=v.get("noNight") is True, other=typed(v.get("other"), "その他の影響", 1000),
        note=typed(v.get("note"), "メモ", 4000), system=system,
        object_id=before.object_id if before else None, updated_at=before.updated_at if before else None, **limits,
    )
    problems = check_outage(o)
    if problems:
        raise OutageInputError("、".join(problems))
    return o


def listed(outages: Sequence[Outage], now: float, recovered: bool = False) -> list[dict]:
    """The outages shown: open ones (with `recovered`, the recovered too), the latest start first, at most MOST."""
    return [value_of(o, now) for o in outages if recovered or o.open(now)][:MOST]


# ---- what the page asks (the 入力の窓口, core/dash_inputs) ------------------------------------------------


def _source(ask: Ask):
    source = ask.config().satellite_outages
    if source is None:
        raise OutageInputError("衛星の障害情報の表が未設定（管理者に連絡: satelliteOutages）［E703］")
    return source


def _read(ask: Ask) -> tuple[list[Outage], bool]:
    """The table read again, and whether it takes systems' outages."""
    source, client = _source(ask), ask.client()
    outages = load_outages(client, source, None)
    systems = takes_systems(client.layer(source.url, None), source)
    return outages, systems


def _written(ask: Ask) -> list[Outage]:
    """After a change: the table read again and handed to MIKAGE (撮像計画's tree, 撮像予定 show them at once, as the dialog's)."""
    outages, _systems = _read(ask)
    ask.env.command("outages", {"outages": outages})
    return outages


def state(ask: Ask) -> dict:
    """What the part shows first: who may change, the choices and the open outages."""
    _source(ask)
    ask.need(SEE, "衛星の障害情報")
    now = ask.now
    outages, systems = _read(ask)
    return {
        "canSave": ask.env.allows(EDIT), "now": now,
        "systems": [s.system for s in ask.config().request_exports] if systems else [],
        "satellites": choices_of(satellites(ask)),
        "directions": [[role, label] for role, _a, _s, label in DIRECTIONS],
        "outages": listed(outages, now), "count": len(outages),
    }


def _list(ask: Ask, body: Any) -> dict:
    ask.need(SEE, "衛星の障害情報")
    now = ask.now
    outages, _systems = _read(ask)
    return {"outages": listed(outages, now, field_of(body, "recovered") is True), "count": len(outages), "now": now}


def _editing(ask: Ask) -> None:
    _source(ask)
    ask.need(EDIT, "障害の登録・復旧・削除")
    ask.user()


def _known(ask: Ask, ids: Any) -> list[Outage]:
    wanted = [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []
    if not wanted:
        raise OutageInputError("障害を選択")
    outages, _ = _read(ask)
    by_id = {o.id: o for o in outages}
    missing = [i for i in wanted if i not in by_id]
    if missing:
        raise OutageInputError(f"{len(missing)} 件の障害が見つからない（他の PC で削除済みの可能性）。一覧を更新")
    return [by_id[i] for i in wanted]


def _save(ask: Ask, body: Any) -> dict:
    _editing(ask)
    v = field_of(body, "outage")
    if not isinstance(v, dict):
        raise OutageInputError("障害の内容なし")
    before = _known(ask, [v["id"]])[0] if isinstance(v.get("id"), str) and v.get("id") else None
    if before is not None:
        # 送られた項目だけ（ページは直した項目だけを送る）。ほかは今の表のまま（開いている間にほかの人が直したものを戻さない）
        v = {**value_of(before, ask.now), **v}
    o = outage_of(v, before, ask.now)
    if before is None:
        o = dataclasses.replace(o, id=ask.made(lambda: o.id))
    try:
        saved = save_outage(ask.client(), _source(ask), o, None, before)
    except ValueError as error:  # a text longer than its column
        raise OutageInputError(str(error)) from error
    _written(ask)
    said = f"「{saved.target}」の障害を{'更新' if before else '登録'}"
    return {"said": said, "outage": value_of(saved, ask.now), "wrote": wrote(_source(ask))}


def _recover(ask: Ask, body: Any) -> dict:
    _editing(ask)
    now = float(int(ask.now) // 60_000 * 60_000)
    chosen = [o for o in _known(ask, field_of(body, "ids")) if o.recovered is None and o.start <= now]
    if not chosen:
        raise OutageInputError("復旧にできる障害なし（発生前か復旧済み）")
    problems, done = [], 0
    for o in chosen:
        try:
            save_outage(ask.client(), _source(ask), dataclasses.replace(o, recovered=now), None, o)
            done += 1
        except Exception as error:  # noqa: BLE001 (each on its own; told)
            problems.append(f"{o.target}: {error}")
    _written(ask)
    said = f"{done} 件を復旧に" + (f"（できなかったもの: {'、'.join(problems[:3])}）" if problems else "")
    return {"said": said, "wrote": wrote(_source(ask)) if done else []}


def _delete(ask: Ask, body: Any) -> dict:
    _editing(ask)
    chosen = _known(ask, field_of(body, "ids"))
    gone, problems = delete_outages(ask.client(), _source(ask), chosen, None)
    _written(ask)
    said = f"{len(gone)} 件を削除" + (f"（できなかったもの: {'、'.join(problems[:3])}）" if problems else "")
    return {"said": said, "wrote": wrote(_source(ask)) if gone else []}


ROUTES = {
    ("POST", "/list"): _list,
    ("POST", "/save"): _save,
    ("POST", "/recover"): _recover,
    ("POST", "/delete"): _delete,
}
