"""
ダッシュボードの「どう見せたい？」 in QGIS (core/dashboard_propose.py): the
page's question asked of 部品の提案's model (`textAssist.tasks.dashboardPart`)
through TextAssistant, started on QGIS's main thread; the server's thread
waits for the answer (at most WAIT_S). One ask at a time. What the model may
answer is the names the page sent (no table is read here), and each ask is
recorded in the audit log (kind chat, dashboardPart): the question, the parts
or settings chosen, the model.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from qgis.PyQt.QtCore import QObject

from ..core import audit
from ..core import dashboard_propose as dp
from .dashboard_words_io import WAIT_S, _Main
from .text_assist_io import PICK_ROOM


class DashboardPropose(QObject):
    """どう見せたい？ for core/analysis_server.py (`propose(body)`, called in a thread of the server's)."""

    def __init__(self, context, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.assistant = context.text_assist
        self._main = _Main(self)
        self._one = threading.Lock()
        self._asked = None

    @property
    def offered(self) -> bool:
        return self.assistant.has(dp.TASK)

    def __call__(self, body: Any) -> dict:
        ask = dp.ask_of(body)
        if ask.prime:
            # Read ahead while the person types: nothing waited for, nothing said when it cannot.
            self._main.asked.emit(lambda: self.prime(ask))
            return {"ready": True}
        if not self._one.acquire(blocking=False):
            raise dp.ProposeError("ほかの提案を作成中（少し待って再実行）")
        try:
            done = threading.Event()
            box: dict = {}

            def finish(value: Optional[dict], error: str = "") -> None:
                box["value"], box["error"] = value, error
                done.set()

            self._main.asked.emit(lambda: self.start(ask, finish))
            if not done.wait(WAIT_S):
                self._main.asked.emit(self.cancel)
                raise dp.ProposeError("生成 AI の答えが時間内になし（もう一度）")
            if box.get("error"):
                raise dp.ProposeError(box["error"])
            return box["value"]
        finally:
            self._one.release()

    def cancel(self) -> None:
        if self._asked is not None:
            self._asked.cancel()

    def _task(self):
        s = self.assistant.settings
        return s.task(dp.TASK) if s is not None and self.offered else None

    def prime(self, ask: dp.Ask) -> None:
        """(QGIS's main thread.) Loads the model and has it read the parts and the data ahead."""
        t = self._task()
        if t is not None:
            self.assistant.prime(dp.TASK, dp.messages_of(t.prompt, ask), PICK_ROOM)

    def start(self, ask: dp.Ask, finish: Callable[[Optional[dict], str], None]) -> None:
        """(QGIS's main thread.) Asks the model; `finish(value, "")` or `finish(None, why)` once."""
        t = self._task()
        started = time.monotonic()
        if t is None:
            finish(None, "生成 AI の「部品の提案」の設定なし（設定ファイルの textAssist）")
            return

        def done(value: dict, _seconds: float) -> None:
            self._asked = None
            self._audit(ask, value, started, "")
            finish(value, "")

        def failed(message: str) -> None:
            self._asked = None
            why = "取消" if message == "取消" else f"生成 AI で提案不可: {message}"
            self._audit(ask, None, started, why)
            finish(None, why)

        self._asked = self.assistant.pick(dp.TASK, "ダッシュボード: どう見せたい？", lambda pick: dp.answer(ask, t.prompt, pick), done, failed)

    def _audit(self, ask: dp.Ask, value: Optional[dict], started: float, refused: str) -> None:
        s = self.assistant.settings
        model = s.model_for(dp.TASK) if s is not None else None
        detail = dp.audit_detail(value, ask, model.name if model is not None else "", time.monotonic() - started, refused)
        audit.record(*dp.AUDIT, ask.question, result="error" if refused else "ok", detail=detail)
