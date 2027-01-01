"""
「撮像計画ファイル出力」 without Qt: the day worked out (計算) and its files
written (書き出し) as the dock (ui/plan_file_dock.py) does them, so that the
dashboards' 入力 part of the same name (core/dash_inputs/plan_files.py;
tsudo 2026-12-19: 「ファイル出力コマンドまでできたらいいな」) does the very same.

* `gather_day` reads what the day needs (the ledger, the history still
  open, the outages, the forecasts, the passes, the quotas …) in a task
  or a thread of the page's server; `fit_day` fits the requests into the
  passes and limits (DayPlan; the hand's changes refit it), and
  `day_text` says what came of it.
* `build_files` makes the files of the plan (or of the one system written
  from here) and counts the day's earlier history; `confirm_lines` is what
  is asked before writing; `write_files` writes them into the systems'
  folders (or the folder for those naming none) and deletes the files an
  earlier writing split otherwise left; `save_written` saves the history,
  the shots and the raises; `written_text` says what was done.

What depends on the place it runs (the satellites, a GET with the sign-in,
the outages and the satellites' other names as MIKAGE keeps them, a JSON
Schema read) is handed in.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Callable, Optional, Sequence

from .. import audit, classification, errors
from ..esri import EsriError
from ..plan.api import attach, fetch_clouds, on_day, summary_text
from .chances import ahead_span, chances_of, wanted
from .daily import HELD, TAKEN, chance_text, occurrence_key, satellite_name
from .export import encoded, files_of, leftover_files, render, write
from .follow import missed_ids
from .area_follow import follow_areas, redo_count
from .model import day_bounds, jst_day
from .passes import day_passes, find_passes
from .quota import QuotaData
from .repository import ScheduleRepository
from .route import system_names
from .store import Saved, followed_where, handed_where, history_where, replaced_where, shot_days_where, shots_replaced_where
from .use_time import UseBook
from .workflow import (
    DayPlan, Rewrite, boost_changes, clouds_of, forecast_places, gone_since, handed_today, history_of, keep_answers, missed_done,
    new_run_id, not_written, old_tle_text, orbiting, plan_day, radar_of, shots_of, written_summary,
)

#: The most names told of each thing 「最適化」 did (improved_names).
NAMES = 20


def _said(error: BaseException) -> str:
    return errors.describe(error)[0]


def follow_step(repo: ScheduleRepository, follow: Optional[tuple], requests: list, now: float,
                cancelled: Optional[Callable[[], bool]] = None, stop: tuple = (),
                said: Callable[[BaseException], str] = _said) -> tuple[Any, list, list]:
    """
    地域の形に合わせる (tsudo 2026-11-24): the requests following an area
    whose shape was changed (in ArcGIS Pro too) take it before the day is
    worked out (only when the named area layer was edited since the last
    time). (its run or None, the requests, what it said).
    """
    if follow is None or not any(r.named_area_id and r.area_follow for r in requests):
        return None, requests, []
    notes: list = []
    followed = None
    areas, area_token, (since, checked) = follow[1:]
    try:
        followed = follow_areas(repo.client, repo.store, repo.token, areas, requests, now, since, area_token, cancelled, checked)
        requests = followed.requests
        if followed.result is not None:
            notes += [t for t in (followed.result.text(),) if t] + followed.result.problems
    except stop:
        raise
    except Exception as error:  # noqa: BLE001 (the day goes on with the requests' areas as they are, said so)
        notes.append(f"地域の形への調整に失敗。依頼の今の範囲で計算（{said(error)}）")
    return followed, requests, notes


# --- 計算 ----------------------------------------------------------------------------------------


@dataclass
class Gathered:
    """What the day was worked out from (gather_day), and what could not be read (`notes`)."""
    requests: list
    history: list
    forecasts: dict
    passes: Any
    notes: list
    groups: Optional[list]
    quotas: QuotaData
    covered: dict
    looked: list
    ahead: Any
    last_looks: dict
    others: list
    #: The day's satellites (their outages' stricter values; the passes' indices) and the outages read.
    sats: list
    outages: list
    #: 地域の形に合わせる's run (area_follow.FollowRun), None when it did not run.
    followed: Any = None
    #: When the shots of the day handed out already were planned for (SHOT_ID → ms, None by counting): of a day begun.
    times: dict = field(default_factory=dict)


def gather_day(repo: ScheduleRepository, systems: Sequence, sats: list, day: date, now: float, *,
               forecast: Any = None, fetch: Optional[Callable[[str], bytes]] = None,
               read_outages: Callable[[Any, Any], tuple] = lambda client, cancelled: ([], ""),
               satellite_names: Callable[[Any, Any], Any] = None, catalog: Any = None, catalog_token: Optional[str] = None,
               follow: Optional[tuple] = None, cancelled: Optional[Callable[[], bool]] = None,
               check: Callable[[], None] = lambda: None, progress: Callable[[int], None] = lambda n: None,
               stop: tuple = (), said: Callable[[BaseException], str] = _said, orbits: bool = True,
               early_notes: Sequence[str] = (), clouds: Optional[Callable] = None) -> Gathered:
    """
    Reads what the day needs (as 「計算」 of the dock): `sats` the imaging
    plan's satellites (with their modes), `forecast` the cloud forecast
    settings and `fetch` a GET with the sign-in (None: no forecast asked),
    `read_outages(client, cancelled)` → (outages, why not), `satellite_names`
    (client, cancelled) → the satellites' other names, `follow` 地域の形に合わせる
    ((key, named area settings, their token, (since, checked)); None
    without the layer). `check()` raises to stop and `stop` are the
    exceptions it raises (never taken for a reading that failed); `said`
    the text of an error.

    日次の計算の Web ツール (core/request/day_material.py): `orbits` False
    reads only (the passes are not worked out: what was read is the
    material, `passes` and `ahead` None); `early_notes` what 地域の形に合わせる
    said when it ran before the reading (follow_step), in its place; `clouds`
    reads the forecasts instead of plan.fetch_clouds (same arguments).
    """
    store = repo.store
    notes: list = []
    # 衛星の障害情報 as they are now: each satellite (mode) carries those that hit it (their passes are left out),
    # and the day's satellites their stricter values (outages.on_day; the same order, the passes' indices).
    outages, problem = read_outages(repo.client, cancelled)
    if problem:
        notes.append(problem)
    hit = attach(sats, outages, system_names(systems))
    day_sats = on_day(hit, day, now)
    requests = repo.load_requests(cancelled)
    followed, requests, more = follow_step(repo, follow, requests, now, cancelled, stop, said)
    notes += list(early_notes) + more
    groups, note = repo.read_groups(cancelled)
    if note:
        notes.append(note)
    # Only the rows still to be followed up or raised for, not the whole (ever growing) table. They are not
    # followed up here (tsudo, 2026-11-11: 「その照合、計算時の照合なくして」): as 照合 (「照合…」, the
    # scheduled scheduled_follow.py) left them.
    history = repo.load_history(history_where(store, open_rows=True), cancelled=cancelled, shapes=True) if store.history else []
    progress(50)
    # What of the 期間内1回 areas is taken already (the catalog's images of their 撮像済み rows) or handed out on
    # earlier days and not followed up yet (撮像待ち): left out of the day's shots (covered.py).
    covered: dict = {}
    if store.history:
        try:
            names = satellite_names(repo.client, cancelled) if satellite_names is not None else None
            covered, more = repo.read_covered(catalog, catalog_token, requests, day, history, names, cancelled)
            notes += more
        except stop:
            raise
        except Exception as error:  # noqa: BLE001 (the day goes on with the whole areas, said so)
            notes.append(f"撮像済み・撮像待ちの範囲は読み込み不可、範囲全体で計算（{said(error)}）")
    progress(60)
    forecasts: dict = {}
    # Also for the requests missed and carried over to this day (they are candidates too).
    places = forecast_places(requests, day, day_sats, missed_ids(history))
    if places and forecast is not None and fetch is not None:
        try:
            forecasts = (clouds or fetch_clouds)(forecast, places, fetch, cancelled)
        except stop:
            raise
        except Exception as error:  # noqa: BLE001 (the day goes on without the weather)
            notes.append(f"雲量予報の取得に失敗: {said(error)}")
    elif places and forecast is not None:
        notes.append("雲量予報は取得不可（MIKAGE の外）")
    elif places:
        notes.append("雲量予報なし（組織の設定）")
    progress(70)
    # The satellites' passes over the day's requests, from their orbits (once; the hand's changes fit again on them).
    # Those gone by already (a day begun) are not planned for (撮像時刻を超過, 2026-12-28).
    passes = day_passes(requests, day, hit, now, cancelled).leave_gone(now) if orbits else None
    check()
    if passes is not None and passes.problems:
        notes.append("TLE の読み込み不可の衛星は軌道を使わず件数のみで割り当て（" + "、".join(passes.problems[:3]) + "）")
    # The passes of the next days over the 期間内1回 requests: their chances left (改修案 4, chances.py).
    ahead = None
    looked = wanted(requests, day, missed_ids(history)) if store.look_ahead_days > 0 else []
    if looked and orbits:
        first, last = ahead_span(day, store.look_ahead_days)
        ahead = find_passes(looked, first, last, hit, now, cancelled)
        check()
    # How each 定点 request's last image was taken: the passes like it first (改修案 5, geometry.py).
    last_looks: dict = {}
    if store.same_geometry:
        try:
            last_looks = repo.read_last_looks(requests, day, cancelled)
        except stop:
            raise
        except Exception as error:  # noqa: BLE001 (the day goes on without it, said so)
            notes.append(f"前回の撮像方法は読み込み不可のため、考慮せずに計算（{said(error)}）")
    quotas = QuotaData()
    if store.quotas:
        # What the yearly quotas have left (年間撮像上限): the shots of their years, as 照合 left them.
        try:
            quotas = repo.read_quota_data([day], cancelled)
        except stop:
            raise
        except Exception as error:  # noqa: BLE001 (the day goes on without the quotas, said so)
            notes.append(f"年間撮像上限は読み込み不可、上限なしで計算（{said(error)}）")
        notes += quotas.problems[:3]
    others: list = []
    if store.shots and any(s.use_time.limited for s in systems):
        # 軌道の使用時間: the shots of the days before and after handed out on the day's passes count too.
        try:
            others = repo.read_other_uses(day, cancelled)
        except stop:
            raise
        except Exception as error:  # noqa: BLE001 (the day goes on with its own shots only, said so)
            notes.append(f"前後の日の撮像の使用時間は読み込み不可のため、この日の撮像のみで計算（{said(error)}）")
    times = _handed_times(repo, day, now, history, notes, cancelled, stop, said)
    outage_line = summary_text(day_sats, *day_bounds(day), now)
    if outage_line:
        notes.insert(0, outage_line)
    redo = redo_count(history, requests, jst_day(now))
    if redo:
        notes.append(f"地域の形状の変更により出し直し候補となった行 {redo} 件（撮像予定の理由欄）")
    return Gathered(requests, history, forecasts, passes, notes, groups, quotas, covered, looked, ahead, last_looks, others,
                    day_sats, list(outages), followed, times)


def _handed_times(repo: ScheduleRepository, day: date, now: float, history: list, notes: list,
                  cancelled: Optional[Callable[[], bool]], stop: tuple, said: Callable[[BaseException], str]) -> dict:
    """
    When the shots of a day that were handed out already were planned for (SHOT_ID → ms): what was handed out for a pass
    gone by since stays as it was (workflow.gone_rows), and 「最適化」 keeps to the rest (DayPlan.written_at).
    """
    if not (repo.store.shots and handed_today(history, day)):
        return {}
    where = shot_days_where(repo.store, day.isoformat(), day.isoformat())
    try:
        return {s.shot_id: s.pass_time for s in repo.load_shots_where(where, cancelled=cancelled)}
    except stop:
        raise
    except Exception as error:  # noqa: BLE001 (told by the satellites' passes then, said so)
        notes.append(f"書き出し済みの撮像の時刻は読み込み不可、衛星のパスで判断（{said(error)}）")
        return {}


def fit_day(g: Gathered, day: date, systems: Sequence, look_ahead_days: int, target: Optional[str] = None) -> DayPlan:
    """The day's candidates fitted (the passes at each pass's moment for the satellites fitted on the orbits)."""
    sats = g.sats
    used = orbiting(systems, sats)
    clouds = clouds_of(g.requests, day, g.forecasts, passes=g.passes, sats=used, radar=radar_of(sats))
    book = g.quotas.book(day) if g.quotas.quotas else None
    chances = chances_of(g.looked, day, g.passes, g.ahead, sats, g.forecasts, used, clouds, look_ahead_days) if g.ahead else None
    return plan_day(g.requests, day, systems, sats, clouds, g.history, target, g.passes, book, g.covered, chances, g.last_looks,
                    UseBook(g.others), g.times)


def plan_stamp(plan: DayPlan) -> str:
    """
    The plan's outcome in a few letters (16 hex): its candidates in order,
    each 採用 or not, where, when and how. 日次の計算の Web ツール: the page
    asks MIKAGE to write the plan it showed, and MIKAGE writes it only when
    the plan worked out again has the same stamp.
    """
    rows = []
    for c in plan.candidates:
        taken = c.result == TAKEN
        planned = c.planned if isinstance(c.planned, (int, float)) and not isinstance(c.planned, bool) else None
        rows.append([c.key, c.result, c.system.system if c.system else "", satellite_name(c) if taken else "",
                     round(planned) if taken and planned is not None else None, c.scenes if taken else None, c.part, c.parts,
                     bool(c.member), [m.key for m in (c.together or ())], bool(c.boost_taken), c.manual or ""])
    text = json.dumps([plan.day.isoformat(), plan.target or "", rows], ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

def merged_text(plan: Optional[DayPlan]) -> str:
    """「・まとめ 2 組（5 件を 2 回の撮像に）」: requests put into one shot."""
    if plan is None:
        return ""
    leads = [c for c in plan.candidates if c.result == TAKEN and c.merged and not c.member]
    if not leads:
        return ""
    return f"・まとめ {len(leads)} 組（{sum(len(c.together) for c in leads)} 件を {len(leads)} 回の撮像に）"


#: The steps of a day worked out, as written on the button 「最適化」 (`improve_stage`).
IMPROVE, IMPROVED, IMPROVE_AGAIN = "最適化", "最適化済み", "最適化し直す"


def improve_stage(plan: Optional[DayPlan]) -> str:
    """
    What the button says for a day worked out: IMPROVE before, IMPROVED after, IMPROVE_AGAIN when the hand changed it
    since (or it was stopped); "" when there is nothing to improve (no request on a satellite's pass).
    """
    if plan is None or not plan.improvable:
        return ""
    if plan.kept is None:
        return IMPROVE
    return IMPROVED if plan.settled else IMPROVE_AGAIN


def improved_text(plan: Optional[DayPlan]) -> str:
    """「最適化: 採用 54 → 61 件（入った 10・外れた 3・時刻か衛星の変更 12）」: what 「最適化」 did to the plan of 「計算」 ("" without)."""
    kept = plan.kept if plan is not None else None
    if kept is None:
        return ""
    parts = [f"{word} {len(keys)}" for word, keys in (("入った", kept.added), ("外れた", kept.removed), ("時刻か衛星の変更", kept.moved)) if keys]
    taken = f"採用 {kept.before} → {kept.after} 件" if kept.added or kept.removed else f"採用 {kept.after} 件のまま"
    text = f"最適化: {taken}（{'・'.join(parts) or '変更なし'}）"
    return text + ("。途中で停止" if not kept.whole else "" if plan.settled else "。その後に手動の変更あり")


def improved_names(plan: DayPlan) -> str:
    """The requests 「最適化」 put in, left out and moved, by name, a line each (its tooltip)."""
    names = {occurrence_key(c.request.id, c.occurrence): c.request.name or c.request.id for c in plan.candidates}
    kept, lines = plan.kept, []
    for word, keys in (("入った", kept.added), ("外れた", kept.removed), ("時刻か衛星の変更", kept.moved)) if kept is not None else ():
        known = [names[k] for k in keys if k in names]
        if known:
            lines.append(f"{word}: {'・'.join(known[:NAMES])}{f' ほか {len(known) - NAMES} 件' if len(known) > NAMES else ''}")
    return "\n".join(lines)


def chances_text(plan: Optional[DayPlan]) -> str:
    """「・残りの撮像機会が少なく先に置いた依頼 2 件・晴れる日を待つ依頼 1 件」: what the chances did."""
    if plan is None:
        return ""
    own = [c for c in plan.candidates if c.main is None and not c.extra]
    scarce = sum(1 for c in own if c.scarce)
    later = sum(1 for c in own if chance_text(c) and c.later)
    parts = []
    if scarce:
        parts.append(f"残りの撮像機会が少なく先に割り当てた依頼 {scarce} 件")
    if later:
        parts.append(f"晴れる日を待つ依頼 {later} 件")
    return "・" + "・".join(parts) if parts else ""


def shared_text(plan: Optional[DayPlan]) -> str:
    """「・分担 2 件（5 回の撮像に）」: areas too big for one shot handed out in shots of several satellites or passes."""
    if plan is None:
        return ""
    heads = [c for c in plan.candidates if c.result == TAKEN and c.part == 1 and c.parts > 1]
    if not heads:
        return ""
    return f"・分担 {len(heads)} 件（{sum(c.parts for c in heads)} 回の撮像に）"


def day_text(plan: DayPlan, notes: Sequence[str], no_systems: bool = False) -> str:
    """「2026-12-20: 候補 14 件・採用 9 件・見送り 5 件…」 after a calculation, with what could not be read."""
    # The shots of an area shared out past its first are rows of it, not requests of their own.
    own = [c for c in plan.candidates if c.main is None]
    taken = sum(1 for c in own if c.result == TAKEN)
    text = f"{plan.day.isoformat()}: 候補 {len(own)} 件・採用 {taken} 件・見送り {len(own) - taken} 件"
    pinned = sum(1 for c in plan.candidates if c.pinned)
    if pinned:
        text += f"（うち 他のシステムで書き出し済み {pinned} 件）"
    past = sum(1 for c in own if c.past is not None and not c.pinned)
    if past:
        text += f"（うち 書き出し済みで撮像時刻を超過 {past} 件: 書き出しの対象外、前回の行は残る）"
    text += merged_text(plan) + shared_text(plan) + chances_text(plan)
    if no_systems:
        text += "（出力するシステムなし。管理者に連絡: requestExports）"
    # The orbits it was placed on from TLEs far from the day (改修案 10).
    old = old_tle_text(plan)
    return "。".join([text, *notes, *([old] if old else [])])


# --- The hand's changes ---------------------------------------------------------------------------


def move_before(plan: DayPlan, chosen: Any, before: Any = None) -> None:
    """
    Puts a candidate in the order just before another (`before`; None: last),
    as places kept in the order (Candidate.rank), then fits again (the dock's
    上へ・下へ move a row past the next one the same way).
    """
    for i, c in enumerate(plan.candidates):
        c.rank = float(i)
    rest = [c for c in plan.candidates if c is not chosen]
    at = next((i for i, c in enumerate(rest) if c is before), len(rest)) if before is not None else len(rest)
    lower = rest[at - 1].rank if at > 0 else -1.0
    upper = rest[at].rank if at < len(rest) else float(len(plan.candidates))
    chosen.rank = (lower + upper) / 2
    plan.refit()


def reset(plan: DayPlan) -> None:
    """The hand's changes undone (採用・見送り, the order, the raises left as offered)."""
    for c in plan.candidates:
        c.manual, c.rank, c.boost_taken = None, None, True
    plan.refit()


def frozen(plan: DayPlan) -> DayPlan:
    """One copy for the files, the history and the raises, whatever is changed meanwhile (#84)."""
    return replace(plan, candidates=[replace(c, warnings=list(c.warnings)) for c in plan.candidates])


# --- 書き出し ----------------------------------------------------------------------------------------


@dataclass
class Built:
    """
    The files of a plan (build_files): None when another system wrote meanwhile (`changed`: their systems), or when
    passes to write went by (`gone`: their requests).
    """
    files: Optional[list]
    earlier: int = 0
    changed: list = field(default_factory=list)
    gone: list = field(default_factory=list)


@dataclass(frozen=True)
class FileShape:
    """
    What writing needs of a plan whose files were made elsewhere (the web tool 「日次の計算」,
    day_remote.py): its day, the system written, the systems, and the other systems' handed rows
    it was worked out with (prepare, write_files, save_written, changed_text and others_changed
    take it for the plan).
    """
    day: date
    target: Optional[str]
    systems: list
    others: frozenset = frozenset()

    def others_handed(self) -> frozenset:
        return self.others


def others_changed(plan: Any, repo: ScheduleRepository) -> list:
    """
    The other systems whose history of the day changed since 「計算」 (when one
    system is written from here): a request would be in two files, or in none.
    """
    target, store = plan.target, repo.store
    if not (target and store and store.history):
        return []
    now = frozenset((r.request_id, r.system) for r in repo.load_history(handed_where(store, plan.day.isoformat()))
                    if r.system and r.system != target)
    return sorted({s for _, s in now ^ plan.others_handed()})


def earlier_count(plan: Any, repo: ScheduleRepository) -> int:
    """The day's history rows already written (of the system written): replaced or kept."""
    store = repo.store
    return repo.count_history(replaced_where(store, plan.day.isoformat(), plan.target)) if store and store.history else 0


def build_files(plan: DayPlan, repo: ScheduleRepository, run: float, load_schema: Callable[[str], dict]) -> Built:
    """
    The files of the plan (only the system written from here, `plan.target`),
    and the day's history rows already written (to be replaced or kept).
    Another system written since 「計算」 would leave a request in two
    files, or in none: then no files (`changed`). Nor are there any when a
    pass to write has gone by since (`gone`).
    """
    gone = gone_since(plan, run)
    if gone:
        return Built(None, gone=gone)
    changed = others_changed(plan, repo)
    if changed:
        return Built(None, 0, changed)
    target = plan.target
    systems = [s for s in plan.systems if s.system == target] if target else plan.systems
    files = render(plan.candidates, systems, plan.day, run, load_schema)
    return Built(files, earlier_count(plan, repo))


def changed_text(plan: DayPlan, changed: Sequence[str], gone: Sequence[str] = ()) -> str:
    """Why writing stopped: another system's history changed since 「計算」, or passes to write went by (`gone`)."""
    if gone:
        names = "・".join(gone[:3]) + (" …" if len(gone) > 3 else "")
        return f"計算後に撮像時刻を超過した依頼 {len(gone)} 件（{names}）のため書き出しを中止。再度「計算」してから書き出し"
    labels = {s.system: s.label for s in plan.systems}
    return f"計算後に {'・'.join(labels.get(s, s) for s in changed)} の出力履歴が変わったため書き出しを中止。再度「計算」してから書き出し"


def file_label(w: Any) -> str:
    """「A システム」, one of a system's files 「A システム（2/3）」."""
    return f"{w.system.label}（{w.part}/{w.parts}）" if w.parts > 1 else w.system.label


def own_folders(systems: Sequence, target: Optional[str] = None) -> tuple[list, bool]:
    """
    Where the files of the systems written (`target`: that one alone) go when the settings say it (`folder`): (the
    systems' labels, folder) of each folder, and whether some have none (theirs go to the folder chosen on the screen).
    """
    mine = [s for s in systems if target is None or s.system == target]
    folders: dict = {}
    for s in mine:
        if s.folder:
            folders.setdefault(s.folder, []).append(s.label)
    return [("・".join(labels), folder) for folder, labels in folders.items()], any(not s.folder for s in mine) or not mine


def _same_folder(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def leftovers(plan: DayPlan, run: float, targets: list, fallback: str = "") -> list:
    """
    (system, folder, name) of the files in the folders named as a system's
    files of the day with another number (`maxPerFile`): left from an
    earlier writing split otherwise, they are deleted once its files are
    written. Never a file that could be another system's of the same
    folder (`fallback`: the folder of the systems that name none).
    """
    out = []
    for system in {w.system.system: w.system for w, _ in targets}.values():
        if system.max_per_file <= 0:
            continue
        for folder in dict.fromkeys(f for w, f in targets if w.system is system):
            try:
                listed = os.listdir(folder)
            except OSError:
                continue
            names = [w.file_name for w, f in targets if w.system is system and f == folder]
            others = [s for s in plan.systems if s.system != system.system and (s.folder or fallback)
                      and _same_folder(s.folder or fallback, folder)]
            out += [(system.system, folder, n) for n in leftover_files(system, plan.day, run, names, listed, others)]
    return out


@dataclass
class Ready:
    """The files to write and what is asked before (prepare)."""
    #: (file, folder) of the systems whose files all fit; the files not fit (schema …).
    targets: list
    broken: list
    lines: list
    #: The day's history rows already written (of the system written): replaced or kept.
    earlier: int = 0
    #: The label of the system written from here ("" for all).
    label: str = ""
    #: Files overwritten, and those left by an earlier writing (deleted).
    existing: list = field(default_factory=list)
    leftovers: list = field(default_factory=list)
    #: Why nothing can be written ("": it can).
    problem: str = ""


def prepare(plan: DayPlan, run: float, files: list, fallback: str, earlier: int = 0) -> Ready:
    """
    The files of the systems whose files all fit, into their folders (or
    `fallback` for those naming none), and what is asked before writing
    them (the files, those overwritten or deleted, those not fit).
    """
    broken = [w for w in files if w.errors]
    unfit = {w.system.system for w in broken}
    good = [w for w in files if w.system.system not in unfit]
    target = plan.target
    label = next((s.label for s in plan.systems if s.system == target), target or "")
    if any(not w.system.folder for w in good) and not fallback:
        return Ready([], broken, [], earlier, label, problem="出力先のフォルダを指定")
    targets = [(w, w.system.folder or fallback) for w in good]
    existing = [os.path.join(f, w.file_name) for w, f in targets if os.path.exists(os.path.join(f, w.file_name))]
    left = leftovers(plan, run, targets, fallback)
    lines = [f"{file_label(w)}: {os.path.join(f, w.file_name)}（{w.count} 件）" for w, f in targets]
    if target:
        lines.append(f"{label} の分のみ書き出し（他のシステムのファイルと出力履歴は変更なし）")
    if broken:
        lines += ["書き出さないもの（スキーマに不一致など）:"] + [f"{file_label(w)}: {'、'.join(w.errors[:3])}" for w in broken]
        if any(w.parts > 1 for w in broken):
            lines.append("（分割したファイルのいずれかが不正なシステムは、全ファイルの書き出しを中止）")
    if existing:
        lines.append(f"上書きするファイル {len(existing)} 件")
    if left:
        lines.append(f"前回の書き出しで残っている番号違いのファイル {len(left)} 件を削除: "
                     + "、".join(n for _, _, n in left[:5]) + (" …" if len(left) > 5 else ""))
    return Ready(targets, broken, lines, earlier, label, existing, left)


def earlier_line(ready: Ready) -> str:
    """What is asked when the day's history has rows already (replace them, or add)."""
    whose = f"{ready.label} の" if ready.label else ""
    return (f"この日の{whose}出力履歴（未判定）が {ready.earlier} 件登録済み。置き換えると前回の行を削除して今回の行を保存。"
            "採否は、今回も同じシステムに出力する依頼には引き継ぎ、今回出力しない依頼の行は採否ごと残る。撮像時刻を超過した行もそのまま残る")


@dataclass
class Writing:
    """The files written (write_files)."""
    paths: list
    done: list
    #: system → why its file was not written (not fit, or the disk refused).
    failures: dict
    problems: list
    cleared: int = 0


def level_of(plan: Any, system: str) -> Optional[classification.Marking]:
    """
    The 機密区分 of a system's file, for the audit log alone (another system reads the file: never marked): its tables' and
    its satellites' own.
    """
    levels = classification.current()
    mine = {c.satellite.level for c in getattr(plan, "candidates", ()) if c.satellite is not None and c.system is not None and c.system.system == system}
    return classification.highest([levels.of_tables("TBL_IMAGING_REQUEST", "TBL_SATELLITE"), *map(levels.named, mine)])


def write_files(plan: Any, ready: Ready, made: Optional[dict] = None) -> Writing:
    """
    Writes the files (the audit log told; `made`: where they were made, added to its lines),
    then deletes the leftovers of the systems written.
    """
    paths, problems, done = [], [], []
    failures: dict = {}
    for w in ready.broken:
        failures.setdefault(w.system.system, "、".join(w.errors[:2]))
    for w, folder in ready.targets:
        try:
            path = write(w, folder)
            paths.append(path)
            done.append(w)
            detail = {"system": w.system.system, "day": plan.day.isoformat(), **(made or {})}
            audit.record("export", "plan-file", path, count=w.count, detail=classification.detail(level_of(plan, w.system.system), detail), file=path)
        except OSError as error:
            reason, said = errors.describe(error)
            problems.append(f"{file_label(w)}: {reason}")
            audit.error("file-save", getattr(error, "filename", None) or folder, reason,
                        detail={"what": "plan-file", "system": w.system.system, "said": said})
            failures.setdefault(w.system.system, reason)
            continue
        _, notes = encoded(w)
        problems += [f"{file_label(w)}: {n}" for n in notes + w.warnings[:3]]
    cleared = 0
    for system, folder, name in ready.leftovers:
        if system in failures:
            continue
        try:
            os.remove(os.path.join(folder, name))
            cleared += 1
            audit.record("export", "plan-file-removed", os.path.join(folder, name), detail={"system": system})
        except OSError as error:
            problems.append(f"{name} の削除に失敗: {errors.describe(error)[0]}")
    return Writing(paths, done, failures, problems, cleared)


@dataclass
class Rows:
    """What goes to the history, the shots and the ledger for the files written (rows_of)."""
    rows: list
    shots: list
    boosts: list
    done_rows: list
    run_id: str
    #: The day's earlier rows kept as they are, their passes gone by (HistoryRow.place of each; DayPlan.gone).
    gone: list = field(default_factory=list)


def rows_of(plan: DayPlan, run: float, writing: Writing, repo: ScheduleRepository) -> Rows:
    """
    A request is 採用 with the file it is in; those of a file not written are
    kept as 見送り, their raises left for later.
    """
    target = plan.target
    written = files_of(writing.done)
    run_id = new_run_id()
    rows = history_of(plan, run, written, run_id, failures=writing.failures, system=target)
    # The shots of the rows written (撮像の範囲), each request's history row naming its own (SHOT_ID).
    shots = shots_of(plan, run, written, run_id, target) if repo.store and repo.store.shots else []
    skip = not_written(plan, written, target)
    return Rows(rows, shots, boost_changes(plan, skip, target), missed_done(plan, skip, target), run_id, sorted(plan.gone))


@dataclass
class SavedRows:
    """What was saved after the files (save_written)."""
    saved: Saved
    raised: Saved
    marked: Saved
    removed: int
    rewrite: Rewrite
    notes: list
    shots: int


def save_written(repo: ScheduleRepository, plan: DayPlan, run: float, rows: Rows, writing: Writing, replace_earlier: bool,
                 earlier: int) -> SavedRows:
    """
    The history rows (replacing the day's earlier rows, their answers
    carried, when `replace_earlier`), the shots, the raises and the missed
    rows done. The history (what each request was) matters more than the
    shots: kept even when the shots cannot be.
    """
    target = plan.target
    day = plan.day.isoformat()
    notes = []
    if any(w.links for w in writing.done) and repo.store is not None and repo.store.history:
        # A file naming its rows by 外部連携ID, and a table that cannot keep them: the answers cannot be matched by them.
        lacking = repo.history_has(("linkId",))
        if lacking:
            notes.append(f"出力履歴に属性 {lacking[0]} がないため外部連携IDの保存に失敗（管理者に連絡）［E704］")
    removed = 0
    rewrite = Rewrite(rows=list(rows.rows))
    if replace_earlier and earlier and repo.store.history:
        # The systems' answers already read in are carried to the new rows, or kept (tsudo, 2026-11-09).
        # With their areas: an answer for an area changed since (地域の形に合わせる) is not carried.
        before = repo.load_history(replaced_where(repo.store, day, target), shapes=True)
        rewrite = keep_answers(before, rows.rows, rows.gone)
        gone = repo.delete_history_rows(rewrite.gone)
        removed, notes = int(gone), notes + gone.problems
        if repo.store.shots:
            # The earlier shots go with their rows; those of rows kept as they were stay, and those of rows
            # already followed up (not replaced: what they were taken in, and its 「数えない」).
            left = {r.shot_id for r in before if r.object_id not in set(rewrite.gone)}
            try:
                left |= {r.shot_id for r in repo.load_history(followed_where(repo.store, day, target))}
                notes += repo.delete_shots(shots_replaced_where(repo.store, day, target, sorted(left))).problems
            except EsriError as error:
                notes.append(f"前回の撮像の範囲は消去不可（{error}）")
    saved = repo.add_history(rewrite.rows)
    try:
        kept_shots = repo.add_shots(rows.shots)
    except EsriError as error:
        kept_shots = Saved(0, [f"撮像の範囲の保存に失敗: {error}"])
    notes += kept_shots.problems
    raised = repo.update_requests(rows.boosts, run)
    marked = repo.update_history(rows.done_rows)
    return SavedRows(saved, raised, marked, removed, rewrite, notes + saved.problems + raised.problems + marked.problems, int(kept_shots))


def written_text(ready: Ready, writing: Writing, rows: Rows, result: SavedRows, history: bool) -> str:
    """「書き出し: A 9 件・出力履歴 9 件…」: what was written and saved."""
    text = f"書き出し: {written_summary(writing.done)}"
    if writing.cleared:
        text += f"・残っていた番号違いのファイル {writing.cleared} 件を削除"
    if history:
        saved = int(result.saved)
        text += f"・出力履歴 {saved} 件" if saved == len(rows.rows) else f"・出力履歴 {saved}/{len(rows.rows)} 件"
        if result.removed:
            text += f"（前回の {result.removed} 件を置き換え）"
        if result.rewrite.carried:
            text += f"・採否を引き継いだ行 {result.rewrite.carried} 件"
        if result.rewrite.kept:
            text += f"・採否ごと残した前回の行 {result.rewrite.kept} 件"
        if result.rewrite.past:
            text += f"・撮像時刻を超過して残した前回の行 {result.rewrite.past} 件"
    if rows.shots:
        text += f"・撮像の範囲 {result.shots} 件" if result.shots == len(rows.shots) else f"・撮像の範囲 {result.shots}/{len(rows.shots)} 件"
    if int(result.raised):
        text += f"・繰り上げ {int(result.raised)} 件"
    if ready.broken:
        unfit = {w.system.system for w in ready.broken}
        text += f"・書き出さなかったシステム {len(unfit)}（{'、'.join(f'{file_label(w)}: {w.errors[0]}' for w in ready.broken)}）"
    if writing.problems:
        text += "・" + "、".join(writing.problems)
    if result.notes:
        text += f"。保存に失敗したもの（再度「書き出し」で置き換えるとやり直し可能）: {'、'.join(result.notes[:5])}"
    return text


__all__ = [
    "Built", "FileShape", "Gathered", "Ready", "Rows", "SavedRows", "Writing", "build_files", "chances_text", "changed_text", "day_text",
    "earlier_count", "earlier_line", "file_label", "IMPROVE", "IMPROVE_AGAIN", "IMPROVED", "improve_stage", "fit_day", "follow_step", "frozen", "gather_day", "leftovers", "merged_text", "move_before", "others_changed", "own_folders", "plan_stamp", "prepare", "reset", "rows_of",
    "save_written", "shared_text", "write_files", "written_text", "HELD", "TAKEN",
]
