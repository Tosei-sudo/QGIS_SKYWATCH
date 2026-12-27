"""
「不具合・要望の連絡」's form: 種類・題名・内容・影響, and what goes with them. The versions, the last operations, the image open
and the picture of the screen are gathered as the report is begun, so that what 「中身を表示」 shows is what is sent; each
is left out by its check box. A report begun from an error (「報告…」) has the error's words and code, and the picture
taken as the button was pressed; one begun here takes the picture only when it is ticked.

The form sends nothing itself: the dock (dock.py) does, told by its signals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ...core import classification
from ...core.feedback import ErrorReport, context_of, new_ticket_id
from ...core.tickets.api import TICKET, over_level, raised
from ...qgis_io.closing import delete_later
from ..docks import plain_label, plain_tip
from ..emphasis import STRONG, emphasize
from ..flow_layout import FlowLayout
from ..level_fields import LevelFields
from .files_box import Attached, FilesBox, PasteText, TextDialog, show_file
from .look import IMPACTS, Chips, link_button, set_ground, tr

#: The longest title (TITLE) and text (BODY) of a ticket.
TITLE_MOST, BODY_MOST = 200, 18_000
#: From this many letters of a title the tickets of the same words are looked for.
TITLE_SOUGHT = 4
#: The tickets alike shown at most.
ALIKE = 3


@dataclass(frozen=True)
class Gathered:
    """What QGIS gave as the report was begun (qgis_io/tickets_io.py)."""
    versions: dict = field(default_factory=dict)
    operations: tuple = ()
    image: Optional[tuple] = None


@dataclass(frozen=True)
class Draft:
    """A report to send: the ticket's id made here (sent again: not a second ticket), its attributes, its files."""
    id: str
    set: dict[str, Any]
    files: tuple = ()


class InfoRow(QWidget):
    """A check box of 付ける情報, 「中身を表示」 after it."""

    def __init__(self, text: str, show: Callable[[], Any], parent: Optional[QWidget] = None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.box = QCheckBox(text)
        self.box.setChecked(True)
        self.look = link_button(tr("中身を表示"))
        self.look.clicked.connect(lambda _on=False: show())
        row.addWidget(self.box)
        row.addWidget(self.look)
        row.addStretch(1)

    def on(self) -> bool:
        return not self.isHidden() and self.box.isChecked()


class ReportForm(QWidget):
    #: 「送信」 with a title: the Draft.
    sent = pyqtSignal(object)
    #: The title (or the error) changed: tickets alike are looked for.
    sought = pyqtSignal()
    #: 「自分も同じ」 and 「開く」 of a ticket alike: its id.
    same = pyqtSignal(str)
    opened = pyqtSignal(str)

    def __init__(self, gather: Callable[[], Gathered], picture: Callable[[], Optional[tuple]], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._gather = gather
        self._take_picture = picture
        self.error: Optional[ErrorReport] = None
        self.gathered: Optional[Gathered] = None
        self.picture: Optional[Attached] = None
        self.busy = False
        #: The project it goes to (Home), and whether its tickets have a 機密区分 of their own.
        self.project: dict[str, Any] = {}
        self._levels = False
        #: The 機密区分 chosen by hand ("": none); what goes with it may raise it.
        self._level = ""
        #: The id of the ticket being written: kept while sending it again, new after it is sent.
        self._id = ""
        self._sought = ""

        # (What takes the whole width is not in the form's rows: QFormLayout gives a wrapped one there too little height.)
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        rows = QFormLayout()
        self.rows = rows
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.error_label = plain_label(QLabel())
        self.error_label.setWordWrap(True)
        self.error_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        set_ground(self.error_label, "error")
        self.error_label.hide()
        whole.addWidget(self.error_label)
        whole.addLayout(rows)
        self.kinds = Chips()
        rows.addRow(tr("種類"), self.kinds)
        self.title = QLineEdit()
        self.title.setMaxLength(TITLE_MOST)
        self.title.setPlaceholderText(tr("例: 観測記録の一覧で並べ替えが戻る"))
        rows.addRow(tr("題名"), self.title)
        self.body = PasteText()
        self.body.setPlaceholderText(tr("何をしたら、どうなったか。要望は、何のために要るか。切り取った画面は貼り付け可能"))
        self.body.setFixedHeight(self.body.fontMetrics().lineSpacing() * 5 + 14)
        rows.addRow(tr("内容"), self.body)
        self.impact = Chips(optional=True)
        self.impact.set_choices([(v, tr(t)) for v, t in IMPACTS])
        rows.addRow(tr("影響"), self.impact)
        self.level = LevelFields(self, tr("このチケットの区分。表の区分と、付けるキャプチャ・ファイルの区分より下は選択不可"))
        self.level.changed.connect(self._level_chosen)
        rows.addRow(tr("機密区分"), self.level.select)
        rows.addRow(tr("情報の種類"), self.level.checks)

        info = QWidget()
        v = QVBoxLayout(info)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        self.versions_row = InfoRow(tr("バージョン"), self._show_versions)
        self.versions_row.box.setToolTip(tr("MIKAGE・QGIS・Windows のバージョン（エラーの報告では、エラーコードと内容も）"))
        self.operations_row = InfoRow(tr("直前の操作 {n} 件（監査ログ）").format(n=0), self._show_operations)
        self.image_row = InfoRow(tr("開いている画像の ID"), self._show_image)
        self.picture_row = InfoRow(tr("画面のキャプチャ"), self._show_picture)
        self.picture_row.box.setChecked(False)
        self.picture_row.box.toggled.connect(self._picture_wanted)
        self.picture_row.look.setEnabled(False)
        self.again = link_button(tr("再撮影"))
        self.again.setToolTip(tr("今の QGIS の画面で取り直す"))
        self.again.clicked.connect(lambda _on=False: self._new_picture())
        self.again.hide()
        self.picture_row.layout().insertWidget(2, self.again)
        for row in (self.versions_row, self.operations_row, self.image_row, self.picture_row):
            v.addWidget(row)
        self.files = FilesBox()
        self.body.files.connect(self.files.take)
        self.files.refused.connect(self.say)
        self.files.over = self._over
        self.files.changed.connect(self._draw_level)
        rows.addRow(tr("付ける情報"), info)
        rows.addRow(tr("添付"), self.files)

        self.alike = QFrame()
        self.alike_rows = QVBoxLayout(self.alike)
        self.alike_rows.setContentsMargins(12, 10, 12, 10)
        set_ground(self.alike, "alike")
        self.alike.hide()
        whole.addWidget(self.alike)

        buttons = FlowLayout()
        self.send_button = emphasize(QPushButton(tr("送信")), STRONG)
        self.send_button.setToolTip(tr("チケットにして送信（Ctrl+Enter でも）。返事と状態は下の「自分の報告」と「通知」に出る"))
        self.send_button.clicked.connect(lambda _on=False: self.send())
        self.clear_button = QPushButton(tr("消去"))
        self.clear_button.setToolTip(tr("書きかけの内容を消す"))
        self.clear_button.clicked.connect(lambda _on=False: self.reset())
        buttons.addWidget(self.send_button)
        buttons.addWidget(self.clear_button)
        whole.addLayout(buttons)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.status.hide()
        whole.addWidget(self.status)

        for watched in (self.title, self.body):
            watched.textChanged.connect(self._begun)
        self.title.editingFinished.connect(self._title_done)
        self._draw_info()
        self._draw_level()

    # ---- what goes with it ---------------------------------------------------------------------------------

    def blank(self) -> bool:
        return self.error is None and not self.title.text().strip() and not self.body.toPlainText().strip() and not self.files.items

    def refresh_info(self) -> None:
        """What goes with a report gathered (again while nothing is written yet)."""
        if self.gathered is None or self.blank():
            self.gathered = self._gather()
            self._draw_info()

    def _begun(self, *_args) -> None:
        if self.gathered is None:
            self.refresh_info()

    def _draw_info(self) -> None:
        g = self.gathered or Gathered()
        self.versions_row.box.setText(tr("エラーの内容とバージョン") if self.error else tr("バージョン"))
        self.operations_row.setVisible(bool(g.operations))
        self.operations_row.box.setText(tr("直前の操作 {n} 件（監査ログ）").format(n=len(g.operations)))
        self.image_row.setVisible(g.image is not None)
        self.image_row.setToolTip(plain_tip(g.image[1]) if g.image else "")

    def _picture_wanted(self, on: bool) -> None:
        if on and self.picture is None:
            self._new_picture()
        self._draw_picture()

    def _new_picture(self) -> None:
        self.set_picture(self._take_picture())

    def set_picture(self, taken: Optional[tuple]) -> None:
        self.picture = Attached(*taken) if taken else None
        self._drop_picture_over()
        if self.picture is None:
            self.picture_row.box.setChecked(False)
        self._draw_picture()

    def _drop_picture_over(self) -> None:
        """The screen's picture taken off again when its 機密区分 is above the project's; why is told."""
        why = self._over(self.picture) if self.picture is not None else ""
        if why:
            self.picture = None
            self.say(why)

    def _draw_picture(self) -> None:
        on = self.picture is not None and self.picture_row.box.isChecked()
        self.picture_row.look.setEnabled(on)
        self.again.setVisible(on)
        self._draw_level()

    # ---- 機密区分 ------------------------------------------------------------------------------------------

    def _over(self, item: Attached) -> str:
        """Why a file may not go with it: its 機密区分 above what the project takes."""
        why = over_level(self.project, item.marked()) if self._levels else ""
        return tr("「{n}」は「{v}」のため添付不可。{w}").format(n=item.name, v=classification.own(TICKET, item.marked()), w=why) if why else ""

    def _floor(self) -> str:
        """The 機密区分 it has without anyone's choosing: the table's, raised by what goes with it."""
        return classification.kept(TICKET, "", *(f.marked() for f in self._going()))

    def _level_chosen(self) -> None:
        self._level = self.level.value()

    def _draw_level(self) -> None:
        """The levels to choose from, as what goes with it leaves them; nothing without `classification` or the column."""
        shown = self._levels and bool(classification.current())
        if shown:
            self.level.fill(self._floor(), self._level, most=self.project.get("maxLevel") or "")
        for part, on in ((self.level.select, shown), (self.level.checks, shown and bool(self.level.boxes))):
            part.setVisible(on)
            self.rows.labelForField(part).setVisible(on)

    def _going(self) -> list[Attached]:
        """The files that go with it, the screen's picture first."""
        files = list(self.files.items) if not self.files.isHidden() else []
        return [self.picture, *files] if self.picture is not None and self.picture_row.on() else files

    def context(self) -> dict[str, Any]:
        """What is sent beside the words (`core/feedback.context_of`), the unticked left out."""
        g = self.gathered or Gathered()
        versions = g.versions if self.versions_row.on() else {}
        return context_of(**versions, error=self.error if self.versions_row.on() else None,
                          image=g.image if self.image_row.on() else None, log=g.operations if self.operations_row.on() else ())

    def _show_versions(self) -> None:
        v = (self.gathered or Gathered()).versions
        lines = [f"MIKAGE {v.get('version', '')}", f"QGIS {v.get('qgis', '')}", v.get("system", "")]
        if self.error is not None:
            lines += ["", self.error.shown, *([self.error.detail] if self.error.detail else [])]
        TextDialog(self.versions_row.box.text(), "\n".join(lines), self.window()).open()

    def _show_operations(self) -> None:
        TextDialog(self.operations_row.box.text(), "\n".join((self.gathered or Gathered()).operations), self.window()).open()

    def _show_image(self) -> None:
        image = (self.gathered or Gathered()).image or ("", "")
        TextDialog(tr("開いている画像の ID"), "\n".join(dict.fromkeys(image)), self.window()).open()

    def _show_picture(self) -> None:
        if self.picture is not None:
            show_file(self, self.picture.name, self.picture.type, self.picture.data, self.picture.level)

    # ---- the project's choices -------------------------------------------------------------------------------

    def set_home(self, home: dict[str, Any]) -> None:
        """The project's kinds (in its order), the largest file, and the highest 機密区分 it takes; no 影響 when the project hides it."""
        project = home.get("feedbackProject") or ""
        self.project = next((p for p in home.get("projects") or () if p.get("id") == project), {})
        self._levels = bool(home.get("levels"))
        kinds = [o for o in home.get("options") or () if o.get("project") == project and o.get("type") == "KIND" and o.get("active", True)]
        kinds.sort(key=lambda o: o.get("order") or 0)
        self.kinds.set_choices([(o["id"], o["name"]) for o in kinds])
        shown = bool(kinds)
        self.kinds.setVisible(shown)
        self.rows.labelForField(self.kinds).setVisible(shown)
        if not self.kinds.value():
            self._choose_kind()
        self.files.set_most(int(home.get("fileMax") or 0))
        attachments = bool(home.get("attachments", True))
        self.files.setVisible(attachments)
        self.rows.labelForField(self.files).setVisible(attachments)
        self.picture_row.setVisible(attachments)
        # (Taken before the project was known.)
        self._drop_picture_over()
        if self.picture is None:
            self.picture_row.box.setChecked(False)
        for item in [f for f in self.files.items if self._over(f)]:
            self.say(self._over(item))
            self.files.remove(item)
        self._draw_picture()

    def _choose_kind(self) -> None:
        """不具合 for an error; else the project's first kind."""
        kinds = {v: b.text() for v, b in self.kinds.buttons.items()}
        bug = next((v for v, name in kinds.items() if "不具合" in name), "") if self.error is not None else ""
        self.kinds.set_value(bug or next(iter(kinds), ""))

    # ---- begun, sent, over -----------------------------------------------------------------------------------

    def start_error(self, error: ErrorReport, picture: Optional[tuple]) -> None:
        """「報告…」 of an error: its words in the form; what the person was writing stays below them."""
        self.error = error
        self._id = ""
        self.gathered = self._gather()
        self.error_label.setText(f"{error.where}: {error.shown}" if error.where and not error.text.startswith(error.where) else error.shown)
        self.error_label.show()
        self.title.setText(error.title)
        self.title.setCursorPosition(0)
        self._choose_kind()
        self.say("")
        self.set_picture(picture)
        self.picture_row.box.setChecked(self.picture is not None)
        self._draw_info()
        self.show_alike([])
        self._sought = self.title.text()
        self.body.setFocus()
        self.sought.emit()

    def _title_done(self) -> None:
        title = self.title.text().strip()
        if len(title) < TITLE_SOUGHT or title == self._sought:
            return
        self._sought = title
        self.sought.emit()

    def question(self) -> dict[str, str]:
        """What the tickets alike are looked for by (`similar`)."""
        return {"code": self.error.code if self.error else "", "key": self.error.key if self.error else "", "title": self.title.text().strip()}

    def show_alike(self, rows: Sequence[dict], names: Optional[Callable[[dict], str]] = None, me: str = "") -> None:
        """The tickets alike found: 「自分も同じ」 (not on one's own) and 「開く」 on each."""
        while self.alike_rows.count():
            item = self.alike_rows.takeAt(0).widget()
            if item is not None:
                item.hide()
                item.setParent(None)
                delete_later(item)
        rows = list(rows)[:ALIKE]
        self.alike.setVisible(bool(rows))
        if not rows:
            return
        head = QLabel(tr("同じエラーのチケットあり") if self.error is not None else tr("似た題名のチケットあり"))
        font = head.font()
        font.setBold(True)
        head.setFont(font)
        self.alike_rows.addWidget(head)
        for row in rows:
            line = QWidget()
            v = QVBoxLayout(line)
            v.setContentsMargins(0, 2, 0, 2)
            text = plain_label(QLabel(tr("{no} {t}（{s}）").format(no=row.get("no") or "", t=row.get("title") or "", s=names(row) if names else "")))
            text.setWordWrap(True)
            v.addWidget(text)
            buttons = QHBoxLayout()
            if (row.get("reporter") or "").casefold() == me.casefold() and me:
                buttons.addWidget(QLabel(tr("自分の報告")))
            else:
                same = QPushButton(tr("自分も同じ"))
                same.setToolTip(tr("新しいチケットを作らず、このチケットに 1 人加える。返事と状態の変化は自分にも届く"))
                same.clicked.connect(lambda _on=False, i=row["id"]: self.same.emit(i))
                buttons.addWidget(same)
            open_ = QPushButton(tr("開く"))
            open_.clicked.connect(lambda _on=False, i=row["id"]: self.opened.emit(i))
            buttons.addWidget(open_)
            buttons.addStretch(1)
            v.addLayout(buttons)
            self.alike_rows.addWidget(line)

    def draft(self) -> Draft:
        if not self._id:
            self._id = new_ticket_id()
        context = self.context()
        given: dict[str, Any] = {"title": self.title.text().strip(), "body": self.body.toPlainText().strip()[:BODY_MOST], "kind": self.kinds.value(),
                                 "impact": self.impact.value(), "context": context or None, "foundVersion": context.get("version", "")}
        if self.error is not None:
            given.update(errorCode=self.error.code, errorKey=self.error.key)
        if self._levels:  # ("": the table's)
            given["level"] = raised("", self.level.value())
        return Draft(self._id, {k: v for k, v in given.items() if v not in ("", None)}, tuple(self._going()))

    def send(self) -> bool:
        if self.busy:
            return False
        if not self.title.text().strip():
            self.say(tr("題名を入力"))
            self.title.setFocus()
            return False
        if self.gathered is None:
            self.refresh_info()
        self.sent.emit(self.draft())
        return True

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.send()
            return
        super().keyPressEvent(event)

    def set_busy(self, on: bool) -> None:
        self.busy = on
        self.send_button.setEnabled(not on)
        self.send_button.setText(tr("送信中…") if on else tr("送信"))
        for part in (self.kinds, self.title, self.body, self.impact, self.files, self.clear_button, self.alike, self.level.select, self.level.checks):
            part.setEnabled(not on)

    def say(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def reset(self) -> None:
        """Nothing written (sent, or 「消去」)."""
        self.error = None
        self._id = self._sought = ""
        self.error_label.hide()
        self.title.clear()
        self.body.clear()
        self.impact.set_value("")
        self._level = ""
        self.files.clear()
        self.picture = None
        self.picture_row.box.setChecked(False)
        for row in (self.versions_row, self.operations_row, self.image_row):
            row.box.setChecked(True)
        self.show_alike([])
        self.gathered = self._gather()
        self._choose_kind()
        self._draw_info()
        self._draw_picture()
        self.say("")


__all__ = ["ALIKE", "Draft", "Gathered", "ReportForm"]
