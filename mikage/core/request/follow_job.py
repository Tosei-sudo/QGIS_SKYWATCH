"""
定期照合 (tsudo, 2026-11-11: 「定期的に照合したいので、QGISに依存せず、照合を
実行するPythonツールを入れてほしい。Windowsのタスクスケジューラに入れる」):
the follow-up of the requests handed out (出力履歴 against the image catalog:
撮像済み・未撮像, and on the ledger the raise undone and 期間内1回 完了), run
without QGIS, e.g. every 5 minutes from the Windows Task Scheduler.

It does what 「計算」 and 「照合…」 of the 撮像計画ファイル出力 dock do first
(follow.follow_and_save), for every `requestStores` entry with a history,
and nothing else (no files written, no raise offered: the next 「計算」 does).

    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" "<plugin folder>\\scheduled_follow.py" --config "\\\\server\\gis\\config.json"

Plain Python with NumPy (the core's imports need it): QGIS's own Python has
both, QGIS itself is not started. Requests go through urllib: the system's
proxy and certificates (on Windows its certificate store). A service's
sign-in is the settings file's `signIn` (core/sign_in.py): `iwa`, the
portal's token asked with the Windows logon of the account the task runs as
(core/windows_auth.py, no password anywhere); for a server `signIn` says
nothing of, a token from the server's generateToken with a user name and
password (--credential: Windows' credential manager, or --user and an
environment variable). `saml` and QGIS's authentication configurations
(authcfg) cannot be used outside QGIS.

One run at a time (a lock the system lets go of when the process ends), a
time limit, a log file a day, the audit log's lines for its edits
(`auditLog`), and an exit code: 0 done (or nothing to do), 1 a ledger could
not be followed up or saved, 2 the settings or the options are wrong.
"""
from __future__ import annotations

import argparse
import logging
import ssl
import sys
import time
from datetime import date
from typing import Callable, Optional, Sequence

from .. import sign_in, windows_auth  # noqa: F401 (windows_auth: the tests replace its functions)
from ..catalog.api import CatalogConfig
from ..config import PluginConfig
from ..esri import EsriClient, EsriError, quote
from ..image_reviews import UnusableImages
# The pieces shared with the other tools (core/job_tools.py), also under this module's names (the tests use them).
from ..job_tools import (  # noqa: F401
    PASSWORD_VARIABLE, RunLock, SignIn, UsageError, add_common_options, credentials, password_of, read_windows_credential,
    renewing, run_main, server_root, set_sign_in, signed_client, signed_transport, url_transport,
)
from ..job_tools import RunAudit as _RunAudit
from ..job_settings import read_settings
from ..plan.api import NO_NAMES, SatelliteNames, load_satellite_names
from .follow import follow_and_save, found_text, with_settled_times
from .model import ImagingRequest, day_bounds
from .store import HistoryRow, RequestStoreConfig, history_where, load_history, load_requests

TOOL = "scheduled_follow"
USER_AGENT = "MIKAGE-scheduled-follow"
#: Request ids asked in one query of the ledger.
IDS_PER_QUERY = 200
LOG_PREFIX = "follow-"
LOCK_NAME = "follow.lock"

log = logging.getLogger(f"mikage.{TOOL}")


class RunAudit(_RunAudit):
    """The audit log of a run of 定期照合 (core/job_tools.RunAudit)."""

    def __init__(self, settings, folder: str):
        super().__init__(settings, folder, TOOL)


# ---------------------------------------------------------------- the follow-up

def catalog_of_store(config: PluginConfig, store: RequestStoreConfig) -> Optional[CatalogConfig]:
    """The image catalog a ledger is followed up against (as the dock: its `catalog`, else the first one)."""
    catalogs = config.image_catalogs
    if store.catalog:
        return next((c for c in catalogs if c.label == store.catalog), None)
    return catalogs[0] if catalogs else None


def due_rows(history: Sequence[HistoryRow], now: float) -> list[HistoryRow]:
    """The rows a follow-up asks the catalog about (follow.follow_up's): 採用, 未判定, their day begun."""
    out = []
    for r in history:
        if r.result != "採用" or r.captured != "未判定":
            continue
        try:
            first, _ = day_bounds(date.fromisoformat(r.day))
        except ValueError:
            continue
        if now >= first:
            out.append(r)
    return out


def requests_of(client: EsriClient, store: RequestStoreConfig, token: Optional[str], ids: Sequence[str],
                cancelled: Optional[Callable[[], bool]] = None) -> dict[str, ImagingRequest]:
    """The requests of some ids (not the whole ledger, read every few minutes), by id."""
    out: dict[str, ImagingRequest] = {}
    ids = sorted(set(ids))
    for i in range(0, len(ids), IDS_PER_QUERY):
        part = ids[i:i + IDS_PER_QUERY]
        where = f"{store.fields['id']} IN ({','.join(quote(x) for x in part)})"
        out.update((r.id, r) for r in load_requests(client, store, token, cancelled, where=where))
    return out


def follow_store(client: EsriClient, config: PluginConfig, store: RequestStoreConfig,
                 names_of: Callable[[], SatelliteNames], now: float, cancelled: Optional[Callable[[], bool]] = None) -> tuple[str, list[str]]:
    """
    Follows one ledger up and saves what was found: what it says (for the
    log), and what could not be saved. The sign-in is the client's transport's (signed_transport).
    """
    catalog = catalog_of_store(config, store)
    if catalog is None:
        raise EsriError(f"照合に使う画像カタログ「{store.catalog}」が imageCatalogs にない" if store.catalog else "画像カタログ（imageCatalogs）がない")
    token = None
    history = load_history(client, store, token, history_where(store, open_rows=True), cancelled=cancelled, shapes=True)
    due = due_rows(history, now)
    if not due:
        return "照合する行なし", []
    requests = requests_of(client, store, token, [r.request_id for r in due], cancelled)
    rows = with_settled_times(client, store, token, history, requests, cancelled)
    catalog_token = None
    problems: list[str] = []
    # 画像の評価: an image rated 不可 all over a request's area is not counted as taken.
    reviews = config.image_reviews
    unusable = UnusableImages(client, reviews, None) if reviews else None
    found, changed = follow_and_save(client, store, token, catalog, catalog_token, rows, requests, now, names_of(), cancelled, problems,
                                     unusable)
    if not found:
        text = f"{len(due)} 行を照合、新たに判定できた行なし"
    else:
        text = f"{len(due)} 行を照合、{found_text(found)}" + ("（台帳を更新）" if changed else "")
    if unusable is not None and unusable.left:
        text += f"（画像の評価が「不可」の画像 {len(unusable.left)} 枚は数えず）"
    return text, problems


def run(args: argparse.Namespace, folder: str) -> int:
    started = time.monotonic()
    deadline = started + args.time_limit * 60

    def cancelled() -> bool:
        return time.monotonic() > deadline

    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    config = read_settings(args, context, log, USER_AGENT)
    if config is None:
        return 1
    labels = {s.label for s in config.request_stores}
    unknown = [label for label in args.store if label not in labels]
    if unknown:
        raise UsageError(f"requestStores にない台帳: {'・'.join(unknown)}（{'・'.join(sorted(labels)) or 'なし'}）")
    stores = [s for s in config.request_stores if s.history and (not args.store or s.label in args.store)]
    if not stores:
        raise UsageError("照合する台帳がない（requestStores に history のある台帳がない）")
    password = credentials(args)
    signed = password is not None
    client = signed_client(config, password, context, url_transport(context), log)

    names: list[SatelliteNames] = []

    def names_of() -> SatelliteNames:
        if not names:
            names.append(NO_NAMES)
            if config.satellite_aliases:
                try:
                    found, failed = load_satellite_names(client, config.satellite_aliases, cancelled)
                except Exception as error:  # noqa: BLE001 (names only make matches better)
                    found, failed = NO_NAMES, [str(error)]
                names[0] = found
                for p in failed:
                    log.info(f"注意: 衛星名の対応表（{p}）")
        return names[0]

    record = RunAudit(config.audit_log, folder)
    failed = False
    try:
        for store in stores:
            if cancelled():
                log.info(f"失敗: {store.label}: 時間切れ（--time-limit {args.time_limit:g} 分）のため照合しない")
                failed = True
                continue
            rule = sign_in.rule_for(store.url)
            if store.authcfg and not signed and (rule is None or rule.method == "saml"):
                log.info(f"注意: {store.label} は QGIS の認証設定（authcfg）を使う設定。このツールでは使用できないため"
                         " signIn の統合 Windows 認証か --user・--credential が要る")
            try:
                text, problems = follow_store(client, config, store, names_of, time.time() * 1000, cancelled)
            except UsageError:
                raise
            except EsriError as error:
                late = f"（時間切れ: --time-limit {args.time_limit:g} 分）" if cancelled() else ""
                log.info(f"失敗: {store.label}: {error}{late}")
                failed = True
                continue
            log.info(f"{store.label}: {text}")
            if problems:
                failed = True
                log.info(f"失敗: {store.label}: 保存できなかった行あり（{'、'.join(problems[:3])}）。次の回にもう一度")
    finally:
        record.finish()
    log.info(f"終了（{time.monotonic() - started:.1f} 秒）" if not failed else f"一部失敗で終了（{time.monotonic() - started:.1f} 秒）")
    return 1 if failed else 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scheduled_follow.py",
        description="出力履歴を画像カタログと照合し、撮像済み・未撮像と台帳（繰り上げの戻し・完了）を更新する（QGIS なし）。"
                    "Windows のタスクスケジューラなどから定期的に実行する。")
    p.add_argument("--store", action="append", default=[], metavar="ラベル",
                   help="照合する台帳（requestStores の label）。何度でも指定可。省略時は history のある台帳すべて")
    add_common_options(p, TOOL, 15, "1 回の実行の上限（分、既定 15）。過ぎたら残りの台帳は次の回")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = parser().parse_args(argv)
    return run_main(args, TOOL, LOG_PREFIX, LOCK_NAME, "前の回の照合がまだ動いているため、今回は実行しない", run)


if __name__ == "__main__":
    sys.exit(main())
