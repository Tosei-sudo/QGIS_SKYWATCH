"""
The dock 「不具合・要望の連絡」: the form, 自分の報告 under it, and a report opened in their place. Every request goes to the
desk of tickets (core/tickets TicketDesk, made by qgis_io/tickets_io.desk_of) in a hidden task, by the names and shapes of
docs/features/tickets.md's 窓口.

自分の報告 is read when the dock is shown (again after `FRESH_SECONDS`) and every `POLL_SECONDS` while it stays shown.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Optional

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...core import classification, edit_stamp, time_display
from ...core.feedback import ErrorReport
from ...core.tickets.api import raised
from ...qgis_io import tickets_io
from ...qgis_io.tasks import run_task
from ..docks import PluginDock, plain_label, plain_tip
from ..list_views import column_menus
from .detail import TicketView
from .files_box import show_file
from .look import STATE_COLOUR, StateDelegate, tr
from .report_form import Draft, Gathered, ReportForm

NAME, TITLE = "SatObsTickets", "不具合・要望の連絡"
#: 自分の報告 is read again: when shown after this long, and this often while shown (s).
FRESH_SECONDS, POLL_SECONDS = 60, 300
#: The project's kinds, states and people are read again after this long (s).
HOME_SECONDS = 1800
COLUMNS = ("番号", "題名", "状態", "更新")
#: Rows of 自分の報告 shown without scrolling it, at least and at most.
LEAST_ROWS, MOST_ROWS = 3, 10


class TicketDock(PluginDock):
    def __init__(self, iface, context, open_settings: Callable[[], None], version: Callable[[], str], parent=None):
        super().__init__(NAME, TITLE, context, open_settings, parent)
        self.iface = iface
        self._version = version
        #: 「ブラウザで開く」 (set by the feature): 統合データ分析's page at a ticket's number ("" : the list).
        self.open_in_browser: Callable[[str], Any] = lambda _no: None
        #: Told that a report was read or answered (the feature: 通知's count follows).
        self.read_one: Callable[[str], None] = lambda _id: None
        #: Whether 通知 has something unread of a ticket (set by the feature): opened here, it is read there too.
        self.unread_of: Callable[[str], bool] = lambda _id: False
        self.home: dict[str, Any] = {}
        self.rows: list[dict[str, Any]] = []
        self._home_at = self._rows_at = float("-inf")
        self._reading = self._again = self._closed = False
        #: The settings file read again: what was asked before is not taken.
        self._generation = 0
        #: The report shown, "" the form and the list.
        self.shown_id = ""
        #: The files not sent of a report that was (ticket id, number, files): 「添付を再送」.
        self._left: Optional[tuple[str, str, tuple]] = None
        #: The files of an answer already sent, by the answer's id (sent again: not twice).
        self._sent_files: dict[str, list] = {}
        self._tasks: set = set()

        self.front = QWidget()
        v = QVBoxLayout(self.front)
        v.setContentsMargins(0, 0, 0, 0)
        self.form = ReportForm(self._gather, lambda: tickets_io.picture_of(iface.mainWindow()))
        self.form.sent.connect(self._send)
        self.form.sought.connect(self._seek)
        self.form.same.connect(self._same)
        self.form.opened.connect(self.open_ticket)
        v.addWidget(self.form)
        self.resend_button = QPushButton(tr("添付を再送"))
        self.resend_button.clicked.connect(lambda _on=False: self._resend())
        self.resend_button.hide()
        v.addWidget(self.resend_button, 0, Qt.AlignmentFlag.AlignLeft)
        head = QHBoxLayout()
        heading = QLabel(tr("自分の報告"))
        font = QFont(heading.font())
        font.setBold(True)
        heading.setFont(font)
        head.addWidget(heading)
        head.addStretch(1)
        self.refresh_button = QPushButton(tr("最新を取得"))
        self.refresh_button.clicked.connect(lambda _on=False: self.refresh(force=True))
        head.addWidget(self.refresh_button)
        v.addLayout(head)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.states = StateDelegate(self.table)
        self.table.setItemDelegateForColumn(2, self.states)
        self.table.cellClicked.connect(lambda r, _c: self._open_row(r))
        self.table.cellActivated.connect(lambda r, _c: self._open_row(r))
        self.table_columns = column_menus("my-tickets", self.table, self)
        v.addWidget(self.table)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        v.addStretch(1)
        self.body.addWidget(self.front)

        self.view = TicketView()
        self.view.back.connect(self.show_list)
        self.view.browsed.connect(lambda no: self.open_in_browser(no))
        self.view.file_asked.connect(self._open_file)
        self.view.answered.connect(self._answer)
        self.view.hide()
        self.body.addWidget(self.view)
        self._render()

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_SECONDS * 1000)
        self.timer.timeout.connect(self._poll)
        context.configChanged.connect(self._config_changed)

    # ---- asking the desk ---------------------------------------------------------------------------------------

    def _run(self, description: str, work: Callable[[Any, Any], Any], done: Callable[[Any], None], failed: Callable[[str], None],
             writes: bool = False) -> None:
        """
        work(desk, task) in a hidden task; its answer dropped once the dock is gone or the settings file was read again.
        `writes`: QGIS closing asks before it stops it (a read is stopped without asking).
        """
        context, generation = self.context, self._generation
        task = None

        def over(then, value) -> None:
            self._tasks.discard(task)
            if not self._closed and not sip.isdeleted(self) and generation == self._generation:
                then(value)

        task = run_task(description, lambda t: work(tickets_io.desk_of(context), t), lambda v: over(done, v), lambda m: over(failed, m), hidden=True,
                        made_again=not writes)
        if task is not None:
            self._tasks.add(task)

    @property
    def project(self) -> str:
        return tickets_io.feedback_project(self.context)

    def _config_changed(self) -> None:
        self._generation += 1
        self._tasks.clear()
        self.home, self.rows = {}, []
        self._home_at = self._rows_at = float("-inf")
        self._reading = self._again = False
        self.form.set_busy(False)
        self.view.set_busy(False)
        self.show_list()
        self._render()
        if self.isVisible():
            self.refresh()

    def _gather(self) -> Gathered:
        return Gathered(tickets_io.versions(self._version()), tuple(tickets_io.operations()), tickets_io.open_image(self.iface.activeLayer()))

    # ---- 自分の報告 ---------------------------------------------------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        self.timer.start()
        self.form.refresh_info()
        self.refresh()
        self._hold()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().hideEvent(event)
        self.timer.stop()
        self._hold()

    def _hold(self) -> None:
        """The screen's 機密区分 raised by the reports shown (core/classification)."""
        shown = [self.view.whole["ticket"]] if self.shown_id and self.view.whole else self.rows if not self.shown_id else []
        classification.hold("チケット", {r.get("level") or "" for r in shown} if self.isVisible() else ())

    def _poll(self) -> None:
        if QApplication.applicationState() == Qt.ApplicationState.ApplicationActive:
            self.refresh()

    def refresh(self, force: bool = False) -> None:
        """自分の報告 read (and the project's kinds and states, when old); a report shown is read again too."""
        project = self.project
        if self._closed or not project:
            return
        now = time.monotonic()
        if self._reading:
            self._again = self._again or force
            return
        if not force and now - self._rows_at < FRESH_SECONDS:
            return
        self._reading = True
        want_home = not self.home or now - self._home_at > HOME_SECONDS
        if not self.rows:
            self.status.setText(tr("読み込み中…"))

        def work(desk, _task):
            return desk.home({}) if want_home else None, desk.mine({"project": project})

        def done(answer) -> None:
            self._reading = False
            home, mine = answer
            if home is not None:
                self._take_home(home)
            self.rows = _newest_first(mine["rows"])
            self._rows_at = time.monotonic()
            self._render()
            if self._again:
                self._again = False
                self.refresh(force=True)

        def failed(message: str) -> None:
            self._reading = self._again = False
            self.status.setText(tr("自分の報告の取得に失敗: {m}").format(m=message))

        self._run(tr("自分の報告の取得"), work, done, failed)
        if force and self.shown_id:
            self._read_shown(self.shown_id)

    def _take_home(self, home: dict[str, Any]) -> None:
        self.home = home
        self._home_at = time.monotonic()
        self._options = {o["id"]: o for o in home.get("options") or ()}
        self._people = {(p.get("user") or "").casefold(): p.get("name") or p.get("user") for p in home.get("people") or ()}
        self.form.set_home({**home, "feedbackProject": self.project})

    _options: dict = {}
    _people: dict = {}

    def _nowhere(self) -> str:
        """Why nothing can be sent: the settings file names no project, or one チケット管理 has not (deleted, a wrong ID)."""
        if self.project and (not self.home or self.home.get("feedbackProject")):
            return ""
        return tr("送り先のプロジェクトなし（管理者に連絡: 設定ファイルの tickets.feedbackProject）")

    def option(self, option_id: str) -> dict:
        return self._options.get(option_id) or {}

    def person(self, user: str) -> str:
        """A person as others know them (the recorder's name of 利用者, else the user name)."""
        return self._people.get((user or "").casefold()) or user or ""

    def _render(self) -> None:
        bold = QFont(self.table.font())
        bold.setBold(True)
        self.table.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            state = self.option(row.get("state") or "")
            values = (row.get("no") or "", row.get("title") or "", state.get("name") or "", time_display.text(row.get("activityAt"), "%m/%d %H:%M"))
            for c, text in enumerate(values):
                item = QTableWidgetItem(text)
                if c == 0:
                    item.setData(Qt.ItemDataRole.UserRole, row["id"])
                elif c == 1:
                    # (Marked when it is above the others: 【極秘】.)
                    level = classification.current().named(row.get("level")) if raised("", row.get("level") or "") else None
                    item.setText(f"{level.mark}{text}" if level is not None else text)
                    item.setToolTip(plain_tip(f"{text}\n{tr('機密区分')}: {level.name}" if level is not None else text))
                elif c == 2:
                    item.setData(STATE_COLOUR, state.get("color") or "gray")
                if row.get("unread"):
                    item.setFont(bold)
                self.table.setItem(r, c, item)
        for c in (0, 2, 3):
            self.table.resizeColumnToContents(c)
        shown = max(LEAST_ROWS, min(MOST_ROWS, len(self.rows)))
        height = self.table.horizontalHeader().sizeHint().height() + shown * self.table.verticalHeader().defaultSectionSize() + 4
        self.table.setFixedHeight(height)
        unread = sum(1 for row in self.rows if row.get("unread"))
        if self._rows_at == float("-inf"):
            said = ""
        elif self.rows:
            said = tr("{n} 件").format(n=len(self.rows)) + (tr("・未読 {n} 件").format(n=unread) if unread else "")
        else:
            said = self._nowhere() or tr("報告なし。送信した報告の状態と返信をここに表示")
        self.status.setText(said)
        self._hold()

    def zone_changed(self) -> None:
        super().zone_changed()
        self._render()

    def _open_row(self, r: int) -> None:
        item = self.table.item(r, 0)
        if item is not None:
            self.open_ticket(item.data(Qt.ItemDataRole.UserRole))

    # ---- one report ----------------------------------------------------------------------------------------------

    def show_list(self) -> None:
        self.shown_id = ""
        self.view.hide()
        self.front.show()
        self._hold()

    def open_ticket(self, ticket: str) -> None:
        """A ticket shown in the form's place (its id), and read by the person then."""
        self.shown_id = ticket
        self.view.wait_for(next((r for r in self.rows if r["id"] == ticket), None))
        self.front.hide()
        self.view.show()
        self.scroll.verticalScrollBar().setValue(0)
        self._read_shown(ticket)

    def _read_shown(self, ticket: str) -> None:
        want_home = not self.home
        told = self.unread_of(ticket)

        def work(desk, _task):
            whole = desk.ticket({"id": ticket})
            desk.read({"ticket": whole["ticket"]["id"], "told": told})
            return desk.home({}) if want_home else None, whole

        def done(answer) -> None:
            home, whole = answer
            if home is not None:
                self._take_home(home)
            for row in self.rows:
                if row["id"] == whole["ticket"]["id"] and row.get("unread"):
                    row["unread"] = False
                    self._render()
            if self.shown_id == ticket:
                self.shown_id = whole["ticket"]["id"]
                self.view.show_whole(whole, self.person, self.option, bool(self.home.get("attachments", True)))
                self._hold()
            self.read_one(whole["ticket"]["id"])

        def failed(message: str) -> None:
            if self.shown_id == ticket:
                self.view.facts.setText("")
                self.view.say(tr("チケットの読み込みに失敗: {m}").format(m=message))

        self._run(tr("チケットの読み込み"), work, done, failed)

    def _open_file(self, ticket: str, file: dict) -> None:
        self.view.say(tr("{n} を読み込み中…").format(n=file["name"]))

        level = (self.view.whole or {}).get("ticket", {}).get("level") or ""

        def done(answer) -> None:
            import base64

            self.view.say("")
            show_file(self.view, answer.get("name") or file["name"], answer.get("type") or file.get("type") or "", base64.b64decode(answer["data"]), level)

        self._run(tr("添付ファイルの読み込み"), lambda desk, _t: desk.file({"ticket": ticket, "id": file["id"]}), done,
                  lambda m: self.view.say(tr("添付ファイルの読み込みに失敗: {m}").format(m=m)))

    def _answer(self, ticket: str, answer_id: str, text: str, files: tuple) -> None:
        self.view.set_busy(True)
        self.view.say("")
        sent = self._sent_files.setdefault(answer_id, [])

        def work(desk, _task):
            for f in files[len(sent):]:
                sent.append(desk.attach(_file_of(ticket, f))["file"]["id"])
            return desk.comment({"newId": answer_id, "ticket": ticket, "body": text or tr("ファイルを追加"), "files": list(sent)})

        def done(answer) -> None:
            self._sent_files.pop(answer_id, None)
            self.view.set_busy(False)
            self.view.answer_sent()
            self.view.say(answer.get("note") or "")
            self._rows_at = float("-inf")
            self.refresh()
            if self.shown_id == ticket:
                self._read_shown(ticket)

        def failed(message: str) -> None:
            self.view.set_busy(False)
            self.view.say(tr("返信に失敗: {m}").format(m=message))

        self._run(tr("チケットへの返信"), work, done, failed, writes=True)

    # ---- the form ------------------------------------------------------------------------------------------------

    def report_error(self, error: ErrorReport, picture: Optional[tuple] = None) -> None:
        """「報告…」 of an error: the form with its words, the picture of the screen as it was then."""
        self.show_list()
        self.form.start_error(error, picture)
        self.scroll.verticalScrollBar().setValue(0)

    def _seek(self) -> None:
        """The tickets alike (the same error, or the title's words), shown in the form."""
        question, project = self.form.question(), self.project
        if not project:
            return

        def done(answer) -> None:
            if self.form.question() == question:
                self.form.show_alike(answer["rows"], lambda row: self.option(row.get("state") or "").get("name") or "", edit_stamp.user_name())

        # (Not found out: the report is written all the same.)
        self._run(tr("同じ内容のチケットの確認"), lambda desk, _t: desk.similar({"project": project, **question}), done, lambda _m: None)

    def _same(self, ticket: str) -> None:
        self.form.set_busy(True)

        def done(answer) -> None:
            self.form.set_busy(False)
            row = next((r for r in answer["rows"] if r["id"] == ticket), {})
            self.form.reset()
            self.form.say(tr("{no} に「自分も同じ」を追加（計 {n} 人）。返信と状態の変化は通知に表示").format(no=row.get("no") or "", n=answer["count"]))
            self.rows = _newest_first(answer["rows"])
            self._rows_at = time.monotonic()
            self._render()

        def failed(message: str) -> None:
            self.form.set_busy(False)
            self.form.say(tr("「自分も同じ」の送信に失敗: {m}").format(m=message))

        project = self.project
        self._run(tr("自分も同じ"), lambda desk, _t: {**desk.same({"ticket": ticket}), "rows": desk.mine({"project": project})["rows"]}, done, failed,
                  writes=True)

    def _send(self, draft: Draft) -> None:
        project, nowhere = self.project, self._nowhere()
        if nowhere:
            self.form.say(nowhere)
            return
        self.form.set_busy(True)
        self.form.say("")

        def work(desk, _task):
            made = desk.save({"newId": draft.id, "project": project, "set": draft.set})
            return made, *_attach_all(desk, made["ticket"]["id"], draft.files)

        def done(answer) -> None:
            made, left, why = answer
            ticket = made["ticket"]
            self.form.set_busy(False)
            self.form.reset()
            self._told(ticket["id"], ticket.get("no") or "", left, why, made.get("note") or "")
            self._rows_at = float("-inf")
            self.refresh()

        def failed(message: str) -> None:
            self.form.set_busy(False)
            self.form.say(tr("送信に失敗: {m}。入力した内容は残るため、再度「送信」が可能").format(m=message))

        self._run(tr("不具合・要望の送信"), work, done, failed, writes=True)

    def _told(self, ticket: str, no: str, left: tuple, why: str, note: str = "") -> None:
        self._left = (ticket, no, left) if left else None
        self.resend_button.setVisible(bool(left))
        said = (tr("{no} を送信。添付 {n} 件の送信に失敗: {w}").format(no=no, n=len(left), w=why) if left
                else tr("{no} を送信。返信と状態の変化は「自分の報告」と「通知」に表示").format(no=no))
        self.form.say(_with_note(said, {"note": note}))

    def _resend(self) -> None:
        if self._left is None:
            return
        ticket, no, files = self._left
        self.resend_button.setEnabled(False)

        def over(left: tuple, why: str) -> None:
            self.resend_button.setEnabled(True)
            self._told(ticket, no, left, why)

        self._run(tr("添付の再送"), lambda desk, _t: _attach_all(desk, ticket, files), lambda answer: over(*answer), lambda m: over(files, m),
                  writes=True)

    def close_down(self) -> None:
        self._closed = True
        self.timer.stop()
        classification.hold("チケット", ())
        for task in list(self._tasks):
            try:
                task.cancel()
            except RuntimeError:
                pass
        self._tasks.clear()


def _newest_first(rows) -> list[dict[str, Any]]:
    """The reports by what happened last to them: one answered comes to the top."""
    return sorted(rows, key=lambda r: -(r.get("activityAt") or 0))


def _file_of(ticket: str, f) -> dict[str, Any]:
    return {"ticket": ticket, "name": f.name, "bytes": f.data, "level": f.level}


def _with_note(text: str, answer: dict[str, Any]) -> str:
    """What was done, with what the desk has to say of it (the ticket written, its record not: `note`)."""
    return "。".join(t for t in (text, answer.get("note") or "") if t)


def _attach_all(desk, ticket: str, files: tuple) -> tuple[tuple, str]:
    """The files sent one by one: (those that were not, why the first was not). The ticket is there already: not a failure."""
    from ...qgis_io.tasks import error_text

    left, why = [], ""
    for f in files:
        try:
            desk.attach(_file_of(ticket, f))
        except Exception as error:  # noqa: BLE001 (told, and sent again with 「添付を再送」)
            left.append(f)
            why = why or error_text(error)
    return tuple(left), why
