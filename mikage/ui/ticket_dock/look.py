"""The look 「不具合・要望の連絡」 and 通知 ▸ チケット share: a state's badge in its colour, and a row of choices one of which is taken."""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QCoreApplication, QRectF, QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont, QPainter
from qgis.PyQt.QtWidgets import QButtonGroup, QLabel, QStyle, QStyledItemDelegate, QToolButton, QWidget

from ...core import classification
from ...core.tickets.api import TICKET
from .. import theme
from ..docks import plain_tip
from ..flow_layout import FlowLayout
from ..form_section import KIND_HUE, ChipButton

#: The colours a project's states and kinds are given (the settings' `Color`).
COLOURS = {"gray": "#64748b", "blue": "#2563eb", "orange": "#c2570c", "purple": "#7c3aed", "green": "#15803d", "red": "#dc2626",
           "teal": "#0f766e", "pink": "#be185d"}
#: 影響: how much it is in the way (Row.impact).
IMPACTS = (("STOP", "仕事が止まる"), ("HARD", "不便"), ("MINOR", "気になる程度"))
#: A cell's data: the colour of the state it names.
STATE_COLOUR = int(Qt.ItemDataRole.UserRole) + 1


#: The grounds of the parts told apart: (in a light QGIS, in a dark one) of the fill, the line and the text.
GROUNDS = {
    "answer": (("#ffffff", "#1f2937"), ("#cbd5e1", "#475569"), ("#0f172a", "#e2e8f0")),
    "mine": (("#eff6ff", "#172a4d"), ("#bfdbfe", "#3b5b92"), ("#0f172a", "#e2e8f0")),
    "alike": (("#fff7e8", "#3a2c12"), ("#f3d08a", "#7c5a1e"), ("#0f172a", "#f1e4c8")),
    "error": (("#fef2f2", "#45181c"), ("#fecaca", "#8b3a40"), ("#b91c1c", "#fca5a5")),
}


def tr(text: str) -> str:
    return QCoreApplication.translate("TicketDock", text)


def set_ground(widget: QWidget, kind: str) -> QWidget:
    """
    A frame or a label on one of GROUNDS (only itself: what is in it keeps its own). A frame's room round its contents is
    its layout's margins: a style sheet's padding is not in the height Qt asks its layout for (what was in it was squeezed).
    """
    fill, line, ink = (pair[theme.is_dark()] for pair in GROUNDS[kind])
    room = " padding: 4px;" if isinstance(widget, QLabel) else ""
    widget.setObjectName(f"SatObsTicket_{kind}")
    return theme.tint(widget, f"#{widget.objectName()} {{ background: {fill}; border: 1px solid {line}; border-radius: 4px;{room} }}"
                              f" #{widget.objectName()}, #{widget.objectName()} QLabel {{ color: {ink}; }}")


def link_button(text: str) -> QToolButton:
    """A small button drawn as a link (「中身を表示」), beside what it shows."""
    button = QToolButton()
    button.setText(text)
    button.setAutoRaise(True)
    ink, pale = (("#1d4ed8", "#94a3b8"), ("#8db4ff", "#64748b"))[theme.is_dark()]
    theme.tint(button, f"QToolButton {{ color: {ink}; }} QToolButton:disabled {{ color: {pale}; }}")
    return button


def badge_colours(colour: str) -> tuple[QColor, QColor]:
    """(the fill, the text) of a badge of one of COLOURS, light or in a dark QGIS."""
    base = QColor(COLOURS.get(colour, COLOURS["gray"]))
    if theme.is_dark():
        return _between(base, QColor("#1e293b"), 0.35), _between(base, QColor("#ffffff"), 0.45)
    return _between(base, QColor("#ffffff"), 0.16), _between(base, QColor("#000000"), 0.85)


def _between(a: QColor, b: QColor, share: float) -> QColor:
    return QColor(*(round(x * share + y * (1 - share)) for x, y in ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue()))))


def set_badge(label: QLabel, text: str, colour: str) -> QLabel:
    """A label as a state's badge."""
    fill, ink = badge_colours(colour)
    label.setText(text)
    label.setVisible(bool(text))
    theme.tint(label, f"QLabel {{ background: {fill.name()}; color: {ink.name()}; border-radius: 4px; padding: 2px 8px; font-weight: bold; }}", badge=True)
    return label


def set_level(label: QLabel, value: str) -> QLabel:
    """A label as a ticket's 機密区分 (its own, else its table's) in the settings' colour; hidden without one to show."""
    level = classification.current().of_item(TICKET, value)
    shown = level is not None and level.shown
    label.setVisible(shown)
    if shown:
        label.setText(level.name)
        label.setToolTip(plain_tip(f"{tr('機密区分')}: {level.line}"))
        theme.tint(label, f"QLabel {{ background: {level.color}; color: {level.ink}; border-radius: 4px; padding: 2px 8px; font-weight: bold; }}", badge=True)
    return label


class StateDelegate(QStyledItemDelegate):
    """A list's column of states, each as its badge (the cell's STATE_COLOUR)."""

    ROOM = 8

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 (Qt's name)
        size = super().sizeHint(option, index)
        return QSize(size.width() + 4 * self.ROOM, size.height())

    def paint(self, painter: QPainter, option, index) -> None:
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        colour = index.data(STATE_COLOUR)
        if not text or not colour:
            super().paint(painter, option, index)
            return
        painter.save()
        # The row's own ground, without the text.
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        fill, ink = badge_colours(colour)
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        width = min(painter.fontMetrics().horizontalAdvance(text) + 2 * self.ROOM, option.rect.width() - 4)
        height = min(painter.fontMetrics().height() + 4, option.rect.height() - 4)
        box = QRectF(option.rect.x() + 4, option.rect.center().y() - height / 2 + 1, width, height)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(ink)
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(width) - 6))
        painter.restore()


class Chips(QWidget):
    """A row of choices of which one is taken (`optional`: or none, pressing it again); wraps in a narrow dock."""

    #: The value taken ("" none).
    changed = pyqtSignal(str)

    def __init__(self, optional: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.optional = optional
        self.row = FlowLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(not optional)
        self.buttons: dict[str, ChipButton] = {}

    def set_choices(self, choices: Sequence[tuple[str, str]], tip: Optional[Callable[[str], str]] = None) -> None:
        """The choices ((value, text) each) in place of those before; the one taken stays taken when still there."""
        if [(v, b.text()) for v, b in self.buttons.items()] == list(choices):
            return
        taken = self.value()
        for button in self.buttons.values():
            self.group.removeButton(button)
        self.row.clear()
        self.buttons = {}
        for value, text in choices:
            button = ChipButton(KIND_HUE)
            button.setText(text.replace("&", "&&"))
            button.setCheckable(True)
            if tip is not None:
                button.setToolTip(tip(value))
            button.clicked.connect(lambda on=False, v=value: self._pressed(v, on))
            self.group.addButton(button)
            self.row.addWidget(button)
            self.buttons[value] = button
        if taken in self.buttons:
            self.set_value(taken)
        self.updateGeometry()

    def _pressed(self, value: str, on: bool) -> None:
        if self.optional and on:
            for v, button in self.buttons.items():
                button.setChecked(v == value)
        self.changed.emit(self.value())

    def value(self) -> str:
        return next((v for v, b in self.buttons.items() if b.isChecked()), "")

    def set_value(self, value: str) -> None:
        self.group.setExclusive(False)
        for v, button in self.buttons.items():
            button.setChecked(v == value)
        self.group.setExclusive(not self.optional)
