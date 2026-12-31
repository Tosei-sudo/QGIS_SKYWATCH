"""
One report in 「不具合・要望の連絡」: its number and state, its words, what went with it, its files, then the answers and the
changes in the order they came, and the box to answer in. Everything others wrote is drawn as plain text.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from ...core import time_display
from ...core.feedback import new_comment_id
from ...qgis_io.closing import delete_later
from .. import theme
from ..docks import plain_label, plain_tip
from ..emphasis import STRONG, emphasize
from ..flow_layout import FlowLayout
from .files_box import FilesBox, PasteText, TextDialog, shorten, size_text
from .look import IMPACTS, link_button, set_badge, set_ground, set_level, tr

#: The longest answer (BODY of a comment).
ANSWER_MOST = 9_000


def context_text(context: Optional[dict]) -> str:
    """What went with a ticket (`context`), as 「内容を表示」 shows it."""
    c = context or {}
    lines = [f"MIKAGE {c['version']}" if c.get("version") else "", f"QGIS {c['qgis']}" if c.get("qgis") else "", c.get("os") or ""]
    if c.get("image"):
        lines.append(tr("開いている画像: {i}").format(i=c["image"].get("id") or c["image"].get("name") or ""))
    if c.get("error"):
        lines += ["", c["error"], c.get("detail") or ""]
    if c.get("log"):
        lines += ["", tr("直前の操作:"), *c["log"]]
    return "\n".join(line for i, line in enumerate(lines) if line or (i and lines[i - 1])).strip()


def change_text(change: dict[str, Any]) -> str:
    """A change in a line (「状態 新規 → 対応中」); "" for one the reader need not see (the ticket made, a value of its own)."""
    action, items = change.get("action"), change.get("changes") or ()
    if action == "CREATE":
        return ""
    if action == "ATTACH":  # (a file added is in its answer, or above)
        return "・".join(tr("添付を削除: {n}").format(n=c.get("from") or "") for c in items if not c.get("to"))
    if action == "SAME":
        return tr("「自分も同じ」を追加")
    parts = [tr("内容を変更") if c.get("field") == "body" else f"{c.get('label') or c.get('field')} {c.get('from') or tr('なし')} → {c.get('to') or tr('なし')}"
             for c in items]
    names = {"LINK": tr("つながりを変更"), "REQUEST": tr("承認を申請"), "APPROVE": tr("承認"), "RETURN": tr("差し戻し")}
    head = names.get(action or "", "")
    return "・".join(t for t in (head, "、".join(parts), change.get("note") or "") if t)


class TicketView(QWidget):
    #: 「一覧へ」, 「ブラウザで開く」 (the ticket's number), a file pressed (ticket, file), an answer to send (ticket, id, text, files).
    back = pyqtSignal()
    browsed = pyqtSignal(str)
    file_asked = pyqtSignal(str, object)
    answered = pyqtSignal(str, str, str, object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.whole: Optional[dict[str, Any]] = None
        self.name_of: Callable[[str], str] = lambda user: user
        self.option_of: Callable[[str], dict] = lambda _id: {}
        self.busy = False
        self._answer_id = ""
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.back_button = QPushButton(tr("← 一覧へ"))
        self.back_button.clicked.connect(lambda _on=False: self.back.emit())
        top.addWidget(self.back_button)
        self.number = QLabel()
        self.number.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(self.number)
        self.state = QLabel()
        top.addWidget(self.state)
        self.level = plain_label(QLabel())
        self.level.hide()
        top.addWidget(self.level)
        top.addStretch(1)
        self.browser_button = QPushButton(tr("ブラウザで開く"))
        self.browser_button.setToolTip(tr("統合データ分析の「チケット」で開く"))
        self.browser_button.clicked.connect(lambda _on=False: self.browsed.emit(self.whole["ticket"]["no"]) if self.whole else None)
        top.addWidget(self.browser_button)
        v.addLayout(top)
        self.title = self._words(bold=True)
        v.addWidget(self.title)
        self.facts = self._words(muted=True)
        v.addWidget(self.facts)
        self.body = self._words()
        v.addWidget(self.body)
        self.context_button = link_button(tr("添付した情報を表示"))
        self.context_button.clicked.connect(lambda _on=False: self._show_context())
        v.addWidget(self.context_button)
        self.files_row = QWidget()
        self.files_flow = FlowLayout(self.files_row)
        self.files_flow.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.files_row)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        v.addWidget(line)
        self.flow = QVBoxLayout()
        self.flow.setSpacing(6)
        v.addLayout(self.flow)
        self.answer = PasteText()
        self.answer.setPlaceholderText(tr("返信。未解決のときも、ここに入力"))
        self.answer.setFixedHeight(self.answer.fontMetrics().lineSpacing() * 3 + 14)
        v.addWidget(self.answer)
        self.files = FilesBox()
        self.answer.files.connect(self.files.take)
        self.files.refused.connect(self.say)
        v.addWidget(self.files)
        row = QHBoxLayout()
        self.answer_button = emphasize(QPushButton(tr("返信")), STRONG)
        self.answer_button.clicked.connect(lambda _on=False: self.send())
        row.addWidget(self.answer_button)
        row.addStretch(1)
        v.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.status.hide()
        v.addWidget(self.status)
        v.addStretch(1)

    @staticmethod
    def _words(bold: bool = False, muted: bool = False) -> QLabel:
        label = plain_label(QLabel())
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if bold:
            font = label.font()
            font.setBold(True)
            label.setFont(font)
        if muted:
            theme.tint(label, "color: #6b6b6b;")
        return label

    # ---- drawn -----------------------------------------------------------------------------------------------

    def wait_for(self, row: Optional[dict]) -> None:
        """The ticket asked and not read yet: what its row says."""
        self.whole = None
        self._answer_id = ""
        self._clear(self.flow)
        self.files_flow.clear()
        self.files_row.hide()
        self.context_button.hide()
        self.body.setText("")
        self.number.setText((row or {}).get("no") or "")
        self.title.setText((row or {}).get("title") or "")
        self.facts.setText(tr("読み込み中…"))
        self.state.hide()
        self.level.hide()
        self.browser_button.setEnabled(False)
        for part in (self.answer, self.files, self.answer_button):
            part.setEnabled(False)
        self.say("")

    def show_whole(self, whole: dict[str, Any], name_of: Callable[[str], str], option_of: Callable[[str], dict], attachments: bool = True) -> None:
        new = self.whole is None or self.whole["ticket"]["id"] != whole["ticket"]["id"]
        self.whole, self.name_of, self.option_of = whole, name_of, option_of
        ticket = whole["ticket"]
        self.number.setText(ticket.get("no") or ticket["id"])
        state = option_of(ticket.get("state") or "")
        set_badge(self.state, state.get("name") or "", state.get("color") or "gray")
        set_level(self.level, ticket.get("level") or "")
        self.title.setText(ticket.get("title") or "")
        impact = dict(IMPACTS).get(ticket.get("impact") or "")
        facts = [option_of(ticket.get("kind") or "").get("name") or "", tr(impact) if impact else "",
                 tr("報告 {n} {t}").format(n=name_of(ticket.get("reporter") or ""), t=time_display.text(ticket.get("reportedAt"))),
                 tr("担当 {n}").format(n=name_of(ticket["assignee"])) if ticket.get("assignee") else tr("担当なし"),
                 # (An error's count has its reporter in it.)
                 tr("同じ報告 {n} 人").format(n=ticket["sameCount"]) if (ticket.get("sameCount") or 0) > bool(ticket.get("errorCode")) else "",
                 tr("修正 {v}").format(v=ticket["fixedVersion"]) if ticket.get("fixedVersion") else ""]
        self.facts.setText("・".join(f for f in facts if f))
        self.body.setText(ticket.get("body") or "")
        self.body.setVisible(bool(ticket.get("body")))
        self.context_button.setVisible(bool(ticket.get("context")))
        files = {f["id"]: f for f in whole.get("files") or ()}
        in_answers = {i for c in whole.get("comments") or () for i in c.get("files") or ()}
        self._draw_files(self.files_flow, [f for i, f in files.items() if i not in in_answers])
        self.files_row.setVisible(any(i not in in_answers for i in files))
        self._draw_flow(files)
        self.browser_button.setEnabled(True)
        for part in (self.answer, self.files, self.answer_button):
            part.setEnabled(not self.busy)
        self.files.setVisible(attachments)
        if new:
            self.answer.clear()
            self.files.clear()

    def _draw_files(self, flow, files) -> None:
        flow.clear()
        for f in files:
            button = QToolButton()
            button.setText(shorten(f["name"], 32).replace("&", "&&"))
            button.setToolTip(plain_tip(tr("{n}（{s}）を開く").format(n=f["name"], s=size_text(f.get("size") or 0))))
            button.clicked.connect(lambda _on=False, one=f: self.file_asked.emit(self.whole["ticket"]["id"], one) if self.whole else None)
            flow.addWidget(button)

    def _draw_flow(self, files: dict) -> None:
        """The answers and the changes, the oldest first."""
        self._clear(self.flow)
        events = [(c.get("at") or 0, 1, c) for c in self.whole.get("comments") or ()]
        events += [(c.get("at") or 0, 0, c) for c in self.whole.get("changes") or () if change_text(c)]
        for at, answer, event in sorted(events, key=lambda e: e[:2]):
            when = time_display.text(at, "%m/%d %H:%M")
            if not answer:
                label = self._words(muted=True)
                label.setText(f"{when} {self.name_of(event.get('actor') or '')} {change_text(event)}")
                self.flow.addWidget(label)
                continue
            card = QFrame()
            set_ground(card, "mine" if event.get("mine") else "answer")
            v = QVBoxLayout(card)
            v.setContentsMargins(12, 9, 12, 9)
            v.setSpacing(3)
            head = self._words(bold=True)
            head.setText(f"{self.name_of(event.get('author') or '')}  {when}" + (tr("（編集済み）") if event.get("editedAt") else ""))
            v.addWidget(head)
            words = self._words()
            words.setText(event.get("body") or "")
            v.addWidget(words)
            own = [files[i] for i in event.get("files") or () if i in files]
            if own:
                row = QWidget()
                flow = FlowLayout(row)
                flow.setContentsMargins(0, 0, 0, 0)
                self._draw_files(flow, own)
                v.addWidget(row)
            self.flow.addWidget(card)
        if not events:
            label = self._words(muted=True)
            label.setText(tr("返信なし"))
            self.flow.addWidget(label)

    @staticmethod
    def _clear(layout) -> None:
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                delete_later(widget)

    def _show_context(self) -> None:
        if self.whole:
            TextDialog(tr("添付した情報"), context_text(self.whole["ticket"].get("context")), self.window(), sent=True).open()

    # ---- the answer --------------------------------------------------------------------------------------------

    def send(self) -> bool:
        if self.busy or self.whole is None:
            return False
        text = self.answer.toPlainText().strip()[:ANSWER_MOST]
        if not text and not self.files.items:
            self.say(tr("返信の文を入力"))
            self.answer.setFocus()
            return False
        self._answer_id = self._answer_id or new_comment_id()
        self.answered.emit(self.whole["ticket"]["id"], self._answer_id, text, tuple(self.files.items))
        return True

    def set_busy(self, on: bool) -> None:
        self.busy = on
        self.answer_button.setText(tr("送信中…") if on else tr("返信"))
        for part in (self.answer, self.files, self.answer_button):
            part.setEnabled(not on)

    def answer_sent(self) -> None:
        self._answer_id = ""
        self.answer.clear()
        self.files.clear()
        self.say("")

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.send()
            return
        super().keyPressEvent(event)

    def say(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))
