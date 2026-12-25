"""
記録フォームの色つきの枠 (tsudo 2026-12-25: 「逆にどこが活動の選択で分類がどこかわかりにくくなったから何か策を考えて」, card 「A 色つきの
枠で囲む」): the rows of buttons that belong to one field, held together: a bar of its colour at the left, a pale strip of it
behind, its name in the colour, the field first and its buttons under it, the chosen one filled with the colour.

分類 is blue and 活動 orange: told apart by every colour vision, and by the name and the gap between them without colour.

Drawn here and not by a style sheet: what is in a frame with one of its own is drawn by Qt another way, and a chosen button
grows by some pixels, moving those after it (tsudo 2026-12-02: 「同じモノでも選択ボタンの位置が変わるのが非常にストレス」).
"""
from __future__ import annotations

from typing import NamedTuple, Optional

from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import QColor, QPainter, QPen
from qgis.PyQt.QtWidgets import QFormLayout, QLabel, QToolButton, QWidget

from . import theme


class Hue(NamedTuple):
    """A section's colours: (in a light QGIS, in a dark one), but the chosen button's, white text on it in both."""
    bar: tuple[str, str]
    strip: tuple[str, str]
    name: tuple[str, str]
    chosen: str
    #: The chosen button held down, and its line with the keyboard on it.
    chosen_dark: str


KIND_HUE = Hue(("#2563eb", "#3b82f6"), ("#eff5ff", "#172a4d"), ("#1d4ed8", "#8db4ff"), "#2563eb", "#1e3a8a")
ACTIVITY_HUE = Hue(("#d97706", "#f59e0b"), ("#fff7e8", "#3a2c12"), ("#b45309", "#fbbf24"), "#b45309", "#78350f")

#: The bar at the left, and the room inside the section (left, top, right, bottom).
BAR = 4
ROOM = (BAR + 6, 6, 6, 6)


class ChipButton(QToolButton):
    """A choice's button; chosen, filled with its section's colour at the size it has when not (without a hue: as Qt draws it)."""

    def __init__(self, hue: Optional[Hue] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.hue = hue

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if self.hue is None or not self.isChecked() or not self.isEnabled():
            super().paintEvent(event)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = self.hue.chosen_dark if self.isDown() else self.hue.chosen
        p.setBrush(QColor(fill))
        p.setPen(QPen(QColor(self.hue.chosen_dark if self.hasFocus() else fill), 1))
        round_ = 6 if theme.smart() else 3
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), round_, round_)
        p.setPen(QColor("#ffffff"))
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextShowMnemonic), self.text())
        p.end()


class FormSection(QWidget):
    """A field and its buttons in a strip of their colour: `set_field` first, then `add` for what goes under it."""

    def __init__(self, name: str, hue: Hue, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.hue = hue
        self.rows = QFormLayout(self)
        self.rows.setContentsMargins(*ROOM)
        self.name = QLabel(name)
        theme.tint(self.name, f"color: {hue.name[theme.is_dark()]}; font-weight: bold;")

    def set_field(self, field: QWidget) -> None:
        self.rows.addRow(self.name, field)

    def add(self, widget: QWidget) -> None:
        self.rows.addRow(widget)

    def line_up(self, room: int, spacing: int) -> None:
        """The field starts where the buttons under it do: after captions `room` wide and `spacing`."""
        self.name.setMinimumWidth(room)
        if spacing >= 0:
            self.rows.setHorizontalSpacing(spacing)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        dark = theme.is_dark()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self.hue.strip[dark]))
        p.fillRect(0, 0, BAR, self.height(), QColor(self.hue.bar[dark]))
        p.end()
