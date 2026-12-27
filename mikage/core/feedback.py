"""
What a report of 「不具合・要望の連絡」 (ui/ticket_dock, docs/features/tickets.md) is made of beside what the person writes:

- the error it is about (`ErrorReport`: of a message with an エラーコード, or of a Python error's traceback), its title and
  its key (`error_key`): two people who met the same error get the same key, whatever the file, the number or the line in
  their messages, and 「自分も同じ」 is offered instead of a second ticket;
- the last operations of 監査ログ (`last_operations`), short: the time, what was done on which table and how it ended.
  Neither the values written, nor the rows' ids, nor the person's and the computer's names;
- all of it as the ticket's `context` (`context_of`), kept under `CONTEXT_CHARS` characters.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from . import audit, errors
from .dashboard_text import new_id

#: The head of a ticket's and of a comment's id (TICKET_ID, COMMENT_ID).
TICKET_HEAD, COMMENT_HEAD = "TK-", "TC-"
#: The longest title made of an error, and the longest a person writes.
TITLE_CHARS = 100
#: The longest `context` (as JSON), and the longest traceback in it.
CONTEXT_CHARS, DETAIL_CHARS = 8000, 4000
#: The lines of 監査ログ sent with a report, and the longest of them.
OPERATIONS, OPERATION_CHARS = 20, 200
#: How much of a day's file is read for them, from its end (an edit's line may be long).
TAIL_BYTES = 262_144
#: The affix of a repeated error's line etc. is left as it is; these parts differ between two people with the same error.
_QUOTED = re.compile(r"「[^」]*」|『[^』]*』|\"[^\"]*\"|'[^']*'|“[^”]*”")
_URL = re.compile(r"\b(?:https?|file)://\S+", re.IGNORECASE)
_PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\|/)[^\s:*?\"<>|「」、。（）]+")
_VARY = re.compile(r"0x[0-9a-fA-F]+|[0-9０-９]+")
_FRAME = re.compile(r'^\s*File "([^"]+)", line \d+, in (.+)$', re.MULTILINE)


@dataclass(frozen=True)
class ErrorReport:
    """An error to report: its エラーコード ("" for none), where it was shown, its words, and a Python error's traceback."""
    code: str = ""
    where: str = ""
    text: str = ""
    detail: str = ""

    @property
    def title(self) -> str:
        """「観測記録: 記録の取得に失敗: サーバーに接続不可」, one line."""
        line = " ".join(self.text.split())
        said = f"{self.where}: {line}" if self.where and not line.startswith(self.where) else line
        return cut(said, TITLE_CHARS)

    @property
    def shown(self) -> str:
        """The error as the dock and the ticket show it: its words, its code after them."""
        return errors.tagged(self.text, self.code) if self.code else self.text

    @property
    def key(self) -> str:
        return error_key(self.code, f"{self.where} {last_place(self.detail) or self.text}")


def cut(text: str, chars: int) -> str:
    return text if len(text) <= chars else text[:chars - 1].rstrip() + "…"


def error_of_message(text: str, where: str = "") -> Optional[ErrorReport]:
    """The error of a message with an エラーコード (a message bar item, a dock's status line); None without one."""
    code = errors.code_of(text)
    return ErrorReport(code, where.strip(), errors.untagged(text).strip()) if code else None


def error_of_traceback(text: str) -> Optional[ErrorReport]:
    """The error of a Python traceback as QGIS logs it: its last line, and the end of it as the detail."""
    if audit.TRACEBACK not in text:
        return None
    lines = [line.rstrip() for line in text[text.index(audit.TRACEBACK):].splitlines()]
    # QGIS adds the Python version and the paths after it: the error's own line is the last before a blank one.
    body = lines[:lines.index("")] if "" in lines else lines
    said = next((line.strip() for line in reversed(body) if line and not line.startswith(" ")), "") or "Python エラー"
    detail = "\n".join(body)
    return ErrorReport("", "", said, detail if len(detail) <= DETAIL_CHARS else "…" + detail[1 - DETAIL_CHARS:])


def last_place(detail: str) -> str:
    """Where a traceback ended: the innermost function of the plugin's files (else of any), and the error's kind."""
    frames = [(re.sub(r"^.*[\\/]", "", path), name.strip()) for path, name in _FRAME.findall(detail)]
    if not frames:
        return ""
    own = [f for (path, _name), f in zip(_FRAME.findall(detail), frames) if re.search(r"[\\/]mikage[\\/]", path)]
    file, name = (own or frames)[-1]
    kind = detail.strip().splitlines()[-1].split(":", 1)[0].strip()
    return f"{file} {name} {kind}"


def error_key(code: str, text: str) -> str:
    """
    The same for the same error met by others (ERROR_KEY): its code and its words without what differs from one to the
    next (the numbers, the names in quotation marks, the paths and URLs). "" for no error.
    """
    if not code and not text.strip():
        return ""
    said = errors.untagged(text)
    for part in (_URL, _QUOTED, _PATH, _VARY):
        said = part.sub(" ", said)
    said = " ".join(said.split()).casefold()
    return hashlib.sha256(f"{code}|{said}".encode("utf-8")).hexdigest()[:16]


# ---- the last operations ---------------------------------------------------------------------------------

def operation_text(rec: dict[str, Any]) -> str:
    """A line of 監査ログ, short: 「10:36:12 edit add TBL_OBSERVATION ok 3 件」, an error's words after it."""
    when = re.search(r"\d{2}:\d{2}:\d{2}", str(rec.get("time") or ""))
    target = str(rec.get("target") or "")
    layer = (rec.get("detail") or {}).get("layer") if isinstance(rec.get("detail"), dict) else ""
    count = rec.get("count")
    parts = (when.group(0) if when else "", rec.get("kind"), rec.get("action"), layer or _short(target), rec.get("result"),
             f"{count} 件" if count not in (None, "") else "", audit.mask(str(rec.get("error") or "")))
    return cut(" ".join(str(p) for p in parts if p not in (None, "")).replace("\n", " "), OPERATION_CHARS)


def _short(target: str) -> str:
    """A target's own name: a file's, not the folders before it; a service's last three parts."""
    if re.match(r"^https?://", target, re.IGNORECASE):
        return "/".join(target.split("?", 1)[0].rstrip("/").split("/")[-3:])
    return re.split(r"[\\/]", target.rstrip("\\/"))[-1]


def last_operations(folder: str, count: int = OPERATIONS, session: str = "") -> list[str]:
    """The last `count` operations kept in this PC's 監査ログ (`audit-YYYYMMDD.jsonl`), the oldest first; [] for none."""
    try:
        names = sorted((n for n in os.listdir(folder) if re.match(r"^audit-\d{8}\.(jsonl|csv)$", n)), reverse=True)
    except OSError:
        return []
    found: list[str] = []
    for name in names[:2]:
        for line in reversed(_tail(os.path.join(folder, name))):
            rec = audit.parse_line(line)
            if rec is None or rec.get("_bad") or (session and rec.get("session") != session):
                continue
            found.append(operation_text(rec))
            if len(found) >= count:
                return found[::-1]
    return found[::-1]


def _tail(path: str) -> list[str]:
    """The whole lines at the end of a file of the log."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    return lines[1:] if size > TAIL_BYTES else lines


# ---- what goes with a ticket -----------------------------------------------------------------------------

def context_of(version: str = "", qgis: str = "", system: str = "", error: Optional[ErrorReport] = None,
               image: Optional[tuple[str, str]] = None, log: Sequence[str] = (), screen: str = "") -> dict[str, Any]:
    """A ticket's `context` (the contract's `Context`): only what is given, the oldest operations left out first when too long."""
    context: dict[str, Any] = {"version": version, "qgis": qgis, "os": system, "screen": screen}
    if error is not None:
        context.update(error=error.shown, detail=error.detail)
    if image is not None and image[0]:
        context["image"] = {"id": image[0], "name": image[1]}
    context["log"] = list(log)
    context = {k: v for k, v in context.items() if v}
    while _size(context) > CONTEXT_CHARS and context.get("log"):
        context["log"] = context["log"][1:]
    if _size(context) > CONTEXT_CHARS and context.get("detail"):
        context["detail"] = "…" + context["detail"][_size(context) - CONTEXT_CHARS + 1:]
    return {k: v for k, v in context.items() if v}


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def new_ticket_id() -> str:
    return new_id(TICKET_HEAD)


def new_comment_id() -> str:
    return new_id(COMMENT_HEAD)
