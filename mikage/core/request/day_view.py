"""
「撮像計画ファイル出力」の 1 日の見せ方と手の変更 (moved out of core/dash_inputs/plan_files.py,
2026-12-20): what the part shows of a plan (its cards, the systems' room, the quotas), and the
hand's changes (採用・見送り・順番・繰り上げ・書き出すシステム・最適化) applied to it. The part and the web tool
「日次の計算」 (day_tool.py) both use them: the page sees the same whichever worked the day out.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from .daily import (
    HELD, TAKEN, chance_text, cover_text, kind_text, merge_text, occurrence_text, pace_text, part_text, past_text, reason_text,
    room_text, satellite_name,
)
from .day_files import improve_stage, improved_names, improved_text, move_before, plan_stamp, reset as reset_plan
from .export import convert_priority
from .geometry import look_text
from .model import priority_text
from .optimize import Kept
from .view import CandidateFilter, shown

#: The most candidates one change names.
MOST = 200


class ChangeError(ValueError):
    """A hand's change that cannot be applied (said as it is)."""


def _text(value: Any, limit: int = 500) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _field(body: Any, name: str) -> Any:
    return body.get(name) if isinstance(body, dict) else None


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def card_json(c, now: float) -> dict[str, Any]:
    """候補 1 枚（ドックの表の 1 行と同じ中身）。"""
    r = c.request
    taken = c.result == TAKEN
    merged = merge_text(c) if taken else ""
    note = [x for x in (past_text(c), part_text(c), cover_text(c), kind_text(c), chance_text(c), look_text(c), pace_text(c)) if x]
    cloud = None if not (c.weather or c.mixed) or c.forecast is None else round(c.forecast)
    boost = ({"offer": c.boost_offer - r.boost, "reason": c.boost_reason, "taken": bool(c.boost_taken)}
             if c.boost_offer is not None else None)
    return {
        "key": c.key, "id": r.id, "name": r.name or r.id, "times": occurrence_text(c), "group": r.group, "category": r.category,
        "priority": priority_text(r.priority), "out": c.priority,
        "outText": convert_priority(c.priority, c.system.priority) if c.system else "",
        "result": c.result, "reason": reason_text(c) if not taken else "", "merged": merged, "notes": note, "warnings": list(c.warnings),
        "system": c.system.label if c.system else "", "systemId": c.system.system if c.system else "",
        "satellite": satellite_name(c), "time": _num(c.planned) if taken else None,
        "scenes": (0 if c.member else c.scenes) if taken else None, "member": bool(c.member) and taken,
        "together": len(c.together) if taken and c.merged and not c.member else 0,
        "cloud": cloud, "weather": bool(c.weather or c.mixed), "boost": boost, "manual": c.manual or "",
        "pinned": " ".join(c.pinned) if c.pinned else "", "part": c.part, "parts": c.parts, "sub": c.main is not None,
        "carried": bool(c.carried),
    }


def view_of(plan, store_label: str, text_: str, folders: Sequence[str], now: float) -> dict[str, Any]:
    """ページに出すもの: 状態の文・システムの枠の残り・年間上限・候補（詰めた順。選んだシステムのもの）。部品も Web ツールも同じ。"""
    target = plan.target
    listed = shown(plan.candidates, CandidateFilter(system=target)) if target else list(plan.candidates)
    rooms = room_text(plan.candidates, plan.systems, plan.sats, plan.day, plan.passes.now if plan.passes is not None else None)
    lines, low = [], False
    if plan.quotas is not None and plan.quotas.usages:
        able = {id(x): x for c in plan.candidates for group in c.able.values() for x in group}
        for t, warn in plan.quotas.texts(able.values()):
            lines.append("年間上限 " + t + ("　※残りわずか" if warn else ""))
            low = low or warn
    for t, warn in plan.uses.texts():
        lines.append("使用時間 " + t + ("　※残りわずか" if warn else ""))
        low = low or warn
    own = [c for c in plan.candidates if c.main is None]
    return {
        "day": plan.day.isoformat(), "store": store_label, "target": target or "", "text": text_,
        "counts": {"all": len(own), "taken": sum(1 for c in own if c.result == TAKEN)},
        "rooms": [{"system": x.system, "label": x.label, "text": rooms.get(x.system, "")} for x in plan.systems
                  if not target or x.system == target],
        "quota": lines, "low": low, "cards": [card_json(c, now) for c in listed], "shown": len(listed), "total": len(plan.candidates),
        "folders": list(folders), "stamp": plan_stamp(plan),
        "improve": {"stage": improve_stage(plan), "text": improved_text(plan), "names": improved_names(plan) if plan.kept is not None else "",
                    "kept": plan.kept.data() if plan.kept is not None else None},
    }


def _find(plan, key: str):
    c = next((c for c in plan.candidates if c.key == key), None) if key else None
    if c is None:
        raise ChangeError("候補が見つからない（再度「計算」）")
    return c


def _place(plan, chosen: Sequence, before: str) -> None:
    """Puts the candidates in the order before the one named (last without one), then fits again."""
    anchor = _find(plan, before) if before else None
    for c in chosen:
        if c is not anchor:
            move_before(plan, c, anchor)


def _by_hand(plan, body: Any, keys: list, result: str) -> None:
    """take・hold: 採用 or 見送り by hand (take with a place in the order too, which an improved plan does not use)."""
    if not keys:
        raise ChangeError("候補を選択")
    chosen = [_find(plan, k) for k in keys]
    before = _text(_field(body, "before"), 200)
    for c in chosen:
        c.manual = result
    if result == TAKEN and plan.kept is None and (before or _field(body, "last") is True):
        _place(plan, chosen, before)
    else:
        plan.refit()


def _take(plan, body: Any, keys: list) -> None:
    _by_hand(plan, body, keys, TAKEN)


def _hold(plan, body: Any, keys: list) -> None:
    _by_hand(plan, body, keys, HELD)


def _move(plan, body: Any, keys: list) -> None:
    if not keys:
        raise ChangeError("候補を選択")
    if plan.kept is not None:
        raise ChangeError("最適化した案では並び順を使わない（「最適化前の案に戻す」で使用可）")
    _place(plan, [_find(plan, k) for k in keys], _text(_field(body, "before"), 200))


def _boost(plan, body: Any, keys: list) -> None:
    for k in keys:
        c = _find(plan, k)
        if c.boost_offer is not None:
            c.boost_taken = _field(body, "on") is not False
    plan.refit()


def _system(plan, body: Any, _keys: list) -> bool:
    target = _text(_field(body, "system"), 200) or None
    if target and target not in {x.system for x in plan.systems}:
        raise ChangeError(f"システム「{target}」が設定ファイルにない")
    if plan.target == target:
        return False
    plan.target = target
    plan.refit()
    return True


def _optimize(plan, body: Any, _keys: list, stopped: Optional[Callable[[], bool]] = None) -> None:
    """optimize: the plan made better, or the one found before put back (`plan`: Kept.data, as the view's improve.kept)."""
    given = _field(body, "plan")
    if given is not None:
        kept = Kept.of(given)
        if kept is None:
            raise ChangeError("最適化した案の読み込みに失敗（再度「計算」）")
        plan.keep(kept)
    elif plan.improvable:
        plan.keep(plan.improved(None, stopped))
    else:
        raise ChangeError("最適化できる依頼なし（軌道で割り当てる依頼がない）")


_CHANGES: dict[str, Callable[[Any, Any, list], Optional[bool]]] = {
    "take": _take, "hold": _hold, "move": _move, "boost": _boost, "system": _system,
    "reset": lambda plan, _body, _keys: reset_plan(plan),
    "unoptimize": lambda plan, _body, _keys: plan.keep(None),
}


def apply_change(plan, body: Any, stopped: Optional[Callable[[], bool]] = None) -> bool:
    """
    手の変更 1 つ（change の中身。日次の計算の Web ツールも、受け取った手の変更をこの順に当てる）。最適化（optimize）・
    最適化前の案に戻す（unoptimize）も同じ並びに入る。stopped: 最適化を止めるか（止めたらその時点の案）。
    True: 書き出すシステムが変わった。
    """
    op = _text(_field(body, "op"), 20)
    keys = [k for k in (_text(x, 200) for x in (_field(body, "keys") or [])[:MOST] if isinstance(_field(body, "keys"), list)) if k]
    if op == "optimize":
        _optimize(plan, body, keys, stopped)
        return False
    change = _CHANGES.get(op)
    if change is None:
        raise ChangeError(f"操作が不明: {op}")
    return change(plan, body, keys) is True


def remembered(body: Any, view: Any) -> Any:
    """
    手の変更を覚えておく形（送り直すとき用）: 最適化は、見つけた案つきに（送り直すたびに探し直さない）。view: それを当てた
    あとの view_of。ほかの変更はそのまま。
    """
    if _text(_field(body, "op"), 20) != "optimize" or _field(body, "plan") is not None:
        return body
    kept = _field(_field(view, "improve"), "kept")
    return {**body, "plan": kept} if isinstance(kept, dict) else body


__all__ = ["ChangeError", "MOST", "apply_change", "card_json", "remembered", "view_of"]
