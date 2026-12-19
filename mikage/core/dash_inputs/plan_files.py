"""
手元用ダッシュボードの入力の部品「撮像計画ファイル出力」 (tsudo 2026-12-19: 案 3「撮像予定の採否と優先度」に
「ファイル出力コマンドまでできたらいいな」; 設計方針を「この方針で作る」で承認): MIKAGE の同じ名前のドックと同じ仕事を
ページから。

* 計算（`run`）: 対象日（はじめは明日）とシステムを選んで、ドックの「計算」と同じ関数（core/request/day_files.py:
  雲量予報・軌道・システムの上限・年間上限・地域の形に合わせる）で、その日の候補を枠に詰める。結果はこの窓口に
  ページのパネルごと（`session`）に残す。
* 手の変更（`change`）: 採用・見送り（ドックの「採用」のチェックと同じ。入れると枠を超えても採用）、順番（上に
  あるほど先に詰める。ドックの「上へ・下へ」と同じ置き方）、繰り上げ、手の変更を戻す。変えるたびに詰め直す。
* 書き出し（`prepare` → `write`）: ドックと同じ確認（ファイル・件数・上書き・前回の出力履歴の置き換え／追加）の
  あと、この PC の各システムの出力先（なければドックで決めたフォルダ）にファイルを書き、出力履歴・撮像の範囲・
  繰り上げを保存する。書いたフォルダは「フォルダを開く」（MIKAGE の操作 open_folder）で開ける。

ページから受けるのは候補の印（Candidate.key）と操作だけで、ファイル・出力履歴は MIKAGE が計算した中身から作る。
機能の決まり: 撮像計画ファイル出力（撮像計画の担当）。計算も地域の形に合わせて台帳を直すことがあるので同じ決まり。

MIKAGE のまわり（衛星カタログ・サインインつきの取得・障害情報・スキーマ・出力先のフォルダ）は、窓口の env の
`plan_tools(ask)` があればそれ（QGIS: ui/dash_inputs_web.py）、なければ設定ファイルから読む（`plain_tools`）。
"""
from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from ..config import load_jsonc
from ..plan.api import load_outages
from ..request.api import (
    HELD, TAKEN, CandidateFilter, ScheduleRepository, build_files, chance_text, changed_text, convert_priority, cover_text, day_text,
    earlier_line, fit_day, frozen, gather_day, JST, kind_text, look_text, merge_text, move_before, occurrence_text, pace_text,
    part_text, prepare, priority_text, reset_plan, room_text, rows_of, satellite_name, save_written, shown, write_files, written_text,
)
from .common import Ask, InputError, field_of, text, wrote
from .sats import satellite_names, satellites

LABEL = "撮像計画ファイル出力"
FEATURE = "撮像計画ファイル出力"
#: 残しておく計算の数（ページのパネルごと）と、残す時間（s）。
SESSIONS, KEEP_S = 8, 6 * 3600
#: 1 回に変えられる候補の数。
MOST = 200
_LOCK = threading.Lock()


# ---- MIKAGE のまわり ------------------------------------------------------------------------------


@dataclass
class PlanTools:
    """計算と書き出しがまわりに頼むもの（QGIS では MIKAGE のもの、単独のサーバーでは設定ファイルから）。"""
    #: 撮像計画の衛星（センサーのモードつき、別名つき）。
    satellites: Callable[[], list]
    #: サインインつきの GET（雲量予報）。None は雲量予報を取らない。
    fetch: Optional[Callable[[str], bytes]] = None
    #: (client, cancelled) → (障害情報, 読めなかった理由)。
    outages: Callable[[Any, Any], tuple] = lambda client, cancelled: ([], "")
    #: (client, cancelled) → 衛星の別名。
    names: Optional[Callable[[Any, Any], Any]] = None
    #: JSON Schema の読み込み（requestExports[].schema がファイルのとき）。
    schema: Callable[[str], dict] = lambda path: (_ for _ in ()).throw(OSError(f"スキーマを読めない: {path}"))
    #: 出力先を決めていないシステムのフォルダ（"" はなし）。
    folder: Callable[[], str] = lambda: ""
    #: 地域の形に合わせる: 保存先 → (覚えるキー, 地域の設定, トークン, (前回, 見た時刻))。None は使わない。
    follow: Callable[[Any], Optional[tuple]] = lambda store: None
    #: 地域の形に合わせたあと、覚えるもの（キー, 印, 今）。
    followed: Callable[[str, Any, float], None] = lambda key, stamp, now: None
    #: 読んだ障害情報を MIKAGE に渡す（撮像計画の木・撮像予定がすぐ出す）。
    outages_read: Callable[[list], None] = lambda outages: None


def plain_tools(ask: Ask) -> PlanTools:
    """設定ファイルから（MIKAGE の外: 単独のサーバー・テスト）。雲量予報は取らない。"""
    config = ask.config()
    env = ask.env
    source = getattr(config, "satellite_outages", None)

    def sats() -> list:
        names = satellite_names(ask)
        found = satellites(ask)
        return [replace(s, aliases=tuple(sorted(names.expand(s.name, s.id)))) for s in found] if names else found

    def outages(client, cancelled) -> tuple:
        if source is None:
            return [], ""
        try:
            return load_outages(client, source, None, cancelled), ""
        except Exception as error:  # noqa: BLE001 (the day goes on without them, said so)
            return [], f"衛星の障害情報は読み込み不可（{error}）"

    base = getattr(env, "files", "") or ""

    def schema(path: str) -> dict:
        full = path if os.path.isabs(path) else os.path.join(base or os.getcwd(), path)
        with open(full, encoding="utf-8-sig") as f:
            value = load_jsonc(f.read())
        if not isinstance(value, dict):
            raise ValueError("JSON Schema はオブジェクトで指定")
        return value

    return PlanTools(sats, None, outages, lambda client, cancelled: satellite_names(ask, client), schema,
                     lambda: getattr(env, "out", "") or "")


def _tools(ask: Ask) -> PlanTools:
    made = getattr(ask.env, "plan_tools", None)
    return made(ask) if callable(made) else plain_tools(ask)


# ---- 計算をページのパネルごとに残す -------------------------------------------------------------------


@dataclass
class Session:
    plan: Any
    store: Any
    notes: list
    text: str
    at: float
    #: 書き出しの確認まで済んだもの（固めた計画, run, Ready, 合言葉）。
    ready: Optional[tuple] = None
    #: 書き出したフォルダ（「フォルダを開く」で開けるもの）。
    folders: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)


def _sessions(ask: Ask) -> OrderedDict:
    return ask.kept.setdefault("plan_files", OrderedDict())


def _key(body: Any) -> str:
    key = text(field_of(body, "session"), 100)
    if not key:
        raise InputError("パネルの印なし（ページを読み直す）")
    return key


def _session(ask: Ask, body: Any) -> Session:
    key = _key(body)
    with _LOCK:
        kept = _sessions(ask)
        s = kept.get(key)
        if s is None or time.monotonic() - s.at > KEEP_S:
            kept.pop(key, None)
            raise InputError("計算の結果なし（「計算」からやり直す）")
        kept.move_to_end(key)
        return s


def _keep(ask: Ask, key: str, s: Session) -> None:
    with _LOCK:
        kept = _sessions(ask)
        kept[key] = s
        kept.move_to_end(key)
        while len(kept) > SESSIONS:
            kept.popitem(last=False)


# ---- 値 -------------------------------------------------------------------------------------------


def _stores(ask: Ask) -> list:
    return list(getattr(ask.config(), "request_stores", None) or [])


def _systems(ask: Ask) -> list:
    return list(getattr(ask.config(), "request_exports", None) or [])


def _day(now: float, ahead: int = 0) -> str:
    return (datetime.fromtimestamp(now / 1000, tz=JST).date() + timedelta(days=ahead)).isoformat()


def state(ask: Ask) -> dict[str, Any]:
    """保存先・システム・明日（日本時間）と、使えるか（担当）。"""
    stores = _stores(ask)
    if not stores:
        raise InputError("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］")
    systems = _systems(ask)
    return {
        "canWrite": ask.env.allows(FEATURE), "stores": [s.label for s in stores],
        "systems": [{"system": s.system, "label": s.label, "folder": bool(s.folder)} for s in systems],
        "today": _day(ask.now), "tomorrow": _day(ask.now, 1),
    }


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _card(c, now: float) -> dict[str, Any]:
    """候補 1 枚（ドックの表の 1 行と同じ中身）。"""
    r = c.request
    taken = c.result == TAKEN
    merged = merge_text(c) if taken else ""
    note = [x for x in (part_text(c), cover_text(c), kind_text(c), chance_text(c), look_text(c), pace_text(c)) if x]
    cloud = None if not (c.weather or c.mixed) or c.forecast is None else round(c.forecast)
    boost = ({"offer": c.boost_offer - r.boost, "reason": c.boost_reason, "taken": bool(c.boost_taken)}
             if c.boost_offer is not None else None)
    return {
        "key": c.key, "id": r.id, "name": r.name or r.id, "times": occurrence_text(c), "group": r.group, "category": r.category,
        "priority": priority_text(r.priority), "out": c.priority,
        "outText": convert_priority(c.priority, c.system.priority) if c.system else "",
        "result": c.result, "reason": c.reason if not taken else "", "merged": merged, "notes": note, "warnings": list(c.warnings),
        "system": c.system.label if c.system else "", "systemId": c.system.system if c.system else "",
        "satellite": satellite_name(c), "time": _num(c.planned) if taken else None,
        "scenes": (0 if c.member else c.scenes) if taken else None, "member": bool(c.member) and taken,
        "together": len(c.together) if taken and c.merged and not c.member else 0,
        "cloud": cloud, "weather": bool(c.weather or c.mixed), "boost": boost, "manual": c.manual or "",
        "pinned": " ".join(c.pinned) if c.pinned else "", "part": c.part, "parts": c.parts, "sub": c.main is not None,
        "carried": bool(c.carried),
    }


def _view(s: Session, now: float) -> dict[str, Any]:
    """ページに出すもの: 状態の文・システムの枠の残り・年間上限・候補（詰めた順。選んだシステムのもの）。"""
    plan = s.plan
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
        "day": plan.day.isoformat(), "store": s.store.label, "target": target or "", "text": s.text,
        "counts": {"all": len(own), "taken": sum(1 for c in own if c.result == TAKEN)},
        "rooms": [{"system": x.system, "label": x.label, "text": rooms.get(x.system, "")} for x in plan.systems
                  if not target or x.system == target],
        "quota": lines, "low": low, "cards": [_card(c, now) for c in listed], "shown": len(listed), "total": len(plan.candidates),
        "folders": list(s.folders),
    }


# ---- 計算 -------------------------------------------------------------------------------------------


def run(ask: Ask, body: Any) -> dict[str, Any]:
    """{session, store?, day, system?} → その日の候補を枠に詰めたもの（ドックの「計算」と同じ）。"""
    ask.need(FEATURE, "計算")
    key = _key(body)
    stores = _stores(ask)
    if not stores:
        raise InputError("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］")
    label = text(field_of(body, "store"), 300)
    store = next((s for s in stores if s.label == label), stores[0]) if label else stores[0]
    day_text_ = text(field_of(body, "day"), 20)
    try:
        day = datetime.strptime(day_text_, "%Y-%m-%d").date()
    except ValueError:
        raise InputError("対象日が日付でない（例: 2026-12-20）") from None
    systems = _systems(ask)
    target = text(field_of(body, "system"), 200) or None
    if target and target not in {s.system for s in systems}:
        raise InputError(f"システム「{target}」が設定ファイルにない")
    tools = _tools(ask)
    config = ask.config()
    catalogs = list(getattr(config, "image_catalogs", None) or [])
    catalog = (next((c for c in catalogs if c.label == store.catalog), None) if store.catalog else (catalogs[0] if catalogs else None))
    sats = tools.satellites()
    repo = ScheduleRepository(ask.client(), store, None)
    follow = tools.follow(store)
    now = float(ask.now)
    gathered = gather_day(repo, systems, sats, day, now, forecast=getattr(config, "cloud_forecast", None), fetch=tools.fetch,
                          read_outages=tools.outages, satellite_names=tools.names, catalog=catalog, follow=follow)
    tools.outages_read(gathered.outages)
    followed = gathered.followed
    if followed is not None and follow is not None and followed.stamp is not None and not (followed.result and followed.result.held):
        tools.followed(follow[0], followed.stamp, now)
    plan = fit_day(gathered, day, systems, store.look_ahead_days, target)
    s = Session(plan, store, list(gathered.notes), day_text(plan, gathered.notes, not systems), time.monotonic())
    _keep(ask, key, s)
    return _view(s, now)


# ---- 手の変更 -------------------------------------------------------------------------------------------


def _find(plan, key: str):
    c = next((c for c in plan.candidates if c.key == key), None) if key else None
    if c is None:
        raise InputError("候補が見つからない（「計算」し直す）")
    return c


def change(ask: Ask, body: Any) -> dict[str, Any]:
    """
    {session, op, keys?, before?, on?, system?}: take（採用）・hold（見送り）・move（before の前へ。なければ最後）・
    boost（繰り上げ on/off）・reset（手の変更を戻す）・system（書き出すシステム）。take に before があれば順番も。
    """
    ask.need(FEATURE, "採用・見送りの変更")
    s = _session(ask, body)
    op = text(field_of(body, "op"), 20)
    keys = [k for k in (text(x, 200) for x in (field_of(body, "keys") or [])[:MOST] if isinstance(field_of(body, "keys"), list)) if k]
    with s.lock:
        if s.ready is not None and op != "system":
            s.ready = None
        plan = s.plan
        if op in ("take", "hold"):
            if not keys:
                raise InputError("候補を選ぶ")
            chosen = [_find(plan, k) for k in keys]
            before = text(field_of(body, "before"), 200)
            for c in chosen:
                c.manual = TAKEN if op == "take" else HELD
            if before and op == "take":
                anchor = _find(plan, before)
                for c in chosen:
                    if c is not anchor:
                        move_before(plan, c, anchor)
            elif field_of(body, "last") is True and op == "take":
                for c in chosen:
                    move_before(plan, c, None)
            else:
                plan.refit()
        elif op == "move":
            if not keys:
                raise InputError("候補を選ぶ")
            before = text(field_of(body, "before"), 200)
            anchor = _find(plan, before) if before else None
            for k in keys:
                c = _find(plan, k)
                if c is not anchor:
                    move_before(plan, c, anchor)
        elif op == "boost":
            for k in keys:
                c = _find(plan, k)
                if c.boost_offer is not None:
                    c.boost_taken = field_of(body, "on") is not False
            plan.refit()
        elif op == "reset":
            reset_plan(plan)
        elif op == "system":
            target = text(field_of(body, "system"), 200) or None
            if target and target not in {x.system for x in plan.systems}:
                raise InputError(f"システム「{target}」が設定ファイルにない")
            if plan.target != target:
                plan.target = target
                plan.refit()
                s.ready = None
        else:
            raise InputError(f"操作が不明: {op}")
        s.text = day_text(plan, s.notes, not plan.systems)
        return _view(s, float(ask.now))


# ---- 書き出し -------------------------------------------------------------------------------------------


def prepare_files(ask: Ask, body: Any) -> dict[str, Any]:
    """{session} → 書き出しの確認（ファイル・件数・上書き・前回の出力履歴）。ほかのシステムが先に書いていれば ok: False。"""
    ask.need(FEATURE, "書き出し")
    s = _session(ask, body)
    tools = _tools(ask)
    with s.lock:
        plan = frozen(s.plan)
        run_at = float(ask.now)
        repo = ScheduleRepository(ask.client(), s.store, None)
        built = build_files(plan, repo, run_at, tools.schema)
        if built.files is None:
            return {"ok": False, "text": changed_text(plan, built.changed)}
        if not any(c.result == TAKEN and not c.pinned and (plan.target is None or c.system.system == plan.target) for c in plan.candidates):
            raise InputError("書き出す採用の依頼なし")
        ready = prepare(plan, run_at, built.files, tools.folder(), built.earlier)
        if ready.problem:
            raise InputError(f"{ready.problem}（出力先のないシステムのフォルダは MIKAGE の「撮像計画ファイル出力」で指定）")
        token = f"{int(run_at)}-{len(ready.targets)}-{id(ready)}"
        s.ready = (plan, run_at, ready, token)
        return {"ok": True, "token": token, "lines": ready.lines, "earlier": ready.earlier,
                "earlierLine": earlier_line(ready) if ready.earlier else "", "label": ready.label, "files": len(ready.targets)}


def write_out(ask: Ask, body: Any) -> dict[str, Any]:
    """{session, token, replace} → 確認したとおりに書き出し、出力履歴・撮像の範囲・繰り上げを保存。"""
    ask.need(FEATURE, "書き出し")
    ask.user()
    s = _session(ask, body)
    token = text(field_of(body, "token"), 100)
    with s.lock:
        if s.ready is None or s.ready[3] != token:
            raise InputError("確認のあとに変更あり（もう一度「書き出し」）")
        plan, run_at, ready, _ = s.ready
        s.ready = None
        replace_earlier = bool(ready.earlier) and field_of(body, "replace") is not False
        writing = write_files(plan, ready)
        repo = ScheduleRepository(ask.client(), s.store, None)
        rows = rows_of(plan, run_at, writing, repo)
        try:
            result = save_written(repo, plan, run_at, rows, writing, replace_earlier, ready.earlier)
        except Exception as error:  # noqa: BLE001 (the files are written: said, as the dock says it)
            raise InputError(f"ファイルは書き出し済み。出力履歴と繰り上げの保存に失敗（もう一度「書き出し」で置き換えるとやり直し可能）: {error}") from None
        text_ = written_text(ready, writing, rows, result, bool(repo.store.history))
        folders = list(dict.fromkeys(os.path.dirname(p) for p in writing.paths))
        s.folders = list(dict.fromkeys([*s.folders, *folders]))
    ask.env.changed("plan_files", list(dict.fromkeys(r.request_id for r in rows.rows)))
    store = s.store
    return {"ok": not writing.failures and not result.notes, "text": text_, "paths": writing.paths, "folders": s.folders,
            "wrote": wrote(store.url, store.history, getattr(store, "shots", None))}


def open_folder(ask: Ask, body: Any) -> dict[str, Any]:
    """{session, folder}: 書き出したフォルダを開く（MIKAGE の操作。書き出したものだけ）。"""
    s = _session(ask, body)
    folder = text(field_of(body, "folder"), 2000)
    if folder not in s.folders:
        raise InputError("書き出したフォルダだけ開ける")
    return ask.env.command("open_folder", {"path": folder})


ROUTES = {
    ("POST", "/run"): run,
    ("POST", "/change"): change,
    ("POST", "/prepare"): prepare_files,
    ("POST", "/write"): write_out,
    ("POST", "/open"): open_folder,
}

__all__ = ["FEATURE", "LABEL", "PlanTools", "ROUTES", "plain_tools", "state"]
