"""
Windows and scroll areas that never draw their rows over one another
(tsudo, 2026-11-15: 「表示が重なる不具合」, found by
scripts/help_shots/check_layout.py in a real QGIS).

* `fit_text(window)`: Qt gives a window no minimum size at all once a
  word-wrapped label is in it (its height depends on its width, which a
  window manager can't keep), so the window opens, or is dragged, lower or
  narrower than its rows and draws them over one another. The window here
  keeps the size its rows need at its width (at most the screen's height).
  Its date boxes take a date typed or pasted whole as written (date_keys.py).
* `VerticalScroll`: a scroll area that scrolls up and down only, as wide as
  what is in it (a QScrollArea without a horizontal scroll bar cuts off the
  right of what is wider than it instead). The wheel scrolls it and does not
  change the choices in it that were not clicked (wheel_guard.py).
* `close_hidden_rows(form)`: Qt 5's QFormLayout keeps the spacing of a row
  whose widgets are hidden (6 px a row; QFormLayout.setRowVisible came in
  Qt 6.4), so a form with rows shown only sometimes had blank strips: 42 px
  above 備考 in the 観測記録 form (2026-11-30, 全画面の見た目の点検). Such a
  row is taken out of the form while hidden and put back in its place.
"""
from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, QObject, QSize
from qgis.PyQt.QtWidgets import QFormLayout, QLayout, QScrollArea, QStyle, QWidget

from . import theme
from .date_keys import DateKeys, guard_dates
from .wheel_guard import WheelGuard, guard_wheel

#: The most of the screen's height a window is made tall for its rows (the rest is the user's to drag).
SCREEN_SHARE = 0.95


def needed_size(window: QWidget) -> QSize | None:
    """The smallest size of the window at its width that its layout's rows need (None: Qt keeps it already)."""
    layout = window.layout()
    if layout is None or not layout.hasHeightForWidth():
        return None
    minimum = layout.totalMinimumSize()
    # The least height at this width: wrapped text whole, lists and tables at their smallest (not the preferred height).
    least = layout.minimumHeightForWidth(max(window.width(), minimum.width()))
    if least < 0:
        return None
    margins = window.contentsMargins()
    height = least + margins.top() + margins.bottom()
    screen = window.screen() if hasattr(window, "screen") else None
    if screen is not None:
        height = min(height, int(screen.availableGeometry().height() * SCREEN_SHARE))
    return QSize(minimum.width(), max(minimum.height(), height))


class _TextFit(QObject):
    def __init__(self, window: QWidget):
        super().__init__(window)
        self._busy = False
        self._dates: DateKeys | None = None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() == QEvent.Type.Show:
            self._dates = guard_dates(obj, self._dates)  # 日付を続けて打つ・貼る（date_keys.py）
        if not self._busy and event.type() in (QEvent.Type.Show, QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self._busy = True
            try:
                need = needed_size(obj)
                if need is not None and obj.minimumSize() != need:
                    obj.setMinimumSize(need)
            finally:
                self._busy = False
        return False


def fit_text(window: QWidget) -> QWidget:
    """The window (a dialog) never lower or narrower than its rows need; call once, before or after its layout is made."""
    window.installEventFilter(_TextFit(window))
    theme.apply(window)  # 画面の見た目（スマート）
    return window


_ROLES = (QFormLayout.ItemRole.LabelRole, QFormLayout.ItemRole.FieldRole, QFormLayout.ItemRole.SpanningRole)


class _HiddenRows(QObject):
    def __init__(self, form: QFormLayout):
        super().__init__(form)
        self.form = form
        #: Every row as made, in order: what finds it in the form (a widget or a layout) and its widgets with their roles
        #: (none: a row with a layout in it, which always stays).
        self.rows: list[tuple[QWidget | QLayout | None, list]] = []
        for r in range(form.rowCount()):
            parts, layout = [], None
            for role in _ROLES:
                item = form.itemAt(r, role)
                if item is None:
                    continue
                if item.widget() is not None:
                    parts.append((item.widget(), role))
                elif item.layout() is not None:
                    layout = item.layout()
            if layout is not None or not parts:
                self.rows.append((layout, []))
            else:
                self.rows.append((parts[0][0], parts))
                for widget, _role in parts:
                    widget.installEventFilter(self)
        self.settle()

    def _row(self, key) -> int:
        if key is None:
            return -1
        row, _role = self.form.getWidgetPosition(key) if isinstance(key, QWidget) else self.form.getLayoutPosition(key)
        return row

    def settle(self) -> None:
        """Rows whose widgets are all hidden out of the form, the others in it, in the order they were made."""
        for i, (key, parts) in enumerate(self.rows):
            if not parts:
                continue
            try:
                shown = any(not widget.isHidden() for widget, _role in parts)
                row = self._row(key)
            except RuntimeError:  # its widget deleted
                continue
            if shown and row < 0:
                self._put_back(i)
            elif not shown and row >= 0:
                self.form.takeRow(row)

    def _put_back(self, i: int) -> None:
        at = 0
        for key, _parts in reversed(self.rows[:i]):
            try:
                row = self._row(key)
            except RuntimeError:
                continue
            if row >= 0:
                at = row + 1
                break
        widgets = {role: widget for widget, role in self.rows[i][1]}
        if QFormLayout.ItemRole.SpanningRole in widgets:
            self.form.insertRow(at, widgets[QFormLayout.ItemRole.SpanningRole])
        else:
            self.form.insertRow(at, widgets.get(QFormLayout.ItemRole.LabelRole), widgets.get(QFormLayout.ItemRole.FieldRole))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent):
            self.settle()
        return False


def close_hidden_rows(form: QFormLayout) -> QFormLayout:
    """A row of the form whose widgets are all hidden leaves no blank (its spacing too); call once, when its rows are made.

    Rows added later are not followed. `labelForField` and `getWidgetPosition` know a hidden row as not in the form."""
    _HiddenRows(form)
    return form


class VerticalScroll(QScrollArea):
    """A scroll area for a form: scrolls up and down, and is never narrower than the form (no part of it cut off at the right)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        from qgis.PyQt.QtCore import Qt

        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._wheel: WheelGuard | None = None

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        # The wheel scrolls the form, not the choice under the pointer (as in the docks).
        self._wheel = guard_wheel(self, self._wheel)

    def setWidget(self, widget: QWidget) -> None:  # noqa: N802 (Qt's name)
        super().setWidget(widget)
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if obj is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().eventFilter(obj, event)

    def _width_for(self, inner: int) -> int:
        bar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, self)
        return inner + bar + 2 * self.frameWidth()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        hint = super().minimumSizeHint()
        widget = self.widget()
        if widget is None:
            return hint
        return QSize(max(hint.width(), self._width_for(widget.minimumSizeHint().width())), hint.height())

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        hint = super().sizeHint()
        widget = self.widget()
        if widget is None:
            return hint
        return QSize(max(hint.width(), self._width_for(widget.sizeHint().width())), hint.height())
