"""
チケットの定期処理 (tsudo 2026-12-27: 「定期的な確認は利用者が多いと色々問題がありそうだから、外部ツールで、今の登録状況リンク
スクリプトみたいな感じで実装して」): what チケット管理 does by itself, run without QGIS, e.g. every 5 minutes from the Windows
Task Scheduler as 定期照合 is (core/request/follow_job.py), and by nothing else:

* 繰り返し: the tickets whose day has come are made,
* 自動化 of the clock: 期限を過ぎた・しばらく動いていない,
* 自動化 of MIKAGE's data (facts.py): the 撮像依頼・画像・観測記録 tickets are linked to, looked at together,
* 汎用通知 by mail (core/notice_post.py: チケット and the 承認 of 撮像依頼), when the settings file's `notices.mail` says how (tsudo 2026-12-28); --mail-test tries it.

    "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" "<plugin folder>\\scheduled_tickets.py" --config "\\\\server\\gis\\config.json"

The changes are told in each ticket's 変更の記録 as made by the account the task runs as (--editor: another name). Sign-in,
log, lock, audit lines and the exit codes (0 done, 1 something could not be read or saved, 2 the options or the settings
are wrong) are the tools' own (core/job_tools.py). docs/features/tickets.md 「定期処理」.
"""
from __future__ import annotations

import argparse
import logging
import ssl
import time
from typing import Any, Optional

from .. import edit_stamp
from ..esri import EsriError
from ..job_settings import read_settings
from ..job_tools import RunAudit, UsageError, add_common_options, credentials, run_main, signed_client, url_transport
from ..notice_mail import MailError, Postman, is_address
from ..notice_post import AddressBook, run as send, test_letter
from ..request.api import RequestMail
from .mail import TicketMail

TOOL = "scheduled_tickets"
USER_AGENT = "MIKAGE-scheduled-tickets"
LOG_PREFIX = "tickets-"
LOCK_NAME = "tickets.lock"

log = logging.getLogger(f"mikage.{TOOL}")


def _mail_test(config: Any, context: Optional[ssl.SSLContext], to: str) -> int:
    """--mail-test: one mail to an address, nothing else; the server's answer in the log."""
    mail = getattr(config.notices, "mail", None)
    if mail is None:
        raise UsageError("設定ファイルに通知のメールの設定（notices.mail）なし")
    if not is_address(to):
        raise UsageError("--mail-test に確認用のメールアドレスを指定")
    try:
        with Postman(mail, context) as post:
            refused = post.send(test_letter(to))
    except MailError as error:
        log.info(f"失敗: {error}")
        return 1
    for address, (code, why) in refused.items():
        log.info(f"失敗: {address} あてをサーバーが断った: {code} {why}")
    if not refused:
        log.info(f"確認のメールを送信: {mail.server}:{mail.port} から {to} へ（差出人 {mail.sender}）")
    return 1 if refused else 0


def run(args: argparse.Namespace, folder: str) -> int:
    from .service import TicketDesk, TicketError

    started = time.monotonic()
    deadline = started + args.time_limit * 60
    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    config = read_settings(args, context, log, USER_AGENT)
    if config is None:
        return 1
    if args.mail_test:
        return _mail_test(config, context, args.mail_test.strip())
    if config.tickets is None:
        raise UsageError("設定ファイルにチケット管理の表（tickets）なし")
    client = signed_client(config, credentials(args), context, url_transport(context, agent=USER_AGENT), log)
    record = RunAudit(config.audit_log, folder, TOOL)
    mails: dict[str, Any] = {"sent": 0, "notes": [], "failed": []}
    try:
        desk = TicketDesk(client, config, edit_stamp.user_name(), developer=True)
        done = desk.tick(lambda: time.monotonic() > deadline)
        mail = getattr(config.notices, "mail", None)
        if mail is not None:
            book = AddressBook(client, config, mail)
            try:
                mails = send(desk.told, mail, [TicketMail(desk, mail, book), RequestMail(client, config, mail, book)], desk.now,
                             lambda mail: Postman(mail, context), lambda: time.monotonic() > deadline)
            except EsriError as error:
                mails["failed"].append(f"通知のメールの確認: {error}")
    except (EsriError, TicketError) as error:
        log.info(f"失敗: {error}")
        return 1
    finally:
        record.finish()
    if done.get("note"):
        log.info(f"注意: {done['note']}")
    for text in mails["notes"]:
        log.info(f"注意: {text}")
    failed = [*done["failed"], *mails["failed"]]
    for why in failed:
        log.info(f"失敗: {why}")
    log.info(f"繰り返し {done['made']} 件を作成、期限・動きなしの自動化 {done['changed']} 件、データの自動化 {done['moved']} 件"
             + (f"、通知のメール {mails['sent']} 件" if getattr(config.notices, "mail", None) is not None else ""))
    took = f"{time.monotonic() - started:.1f} 秒"
    log.info(f"一部失敗で終了（{took}）" if failed else f"終了（{took}）")
    return 1 if failed else 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scheduled_tickets.py",
        description="チケットの繰り返しと、時間やデータの動きで始まる自動化を実行し、通知のメールを送る（QGIS なし）。Windows のタスクスケジューラなどから定期的に実行する。")
    add_common_options(p, TOOL, 15, "1 回の実行の上限（分、既定 15）。過ぎたら残りは次の回")
    p.add_argument("--mail-test", default="", metavar="アドレス", help="設定ファイルの notices.mail で確認のメールを 1 通だけ送り、ほかは何もしない")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = parser().parse_args(argv)
    return run_main(args, TOOL, LOG_PREFIX, LOCK_NAME, "前の回がまだ動いているため、今回は実行しない", run)


__all__ = ["main", "run"]
