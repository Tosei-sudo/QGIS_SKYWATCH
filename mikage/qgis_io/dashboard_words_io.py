"""
ダッシュボードの「言葉で作る」 in QGIS (core/dashboard_words.py): the page's
words asked of 「ミカゲと話す」's model on QGIS's main thread, with a
DataChat of its own (the tables and values read as 「ミカゲと話す」 reads them;
no earlier questions, the dock's conversation untouched); the server's
thread waits for the SQL (at most WAIT_S). One ask at a time. Each is
recorded in the audit log (kind chat, dashboard): the words, the SQL, the
model; no rows (none are read here: the page runs the SQL).
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from qgis.PyQt.QtCore import QObject, Qt, pyqtSignal

from ..core import audit, time_display
from ..core import dashboard_words as dw
from ..core import data_chat as dc
from .data_chat_io import DataChat

#: How long the page's request waits for the model (s): a computer's model may load first.
WAIT_S = 240


class _Main(QObject):
    """Runs a job on QGIS's main thread for the server's thread."""

    asked = pyqtSignal(object)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.asked.connect(self._run, Qt.ConnectionType.QueuedConnection)

    @staticmethod
    def _run(job: Callable[[], None]) -> None:
        job()


class MainAsk(QObject):
    """
    What the page asks of the model, in a thread of the server's: begun on QGIS's main thread, waited for (WAIT_S), one at a
    time. A class of its own says the errors (`error`) and what it says when another is being answered (`busy`).
    """

    error: type = Exception
    busy = ""

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._main = _Main(self)
        self._one = threading.Lock()
        self._asked = None

    def waited(self, begin: Callable[[Callable[..., None]], None]) -> dict:
        """What `begin(finish)`, run on QGIS's main thread, finishes with: `finish(value, "")` or `finish(None, why)` once."""
        if not self._one.acquire(blocking=False):
            raise self.error(f"{self.busy}（しばらく待って再実行）")
        try:
            done = threading.Event()
            box: dict = {}

            def finish(value: Optional[dict], error: str = "") -> None:
                box["value"], box["error"] = value, error
                done.set()

            self._main.asked.emit(lambda: begin(finish))
            if not done.wait(WAIT_S):
                self._main.asked.emit(self.cancel)
                raise self.error("生成 AI の応答が制限時間内になし（再度実行）")
            if box.get("error"):
                raise self.error(box["error"])
            return box["value"]
        finally:
            self._one.release()

    def cancel(self) -> None:
        if self._asked is not None:
            self._asked.cancel()


class DashboardWords(MainAsk):
    """言葉で作る for core/analysis_server.py (`words(body)`, called in a thread of the server's)."""

    error, busy = dw.WordsError, "他の問いを作成中"

    def __init__(self, context, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.chat = DataChat(context, self)

    @property
    def offered(self) -> bool:
        return self.chat.offered

    def __call__(self, body: Any) -> dict:
        ask = dw.ask_of(body)
        return self.waited(lambda finish: self.start(ask, finish))

    def cancel(self) -> None:
        super().cancel()
        self.chat.cancel()

    def start(self, ask: dw.WordsAsk, finish: Callable[[Optional[dict], str], None]) -> None:
        """(QGIS's main thread.) Reads the tables (kept a while), asks the model; `finish(value, "")` or `finish(None, why)` once."""
        chat = self.chat
        t = chat.task()
        started = time.monotonic()
        if t is None or not chat.offered:
            finish(None, "生成 AI の「ミカゲと話す」の設定なし（設定ファイルの textAssist）")
            return

        def refuse(why: str, retried: bool = False) -> None:
            self._audit(ask, None, started, why, retried)
            finish(None, why)

        def with_schema(schema: dc.Schema) -> None:
            periods = dc.Periods(time_display.now().replace(tzinfo=None))
            self._write(schema, dw.messages_of(t, schema, periods, ask, chat.values), ask, finish, refuse, started,
                        retried=bool(ask.written))

        chat.read_tables(with_schema, refuse)

    def _write(self, schema: dc.Schema, messages: list, ask: dw.WordsAsk, finish, refuse, started: float, retried: bool) -> None:
        def written(raw: str, _seconds: float) -> None:
            self._asked = None
            try:
                value = dw.panel_of(raw, schema, ask)
            except dc.ChatError as error:
                if retried:
                    refuse(f"SQL の修正に失敗: {error}", True)
                    return
                self._write(schema, dc.retry_messages(messages, raw, str(error)), ask, finish, refuse, started, True)
                return
            except dw.WordsError as error:
                refuse(str(error), retried)
                return
            self._audit(ask, value, started, "", retried)
            finish(value, "")

        def failed(message: str) -> None:
            self._asked = None
            refuse("取消" if message == "取消" else f"生成 AI で作成不可: {message}", retried)

        t = self.chat.task()
        self._asked = self.chat.assistant.ask(dc.TASK, "ダッシュボード: 言葉で作る", messages, written, failed, keep=not retried,
                                              max_tokens=t.max_tokens if t is not None else None)

    def _audit(self, ask: dw.WordsAsk, value: Optional[dict], started: float, refused: str, retried: bool) -> None:
        s = self.chat.assistant.settings
        model = s.model_for(dc.TASK) if s is not None else None
        detail = dw.audit_detail(value, model.name if model is not None else "", time.monotonic() - started, refused, retried)
        audit.record(*dw.AUDIT, ask.question, result="error" if refused else "ok", detail=detail)
