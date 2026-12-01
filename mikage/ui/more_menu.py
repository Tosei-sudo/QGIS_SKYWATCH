"""
「その他 ▾」 (tsudo 2026-12-01, 「同時に出る UI を減らす」, as 画像カタログ and
観測記録): the buttons of a crowded row that are used less often, taken off
the row into one menu, also the list's right-click menu.

The buttons themselves stay: the dock's code makes, shows, enables, checks
and clicks them as before, and its tests do. They are kept in a widget that
is never shown; each has an item in the menu that follows it (words, tip,
shown, enabled, checked) when the menu opens, and clicks it when chosen.
Whether a kept button is "shown" is whether it was hidden on purpose
(`wanted`): its own `isVisible()` is always false.
"""
from __future__ import annotations

from typing import Iterable, Optional, Sequence

from qgis.PyQt.QtCore import QObject, Qt
from qgis.PyQt.QtWidgets import QAbstractButton, QAbstractItemView, QMenu, QToolButton, QWidget

from .list_views import MenuToolButton

try:
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt 5
    from qgis.PyQt.QtWidgets import QAction


def wanted(button: QAbstractButton) -> bool:
    """Whether the code wants `button` shown (not hidden on purpose): also for a button kept in a 「その他」 menu."""
    return not (button.isHidden() and button.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide))


class MoreMenu(QObject):
    """
    `buttons` (None: a line between them) in a 「その他」 menu: `self.button` goes on the row, `self.menu` is its menu,
    `add_to(view)` puts the same items in a list's right-click menu (after the row's buttons named there).
    The button's tooltip names the items (`tip` instead), and says the right-click once there is one.
    """

    def __init__(self, parent: QWidget, buttons: Sequence[Optional[QAbstractButton]], tip: str = "", text: str = ""):
        super().__init__(parent)
        #: Where the buttons are kept: never shown.
        self.keep = QWidget(parent)
        self.keep.setObjectName("mikageMoreMenuKeep")
        self.keep.hide()
        self.items: list[tuple[Optional[QAbstractButton], Optional[QAction]]] = []
        self.menu = QMenu(parent)
        self.menu.setToolTipsVisible(True)
        for b in buttons:
            if b is None:
                self.items.append((None, None))
                continue
            b.setParent(self.keep)
            action = QAction(b.text(), self.menu)
            action.setCheckable(b.isCheckable())
            action.triggered.connect(lambda _on=False, b=b: b.click() if b.isEnabled() else None)
            self.items.append((b, action))
        self._fill(self.menu)
        self.menu.aboutToShow.connect(self.sync)
        self.button = MenuToolButton(parent)
        self.button.setText(text or self.tr("その他"))
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.button.setMenu(self.menu)
        self.button.setToolTip(tip or "・".join(b.text().rstrip("…") for b, _a in self.items if b is not None))
        self._menus: list[QMenu] = []

    def _fill(self, menu: QMenu) -> None:
        menu.clear()
        for b, action in self.items:
            if b is None:
                menu.addSeparator()
            else:
                menu.addAction(action)

    def sync(self) -> None:
        """Each item as its button is now."""
        for b, action in self.items:
            if b is None:
                continue
            action.setText(b.text())
            action.setToolTip(b.toolTip())
            action.setVisible(wanted(b))
            action.setEnabled(b.isEnabled())
            if b.isCheckable():
                action.setChecked(b.isChecked())

    def actions(self) -> list[QAction]:
        """The items shown now (after `sync`)."""
        self.sync()
        return [a for b, a in self.items if b is not None and a.isVisible()]

    def add_to(self, view: QAbstractItemView, first: Iterable[QAbstractButton] = ()) -> None:
        """`view`'s right-click menu: the row's buttons `first` (those shown), then these items."""
        first = list(first)
        if not self.button.toolTip().endswith(self.tr("（一覧の右クリックでも）")):
            self.button.setToolTip(self.button.toolTip() + self.tr("（一覧の右クリックでも）"))
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(lambda at: self.popup(view, at, first))

    def context_menu(self, parent: QWidget, first: Iterable[QAbstractButton] = ()) -> QMenu:
        """The right-click menu: `first` (the row's buttons shown), a line, these items (shown)."""
        menu = QMenu(parent)
        menu.setToolTipsVisible(True)
        own = []
        for b in first:
            if not wanted(b):
                continue
            action = QAction(b.text(), menu)
            action.setToolTip(b.toolTip())
            action.setEnabled(b.isEnabled())
            if b.isCheckable():
                action.setCheckable(True)
                action.setChecked(b.isChecked())
            action.triggered.connect(lambda _on=False, b=b: b.click())
            own.append(action)
        self.sync()
        groups, group = [own], []
        for b, action in self.items:
            if b is None:
                groups.append(group)
                group = []
            elif action.isVisible():
                group.append(action)
        groups.append(group)
        for group in [g for g in groups if g]:
            if menu.actions():
                menu.addSeparator()
            menu.addActions(group)
        return menu

    def popup(self, view: QAbstractItemView, at, first: Sequence[QAbstractButton] = ()) -> None:
        menu = self.context_menu(view, first)
        self._menus = [menu]  # kept until the next one
        menu.popup(view.viewport().mapToGlobal(at))
