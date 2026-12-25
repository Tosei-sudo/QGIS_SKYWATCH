"""A layout that wraps its widgets onto the next line (the viewer's chips), as Qt's flow layout example."""
from __future__ import annotations

from qgis.PyQt.QtCore import QPoint, QRect, QSize, Qt
from qgis.PyQt.QtWidgets import QLayout

from ..qgis_io.closing import delete_later


def show_now(widget, parent) -> None:
    """
    A widget just put in a shown layout shown now, as Qt would show it a moment later (QLayout's addChildWidget queues
    it; one hidden on purpose stays hidden): a row of buttons filled on a click is laid out before the screen is drawn,
    and what is under it does not move up for that moment (tsudo 2026-12-02, ui/obs_dock/form.py _hold_form).
    """
    if widget is None or parent is None or not parent.isVisible():
        return
    if widget.isHidden() and widget.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide):
        return
    widget.show()


class FlowLayout(QLayout):
    def __init__(self, parent=None, spacing: int = 4):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item) -> None:  # noqa: N802 (Qt's name)
        self._items.append(item)
        show_now(item.widget(), self.parentWidget())

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._place(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._place(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def clear(self) -> None:
        """Removes and deletes every widget."""
        while self._items:
            item = self._items.pop()
            w = item.widget()
            if w is not None:
                # Hidden for good first: Qt may still have its showing queued (a row filled and cleared in one go),
                # which would show it as a window of its own once it has no parent.
                w.hide()
                w.setParent(None)
                delete_later(w)
        self.invalidate()

    def _place(self, rect: QRect, test: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        space = self.spacing()
        row: list = []

        def put() -> None:
            # Each widget at the middle of its line's height (a label beside a taller box or button).
            for item, at, hint in row:
                item.setGeometry(QRect(QPoint(at, y + (line - hint.height()) // 2), hint))

        for item in self._items:
            if item.isEmpty():
                # A hidden widget takes no place (nor the space after it).
                continue
            hint = item.sizeHint()
            nxt = x + hint.width() + space
            if nxt - space > rect.right() and line > 0:
                if not test:
                    put()
                x, y = rect.x(), y + line + space
                nxt, line, row = x + hint.width() + space, 0, []
            row.append((item, x, hint))
            x, line = nxt, max(line, hint.height())
        if not test:
            put()
        return y + line - rect.y()
