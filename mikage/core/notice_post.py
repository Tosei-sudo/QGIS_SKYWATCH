"""
What of TBL_NOTICE is mailed (`notices.mail`; core/notice_mail.py is how), whatever it tells of: チケット (core/tickets/mail.py) and
the 承認 of 撮像依頼 (core/request/approval_mail.py) are a `Source` each. One run of the tool of the Task Scheduler:

1. `found`: what the features' own tables tell people of (a reply, a new 担当, an 承認), written into TBL_NOTICE once an event.
   The screens make those notices themselves, as before the table; only the mail needs the rows, so nobody's save waits for them.
2. the rows not mailed yet, made into letters (`parcels`), and sent.

A row is marked (MAILED_AT) before its mail is handed to the server, and the mark is taken back when the server takes
nothing: a table that cannot be written then costs a mail, never the same mail every five minutes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional, Protocol, Sequence

from .classification import Marking, text as marked
from .esri import EsriClient, EsriError
from .job_tools import UsageError
from .notice_mail import Letter, MailError, MailSettings, Postman, address_of, is_address
from .notice_table import NoticeTable, Target
from .users import load_addresses

if TYPE_CHECKING:
    import logging
    import ssl

HOUR = 3_600_000
#: What is older is not mailed any more: neither when `notices.mail` is first written, nor after the tool stood still.
MAILED_FOR = 24 * HOUR
#: The most mails of one run (the rest next time).
MOST = 200
END = "このメールは MIKAGE が自動で送信しています。返信は受け取れません。"


def test_letter(to: str) -> Letter:
    return Letter((to,), "[MIKAGE] 通知メールの確認", "これは MIKAGE の通知メールの確認です。受信できていれば、設定ファイルの notices.mail で送信できます。\n")


def mail_test(config: Any, context: Optional["ssl.SSLContext"], to: str, log: "logging.Logger") -> int:
    """--mail-test of a tool: one mail to an address, nothing else; the server's answer in the log, and the exit code."""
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
        log.info(f"失敗: {address} あてをサーバーが拒否: {code} {why}")
    if not refused:
        log.info(f"確認のメールを送信: {mail.server}:{mail.port} から {to} へ（差出人 {mail.sender}）")
    return 1 if refused else 0


@dataclass(frozen=True)
class Parcel:
    """The rows of one event, and their letter (None: nobody to send one to)."""
    oids: tuple[int, ...]
    letter: Optional[Letter] = None


class Source(Protocol):
    """A feature whose notices are mailed."""
    #: ITEM_KIND of its rows.
    item_kind: str

    def found(self, since: int) -> list[tuple[Target, Mapping[str, Any]]]:
        """What its tables tell of since a time (ms), as NoticeTable.post takes it."""

    def parcels(self, events: Sequence[list[dict[str, Any]]]) -> tuple[list[Parcel], list[str]]:
        """The rows of each event as letters, and what to say in the log."""


class AddressBook:
    """The people's addresses: TBL_USERS read when first asked."""

    def __init__(self, client: EsriClient, config: Any, mail: MailSettings):
        self.client, self.config, self.mail = client, config, mail
        self._known: Optional[dict[str, str]] = None

    def of(self, user: str) -> str:
        if self._known is None:
            users = getattr(self.config, "users", None)
            self._known = load_addresses(self.client, users) if users is not None else {}
        return address_of(self.mail, user, self._known)

    def split(self, users: Iterable[str]) -> tuple[list[str], list[str]]:
        """(the addresses, those without one)."""
        to, without = [], []
        for u in users:
            address = self.of(u)
            (to if address else without).append(address or u)
        return to, without


def letter(mail: MailSettings, config: Any, to: tuple[str, ...], said: str, name: str, project: str, title: tuple[str, str],
           inside: Sequence[tuple[str, str]], level: Optional[Marking], where: Sequence[str]) -> Letter:
    """
    `said` of `name` in `project` ("": in none), and `where` it is opened. The `title` and what is `inside` (what each is, its
    text) only up to `titleLevel`, with the mark of their `level` (one that cannot be told: not written).
    """
    limit = config.classification.find(mail.title_level)
    titled = limit is not None and level is not None and level.rank <= limit.rank
    lines = [f"{said}: {name}", *([f"プロジェクト: {project}"] if project else []), *(f"{k}: {v}" for k, v in (title, *inside) if titled and v), "", *where, "", END]
    subject, text = f"[MIKAGE] {said} {name} {title[1] if titled else f'（{project}）' if project else ''}".strip(), "\n".join(lines) + "\n"
    return Letter(to, *((marked(subject, level), marked(text, level)) if titled else (subject, text)))


def _wanted(mail: MailSettings, kind: str) -> bool:
    return not mail.kinds or kind in mail.kinds


def run(table: NoticeTable, mail: MailSettings, sources: Sequence[Source], now: Callable[[], int],
        postman: Callable[[MailSettings], Postman] = Postman, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """One run: {sent: the mails, notes: who has no address, failed: why some were not sent}. EsriError when TBL_NOTICE cannot be written."""
    out: dict[str, Any] = {"sent": 0, "notes": [], "failed": []}
    letters: list[Parcel] = []
    since = now() - MAILED_FOR
    for source in sources:
        try:
            told = [(t, v) for t, v in source.found(since) if _wanted(mail, v["kind"])]
            table.post_new(told, source.item_kind, since - HOUR)
            events: dict[str, list[dict]] = {}
            for r in table.unsent(source.item_kind, since):
                if _wanted(mail, r["kind"]):
                    events.setdefault(r["event"] or r["id"], []).append(r)
            if not events:
                continue
            parcels, notes = source.parcels(list(events.values()))
        except EsriError as error:  # (the others' are sent all the same)
            out["failed"].append(f"通知のメールの確認: {error}")
            continue
        out["notes"] += notes
        table.mailed([i for p in parcels if p.letter is None for i in p.oids], now())
        letters += [p for p in parcels if p.letter is not None]
    if not letters:
        return out
    try:
        with postman(mail) as post:
            for k, parcel in enumerate(letters):
                if k >= MOST or cancelled():
                    out["failed"].append(f"通知のメール {len(letters) - k} 件は次の回")
                    break
                table.mailed(parcel.oids, now())
                try:
                    refused = post.send(parcel.letter)
                except MailError:
                    table.mailed(parcel.oids, None)
                    raise
                if len(refused) < len(parcel.letter.to):
                    out["sent"] += 1
                elif any(code < 500 for code, _why in refused.values()):  # (busy: the same one again next time)
                    table.mailed(parcel.oids, None)
                for address, (code, why) in refused.items():
                    out["failed"].append(f"{address} あてのメールをサーバーが拒否: {code} {why}")
    except MailError as error:
        out["failed"].append(str(error))
    return out


__all__ = ["AddressBook", "MAILED_FOR", "MOST", "Parcel", "Source", "letter", "mail_test", "run", "test_letter"]
