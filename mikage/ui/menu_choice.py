"""
メニューの中の選択肢: one of a few choices kept in a menu (radio items), read
and set as a combo box is (`currentData`, `findData`, `setCurrentIndex`,
`currentIndexChanged`). For a setting moved off a crowded row into a menu
(観測記録「画像 ▾ ▸ 地図の記録の印」, tsudo 2026-12-01), the code using it
unchanged.
"""
from __future__ import annotations

from typing import Any, Optional

from qgis.PyQt.QtCore import QObject, pyqtSignal
from qgis.PyQt.QtWidgets import QMenu

try:
    from qgis.PyQt.QtGui import QAction, QActionGroup
except ImportError:  # Qt 5
    from qgis.PyQt.QtWidgets import QAction, QActionGroup


class MenuChoice(QObject):
    """The choices of `menu`, one checked; `currentIndexChanged` (its index) when another is chosen."""

    currentIndexChanged = pyqtSignal(int)

    def __init__(self, menu: QMenu, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.menu = menu
        self.group = QActionGroup(self)
        self.group.setExclusive(True)
        self.actions: list[QAction] = []
        self._index = -1

    def addItem(self, text: str, data: Any = None) -> QAction:  # noqa: N802 (as QComboBox's)
        action = self.menu.addAction(text)
        action.setCheckable(True)
        action.setData(data)
        self.group.addAction(action)
        i = len(self.actions)
        self.actions.append(action)
        action.triggered.connect(lambda _on=False, i=i: self.setCurrentIndex(i))
        if self._index < 0:
            self.setCurrentIndex(0)
        return action

    def count(self) -> int:
        return len(self.actions)

    def currentIndex(self) -> int:  # noqa: N802
        return self._index

    def currentData(self) -> Any:  # noqa: N802
        return self.actions[self._index].data() if 0 <= self._index < len(self.actions) else None

    def currentText(self) -> str:  # noqa: N802
        return self.actions[self._index].text() if 0 <= self._index < len(self.actions) else ""

    def itemData(self, i: int) -> Any:  # noqa: N802
        return self.actions[i].data() if 0 <= i < len(self.actions) else None

    def findData(self, data: Any) -> int:  # noqa: N802
        return next((i for i, a in enumerate(self.actions) if a.data() == data), -1)

    def setCurrentIndex(self, i: int) -> None:  # noqa: N802
        if not 0 <= i < len(self.actions):
            return
        self.actions[i].setChecked(True)
        if i != self._index:
            self._index = i
            self.currentIndexChanged.emit(i)
