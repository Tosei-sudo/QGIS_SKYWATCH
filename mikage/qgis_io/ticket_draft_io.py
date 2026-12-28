"""
チケットの「文章から仮入力」's model part in QGIS (core/ticket_draft.py): the kind picked among the project's and a short title of
the text the page sends, by チケットの下書き's model (`textAssist.tasks.ticketDraft`) through TextAssistant; started on QGIS's main
thread, the server's thread waits (dashboard_words_io.MainAsk). The text goes to that model only (this computer's, or the internal
server the settings name), and the audit log says that it was asked, the kind and how long it took: neither the text nor the title.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Callable, Optional

from qgis.PyQt.QtCore import QObject

from ..core import audit
from .dashboard_words_io import MainAsk
from .text_assist_io import PICK_ROOM

if TYPE_CHECKING:
    from ..core.ticket_draft import Ask

#: core/ticket_draft.TASK (that module, many patterns, is read only when a text is given: not at QGIS's start).
TASK = "ticketDraft"
#: What the audit log says was asked.
WHAT = "チケット: 文章から仮入力"


class TicketDraft(MainAsk):
    """文章から仮入力 for core/analysis_server.py (`ticket_draft(body)`, called in a thread of the server's)."""

    busy = "ほかの文章を読み取り中"

    def __init__(self, context, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.assistant = context.text_assist

    @property
    def error(self) -> type:
        from ..core.ticket_draft import DraftError

        return DraftError

    @property
    def offered(self) -> bool:
        return self.assistant.has(TASK)

    def __call__(self, body: Any) -> dict:
        from ..core.ticket_draft import ask_of

        ask = ask_of(body)
        if ask.prime:
            # The model loaded while the person pastes the text: nothing waited for, nothing said when it cannot.
            self._main.asked.emit(lambda: self.prime(ask))
            return {"ready": True}
        return self.waited(lambda finish: self.start(ask, finish))

    def _task(self):
        s = self.assistant.settings
        return s.task(TASK) if s is not None and self.offered else None

    def prime(self, ask: Ask) -> None:
        """(QGIS's main thread.) Loads the model and has it read the kinds ahead."""
        from ..core.ticket_draft import kind_messages

        if self._task() is not None:
            self.assistant.prime(TASK, kind_messages(ask), PICK_ROOM)

    def start(self, ask: Ask, finish: Callable[[Optional[dict], str], None]) -> None:
        """(QGIS's main thread.) The kind, then the title; `finish(value, "")` or `finish(None, why)` once."""
        from ..core import ticket_draft as td

        t, started = self._task(), time.monotonic()
        if t is None:
            finish(None, "生成 AI の「チケットの下書き」の設定なし（設定ファイルの textAssist）")
            return
        value = {"kind": "", "title": ""}

        def over() -> None:
            self._asked = None
            self._audit(value, started, "")
            finish(value, "")

        def failed(message: str) -> None:
            self._asked = None
            why = "取消" if message == "取消" else f"生成 AI で読み取り不可: {message}"
            self._audit(None, started, why)
            finish(None, why)

        def titled(raw: str, _seconds: float) -> None:
            value["title"] = td.title_of(raw, ask.text)
            over()

        def title() -> None:
            if not ask.title:
                over()
                return
            self._asked = self.assistant.ask(TASK, WHAT, td.title_messages(t.prompt, ask), titled, failed, one_line=True)

        def picked(kind: str, _seconds: float) -> None:
            value["kind"] = kind
            title()

        if len(ask.kinds) > 1:
            self._asked = self.assistant.pick(TASK, WHAT, lambda pick: td.pick_kind(ask, pick), picked, failed)
        else:
            title()

    def _audit(self, value: Optional[dict], started: float, refused: str) -> None:
        from ..core import ticket_draft as td

        s = self.assistant.settings
        model = s.model_for(TASK) if s is not None else None
        audit.record(*td.AUDIT, WHAT, result="error" if refused else "ok",
                     detail=td.audit_detail(value, model.name if model is not None else "", time.monotonic() - started, refused))
