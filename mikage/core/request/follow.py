"""
Following up requests handed out (出力履歴): whether the image catalog has
an image of the request's area taken on its day (撮像済み), or still none
`miss_after_days` after it (未撮像). The day is widened to the one its
system says it takes it on (PLANNED_AT, follow_window). A request taken has its raise undone
(and, 期間内1回, becomes 完了); one missed is offered a raise the next day.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import date
from typing import Callable, Optional, Sequence

from ..catalog.api import CatalogConfig
from ..esri import EsriClient, EsriError
from ..plan.api import ANY_KIND, NO_NAMES, SatelliteNames, best_named, names_satellite, plain
from .. import time_zone
from ..time_query import between_condition, text_sample
from ..time_zone import read_text_instant
from .area_link import rings_moved
from .model import ImagingRequest
from .model import day_bounds, jst_day
from .store import (
    IMAGE_ARRIVED, HistoryRow, RequestStoreConfig, Saved, history_where, load_history, sync_shots, update_history,
    update_requests,
)
from ..shapes import esri_rings


@dataclass
class Finding:
    """What a follow-up found for one history row."""
    row: HistoryRow
    captured: str
    image_id: str = ""
    #: For a 期間内1回 area found taken: the share of the request's area its images take so far (covered.py).
    coverage: Optional[float] = None


def follow_up(client: EsriClient, catalog: CatalogConfig, token: Optional[str], rows: Sequence[HistoryRow],
              requests: dict, now: float, miss_after_days: float,
              cancelled: Optional[Callable[[], bool]] = None, names: SatelliteNames = NO_NAMES,
              unusable: Optional[Callable[[str, Sequence], bool]] = None) -> list[Finding]:
    """
    The rows (採用, 未判定, their day begun) whose outcome is now known. Of the
    images found, one whose sensor names the row's satellite (or an alias of
    `names`) is preferred. A row whose request is not in the ledger (or has
    no area) is left 未判定: the day's images anywhere do not settle it (#77).

    The times of a request taken several times a day (1 日の回数) are
    followed up together: each takes an image of its own, `times_gap` hours
    (1) or more from the others' (images of one pass are one time), in the
    order of the times; an image already taken by one of its rows (in
    `rows`, 撮像済み) is not counted again.

    `unusable(image id, rings)` (画像の評価, core/image_reviews.py
    UnusableImages): an image rated 使えない all over the row's area does not
    count as taken (the row stays 未判定, and is 未撮像 when no other image
    comes). When it has `read`, the images of an area are given to it at once.
    """
    acquired = catalog.fields.get("acquired")
    if not acquired:
        raise EsriError(f"{catalog.label}に撮像日時の項目なし（管理者に連絡: fields.acquired）", code="E704")
    types = client.layer(catalog.url, token).field_types
    zone = time_zone.zone_for(catalog.url)
    like: Optional[str] = None
    out: list[Finding] = []
    groups: dict = {}
    settled: dict = {}
    for row in rows:
        if row.result != "採用":
            continue
        if row.captured == "未判定":
            groups.setdefault((row.request_id, row.day), []).append(row)
        elif row.captured == "撮像済み":
            settled.setdefault((row.request_id, row.day), []).append(row)
    for (request_id, day_text), group in groups.items():
        if cancelled and cancelled():
            break
        try:
            day = date.fromisoformat(day_text)
        except ValueError:
            continue
        first, last = follow_window(day, group)
        if now < first:
            continue
        req: Optional[ImagingRequest] = requests.get(request_id)
        if req is None or not req.rings:
            # No area to ask about (the request left the ledger): any image of the day would do, so none is asked (#77).
            continue
        if like is None:
            like = text_sample(client, catalog.url, acquired, types.get(acquired), token, catalog.where)
        where = " AND ".join([between_condition(acquired, types.get(acquired), first, last, like, zone),
                              *([f"({catalog.where})"] if catalog.where else [])])
        asked: dict = {}

        def images(rings: Sequence) -> list:
            """The day's images over an area (asked once an area)."""
            key = json.dumps(rings)
            if key not in asked:
                params = {"where": where, "outFields": "*", "returnGeometry": "false",
                          "geometry": json.dumps({"rings": esri_rings(rings), "spatialReference": {"wkid": 4326}}),
                          "geometryType": "esriGeometryPolygon", "inSR": "4326", "spatialRel": "esriSpatialRelIntersects"}
                asked[key] = client.ask(f"{catalog.url}/query", params, token).get("features") or []
                if unusable is not None and hasattr(unusable, "read"):
                    unusable.read([image_id_of(f, catalog) for f in asked[key]])
            return asked[key]

        found = images(req.rings)
        sensor = catalog.fields.get("sensor")
        done = settled.get((request_id, day_text), ())
        # Taken several times that day (rows of more than one time; rows of one time written twice are each their own).
        several = req.times[1] > 1 or any(r.occurrence > 1 for r in (*group, *done))
        # The shots of an area shared out (分担): each row asks about its own part, and takes an image of its own.
        shared = any(r.part > 0 for r in (*group, *done))
        # Images taken by the request's other times (already settled): neither they nor their pass count again.
        used = {r.image_id for r in done if r.image_id}
        time_of_image = {r.image_id: r.occurrence for r in done if r.image_id}
        moments = [(time_of_image[image_id_of(f, catalog)], t) for f in found if image_id_of(f, catalog) in used
                   for t in [_moment(f, acquired, zone)] if t is not None]
        for row in sorted(group, key=lambda r: (r.occurrence, r.part)):
            # Each row asks about the area it was handed out with (its own: a shot's part, 分担; or the request's area
            # then, which may have changed since, 地域の形に合わせる 2026-11-24); a row without one, the request's now.
            own = images(row.rings) if row.rings and (row.part or rings_moved(row.rings, req.rings)) else found
            mine = fitting_images(own, sensor, row, req, names) if own and sensor else list(own)
            if unusable is not None:
                area = row.rings if row.part and row.rings else req.rings
                mine = [f for f in mine if not unusable(image_id_of(f, catalog), area)]
            if several or shared:
                gap = req.gap_ms if several else 0
                # The shots of one time shared out are not kept apart (they are that time).
                mine = [f for f in mine if image_id_of(f, catalog) not in used
                        and (gap <= 0 or (t := _moment(f, acquired, zone)) is None
                             or all(abs(t - u) >= gap for o, u in moments if not (row.part and o == row.occurrence)))]
            if mine:
                wanted = names.expand(row.satellite) if sensor else set()
                best = best_named(mine, lambda x: (x.get("attributes") or {}).get(sensor), wanted)
                value = image_id_of(best, catalog)
                used.add(value)
                t = _moment(best, acquired, zone)
                if t is not None:
                    moments.append((row.occurrence, t))
                out.append(Finding(row, "撮像済み", value))
            elif now - last > miss_after_days * 86400000:
                out.append(Finding(row, "未撮像"))
    return out


def follow_window(day: date, rows: Sequence[HistoryRow]) -> tuple[float, float]:
    """
    The span (ms) a day's rows are looked for in the catalog: the target day,
    widened to the JST day each row's system says it takes it (PLANNED_AT,
    採否; 改修案 10, G6: a system that moves a shot to the next day). A row
    is 未撮像 only `miss_after_days` after the end of it.
    """
    first, last = day_bounds(day)
    for r in rows:
        if r.planned_at is not None and math.isfinite(r.planned_at):
            a, b = day_bounds(jst_day(r.planned_at))
            first, last = min(first, a), max(last, b)
    return first, last


def image_id_of(feature: dict, catalog: CatalogConfig) -> str:
    """An image's id in the catalog (its id field, else its object id)."""
    a = feature.get("attributes") or {}
    id_field = catalog.fields.get("id")
    value = a.get(id_field) if id_field else None
    if value is None:
        value = next((a[k] for k in ("OBJECTID", "objectid", "FID") if a.get(k) is not None), "")
    return str(value)


def _moment(feature: dict, acquired: str, zone) -> Optional[float]:
    """When an image was taken (ms), None when its time cannot be read."""
    v = (feature.get("attributes") or {}).get(acquired)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return float(v)
    if isinstance(v, str):
        return read_text_instant(v, zone or time_zone.UTC)
    return None


def accepted_names(row: HistoryRow, req: Optional[ImagingRequest], names: SatelliteNames = NO_NAMES) -> set:
    """
    The satellites an image may come from to count for a row: none (any
    satellite) when the request names no satellite or series; otherwise the
    satellite the row was handed to and the request's satellites and series,
    with their other names (`satelliteAliases`).
    """
    if req is None or not (req.satellites or req.series):
        return set()
    return names.expand(row.satellite, *req.satellites, *req.series)


def fitting_images(found: Sequence[dict], sensor: str, row: HistoryRow, req: Optional[ImagingRequest],
                   names: SatelliteNames = NO_NAMES) -> list[dict]:
    """
    The images that count for a row: all of them for a request open to any
    satellite, else those whose sensor names an accepted satellite (an
    image of another satellite over the area does not settle a request
    that named its satellites). An image the alias table gives a kind
    (種別, SatelliteNames.kind_of: 「K3A-IR」 is IR) does not count for a
    request of another kind (2026-12-25: a satellite with a camera and an
    infrared sensor).
    """
    if req is not None and req.kind and req.kind != ANY_KIND:
        def of_kind(f: dict) -> bool:
            kind = names.kind_of((f.get("attributes") or {}).get(sensor))
            return kind is None or plain(kind) == plain(req.kind)

        found = [f for f in found if of_kind(f)]
    wanted = accepted_names(row, req, names)
    if not wanted:
        return list(found)
    written = [row.satellite, *req.satellites, *req.series] if req is not None else [row.satellite]
    return [f for f in found if names_satellite((f.get("attributes") or {}).get(sensor), wanted, written)]


def _row_key(r: HistoryRow):
    return r.object_id if r.object_id is not None else id(r)


def captured_times(findings: Sequence[Finding], history: Sequence[HistoryRow] = ()) -> dict:
    """(request id, day) → the rows 撮像済み (`history` as `findings` leave it): how many times the day was taken."""
    state = {_row_key(r): (r, r.captured) for r in history}
    state.update((_row_key(f.row), (f.row, f.captured)) for f in findings)
    out: dict = {}
    for r, captured in state.values():
        if r.result == "採用" and captured == "撮像済み":
            out[(r.request_id, r.day)] = out.get((r.request_id, r.day), 0) + 1
    return out


def request_changes(findings: Sequence[Finding], requests: dict, history: Sequence[HistoryRow] = (),
                    partial: Optional[set] = None) -> list[tuple[int, dict]]:
    """
    What the ledger takes from findings: a request taken loses its raise
    and, 期間内1回, is 完了 — unless it is one of `partial` (an area whose
    images take less than covered.GOAL of it so far, shortfall: it stays
    有効 and its rest is handed out on the next days). A request taken
    several times a day (1 日の回数) counts as taken when n of its rows of
    the day are 撮像済み (with those of `history`).
    """
    out: dict[int, dict] = {}
    counts = captured_times(findings, history)
    for f in findings:
        req = requests.get(f.row.request_id)
        if f.captured != "撮像済み" or req is None or req.object_id is None:
            continue
        if counts.get((f.row.request_id, f.row.day), 0) < req.times[0]:
            continue
        change = {"boost": 0}
        if req.achieve == "期間内1回" and req.id not in (partial or ()):
            change["status"] = "完了"
        out[req.object_id] = change
    return list(out.items())


def shortfall(client: EsriClient, store: RequestStoreConfig, token: Optional[str], catalog: CatalogConfig,
              catalog_token: Optional[str], findings: Sequence[Finding], requests: dict, names: SatelliteNames = NO_NAMES,
              cancelled: Optional[Callable[[], bool]] = None, problems: Optional[list] = None) -> set:
    """
    The 期間内1回 areas found taken (covered.subtracts) whose images so far
    (those of all their 撮像済み rows, covered.taken_outlines) take less than
    GOAL of them (tsudo, 2026-11-12: 「照合で撮れた割合を見て、95% に届くまで
    は完了にしない」): their ids; each finding of them is told the share. One
    whose images cannot be read is 完了 as before (said in `problems`).
    """
    from .covered import GOAL, IDS_PER_QUERY, samples_of, share_of, subtracts, taken_outlines

    mine = {f.row.request_id for f in findings if f.captured == "撮像済み"
            and (req := requests.get(f.row.request_id)) is not None and subtracts(req) and req.achieve == "期間内1回"}
    if not mine:
        return set()
    hf = store.history_fields
    keys = sorted(mine)
    rows: dict = {}
    try:
        for i in range(0, len(keys), IDS_PER_QUERY):
            where = f"({history_where(store, request_ids=keys[i:i + IDS_PER_QUERY])}) AND {hf['captured']} = '撮像済み'"
            for r in load_history(client, store, token, where, cancelled=cancelled):
                rows.setdefault(r.request_id, {})[r.object_id if r.object_id is not None else id(r)] = r
    except EsriError as error:
        if problems is not None:
            problems.append(f"撮像済みの範囲の割合を確認できないため完了扱い（{error}）")
        return set()
    for f in findings:
        if f.captured == "撮像済み" and f.row.request_id in mine:
            # As the finding makes it (asked before it is saved: follow_and_save saves the ledger first).
            rows.setdefault(f.row.request_id, {})[f.row.object_id if f.row.object_id is not None else id(f.row)] = \
                replace(f.row, captured=f.captured, image_id=f.image_id)
    out: set = set()
    for rid in keys:
        req = requests[rid]
        try:
            outlines = taken_outlines(client, catalog, catalog_token, req, list(rows.get(rid, {}).values()), names, cancelled)
        except EsriError as error:
            if problems is not None:
                problems.append(f"「{req.name or rid}」の撮像済みの範囲は読み込み不可のため完了扱い（{error}）")
            continue
        share = share_of(samples_of(req), outlines)
        for f in findings:
            if f.row.request_id == rid and f.captured == "撮像済み":
                f.coverage = share
        if share < GOAL:
            out.add(rid)
    return out


def missed_ids(rows: Sequence[HistoryRow]) -> set:
    """Requests found 未撮像 and not yet offered a raise for it."""
    return {r.request_id for r in rows if r.captured == "未撮像" and not r.boost_done}


def marked(rows: Sequence[HistoryRow], captured: str, image_id: str = "") -> list[Finding]:
    """Findings set by hand (「撮像済みに変更」・「未撮像に変更」) for 採用 rows whose outcome differs."""
    return [Finding(r, captured, image_id if captured == "撮像済み" else "") for r in rows
            if r.result == "採用" and r.captured != captured]


def undone_changes(findings: Sequence[Finding], requests: dict, history: Sequence[HistoryRow]) -> list[tuple[int, dict]]:
    """
    A 期間内1回 request marked 未撮像 (or put back to 未判定, 画像とショットの
    関連付けを外す) by hand after it was 完了 goes back to 有効, unless another
    of its days is still taken (撮像済み rows, n of them for a request taken
    several times a day).
    """
    counts = captured_times(findings, history)
    still = {rid for (rid, _day), n in counts.items() if n >= (requests[rid].times[0] if rid in requests else 1)}
    out: dict[int, dict] = {}
    for f in findings:
        req = requests.get(f.row.request_id)
        if (f.captured == "撮像済み" or req is None or req.object_id is None or req.achieve != "期間内1回"
                or req.status != "完了" or req.id in still):
            continue
        out[req.object_id] = {"status": "有効"}
    return list(out.items())


def history_changes(findings: Sequence[Finding]) -> list[tuple[int, dict]]:
    """
    The history rows' new outcome (a row made 未撮像 again is offered its raise
    again). A row found taken was in the system's plan after all: 採用 (画像の
    入着), whatever its answer was; made 未撮像 by hand again, that 採用 is
    taken back (an answer from the system or by hand stays).
    """
    out = []
    for f in findings:
        if f.row.object_id is None:
            continue
        change = {"captured": f.captured, "imageId": f.image_id, **_adoption_change(f)}
        if f.captured == "未撮像":
            change["boostDone"] = 0
        out.append((f.row.object_id, change))
    return out


def _adoption_change(f: Finding) -> dict:
    row = f.row
    if f.captured == "撮像済み" and row.adoption != "採用":
        return {"adoption": "採用", "adoptionSource": IMAGE_ARRIVED}
    if f.captured != "撮像済み" and row.adoption_source == IMAGE_ARRIVED:
        return {"adoption": "不明", "adoptionSource": None}
    return {}


def settle(findings: Sequence[Finding]) -> None:
    """Puts the findings' outcome on their rows (after they were saved)."""
    for f in findings:
        adoption = _adoption_change(f)
        f.row.captured, f.row.image_id = f.captured, f.image_id
        if adoption:
            f.row.adoption, f.row.adoption_source = adoption["adoption"], adoption["adoptionSource"] or ""
        if f.captured == "未撮像":
            f.row.boost_done = 0


@dataclass
class Tally:
    """How a system's handed-out requests came out."""
    system: str
    taken: int = 0
    missed: int = 0
    pending: int = 0

    @property
    def total(self) -> int:
        return self.taken + self.missed + self.pending

    @property
    def text(self) -> str:
        """「撮像済み 8・未撮像 1・未判定 3（撮像率 89%）」 (the rate over those settled)."""
        settled = self.taken + self.missed
        rate = f"（撮像率 {round(100 * self.taken / settled)}%）" if settled else ""
        return f"撮像済み {self.taken}・未撮像 {self.missed}・未判定 {self.pending}{rate}"


def tally(rows: Sequence[HistoryRow]) -> list[Tally]:
    """The 採用 rows counted per system (in the order met), then all of them as 「計」."""
    by: dict[str, Tally] = {}
    total = Tally("計")
    for r in rows:
        if r.result != "採用":
            continue
        t = by.setdefault(r.system or "—", Tally(r.system or "—"))
        for x in (t, total):
            if r.captured == "撮像済み":
                x.taken += 1
            elif r.captured == "未撮像":
                x.missed += 1
            else:
                x.pending += 1
    return [*by.values(), total] if by else []


def next_step(row: HistoryRow, req: Optional[ImagingRequest], day: date) -> str:
    """
    What becomes of a row's request next (as of `day`, the JST day now):
    完了, 次回の計算で繰り上げ候補 (missed, not yet offered), 繰り上げ確認済み, 期間終了 (missed with
    nothing left of its period), 依頼なし, or 撮像待ち.
    """
    if row.result != "採用":
        return ""
    if req is None:
        return "台帳に依頼なし"
    if row.captured == "撮像済み":
        if req.status == "完了":
            return "完了"
        from .covered import subtracts

        if req.status == "有効" and subtracts(req):
            # Its images take only part of its area (shortfall): the rest goes out on the next days.
            return "撮像済み（範囲の残りは次の出力へ）"
        return "撮像済み"
    if row.captured == "未撮像":
        if req.status != "有効":
            return f"依頼は{req.status}"
        if math.isfinite(req.end) and day_bounds(day)[0] > req.end:
            return "期間終了"
        return "繰り上げ確認済み" if row.boost_done else "次回の計算で持ち越し・繰り上げ候補"
    return "撮像待ち"


def in_days(rows: Sequence[HistoryRow], first: date, last: date) -> list[HistoryRow]:
    """The rows whose target day falls in [first, last]."""
    a, b = first.isoformat(), last.isoformat()
    return [r for r in rows if a <= r.day <= b]


def _saved_only(findings: Sequence[Finding], saved) -> list[Finding]:
    """The findings whose row was saved (`saved.ok`: object ids), the others left as they were."""
    return [f for f in findings if f.row.object_id is not None and f.row.object_id in saved.ok]


def save_shots(client: EsriClient, store: RequestStoreConfig, token: Optional[str], findings: Sequence[Finding],
               problems: list) -> None:
    """
    Puts the outcome of the shots of the rows saved on the shot layer
    (store.sync_shots: 撮像済み when any request of the shot is); what fails
    goes to `problems` and never stops the follow-up (the history is what
    counts for the requests).
    """
    ids = [f.row.shot_id for f in findings if f.row.shot_id]
    if not ids:
        return
    try:
        problems += sync_shots(client, store, token, ids).problems
    except EsriError as error:
        problems.append(f"撮像の範囲の撮像結果の更新に失敗: {error}")


def follow_and_save(client: EsriClient, store: RequestStoreConfig, token: Optional[str], catalog: CatalogConfig, catalog_token: Optional[str],
                    history: Sequence[HistoryRow], requests: dict, now: float, names: SatelliteNames = NO_NAMES,
                    cancelled: Optional[Callable[[], bool]] = None, problems: Optional[list] = None,
                    unusable: Optional[Callable[[str, Sequence], bool]] = None) -> tuple[list[Finding], bool]:
    """
    Follows the history up against the catalog and saves what was found:
    the rows' outcome, their shots' (save_shots), and on the ledger the
    raises undone and 完了. The findings saved, and whether the ledger was
    changed. Rows that could not be saved keep their outcome (they are
    followed up again next time) and the reasons go to `problems`.
    `unusable`: follow_up's (画像の評価).

    The ledger is saved first, then the rows (_save_outcomes): a row saved
    撮像済み is not followed up again, so one whose request kept its raise
    (the ledger not saved) would be handed out every day.
    """
    problems = problems if problems is not None else []
    found = follow_up(client, catalog, catalog_token, history, requests, now, store.miss_after_days, cancelled, names, unusable)
    problems += list(getattr(unusable, "problems", ()) or ())
    found = _savable(store, found)
    if not found:
        return [], False
    # An area whose images take only part of it stays 有効, its rest handed out on the next days.
    partial = shortfall(client, store, token, catalog, catalog_token, found, requests, names, cancelled, problems)
    return _save_outcomes(client, store, token, found, requests, request_changes(found, requests, history, partial), now, problems)


def save_marked(client: EsriClient, store: RequestStoreConfig, token: Optional[str], findings: Sequence[Finding], requests: dict,
                history: Sequence[HistoryRow], now: float, problems: Optional[list] = None) -> bool:
    """Saves outcomes set by hand (ledger, then rows); whether the ledger was changed (the reasons of what failed in `problems`)."""
    problems = problems if problems is not None else []
    findings = _savable(store, findings)
    if not findings:
        return False
    changes = request_changes(findings, requests, history) + undone_changes(findings, requests, history)
    _, changed = _save_outcomes(client, store, token, findings, requests, changes, now, problems)
    return changed


def _savable(store: RequestStoreConfig, findings: Sequence[Finding]) -> list[Finding]:
    """The findings whose row can be saved (a history kept, the row's object id known): the others change nothing."""
    return [f for f in findings if f.row.object_id is not None] if store.history else []


def _save_outcomes(client: EsriClient, store: RequestStoreConfig, token: Optional[str], findings: list[Finding], requests: dict,
                   changes: list[tuple[int, dict]], now: float, problems: list) -> tuple[list[Finding], bool]:
    """
    Saves the ledger's `changes`, then the rows of the findings: those whose
    request's change was not saved are left as they were (followed up, or
    marked, again: their request changed again then). The findings saved, and
    whether the ledger was changed.
    """
    ledger = update_requests(client, store, token, changes, now) if changes else Saved()
    problems += ledger.problems
    _log_auto(client, store, token, requests, changes, ledger, now, problems)
    waiting = {object_id for object_id, _ in changes if object_id not in ledger.ok}
    findings = [f for f in findings if getattr(requests.get(f.row.request_id), "object_id", None) not in waiting]
    saved = update_history(client, store, token, history_changes(findings))
    problems += saved.problems
    findings = _saved_only(findings, saved)
    settle(findings)
    save_shots(client, store, token, findings, problems)
    return findings, bool(ledger.ok)


def _log_auto(client: EsriClient, store: RequestStoreConfig, token: Optional[str], requests: dict,
              changes: list[tuple[int, dict]], ledger: Saved, now: float, problems: list) -> None:
    """
    撮像依頼の承認制: an approved request made 完了 (or 有効 again) here keeps its
    approval; the change is logged 「自動」 (approval.auto_records).
    """
    if not store.approvals:
        return
    from .approval import add_records, auto_records

    by_oid = {r.object_id: r for r in requests.values() if getattr(r, "object_id", None) is not None}
    done = [(by_oid[oid], c["status"]) for oid, c in changes if "status" in c and oid in ledger.ok and oid in by_oid]
    records = [x for status in ("完了", "有効") for x in auto_records([r for r, s in done if s == status], now,
                                                                     "撮像済みで完了" if status == "完了" else "未撮像に戻して有効")]
    try:
        add_records(client, store, token, records)
    except Exception as error:  # noqa: BLE001 (the log never stops the follow-up)
        problems.append(f"承認の記録は保存不可（{error}）")


def found_text(found: Sequence[Finding]) -> str:
    from .covered import GOAL

    taken = sum(1 for f in found if f.captured == "撮像済み")
    text = f"撮像済み {taken} 件・未撮像 {len(found) - taken} 件を確認"
    part = len({f.row.request_id for f in found if f.coverage is not None and f.coverage < GOAL})
    if part:
        text += f"（範囲の一部のみ撮像済みの依頼 {part} 件は未完了とし、残りを次の出力へ）"
    return text


def with_settled_times(client: EsriClient, store: RequestStoreConfig, token: Optional[str], history: Sequence[HistoryRow],
                       requests: dict, cancelled: Optional[Callable[[], bool]] = None) -> list[HistoryRow]:
    """
    The rows to follow up: `history` (the rows still open) and, for a request
    taken several times a day (1 日の回数) with a time of a day still open,
    that day's rows already 撮像済み. Without them a time settled by an
    earlier follow-up was not known: its image was taken again by the next
    time, and the day never counted n (the follow-up run every few minutes,
    core/request/follow_job.py, settles the times one by one).
    """
    pairs = set()
    for r in history:
        req = requests.get(r.request_id)
        if r.result == "採用" and r.captured == "未判定" and (r.occurrence > 1 or (req is not None and req.times[1] > 1)):
            pairs.add((r.request_id, r.day))
    if not pairs or not store.history:
        return list(history)
    captured = store.history_fields["captured"]
    days = sorted(day for _, day in pairs)
    where = (f"({history_where(store, first=days[0], last=days[-1], request_ids=sorted({rid for rid, _ in pairs}))})"
             f" AND {captured} = '撮像済み'")
    known = {r.object_id for r in history if r.object_id is not None}
    extra = [r for r in load_history(client, store, token, where, cancelled=cancelled)
             if (r.request_id, r.day) in pairs and r.object_id not in known]
    return [*history, *extra]
