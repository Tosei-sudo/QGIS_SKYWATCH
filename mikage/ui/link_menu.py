"""
「紐付け…」 of an event's tabs (ui/events_dock.py) and of a 参考情報's form (ui/reference_dock.py): a menu of what the other
docks have chosen now, to link here (tsudo 2026-12-28: the row of the links had nothing to add one with; 「イベントに追加」・
「参考情報に紐付け…」 of the other docks go the other way). What has nothing chosen is listed too, with how to choose it.
"""
from __future__ import annotations

from typing import Any, Callable, NamedTuple, Sequence

from qgis.PyQt.QtCore import QCoreApplication, QPoint, Qt
from qgis.PyQt.QtWidgets import QMenu, QWidget

from .docks import menu_text


class LinkChoice(NamedTuple):
    """One line of the menu."""

    #: What it links, as 「観測記録で選択した記録」.
    what: str
    #: Those chosen now (each with its `label`), asked when the menu opens.
    items: Callable[[], Sequence[Any]]
    #: How to have some, as 「観測記録の一覧で選択」.
    how: str


def _tr(text: str) -> str:
    return QCoreApplication.translate("LinkMenu", text)


def link_menu(anchor: QWidget, choices: Sequence[LinkChoice], link: Callable[[list], Any]) -> QMenu:
    """The menu for `anchor` (not shown yet: `pop_up`); a line pressed links its items (`link(items)`)."""
    menu = QMenu(anchor)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    for choice in choices:
        items = list(choice.items())
        if not items:
            menu.addAction(_tr("{what}なし（{how}）").format(what=choice.what, how=choice.how)).setEnabled(False)
            continue
        text = (menu_text(_tr("{what}: {name}").format(what=choice.what, name=items[0].label or items[0].item_id)) if len(items) == 1
                else _tr("{what}（{n} 件）").format(what=choice.what, n=len(items)))
        menu.addAction(text).triggered.connect(lambda _on=False, items=items: link(items))
    return menu


def pop_up(menu: QMenu, anchor: QWidget) -> QMenu:
    """The menu shown under its button."""
    menu.popup(anchor.mapToGlobal(QPoint(0, anchor.height())))
    return menu
