"""
稼働の確認 (tsudo 2026-12-30: 「今ない機能でチケットとかログ分析ツールみたいな、おっきいレベルでの追加推奨機能ある？」 → this one, the design
https://claude.ai/artifact/2n7ShFj4DnrWkMyQcNKJxh): what MIKAGE needs to work is looked at every 5 minutes by one PC, without
QGIS, from the Windows Task Scheduler as 定期照合 is (core/request/follow_job.py). No open MIKAGE and no page looks.

    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" "<plugin folder>\\scheduled_watch.py" --config "\\\\server\\gis\\config.json"

One run: the 対象 are looked at (servers.py, things.py), made into states and 出来事 (states.py), kept in files (store.py: no
Esri table, to be read while ArcGIS is down), and what has stopped or is back is mailed to 開発者グループ, with 朝のまとめ on
weekdays (letters.py). A 停止 has its ticket too (ticketing.py), once ArcGIS can be written. Nothing else is written there,
and nothing is restarted.

A second PC may be registered as a stand-by: it does nothing while the results of the other are new (store.OTHER).
The exit codes: 0 looked at (whatever was found), 1 the settings, the results' folder or the mail server could not be used,
2 the options or the settings are wrong. docs/features/uptime.md.
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import ssl
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Mapping, Optional

from .. import config_item
from ..config import read_config_text
from ..esri import EsriClient, EsriError
from ..job_runs import OWN, pc_name, read_json, write_whole
from ..job_settings import read_settings
from ..job_tools import (
    RunAudit, UsageError, add_common_options, bundled_config, credentials, get_text, run_main, signed_client, url_transport,
)
from ..notice_mail import MailError, MailSettings, Postman
from ..notice_post import mail_test
from ..server_logs import sites_of
from ..time_display import JST
from . import letters, servers, things, ticketing
from .keys import UptimeSettings
from .states import DAY, MINUTE, STOP, WORDS, Item, Seen, follow, forget, settle, work
from .store import OTHER, State, Store, day_name, read_mute

TOOL = "scheduled_watch"
USER_AGENT = "MIKAGE-scheduled-watch"
LOG_PREFIX = "watch-"
LOCK_NAME = "watch.lock"
#: The folder of this PC's own copy of the results, and of the settings of the last run that could read them.
STATE, SETTINGS = "state", "settings.json"
#: Seconds a request may take (`slowSeconds` is less: a slow answer is to be told from none).
TIMEOUT = 30
#: Minutes before 朝のまとめ the looks of once a day are made.
DAILY_BEFORE = 30

#: 「稼働状況」 of the 統合データ分析 page (mikage-analysis src/main.ts), as a mail names it.
PAGE = "http://127.0.0.1:{port}/#logs/uptime （ミカゲを起動している PC で開けます）"

log = logging.getLogger(f"mikage.{TOOL}")


# ---------------------------------------------------------------- one look at everything

@dataclass
class Look:
    """What a run looks at and with what. `daily`: with the looks of once a day."""
    client: EsriClient
    config: Any
    settings: UptimeSettings
    now: int
    before: Mapping[str, Item]
    daily: bool
    cancelled: Callable[[], bool] = lambda: False
    context: Optional[ssl.SSLContext] = None
    #: The results' shared folder can be used.
    results: Optional[Seen] = None
    seen: list[Seen] = field(default_factory=list)
    #: The 対象 left as they were: they could not be looked at, which another 対象 says.
    kept: set[str] = field(default_factory=set)
    #: The looks of once a day were put off (a server does not answer).
    put_off: bool = False

    def _add(self, looked: tuple[list[Seen], set[str]]) -> None:
        self.seen += looked[0]
        self.kept |= looked[1]

    def run(self) -> None:
        self._services()
        self._jobs()
        self.seen += things.check_folders(things.folders_of(self.config, self.settings), self.settings)
        self._catalogs()
        if self.daily:
            self._once_a_day()
        else:
            self.kept |= {k for k, i in self.before.items() if i.get("daily")}

    def _services(self) -> None:
        heads = [*servers.check_portals(self.client, self.config, self.settings), *servers.check_sites(self.client, self.config, self.settings)]
        self.seen += heads
        self._add(servers.check_services(self.client, self.config, self.settings, heads, self.cancelled))
        if self.daily and any(s.level == STOP for s in heads):
            self.daily, self.put_off = False, True

    def _down(self, url: str) -> bool:
        """Whether the service of a layer's URL did not answer just now."""
        return any(s.level == STOP and s.id.startswith("service:") and url.lower().startswith(s.id[len("service:"):].lower()) for s in self.seen)

    def unreachable(self, url: str) -> bool:
        """Whether a layer cannot be used now: its service, or the server before it, did not answer or was not asked."""
        kept = any(k.startswith("service:") and url.lower().startswith(k[len("service:"):].lower()) for k in self.kept)
        return kept or self._down(url)

    def _jobs(self) -> None:
        if self.results is not None:
            self.seen.append(self.results)
        ready = self.results is None or self.results.level != STOP
        jobs = things.check_jobs(self.settings.folder, self.settings, self.now) if ready else None
        if jobs is None:
            self.kept |= {k for k in self.before if k.startswith("job:")}
        else:
            self.seen += jobs

    def _catalogs(self) -> None:
        self._add(things.check_catalogs(self.client, self.config, self.settings, self.now, self.before, self.daily, self._down, self.cancelled))

    def _once_a_day(self) -> None:
        portals = [r.portal for r in self.config.sign_in if r.portal]
        self._add(servers.check_certificates([*(s.url for s in sites_of(self.config)), *portals], self.settings, self.now, self.context))
        self._add(things.check_satellites(self.client, self.config, self.settings, self.now, self._down))
        forecast = things.check_forecast(self.config, self.settings, self.now)
        self.seen += [forecast] if forecast is not None else []
        tables = servers.check_tables(self.client, self.config, self.cancelled)
        if tables is None:
            self.kept.add("tables")
        else:
            self.seen.append(tables)


def settled(look: Look) -> dict[str, Item]:
    """The states after a look, in its order; those kept after."""
    items = {s.id: settle(look.before.get(s.id), s, look.now) for s in look.seen}
    items.update((k, i) for k, i in look.before.items() if k in look.kept and k not in items)
    return items


def changes(before: Mapping[str, Item], items: Mapping[str, Item]) -> dict[str, str]:
    """対象 → its state now, of those whose state is another ("": no longer looked at)."""
    out = {k: i["level"] for k, i in items.items() if (before.get(k) or {}).get("level") != i["level"]}
    out.update((k, "") for k in before if k not in items)
    return out


def daily_due(state: State, settings: UptimeSettings, now: int) -> bool:
    """Whether the looks of once a day are made: the first time, else before 朝のまとめ."""
    last = state.more.get("dailyDay")
    if not last:
        return True
    d = datetime.fromtimestamp(now / 1000, JST)
    return last != day_name(now) and d.hour * 60 + d.minute >= settings.summary_at - DAILY_BEFORE


# ---------------------------------------------------------------- the mails

def _addressed(config: Any, settings: UptimeSettings) -> tuple[Optional[MailSettings], tuple[str, ...]]:
    """How and to whom it is mailed; (None, ()) when the settings do not say (it is only kept in the files)."""
    mail = getattr(config.notices, "mail", None)
    to = settings.mail_to or ((mail.group,) if mail is not None and mail.group else ())
    return (mail, to) if mail is not None and to else (None, ())


def tell(state: State, settings: UptimeSettings, where: str, mail: MailSettings, to: tuple[str, ...], muted: Optional[Mapping[str, Any]],
         save: Callable[[State], None], postman: Callable[[MailSettings], Any]) -> tuple[int, list[str]]:
    """
    The mails of a run sent: how many, and why the others were not (`where`: where they say more is to be read). Each is
    marked as sent and the state saved before it is handed over, and the mark taken back when the server takes nothing:
    files that cannot be written cost a mail, never the same one every five minutes.
    """
    now, pc = state.at, state.pc
    waiting: list[tuple[Any, Callable[[Optional[int]], None]]] = []
    for kind, incident in letters.due(state.incidents, now, muted is not None):
        def mark(at: Optional[int], i=incident, kind=kind) -> None:
            i["mail"] = {**i["mail"], **({"stop": at} if kind == "stop" else {"back": at})}
        waiting.append((letters.letter(kind, incident, to, now, pc, where), mark))
    if letters.summary_due(now, settings.summary_at, state.more.get("summaryDay", "")):
        since, day = state.more.get("summaryAt"), state.more.get("summaryDay", "")

        def mark_summary(at: Optional[int]) -> None:
            state.more.update(summaryDay=day_name(now) if at else day, summaryAt=at or since)
        until = things.clock(muted["until"], now) if muted else ""
        waiting.append((letters.summary(state.items, state.incidents, since or now - DAY, to, now, pc, where, until), mark_summary))
    if not waiting:
        return 0, []
    sent, failed = 0, []
    try:
        with postman(mail) as post:
            for letter, mark in waiting:
                mark(now)
                save(state)
                try:
                    refused = post.send(letter)
                except MailError:
                    mark(None)
                    raise
                if len(refused) < len(letter.to):
                    sent += 1
                elif any(code < 500 for code, _why in refused.values()):  # (busy: the same one again next time)
                    mark(None)
                failed += [f"{address} あてのメールをサーバーが断った: {code} {why}" for address, (code, why) in refused.items()]
    except MailError as error:
        failed.append(str(error))
    return sent, failed


# ---------------------------------------------------------------- the tickets

def _tickets(look: Look, state: State, muted: bool, where: str, save: Callable[[], None], folder: str) -> list[str]:
    """The tickets of the 停止 and what is said in them after (ticketing.py); what failed of it."""
    settings = look.config.tickets
    if settings is None or not settings.feedback_project:
        if look.daily and settings is not None:
            log.info("注意: チケットの送り先（tickets.feedbackProject）なしのため、停止のチケットは作らない")
        return []
    if look.unreachable(settings.tables["url"].url):
        if ticketing.due(state.incidents, state.at, muted):
            log.info("チケットは、チケットの表が使えるようになった回に書く")
        return []
    record = RunAudit(look.config.audit_log, folder, TOOL)
    try:
        done, why = ticketing.file_tickets(state.incidents, look.client, look.config, state.at, muted, state.pc, where, save, look.cancelled)
    finally:
        record.finish()
    if done:
        log.info(f"チケットに {done} 件を書き込み")
    return [f"停止のチケットは書き込み不可（次の回に書く）: {why}"] if why else []


# ---------------------------------------------------------------- the run

def keep_settings(args: argparse.Namespace, folder: str, context: Optional[ssl.SSLContext]) -> None:
    """
    Reads the settings file into this PC's own folder and works by that copy (`args.config`): while the file cannot be read
    (the server it is on has stopped, which is what is to be told), by the one of the last run that could.
    """
    source = args.config or bundled_config()
    if not source:
        return
    copy = os.path.join(folder, SETTINGS)
    text, why = None, ""
    try:
        if re.match(r"^https?://", source, re.IGNORECASE):
            text = get_text(source, context, TIMEOUT, USER_AGENT)
            why = config_item.wrong_answer(text)
        else:
            text, why = things.in_time(lambda: read_config_text(source))
    except (EsriError, OSError) as error:
        why = str(error)
    if why or text is None:
        if not os.path.isfile(copy):
            return  # (read_settings says what is wrong with it)
        log.info(f"注意: 設定ファイルは読み込み不可（{why}）。前に読んだ設定で実行")
    else:
        write_whole(copy, lambda part: _write_text(part, text))
    args.config = copy


def _write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _say(seen: list[Seen]) -> None:
    """--dry-run: what was seen, a line each."""
    for s in seen:
        log.info(f"[{WORDS[s.level]}] {s.name}: {s.value}" + (f"（{' / '.join(s.why.splitlines())}）" if s.why else ""))


def _count_text(items: Mapping[str, Item]) -> str:
    return "・".join(f"{WORDS[level]} {n}" for level, n in letters.counts(items.values()).items())


def _now() -> int:
    return int(time.time() * 1000)


def run(args: argparse.Namespace, folder: str) -> int:
    started = time.monotonic()
    deadline = started + args.time_limit * 60
    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    keep_settings(args, folder, context)
    config = read_settings(args, context, log, USER_AGENT)
    if config is None:
        return 1
    if args.mail_test:
        return mail_test(config, context, args.mail_test.strip(), log)
    settings = config.uptime
    if settings is None:
        raise UsageError("設定ファイルに稼働の確認の設定（uptime）なし")
    now, pc = _now(), pc_name()
    results = things.check_results_folder(settings)
    store = Store(os.path.join(folder, STATE), settings.folder if results.level != STOP else "", pc)
    state, other = store.load()
    if other and now - state.at < OTHER and not args.dry_run:
        log.info(f"ほかの PC（{other}）が確認しているため、今回は実行しない")
        return 0
    client = signed_client(config, credentials(args), context, url_transport(context, TIMEOUT, agent=USER_AGENT), log, TIMEOUT)
    look = Look(client, config, settings, now, state.items, args.dry_run or daily_due(state, settings, now),
                lambda: time.monotonic() > deadline, context, results)
    look.run()
    if args.dry_run:
        _say(look.seen)
        log.info(f"終了（{time.monotonic() - started:.1f} 秒）。記録もメールもなし（--dry-run）")
        return 0
    if other:
        log.info(f"{other} の続きを、この PC が引き継ぐ")
        store.take_over()
    failed = keep(look, state, store, config, context, folder)
    if look.cancelled():
        failed.append(f"時間切れ（--time-limit {args.time_limit:g} 分）: 残りの対象は次の回")
    for why in failed:
        log.info(f"失敗: {why}")
    took = f"{time.monotonic() - started:.1f} 秒"
    log.info(f"一部失敗で終了（{took}）" if failed else f"終了（{took}）")
    return 1 if failed else 0


def keep(look: Look, before: State, store: Store, config: Any, context: Optional[ssl.SSLContext], folder: str) -> list[str]:
    """A look made into the state of this run, kept and told; what failed of it."""
    now, settings = look.now, look.settings
    items = settled(look)
    muted = read_mute(settings.folder, now) if store.shared else None
    incidents = forget(work(follow(before.incidents, items, now, muted is not None), muted, now), now, settings.keep_days)
    mail, to = _addressed(config, settings)
    starts = (read_json(os.path.join(folder, OWN)) or {}).get("starts") or []
    more = {**before.more, "minutes": round(things.interval_of(starts) / MINUTE) or None, "mail": mail is not None}
    if look.daily:
        more["dailyDay"] = day_name(now)
    state = State(now, store.pc, items, incidents, more)
    _say_changes(before, state)
    store.add_line(state, changes(before.items, items))
    store.save(state)
    failed: list[str] = []
    where = PAGE.format(port=config.analysis_port)
    if mail is not None:
        sent, failed = tell(state, settings, where, mail, to, muted, store.save, lambda m: Postman(m, context))
        store.save(state)
        if sent:
            log.info(f"メール {sent} 通を送信")
    elif look.daily:
        log.info("注意: メールの設定（notices.mail と、その groupAddress か uptime.mailTo）なしのため、知らせは記録だけ")
    failed += _tickets(look, state, muted is not None, where, lambda: store.save(state), folder)
    if look.put_off:
        log.info("1 日 1 回の確認は、サーバーが応答する回に行う")
    log.info(_count_text(items) + ("（知らせを止めている間）" if muted else ""))
    if not store.shared:
        return failed  # (its own 対象 says why, and it is mailed)
    try:
        store.share(now, settings.keep_days)
    except OSError as error:
        failed.append(f"結果の共有フォルダに書き込み不可（{settings.folder}: {error.strerror or error}）")
    return failed


def _say_changes(before: State, state: State) -> None:
    """The 出来事 that began or ended in this run, in the log."""
    known = {i["id"]: i for i in before.incidents}
    for i in state.incidents:
        was = known.get(i["id"])
        if was is None:
            log.info(f"{WORDS[i['level']]}: {i['title']}（{i['id']}）")
        elif was["to"] is None and i["to"] is not None:
            log.info(f"終わり: {i['title']}（{i['id']}）")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scheduled_watch.py",
        description="ArcGIS・画像の取り込み・定期処理・軌道と予報が動いているかを確かめ、結果を共有フォルダに残し、止まったときと戻ったときにメールを送る（QGIS なし）。"
                    "表に書くのは停止のチケットだけで、自動の再起動はしない。Windows のタスクスケジューラなどから 5 分おきに実行する。")
    add_common_options(p, TOOL, 10, "1 回の実行の上限（分、既定 10）。過ぎたら残りの対象は次の回")
    p.add_argument("--dry-run", action="store_true", help="確かめた結果を出すだけ（1 日 1 回の確認も行う）。記録もメールもなし")
    p.add_argument("--mail-test", default="", metavar="アドレス", help="設定ファイルの notices.mail で確認のメールを 1 通だけ送り、ほかは何もしない")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = parser().parse_args(argv)
    return run_main(args, TOOL, LOG_PREFIX, LOCK_NAME, "前の回の確認がまだ動いているため、今回は実行しない", run,
                    counted=not (args.dry_run or args.mail_test))


__all__ = ["Look", "main", "run"]
