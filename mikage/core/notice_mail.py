"""
汎用通知のメール (tsudo 2026-12-28: 「Exchangeサーバーならあるけど…」「Exchangeは社内設置だね」; the design
https://claude.ai/artifact/DWhtiNSyAhwkQkkdDHp128): `notices.mail` of the settings file, and the sending itself, by SMTP to
the organization's own Exchange. Only the tool of the Task Scheduler sends (scheduled_tickets.py, on
one PC; what is mailed: core/notice_post.py): nobody's MIKAGE does. Without the setting nothing is sent.

There is no sign-in: Exchange's 「Default Frontend」 takes port 25 from inside without one, for the organization's own
addresses only. The settings file is read by everybody, so a password has no place in it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence

from .util import is_record

if TYPE_CHECKING:
    import smtplib
    import ssl

KEYS = ("server", "port", "startTls", "from", "address", "groupAddress", "titleLevel", "kinds")
#: What is mailed (NOTICE_KIND, and its name): `kinds` chooses among them.
KINDS = {
    "TICKET_CREATE": "新しいチケット", "TICKET_RULE": "自動化の「知らせる」", "TICKET_ASSIGN": "担当に指定", "TICKET_MENTION": "コメントでの指名",
    "TICKET_COMMENT": "返信", "TICKET_DONE": "完了", "TICKET_APPROVAL": "チケットの承認", "TICKET_DUE": "期限（1 日以内）", "REQUEST_APPROVAL": "撮像依頼の承認",
}
#: In `address`, the place of the user name.
USER_NAME = "{user}"
PORT = 25
#: The name shown before the sender's address.
SENDER = "MIKAGE"
#: How long the server is waited for (seconds), and the most addresses of one mail (Exchange's connectors take 200).
TIMEOUT, MOST = 30, 100
#: An address as SMTP takes it without an extension (no Japanese, no space): what is not one is never handed to the server.
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*")


class MailError(Exception):
    """The server cannot be reached, or takes nothing from us: nothing more is sent this time."""


@dataclass(frozen=True)
class MailSettings:
    """`notices.mail`."""
    server: str
    #: `from`: the address the mails come from.
    sender: str
    port: int = PORT
    start_tls: bool = False
    #: A person's address by their user name (`{user}@…`) where TBL_USERS has none; "": those without one get no mail.
    address: str = ""
    #: `groupAddress`: the distribution list of 「開発者グループ」 (its members cannot be read by everyone); "": no mail to it.
    group: str = ""
    #: `titleLevel`: the highest 機密区分 whose 題名 is written in a mail; "": none's.
    title_level: str = ""
    #: `kinds`: only these (of `KINDS`); none: all.
    kinds: frozenset = frozenset()


def is_address(text: str) -> bool:
    return len(text) <= 254 and _ADDRESS.fullmatch(text) is not None


def mail_settings_of(value: Any, problems: list[str], at: str = "notices.mail") -> Optional[MailSettings]:
    """`notices.mail`; None when it cannot be used (said in `problems`)."""
    if not is_record(value):
        problems.append(f'{at} は {{ "server", "from", "address", … }} で指定（docs/admin/config-file.md）')
        return None
    before = len(problems)
    for k in value:
        if k not in KEYS:
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(KEYS)}）")
    texts: dict[str, str] = {}
    for k in ("server", "from", "address", "groupAddress", "titleLevel"):
        given = value.get(k)
        if given is not None and not isinstance(given, str):
            problems.append(f"{at}.{k} は文字列で指定")
        texts[k] = given.strip() if isinstance(given, str) else ""
    if not texts["server"] or re.search(r"[\s/:]", texts["server"]):
        problems.append(f"{at}.server に Exchange サーバーの名前を指定（例: mail.example.local。ポートは port）")
    if not is_address(texts["from"]):
        problems.append(f"{at}.from に差出人のメールアドレスを指定")
    if texts["address"] and (texts["address"].count(USER_NAME) != 1 or not is_address(texts["address"].replace(USER_NAME, "user"))):
        problems.append(f"{at}.address は {USER_NAME} を 1 つ入れたアドレスで指定（例: {USER_NAME}@example.local）")
    if texts["groupAddress"] and not is_address(texts["groupAddress"]):
        problems.append(f"{at}.groupAddress はメールアドレスで指定（開発者グループの配布リスト）")
    port, tls = value.get("port", PORT), value.get("startTls", False)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        problems.append(f"{at}.port は 1〜65535 の整数で指定（既定 {PORT}）")
    if not isinstance(tls, bool):
        problems.append(f"{at}.startTls は true か false で指定")
    kinds = value.get("kinds")
    if kinds is not None and not (isinstance(kinds, list) and kinds and all(isinstance(k, str) and k in KINDS for k in kinds)):
        problems.append(f"{at}.kinds は {'・'.join(KINDS)} から選んだ配列で指定（省略はすべて）")
    if len([p for p in problems[before:] if "使用不可のキー" not in p]):
        return None
    return MailSettings(texts["server"], texts["from"], port, tls, texts["address"], texts["groupAddress"], texts["titleLevel"],
                        frozenset(kinds or ()))


def address_of(settings: MailSettings, user: str, known: Mapping[str, str]) -> str:
    """Where a person's mail goes: TBL_USERS' (`known`, by the user name in capitals), else by `address`; "" when unknown."""
    name = user.strip()
    own = known.get(name.upper(), "")
    if own:
        return own if is_address(own) else ""
    made = settings.address.replace(USER_NAME, name.rpartition("\\")[2]) if settings.address else ""
    return made if is_address(made) else ""


@dataclass(frozen=True)
class Letter:
    to: tuple[str, ...]
    subject: str
    text: str


def message_of(settings: MailSettings, letter: Letter):
    """The mail as it is sent: no out-of-office answer comes back for it."""
    from email import message_from_bytes
    from email.message import EmailMessage
    from email.policy import SMTP, default
    from email.utils import formataddr, formatdate, make_msgid

    m = EmailMessage(policy=SMTP)
    m["From"] = formataddr((SENDER, settings.sender))
    m["To"] = ", ".join(letter.to)
    # (One line: a line break in a 題名 would be another header.)
    subject = " ".join(letter.subject.split())
    m["Subject"] = subject
    if message_from_bytes(m.as_bytes(), policy=default)["Subject"] != subject:
        # Python loses a space where it folds a long Japanese subject: a no-break one stays.
        m.replace_header("Subject", subject.replace(" ", "\u00a0"))
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid(domain=settings.sender.rpartition("@")[2])
    m["Auto-Submitted"] = "auto-generated"
    m["X-Auto-Response-Suppress"] = "All"
    m.set_content(letter.text, charset="utf-8", cte="base64")
    return m


class Postman:
    """A connection to the server for one run (`with`): MailError when it cannot be had."""

    def __init__(self, settings: MailSettings, context: Optional["ssl.SSLContext"] = None, timeout: float = TIMEOUT):
        self.settings, self.context, self.timeout = settings, context, timeout
        self._smtp: Optional["smtplib.SMTP"] = None

    def __enter__(self) -> "Postman":
        import smtplib
        import ssl

        s = self.settings
        smtp = None
        try:
            smtp = smtplib.SMTP(s.server, s.port, timeout=self.timeout)
            if s.start_tls:
                smtp.starttls(context=self.context or ssl.create_default_context())
            smtp.ehlo_or_helo_if_needed()
        except (OSError, UnicodeError, smtplib.SMTPException) as error:
            if smtp is not None:
                smtp.close()
            raise MailError(f"メールサーバー {s.server}:{s.port} に接続不可: {_why(error)}") from error
        self._smtp = smtp
        return self

    def __exit__(self, *_error: Any) -> None:
        import smtplib

        smtp, self._smtp = self._smtp, None
        if smtp is not None:
            try:
                smtp.quit()
            except (OSError, smtplib.SMTPException):
                smtp.close()

    def send(self, letter: Letter) -> dict[str, tuple[int, str]]:
        """Sends one; the addresses the server did not take: (its code, why). All of them: nobody got it."""
        import smtplib

        assert self._smtp is not None
        message, refused = message_of(self.settings, letter), {}
        for k in range(0, len(letter.to), MOST):
            to = letter.to[k:k + MOST]
            try:
                no = self._smtp.send_message(message, self.settings.sender, to)
            except smtplib.SMTPRecipientsRefused as error:
                no = error.recipients
            except (OSError, UnicodeError, smtplib.SMTPException) as error:
                raise MailError(f"メールサーバーが送信を受け付けない: {_why(error)}") from error
            refused.update({a: (int(code), _text(why)) for a, (code, why) in no.items()})
        return refused


def _text(value: Any) -> str:
    return " ".join((value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)).split())


def _why(error: BaseException) -> str:
    code, why = getattr(error, "smtp_code", None), getattr(error, "smtp_error", None)
    return f"{code} {_text(why)}" if code is not None and why is not None else _text(error) or type(error).__name__


def unique_addresses(addresses: Sequence[str]) -> tuple[str, ...]:
    """Each address once (compared in small letters), as first written."""
    out: dict[str, str] = {}
    for a in addresses:
        if a:
            out.setdefault(a.lower(), a)
    return tuple(out.values())


__all__ = ["KINDS", "Letter", "MailError", "MailSettings", "Postman", "address_of", "is_address", "mail_settings_of", "message_of", "unique_addresses"]
