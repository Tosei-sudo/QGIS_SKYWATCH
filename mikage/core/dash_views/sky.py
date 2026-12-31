"""
天空図 (A3 of the design, tsudo 2026-12-20 「ほな全部作って」; 「MIKAGE に計算させる」 10:26 JST): the sky seen from a
見通しの対象 (TBL_SIGHT_TARGET) and the passes of the imaging plan through it, for a dashboard's panel. MIKAGE makes
the window as the 見通し dock does with its own code (core/plan/sight*: the buildings and the openings read around the
point, else the opening's numbers), and plans the passes through it (sight_search: the satellites that look forward
or back planned again with the window); the page only draws the chart and lists the passes.

* POST `sky` {target, start?, days?, kinds?, satellites?, fresh?}: the target (its point, height and opening), the window
  (rows of [azimuth, lowest, highest elevation] and what it was made from) and every pass over the point in the
  period, each with where it comes from (azimuth, elevation), whether it is in the window and as the dock lists it.

Read only. What was read (the targets, the buildings, the window) is kept a while (Ask.kept), so a dashboard asked
again (a new period, other satellites) does not read the buildings again; `fresh` (the page's 計算し直す) reads them again.
"""
from __future__ import annotations

import json
import time
from typing import Any

from ..plan.api import (
    CLOSED, PlanOptions, PlanTarget, SightBox, attach, depth_text, kind_of_sat, leave_out, load_buildings, load_openings,
    load_outages, load_targets, opening_rect, overlap_text, plain, satellite_label, set_kinds, sight_pass, sight_search,
    squint_text, swung, window_of, window_profile, window_text,
)
from ..request.api import system_names
from ..dash_inputs.sats import satellite_names, satellites
from .common import Ask, ViewError, field_of, text, texts, whole

LABEL = "天空図"
#: Without the satellites over the 表示の上限 (dash_inputs/sats.satellites).
CAPPED = True
#: The period's days: at first, and at most (the 見通し dock's).
DAYS = 7
MAX_DAYS = 14
#: How long the targets and a window are kept (s).
KEEP_S = 300
#: Windows kept at most.
MOST_WINDOWS = 20


def _settings(ask: Ask) -> Any:
    s = getattr(ask.config(), "sight", None)
    if s is None or s.targets is None:
        raise ViewError("設定ファイルに見通しの対象の表なし（sight.targets）")
    return s


def state(ask: Ask) -> dict[str, Any]:
    _settings(ask)
    if not list(getattr(ask.config(), "satellite_catalogs", None) or []):
        raise ViewError("設定ファイルに衛星カタログなし（satelliteCatalogs）")
    return {"days": DAYS, "maxDays": MAX_DAYS}


def _kept(ask: Ask, key: str, read) -> Any:
    old = ask.kept.get(key)
    if old is not None and time.monotonic() - old[0] < KEEP_S:
        return old[1]
    value = read()
    ask.kept[key] = (time.monotonic(), value)
    return value


def _target(ask: Ask, settings: Any, target_id: str) -> Any:
    targets = _kept(ask, "sky:targets", lambda: load_targets(ask.client(), settings))
    found = next((t for t in targets if t.id == target_id), None)
    if found is None:
        # Saved a moment ago: read again once.
        ask.kept.pop("sky:targets", None)
        targets = _kept(ask, "sky:targets", lambda: load_targets(ask.client(), settings))
        found = next((t for t in targets if t.id == target_id), None)
    if found is None:
        raise ViewError(f"見通しの対象「{target_id}」なし")
    return found


def _window(ask: Ask, settings: Any, target: Any) -> dict[str, Any]:
    """
    The window of a target as the 見通し dock makes it: from the buildings read around its point (through its
    opening's line, else from the open), else from its opening's numbers (and what stands in front of it); none
    without either.
    """
    key = "sky:window:" + json.dumps([target.id, round(target.lon, 7), round(target.lat, 7), target.height, target.opening,
                                       target.block_distance, target.block_height])
    old = ask.kept.get(key)
    if old is not None and time.monotonic() - old[0] < KEEP_S:
        return old[1]
    client = ask.client()
    at = (target.lon, target.lat)
    problems: list[str] = []
    got = None
    if settings.has_buildings:
        got = load_buildings(client, settings, at)
        problems += list(got.problems)
    openings = []
    if settings.openings is not None:
        try:
            openings = load_openings(client, settings, at)
        except Exception as error:  # noqa: BLE001 (as the dock: computed without them, said)
            problems.append(f"開口部は読み込み不可: {error}")
    opening = next((o for o in openings if o.id == target.opening), None) if target.opening else None
    if target.opening and opening is None:
        problems.append(f"開口部「{target.opening}」が点の近くにない（屋外の点として計算）")
    if opening is not None and not opening.line:
        raise ViewError(f"開口部「{opening.name or opening.id}」に線なし（見通しのドックで開口部を描く）")
    rect = opening_rect(opening, at) if opening is not None else None
    if got is not None and got.buildings:
        box: Any = window_of(list(got.buildings), target.height, rect, got.text)
        made = "buildings"
        what = box.text()
    elif rect is not None:
        blocked = target.block_distance is not None and target.block_height is not None
        box = SightBox(opening.facing, rect.width, opening.bottom, opening.top, max(0.0, rect.depth_of(0.0, 0.0)), target.height,
                       target.block_distance if blocked else None, target.block_height if blocked else None,
                       offset=rect.offset_of(0.0, 0.0))
        made = "opening"
        what = window_text(box)
    else:
        raise ViewError("建物も開口部もないため窓は作成不可（見通しのドックで開口部を選択するか、設定ファイルに建物の表を指定）")
    rows = [[round(a, 2), round(lo, 2), round(hi, 2)] for a, lo, hi in window_profile(box)]
    out = {"box": box, "rows": rows, "made": made, "text": what, "problems": problems,
           "opening": opening.label() if opening is not None else "", "closed": bool(opening is not None and opening.state == CLOSED)}
    if len(ask.kept) > MOST_WINDOWS * 2:
        for k in [k for k in ask.kept if isinstance(k, str) and k.startswith("sky:window:")]:
            ask.kept.pop(k, None)
    ask.kept[key] = (time.monotonic(), out)
    return out


def _satellites(ask: Ask, kinds: list[str], names: list[str]) -> list:
    sats = list(satellites(ask))
    if kinds:
        sats = [s for s in sats if (kind_of_sat(s).name if kind_of_sat(s) is not None else "") in kinds]
    if names:
        known = satellite_names(ask)
        want = {plain(n) for n in names}
        sats = [s for s in sats if known.expand(s.name, s.id) & want or plain(s.name) in want or plain(s.id) in want]
    return sats


def _sky(ask: Ask, body: Any) -> dict[str, Any]:
    settings = _settings(ask)
    config = ask.config()
    days = whole(field_of(body, "days"))
    days = DAYS if days is None else days
    if not 1 <= days <= MAX_DAYS:
        raise ViewError(f"期間は 1〜{MAX_DAYS} 日")
    target_id = text(field_of(body, "target"), 200)
    if not target_id:
        raise ViewError("見通しの対象を選択")
    if field_of(body, "fresh") is True:
        for k in [k for k in ask.kept if isinstance(k, str) and (k == "sky:targets" or k.startswith("sky:window:"))]:
            ask.kept.pop(k, None)
    target = _target(ask, settings, target_id)
    start = whole(field_of(body, "start"))
    start = ask.now if start is None else start
    end = start + days * 86400000
    window = _window(ask, settings, target)
    set_kinds(config.satellite_kinds)
    sats = _satellites(ask, texts(field_of(body, "kinds"), 20), texts(field_of(body, "satellites"), 50))
    problems = list(window["problems"])
    passes: list[dict] = []
    if sats:
        client = ask.client()
        outages = []
        if getattr(config, "satellite_outages", None) is not None:
            try:
                outages = load_outages(client, config.satellite_outages)
            except Exception as error:  # noqa: BLE001 (planned without them, said)
                problems.append(f"衛星の障害情報は読み込み不可: {error}")
        planned = attach(sats, outages, system_names(config.request_exports))
        lon_lat = (target.lon, target.lat)
        ops, more = sight_search(planned, PlanTarget(target.name, lon_lat, []), PlanOptions(start=start, end=end, now=ask.now),
                                 window["box"], None, lambda result, of: leave_out(result, of, ask.now))
        problems += [p for p in more if p not in problems]
        for op in ops:
            sat = planned[op.satellite]
            p = sight_pass(window["box"], op, sat, lon_lat)
            passes.append({
                "time": int(op.time), "satellite": satellite_label(sat), "name": sat.name, "mode": sat.mode or "",
                "sar": bool(getattr(sat, "sar", False)), "azimuth": round(op.azimuth, 2), "elevation": round(op.elevation, 2),
                "incidence": round(op.incidence, 2), "offNadir": round(op.offNadir, 2), "side": op.side, "ascending": bool(op.ascending),
                "inside": p.inside, "edge": p.edge, "depth": depth_text(p.depth) if p.inside else "", "sun": p.sun or "",
                "overlap": overlap_text(p.overlap) if p.overlap is not None else "", "squint": squint_text(op, sat), "swung": swung(op),
            })
    return {
        "target": {"id": target.id, "name": target.name, "lon": target.lon, "lat": target.lat, "height": target.height,
                   "opening": window["opening"], "closed": window["closed"]},
        "window": {"rows": window["rows"], "made": window["made"], "text": window["text"]},
        "start": start, "end": end, "satellites": len({(s.source, s.id) for s in sats}), "passes": passes, "problems": problems,
    }


ROUTES = {
    ("POST", "/sky"): _sky,
}

__all__ = ["DAYS", "LABEL", "MAX_DAYS", "ROUTES", "state"]
