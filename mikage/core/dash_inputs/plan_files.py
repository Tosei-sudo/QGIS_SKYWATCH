"""
手元用ダッシュボードの入力の部品「撮像計画ファイル出力」 (tsudo 2026-12-19: 案 3「撮像予定の採否と優先度」に
「ファイル出力コマンドまでできたらいいな」; 設計方針を「この方針で作る」で承認): MIKAGE の同じ名前のドックと同じ仕事を
ページから。

* 計算（`run`）: 対象日（はじめは明日）とシステムを選んで、ドックの「計算」と同じ関数（core/request/day_files.py:
  雲量予報・軌道・システムの上限・年間上限・地域の形に合わせる）で、その日の候補を枠に詰める。結果はこの窓口に
  ページのパネルごと（`session`）に残す。
* 手の変更（`change`）: 採用・見送り（ドックの「採用」のチェックと同じ。入れると枠を超えても採用）、順番（上に
  あるほど先に詰める。ドックの「上へ・下へ」と同じ置き方）、繰り上げ、手の変更を戻す。変えるたびに詰め直す。
  「最適化」（optimize。core/request/optimize.py）と「最適化前の案に戻す」（unoptimize）も同じ窓口で、途中で止めるのは
  `stop`（この PC で計算しているときはその時点の案、Web ツールなら前の案のまま）。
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
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional, Sequence

from ..jsonc import load_jsonc
from ..plan.api import load_outages
from ..request.api import (
    apply_plan_change, build_files, catalog_of, ChangeError, changed_text, compute_daily, DailyError, DailyRemote, DailyRemoteError,
    DailyRemoteStopped,
    day_text, earlier_count, earlier_line, FileShape, fit_day, frozen, gather_day, JST, others_changed, pack_material, plan_view, prepare,
    read_material, remembered_change, rows_of, rows_of_json, save_written, ScheduleRepository, unpack_material, write_files, written_of, written_text,
)
from .common import Ask, InputError, field_of, text, wrote
from .sats import satellite_names, satellites

LABEL = "撮像計画ファイル出力"
FEATURE = "撮像計画ファイル出力"
#: 残しておく計算の数（ページのパネルごと）と、残す時間（s）。
SESSIONS, KEEP_S = 8, 6 * 3600
#: 「計算」 に添える手の変更の数（ページが Web ツールで計算した計画）と、その本体の名前（change のもの）。
MOST_CHANGES = 2000
CHANGE_FIELDS = ("op", "keys", "before", "last", "on", "system", "plan")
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
    schema: Callable[[str], dict] = lambda path: (_ for _ in ()).throw(OSError(f"スキーマは読み込み不可: {path}"))
    #: 出力先を決めていないシステムのフォルダ（"" はなし）。
    folder: Callable[[], str] = lambda: ""
    #: 地域の形に合わせる: 保存先 → (覚えるキー, 地域の設定, トークン, (前回, 見た時刻))。None は使わない。
    follow: Callable[[Any], Optional[tuple]] = lambda store: None
    #: 地域の形に合わせたあと、覚えるもの（キー, 印, 今）。
    followed: Callable[[str, Any, float], None] = lambda key, stamp, now: None
    #: 読んだ障害情報を MIKAGE に渡す（撮像計画の木・撮像予定がすぐ出す）。
    outages_read: Callable[[list], None] = lambda outages: None
    #: 設定ファイルの JSON（Web ツール「日次の計算」に送る材料の settings）。None は Web ツールを使わない。
    settings: Callable[[], Optional[dict]] = lambda: None
    #: ファイルの multipart POST (url, ファイル名, 中身) → JSON（Web ツールのアップロード）。None は Web ツールを使わない。
    upload: Optional[Callable[[str, str, bytes], dict]] = None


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

    def settings() -> Optional[dict]:
        made = getattr(env, "settings", None)
        value = (made() or {}).get("config") if callable(made) else None
        return value if isinstance(value, dict) else None

    upload = getattr(env, "upload", None)
    return PlanTools(sats, None, outages, lambda client, cancelled: satellite_names(ask, client), schema,
                     lambda: getattr(env, "out", "") or "", settings=settings, upload=upload if callable(upload) else None)


def _tools(ask: Ask) -> PlanTools:
    made = getattr(ask.env, "plan_tools", None)
    return made(ask) if callable(made) else plain_tools(ask)


# ---- 計算をページのパネルごとに残す -------------------------------------------------------------------


@dataclass
class Daily:
    """
    Web ツール「日次の計算」で計算するパネル（設定ファイルの dailyService が use: server）: 読んだ材料と、
    手の変更（変えるたびに全部を送り直す）。ツールが計算できなければ、同じ材料をこの PC で計算する。
    """
    #: Web ツール（day_remote.Remote）。計算できなかったあとは None（このパネルはこの PC で計算）。
    remote: Any
    material: dict
    data: bytes
    stamp: str
    #: アップロードした材料の印（まだなら None）。
    item: Optional[str] = None
    changes: list = field(default_factory=list)
    #: 最後の計算の結果（day_tool.compute の形）。
    result: Optional[dict] = None
    #: この PC で計算したわけ（"" は Web ツールで計算）。
    why_here: str = ""

    def forget(self) -> None:
        remote, item, self.item = self.remote, self.item, None
        if remote is not None and item is not None:
            remote.forget(item)


@dataclass
class Session:
    plan: Any
    store: Any
    notes: list
    text: str
    at: float
    #: 書き出しの確認まで済んだもの（固めた計画, run, Ready, 合言葉[, ツールの書き出しの結果]）。
    ready: Optional[tuple] = None
    #: 書き出したフォルダ（「フォルダを開く」で開けるもの）。
    folders: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    #: Web ツールで計算するパネル（なければ plan をこの PC で計算）。
    daily: Optional[Daily] = None
    #: 変更を当てている間だけ: 最適化を止める印（stop が立てる）。
    halt: Optional[threading.Event] = None


def _sessions(ask: Ask) -> OrderedDict:
    return ask.kept.setdefault("plan_files", OrderedDict())


def _key(body: Any) -> str:
    key = text(field_of(body, "session"), 100)
    if not key:
        raise InputError("パネルの識別子なし（ページを再読み込み）")
    return key


def _session(ask: Ask, body: Any) -> Session:
    key = _key(body)
    with _LOCK:
        kept = _sessions(ask)
        s = kept.get(key)
        old = None
        if s is None or time.monotonic() - s.at > KEEP_S:
            old = kept.pop(key, None)
        else:
            kept.move_to_end(key)
    if old is not None or s is None:
        _drop([old])
        raise InputError("計算の結果なし（「計算」から再実行）")
    return s


def _keep(ask: Ask, key: str, s: Session) -> None:
    gone = []
    with _LOCK:
        kept = _sessions(ask)
        before = kept.get(key)
        if before is not None and before is not s:
            gone.append(before)
        kept[key] = s
        kept.move_to_end(key)
        while len(kept) > SESSIONS:
            gone.append(kept.popitem(last=False)[1])
    _drop(gone)


def _drop(sessions: list) -> None:
    """The uploads of the panels let go are deleted from the web tool's server (it would keep them until its cleanup)."""
    for s in sessions:
        if s is not None and s.daily is not None:
            s.daily.forget()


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
        # Web ツール「日次の計算」（dailyService: ページも use が server のとき直接呼べる）と、この MIKAGE の版（ページは版の
        # 違うツールの答えを使わない）。
        "daily": _daily_json(_service(ask.config())),
    }


def _daily_json(service: Any) -> Optional[dict]:
    from ..job_tools import plugin_version

    return {**service.as_json(), "mikage": plugin_version()} if service is not None else None


def _service(config: Any) -> Any:
    return getattr(config, "daily_service", None)


def _view(s: Session, now: float) -> dict[str, Any]:
    """
    ページに出すもの: 状態の文・システムの枠の残り・年間上限・候補（詰めた順。選んだシステムのもの）、
    どこで計算したか（computed: server か here。here のときは why にわけ）。
    """
    d = s.daily
    if d is None:
        return {**plan_view(s.plan, s.store.label, s.text, s.folders, now), "computed": {"on": "here", "why": ""}}
    view = dict((d.result or {}).get("view") or {})
    view["folders"] = list(s.folders)
    if d.why_here:
        view["text"] = f"{view.get('text') or ''}（{d.why_here}）"
    view["computed"] = {"on": "here" if d.why_here else "server", "why": d.why_here}
    return view


# ---- 計算 -------------------------------------------------------------------------------------------


def run(ask: Ask, body: Any) -> dict[str, Any]:
    """
    {session, store?, day, system?, changes?, stamp?} → その日の候補を枠に詰めたもの（ドックの「計算」と同じ）。
    changes: 手の変更（change の本体を順に。ページが Web ツールで計算した計画を書き出すとき）、stamp: ページの見た
    計画の印（送ったときは same: この計算の印と同じか。同じなら、この計画をそのまま書き出せる）。
    設定ファイルの dailyService が use: server なら Web ツール「日次の計算」で計算する（できなければこの PC で）。
    """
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
    changes = _changes_of(field_of(body, "changes"))
    seen = text(field_of(body, "stamp"), 100)
    # ページの見た計画の書き出しを頼まれたとき（stamp）: 計算のあとで台帳などが変わり、当てられなくなった手の変更は飛ばす
    # （計画は変わったので same は false。飛ばした変更は skipped に）。stamp なしでは今までどおり断る
    skipped: Optional[list] = [] if seen else None
    tools = _tools(ask)
    now = float(ask.now)
    service = _service(ask.config())
    settings = tools.settings() if service is not None and service.on and tools.upload is not None else None
    s, notes = None, []
    if settings is not None:
        s = _run_daily(ask, tools, store, day, systems, target, changes, settings, service, now, skipped)
        notes = ["Web ツールに送る材料に不足があったため、この PC で計算"] if s is None else []
    if s is None:
        if skipped:
            skipped.clear()
        s = _run_here(ask, tools, store, day, systems, target, changes, now, notes, skipped)
    _keep(ask, key, s)
    view = _view(s, now)
    if not seen:
        return view
    return {**view, "same": view.get("stamp") == seen and not skipped, **({"skipped": skipped} if skipped else {})}


class ChangeRefused(InputError):
    """A hand's change the day refuses (its request no longer a candidate …): `index` in the changes, `why`."""

    def __init__(self, message: str, index: int, why: str):
        super().__init__(message)
        self.index = index
        self.why = why


def _changes_of(value: Any) -> list:
    """The hand's changes sent with 「計算」 (change's bodies, in order), only their own fields."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MOST_CHANGES:
        raise InputError(f"手の変更は配列（{MOST_CHANGES} 件まで）")
    return [_change_body(c) for c in value]


def _change_body(body: Any) -> dict:
    if not isinstance(body, dict):
        raise InputError("手の変更がオブジェクトでない")
    return {k: body[k] for k in CHANGE_FIELDS if k in body}


def _read(ask: Ask, tools: PlanTools, store: Any) -> tuple:
    """「計算」 of either kind: the catalog, the satellites, the store's repository, 地域の形に合わせる."""
    catalog = catalog_of(ask.config(), store)
    sats = tools.satellites()
    return catalog, sats, ScheduleRepository(ask.client(), store, None), tools.follow(store)


def _followed(tools: PlanTools, follow: Optional[tuple], followed: Any, now: float) -> None:
    if followed is not None and follow is not None and followed.stamp is not None and not (followed.result and followed.result.held):
        tools.followed(follow[0], followed.stamp, now)


def _run_here(ask: Ask, tools: PlanTools, store: Any, day: date, systems: list, target: Optional[str], changes: list, now: float,
              notes: Sequence[str] = (), skipped: Optional[list] = None) -> Session:
    """
    この PC で計算（ドックと同じ）: 読みながら計算し、計画を残す。当てられない手の変更は、skipped があればそこに
    わけを足して飛ばす（なければ断る）。
    """
    config = ask.config()
    catalog, sats, repo, follow = _read(ask, tools, store)
    gathered = gather_day(repo, systems, sats, day, now, forecast=getattr(config, "cloud_forecast", None), fetch=tools.fetch,
                          read_outages=tools.outages, satellite_names=tools.names, catalog=catalog, follow=follow, early_notes=notes)
    tools.outages_read(gathered.outages)
    _followed(tools, follow, gathered.followed, now)
    plan = fit_day(gathered, day, systems, store.look_ahead_days, target)
    for i, change in enumerate(changes):
        try:
            apply_plan_change(plan, change)
        except ChangeError as error:
            if skipped is None:
                raise InputError(f"手の変更（{i + 1} 番目）: {error}") from None
            skipped.append(f"手の変更（{i + 1} 番目）: {error}")
    return Session(plan, store, list(gathered.notes), day_text(plan, gathered.notes, not systems), time.monotonic())


def _run_daily(ask: Ask, tools: PlanTools, store: Any, day: date, systems: list, target: Optional[str], changes: list, settings: dict,
               service: Any, now: float, skipped: Optional[list] = None) -> Optional[Session]:
    """
    Web ツールで計算: 材料を読み（地域の形に合わせるも）、送って計算させる。ツールが計算できなければ同じ材料を
    この PC で。材料に足りない読み込みがあれば None（この PC で読みながら計算し直す）。当てられない手の変更は、
    skipped があれば、その変更を外して計算し直す（ツールは並び全体を断るので、通るまで 1 つずつ）。
    """
    config = ask.config()
    catalog, sats, repo, follow = _read(ask, tools, store)
    read = read_material(repo, systems, sats, day, now, settings=settings, target=target, forecast=getattr(config, "cloud_forecast", None),
                         fetch=tools.fetch, read_outages=tools.outages, satellite_names=tools.names, catalog=catalog, follow=follow,
                         load_schema=tools.schema)
    tools.outages_read(read.outages)
    _followed(tools, follow, read.followed, now)
    data = pack_material(read.material)
    client = ask.client()
    remote = DailyRemote(service, lambda url, params: client.ask(url, params), tools.upload)
    d = Daily(remote, read.material, data, unpack_material(data)[1])
    changes, order = list(changes), list(range(len(changes)))
    while True:
        try:
            d.result = _compute(d, changes)
            break
        except ChangeRefused as error:
            if skipped is None or not 0 <= error.index < len(changes):
                d.forget()
                raise
            skipped.append(f"手の変更（{order[error.index] + 1} 番目）: {error.why}")
            del changes[error.index], order[error.index]
        except Exception:
            d.forget()
            raise
    if d.result.get("misses"):
        # The material lacks a read the day needed (a reading MIKAGE does not record yet): worked out here, reading as it goes.
        d.forget()
        return None
    d.changes = list(changes)
    return Session(None, store, [], str(d.result["view"].get("text") or ""), time.monotonic(), daily=d)


def _compute(d: Daily, changes: list, write: Optional[dict] = None, stopped: Optional[Callable[[], bool]] = None) -> dict:
    """
    The day of the panel's material with `changes` (and `write`): on the web tool, or here when it cannot
    (then this panel stays here: said in its text). A change or 書き出し the calculation refuses → InputError.
    `stopped`: to stop 最適化 (the web tool's job has no plan then; here, the plan as far as it got).
    """
    from ..job_tools import plugin_version

    failed = None
    if d.remote is not None:
        try:
            if d.item is None:
                d.item = d.remote.put(d.data)
            result = d.remote.run(d.item, changes, write, stopped)
            if result.get("material") != d.stamp:
                raise DailyRemoteError("Web ツールの結果が送信した材料と不一致")
            if result.get("mikage") != plugin_version():
                raise DailyRemoteError(f"Web ツールの MIKAGE（{result.get('mikage')}）がこの MIKAGE（{plugin_version()}）と不一致。Web ツールの再公開が必要"
                                       "")
            return result
        except DailyRemoteStopped:
            raise InputError("最適化を中止（案は変更なし）") from None
        except DailyRemoteError as error:
            failed = error
    try:
        result = compute_daily(d.material, changes, write, material_stamp=d.stamp, use=False, stopped=stopped)
    except DailyError as error:
        # Refused here too: the request itself (a change of a request no longer there …), not the web tool.
        if error.change is not None:
            raise ChangeRefused(str(error), error.change, str(error).split(": ", 1)[-1]) from None
        raise InputError(str(error)) from None
    if failed is not None:
        d.forget()
        d.remote = None
        d.why_here = f"Web ツールで計算できず、この PC で計算: {failed}"
    return result


# ---- 手の変更 -------------------------------------------------------------------------------------------


def change(ask: Ask, body: Any) -> dict[str, Any]:
    """
    {session, op, keys?, before?, on?, system?}: take（採用）・hold（見送り）・move（before の前へ。なければ最後）・
    boost（繰り上げ on/off）・reset（手の変更を戻す）・system（書き出すシステム）・optimize（最適化。stop で止まる）・
    unoptimize（最適化前の案に戻す）。take に before があれば順番も。
    """
    ask.need(FEATURE, "採用・見送りの変更")
    s = _session(ask, body)
    with s.lock:
        halt = s.halt = threading.Event()
        try:
            return _changed(s, body, halt.is_set, float(ask.now))
        finally:
            s.halt = None


def _changed(s: Session, body: Any, stopped: Callable[[], bool], now: float) -> dict[str, Any]:
    d = s.daily
    if d is not None:
        # Web ツール: 手の変更を全部送り直して計算し直す（断られた変更は足さない）。
        s.ready = None
        change_ = _change_body(body)
        d.result = _compute(d, [*d.changes, change_], stopped=stopped)
        d.changes = [*d.changes, remembered_change(change_, d.result.get("view"))]
        return _view(s, now)
    if text(field_of(body, "op"), 20) != "system":
        s.ready = None
    try:
        if apply_plan_change(s.plan, body, stopped):
            s.ready = None
    except ChangeError as error:
        raise InputError(str(error)) from None
    s.text = day_text(s.plan, s.notes, not s.plan.systems)
    return _view(s, now)


def stop(ask: Ask, body: Any) -> dict[str, Any]:
    """{session}: 途中の最適化を止める（その答えは change のほうに返る）。stopped: 止めるものがあったか。"""
    halt = _session(ask, body).halt
    if halt is not None:
        halt.set()
    return {"stopped": halt is not None}


# ---- 書き出し -------------------------------------------------------------------------------------------


def prepare_files(ask: Ask, body: Any) -> dict[str, Any]:
    """{session} → 書き出しの確認（ファイル・件数・上書き・前回の出力履歴）。ほかのシステムが先に書いていれば ok: False。"""
    ask.need(FEATURE, "書き出し")
    s = _session(ask, body)
    tools = _tools(ask)
    if s.daily is not None:
        return _prepare_daily(ask, s, tools)
    with s.lock:
        plan = frozen(s.plan)
        run_at = float(ask.now)
        repo = ScheduleRepository(ask.client(), s.store, None)
        built = build_files(plan, repo, run_at, tools.schema)
        if built.files is None:
            return {"ok": False, "text": changed_text(plan, built.changed, built.gone)}
        if not any(c.to_write and (plan.target is None or c.system.system == plan.target) for c in plan.candidates):
            raise InputError("書き出す採用の依頼なし")
        ready = prepare(plan, run_at, built.files, tools.folder(), built.earlier)
        if ready.problem:
            raise InputError(f"{ready.problem}（出力先のないシステムのフォルダは MIKAGE の「撮像計画ファイル出力」で指定）")
        token = f"{int(run_at)}-{len(ready.targets)}-{id(ready)}"
        s.ready = (plan, run_at, ready, token)
        return {"ok": True, "token": token, "lines": ready.lines, "earlier": ready.earlier,
                "earlierLine": earlier_line(ready) if ready.earlier else "", "label": ready.label, "files": len(ready.targets)}


def _prepare_daily(ask: Ask, s: Session, tools: PlanTools) -> dict[str, Any]:
    """書き出しの確認（Web ツール）: ファイルと行をツールに作らせ、ほかのシステムの出力履歴が変わっていないか確かめる。"""
    d = s.daily
    with s.lock:
        run_at = float(ask.now)
        w = _compute(d, d.changes, {"run": run_at})["write"]
        systems = _systems(ask)
        shape = FileShape(date.fromisoformat(d.material["day"]), w.get("target") or None, systems,
                          frozenset(tuple(p) for p in w.get("others") or []))
        repo = ScheduleRepository(ask.client(), s.store, None)
        gone = w.get("gone") or []
        changed = [] if gone else others_changed(shape, repo)
        if gone or changed:
            return {"ok": False, "text": changed_text(shape, changed, gone)}
        if not w.get("taken"):
            raise InputError("書き出す採用の依頼なし")
        try:
            files = [written_of(f, systems) for f in w.get("files") or []]
        except DailyError as error:
            raise InputError(str(error)) from None
        ready = prepare(shape, run_at, files, tools.folder(), earlier_count(shape, repo))
        if ready.problem:
            raise InputError(f"{ready.problem}（出力先のないシステムのフォルダは MIKAGE の「撮像計画ファイル出力」で指定）")
        token = f"{int(run_at)}-{len(ready.targets)}-{id(ready)}"
        s.ready = (shape, run_at, ready, token, w)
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
            raise InputError("確認後に変更あり（再度「書き出し」）")
        plan, run_at, ready = s.ready[:3]
        made = s.ready[4] if len(s.ready) > 4 else None
        s.ready = None
        replace_earlier = bool(ready.earlier) and field_of(body, "replace") is not False
        repo = ScheduleRepository(ask.client(), s.store, None)
        if made is None:
            writing = write_files(plan, ready)
            rows = rows_of(plan, run_at, writing, repo)
        else:
            writing, rows = _write_daily(s, plan, run_at, ready, made)
        try:
            result = save_written(repo, plan, run_at, rows, writing, replace_earlier, ready.earlier)
        except Exception as error:  # noqa: BLE001 (the files are written: said, as the dock says it)
            raise InputError(f"ファイルは書き出し済み。出力履歴と繰り上げの保存に失敗（再度「書き出し」で置き換えるとやり直し可能）: {error}") from None
        text_ = written_text(ready, writing, rows, result, bool(repo.store.history))
        folders = list(dict.fromkeys(os.path.dirname(p) for p in writing.paths))
        s.folders = list(dict.fromkeys([*s.folders, *folders]))
    ask.env.changed("plan_files", list(dict.fromkeys(r.request_id for r in rows.rows)))
    store = s.store
    return {"ok": not writing.failures and not result.notes, "text": text_, "paths": writing.paths, "folders": s.folders,
            "wrote": wrote(store.url, store.history, getattr(store, "shots", None))}


def _write_daily(s: Session, shape: Any, run_at: float, ready: Any, made: dict) -> tuple:
    """
    Web ツールの作ったファイルを書き、その行を受け取る。書けなかったファイルがあれば、そのことを添えてツールに
    行を作り直させる（その依頼は見送り。ドックと同じ）。
    """
    d = s.daily
    on = "server" if d.remote is not None else "here"
    writing = write_files(shape, ready, {"computed": on, "material": d.stamp})
    missing = [w for w, _ in ready.targets if all(w is not x for x in writing.done)]
    if missing:
        failed = {w.file_name: writing.failures.get(w.system.system, "書き込み失敗") for w in missing}
        try:
            made = _compute(d, d.changes, {"run": run_at, "failed": failed})["write"]
        except InputError as error:
            raise InputError(f"ファイルの一部は書き出し済み。出力履歴は作成不可（再度「書き出し」で置き換えるとやり直し可能）: {error}") from None
    return writing, rows_of_json(made.get("rows") or {})


def open_folder(ask: Ask, body: Any) -> dict[str, Any]:
    """{session, folder}: 書き出したフォルダを開く（MIKAGE の操作。書き出したものだけ）。"""
    s = _session(ask, body)
    folder = text(field_of(body, "folder"), 2000)
    if folder not in s.folders:
        raise InputError("書き出したフォルダのみ表示可能")
    return ask.env.command("open_folder", {"path": folder})


ROUTES = {
    ("POST", "/run"): run,
    ("POST", "/change"): change,
    ("POST", "/stop"): stop,
    ("POST", "/prepare"): prepare_files,
    ("POST", "/write"): write_out,
    ("POST", "/open"): open_folder,
}

__all__ = ["FEATURE", "LABEL", "PlanTools", "ROUTES", "plain_tools", "state"]
