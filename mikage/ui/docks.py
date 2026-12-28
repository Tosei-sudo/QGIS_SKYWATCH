"""
The plugin's docks. The settings file is chosen only from the plugin's menu
(「設定…」); the docks don't repeat it (tsudo, 2026-11-07). Problems found when
it is read go to QGIS's message bar instead (plugin.py).

Every dock's body sits in a scroll area (tsudo, 2026-11-07): without it a dock
can't be smaller than everything in it, and QGIS's window then grows past the
screen when several docks are stacked on one side (all docks open: about
1250 × 1055 at least), so the lower docks and the window's bottom are out of
reach. In the scroll area a dock gets as small as the user drags it and its
body scrolls; at its full size nothing changes.
"""
from __future__ import annotations

import html
import re
import weakref
from typing import Callable, Optional, Sequence

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QTimer, Qt
from qgis.PyQt.QtGui import QGuiApplication
from qgis.PyQt.QtWidgets import QAbstractItemView, QDialogButtonBox, QDockWidget, QFrame, QLabel, QMessageBox, QScrollArea, QVBoxLayout, QWidget

from ..core import audit, classification, errors, roles, time_display
from ..core.classification import Marking
from ..qgis_io.context import PluginContext
from . import error_help, theme
from .date_keys import DateKeys, guard_dates
from .wheel_guard import WheelGuard, guard_wheel

#: A row saved from here and not answered yet (送信中: a slow server, tsudo 2026-11-28), in every dock's list.
SENDING_ROW = "#e0f2fe"


def settle_layouts(depth: int = 24) -> None:
    """
    The layouts waiting to be done, done now: sizes and places are then those
    the screen will show, not those of before a widget was shown, hidden or
    filled. Each layout done asks the one of the widget above it, which Qt
    does in its next turn only (a row of buttons in a dock's form: a dozen
    widgets up to the dock's scroll area), so up to `depth` turns.
    """
    for _ in range(depth):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)


#: The plugin's messages left on QGIS's message bar until closed (their buttons call into the plugin): taken off as it
#: stops (else 「元に戻す」 and the like ran the stopped plugin's code after a reload; sequence audit 2026-12-16).
_bar_messages: list = []


def push_message(bar, item, level, duration: int = 0) -> None:
    """`item` (bar.createMessage's) pushed on `bar`, and taken off by `take_off_messages` if it is still there then."""
    from qgis.PyQt import sip

    bar.pushWidget(item, level, duration)
    _bar_messages[:] = [(b, i) for b, i in _bar_messages if not sip.isdeleted(i)] + [(bar, item)]


def take_off(bar, item) -> None:
    """A message taken off the bar, if it is still there (not closed, nor gone with its time)."""
    from qgis.PyQt import sip

    try:
        if not sip.isdeleted(bar) and not sip.isdeleted(item) and any(i is item for i in bar.items()):
            bar.popWidget(item)
    except RuntimeError:
        pass


def take_off_messages() -> None:
    """The plugin stopping: its messages still on the bar taken off."""
    pushed, _bar_messages[:] = list(_bar_messages), []
    for bar, item in pushed:
        take_off(bar, item)


def plain_tip(text: str) -> str:
    """
    Other people's text (a name, a note, a URL) for a tooltip, a message box
    or the message bar, which Qt reads as HTML when it looks like it: shown as
    it is, never as a link or markup.
    """
    if not any(c in text for c in "<>&"):
        return text
    return "<p style='white-space:pre-wrap'>" + html.escape(text).replace("\n", "<br>") + "</p>"


#: The most characters of a name people gave shown as an entry of a menu.
MENU_NAME_MAX = 40


def menu_text(name: str) -> str:
    """
    A name people gave (a layout, a view, a map of columns) as an entry of a menu: its & shown (Qt takes one for the
    letter to press, and leaves it out), and a long one cut (a name of 300 letters made a menu wider than the screen).
    """
    name = " ".join(name.split())
    return (name if len(name) <= MENU_NAME_MAX else name[:MENU_NAME_MAX - 1] + "…").replace("&", "&&")


def plain_label(label: QLabel) -> QLabel:
    """
    A label that shows its text as it is, never as HTML (Qt reads a label's
    text as HTML when it looks like it): for labels that show other people's
    text (names, notes) or a server's message. Security re-check 2026-11-09:
    markup there could load an image from a share (\\\\host\\…), which makes
    Windows sign in to that host.

    A line whose text has an エラーコード (「［E101］」) opens the help at it on a
    click (ui/error_help.py): no link in the text, which stays plain.
    """
    label.setTextFormat(Qt.TextFormat.PlainText)
    return error_help.watch(label)


def breakable(path: str) -> str:
    """A path for a label that wraps its lines: it may break after its separators (whole, a long one would widen the dock)."""
    return re.sub(r"([\\/_])", "\\1\u200b", path)


def save_text(path: str, text: str, encoding: str = "utf-8", newline: Optional[str] = None, what: str = "file",
              count: Optional[int] = None, level: Optional[Marking] = None) -> Optional[str]:
    """
    Writes a file the user chose to save: None when it worked, else why not
    (the CSV still open in Excel, a folder that can't be written), to be told
    in the dock instead of a Python error. Recorded in the audit log as
    `what` (an export, with how many rows when `count`, and its 機密区分 when
    `level`: its mark is in the name the dialog offered, classification.file_name).
    """
    try:
        with open(path, "w", encoding=encoding, newline=newline) as f:
            f.write(text)
    except OSError as error:
        reason, said = errors.describe(error)
        audit.error("file-save", path, reason, detail={"what": what, "said": said})
        return reason
    audit.record("export", what, path, count=count, detail=classification.detail(level), file=path)
    return None


def ask_no(parent, title: str, text: str, yes: str = "") -> bool:
    """
    Asks before something that can't be undone; Enter (and Esc) answer いいえ,
    so a key pressed by habit never deletes anything. True for はい.

    With `yes` (an action such as 「削除」, tsudo 2026-11-23): the text says what
    will happen (言い切り, no question) and the buttons are that action and 「取消」
    instead of はい・いいえ; Enter and Esc still answer 取消.
    """
    if not yes:
        ok, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        return QMessageBox.question(parent, title, plain_tip(text), ok | no, no) == ok
    box = QMessageBox(QMessageBox.Icon.Question, title, plain_tip(text), parent=parent)
    go = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(CANCEL, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is go


def ask_which(parent, title: str, text: str, choices: Sequence[tuple[str, str]], back: str = "") -> str:
    """
    Asks which of a few things is meant: `choices` (answer, its button's text), and a button that gives up (`back`, else
    取消; Enter and Esc press it). The answer, '' for none.
    """
    box = QMessageBox(QMessageBox.Icon.Question, title, plain_tip(text), parent=parent)
    buttons = [(box.addButton(label, QMessageBox.ButtonRole.AcceptRole), answer) for answer, label in choices]
    cancel = box.addButton(back or CANCEL, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return next((answer for button, answer in buttons if box.clickedButton() is button), "")


#: The word on every button that gives up (tsudo 2026-11-23 with `ask_no`; 2026-11-28 the standard ones too, not Qt's 「キャンセル」).
CANCEL = "取消"


def name_cancel(buttons: QDialogButtonBox) -> QDialogButtonBox:
    """A button box's standard Cancel button named 「取消」 (CANCEL) like the plugin's own; the box, for chaining."""
    cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
    if cancel is not None:
        cancel.setText(CANCEL)
    return buttons


class PluginDock(QDockWidget):
    """A dock with a body. `open_settings` is kept for the docks that link to the settings dialog."""

    def __init__(self, object_name: str, title: str, context: PluginContext, open_settings: Callable[[], None], parent: QWidget | None = None):
        super().__init__(title, parent)
        self.setObjectName(object_name)
        theme.apply_dock(self)
        self.context = context
        self.open_settings = open_settings
        self.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        body = QWidget()
        theme.apply(body, body=True, area=theme.area_of(object_name))
        self.body = QVBoxLayout(body)
        scroll = QScrollArea()
        scroll.setObjectName(object_name + "Scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        self.setWidget(scroll)
        self.scroll = scroll
        #: The wheel over the dock's tabs scrolls the dock, never turns the tab (ui/wheel_guard.py; set on each show).
        self.tab_guard: Optional[WheelGuard] = None
        self.date_keys: Optional[DateKeys] = None
        self.topLevelChanged.connect(lambda _: QTimer.singleShot(0, self.keep_on_screen))
        _DOCKS.add(self)

    #: Whether the person's roles (担当, core/roles.py) use a feature: the plugin sets it (`set_allows`).
    allows: Callable[[str], bool] = staticmethod(lambda _feature: True)

    def set_allows(self, allows: Callable[[str], bool]) -> None:
        self.allows = allows
        self.roles_changed()

    def roles_changed(self) -> None:
        """The roles in use changed: a dock shows only the buttons of the features they use (each dock its own)."""

    def denied(self, feature: str) -> bool:
        """
        True when the roles in use do not have `feature` (its buttons are not
        shown, but a double click or a script may still ask): why, in the dock's status.
        """
        if self.allows(feature):
            return False
        status = getattr(self, "status", None)
        if isinstance(status, QLabel):
            status.setText(roles.refusal(feature))
        return True

    def zone_changed(self) -> None:
        """
        時刻の表示 (日本時間・UTC, core/time_display.py) changed: the times shown drawn again in it. Here the lists
        drawn from their models (their text asked again as they paint); the docks that fill their lists once
        (each its `render` or `refresh`, from what they read: no server asked) do that again too. The time
        boxes follow by themselves (ui/time_edit.py).
        """
        for view in self.findChildren(QAbstractItemView):
            view.viewport().update()

    def reveal(self, widget: QWidget) -> None:
        """Scrolls the dock so that a part just shown (as a form under a list) is in view, once it is laid out (scroll_to)."""
        def show() -> None:
            try:
                if widget.isVisible():
                    self.scroll_to(widget)
            except RuntimeError:  # closed meanwhile
                pass

        QTimer.singleShot(0, show)

    def scroll_to(self, widget: QWidget) -> None:
        """
        Scrolls the dock so that `widget` is in view: all of it when it fits,
        else its top and left (Qt's own would show its middle). Its size is
        the one laid out at last (filled after it was shown, as the record
        form's candidates: tsudo 2026-12-02 「ちょっと見切れている気がする」).
        """
        settle_layouts()
        scroll = self.scroll
        at = widget.mapTo(scroll.widget(), widget.rect().topLeft())
        view = scroll.viewport().size()
        bars = ((scroll.verticalScrollBar(), at.y(), widget.height(), view.height()),
                (scroll.horizontalScrollBar(), at.x(), widget.width(), view.width()))
        for bar, start, size, room in bars:
            if size > room:
                bar.setValue(start)
            elif start < bar.value():
                bar.setValue(start)
            elif start + size > bar.value() + room:
                bar.setValue(start + size - room)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        # Those the dock made since it was last shown included: tabs never take the wheel (tsudo 2026-12-05, ホイールで
        # よくわからない画面に飛ぶ), choices and numbers only once clicked (2026-12-28), and a date typed whole is kept.
        self.tab_guard = guard_wheel(self, self.tab_guard)
        self.date_keys = guard_dates(self, self.date_keys)
        QTimer.singleShot(0, self.keep_on_screen)

    def keep_on_screen(self) -> None:
        """
        Docks a floating dock again when its title bar is off every screen (as after a screen is unplugged),
        and makes one larger than its screen (as one saved on a larger screen) fit in it.
        """
        if not self.isFloating():
            return
        frame = self.frameGeometry()
        title = frame.adjusted(0, 0, 0, -max(0, frame.height() - 30))
        screens = [s.availableGeometry() for s in QGuiApplication.screens()]
        if not any(s.intersects(title) for s in screens):
            self.setFloating(False)
            return
        screen = next(s for s in screens if s.intersects(title))
        if frame.width() <= screen.width() and frame.height() <= screen.height():
            return
        extra_w, extra_h = frame.width() - self.width(), frame.height() - self.height()
        w = min(frame.width(), screen.width()) - extra_w
        h = min(frame.height(), screen.height()) - extra_h
        x = min(max(frame.x(), screen.x()), screen.right() + 1 - (w + extra_w))
        y = min(max(frame.y(), screen.y()), screen.bottom() + 1 - (h + extra_h))
        self.setGeometry(x + (self.geometry().x() - frame.x()), y + (self.geometry().y() - frame.y()), w, h)


#: The docks made (the plugin's, until they are deleted), told when 時刻の表示 changes.
_DOCKS: "weakref.WeakSet[PluginDock]" = weakref.WeakSet()


def _zone_changed() -> None:
    for dock in list(_DOCKS):
        try:
            dock.zone_changed()
        except RuntimeError:  # deleted (the plugin unloaded)
            _DOCKS.discard(dock)
        except Exception as error:  # noqa: BLE001 (one dock failing: the others still drawn, QGIS not stopped)
            QgsMessageLog.logMessage(f"時刻の表示の切り替え（{dock.objectName()}）: {error!r}", "MIKAGE", Qgis.MessageLevel.Warning,
                                     notifyUser=False)


time_display.on_change(_zone_changed)
