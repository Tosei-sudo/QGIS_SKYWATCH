"""
The mouse wheel scrolls the dock, not the choice under the pointer
(tsudo, 2026-11-18: 「画像補正のカラースケールの誤操作が多い」).

Qt gives a wheel turn to the combo box, spin box or slider under the
pointer even when it was never clicked, so scrolling a long dock down
changed whatever passed under the pointer on the way: the colour scale
coloured the image, a slider moved. `guard_wheel(widget)` has the combo
boxes, spin boxes and sliders in `widget` take the wheel only once they
have the focus (clicked, or reached with Tab); before that the wheel goes
on to the scroll area around them, which scrolls. Every dock does it when
shown (PluginDock.showEvent; the colour scale and the record form first, the
others since 2026-12-28: scrolling past 雲量マップ changed its colours, 撮像計画
ファイル出力 its filter), and the forms in a `fit.VerticalScroll`.

Tabs never take the wheel (tsudo, 2026-12-05: 「観測記録の、基本と詳細の
タブのところでホイール回すとよくわかんない画面に飛ばされる」). Qt turns
to the next tab with the wheel, and Qt 5 (QGIS 3) also onto a hidden one
(the record form's 「可動部」 while the class has no parts): its page came
up with no tab lit. `guard_tabs(widget)` sends the wheel over the tabs in
`widget` on to the scroll area too (`guard_wheel` does it as well). Tabs are still switched by a click or the keys.
"""
from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, QObject, Qt
from qgis.PyQt.QtWidgets import QAbstractSlider, QAbstractSpinBox, QComboBox, QScrollBar, QTabBar, QWidget

#: The kinds of widget whose value a wheel turn changes.
GUARDED = (QComboBox, QAbstractSpinBox, QAbstractSlider)


class WheelGuard(QObject):
    """
    Event filter: a wheel turn over a guarded widget without the focus, or
    over tabs (focus or not), goes on to its parents (the scroll area).
    """

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() == QEvent.Type.Wheel and isinstance(obj, QWidget) and (isinstance(obj, QTabBar) or not obj.hasFocus()):
            # Not accepted, so Qt hands the turn to the parents in turn; the widget itself never sees it.
            event.ignore()
            return True
        return False


def guarded(widget: QWidget) -> list:
    """The widgets in `widget` whose value the wheel changes (not scroll bars, which are for the wheel)."""
    return [w for w in widget.findChildren(GUARDED) if not isinstance(w, QScrollBar)]


def _install(guard: WheelGuard, widgets) -> None:
    for w in widgets:
        # Installed once (a second install would only move it to the front).
        w.removeEventFilter(guard)
        w.installEventFilter(guard)


def guard_wheel(widget: QWidget, guard: WheelGuard | None = None) -> WheelGuard:
    """
    The combo boxes, spin boxes and sliders in `widget` take the wheel only
    with the focus (and get the focus only by a click or Tab, not the wheel);
    its tabs never take it (guard_tabs). Call again with the guard returned
    for widgets added later.
    """
    guard = guard or WheelGuard(widget)
    found = guarded(widget)
    for w in found:
        if w.focusPolicy() == Qt.FocusPolicy.WheelFocus:
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    _install(guard, found + widget.findChildren(QTabBar))
    return guard


def guard_tabs(widget: QWidget, guard: WheelGuard | None = None) -> WheelGuard:
    """
    The tabs in `widget` never take the wheel: it scrolls what is around
    them instead. Call again with the guard returned for tabs added later.
    """
    guard = guard or WheelGuard(widget)
    _install(guard, widget.findChildren(QTabBar))
    return guard
