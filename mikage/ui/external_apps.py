"""
外部ソフトで開く (core/external_apps.py, tsudo 2026-12-18)'s screens: the entry of the image catalog and of the layers'
right-click menu (「ENVI で開く」 for one program, 「外部ソフトで開く ▸ ENVI・Photoshop」 for several), the program chosen
and the file window of the menu's 「外部ソフトで開く…」, and what was handed over, said shortly.
"""
from __future__ import annotations

import os
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QCoreApplication, Qt, pyqtSignal
from qgis.PyQt.QtGui import QCursor
from qgis.PyQt.QtWidgets import QCheckBox, QFileDialog, QMenu, QVBoxLayout, QWidget

try:  # Qt6
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt5
    from qgis.PyQt.QtWidgets import QAction

from ..core.external_apps import MOST_AT_ONCE, ExternalApp
from ..qgis_io.closing import delete_later
from ..qgis_io.prefs import images as image_prefs
from .docks import plain_tip

#: The submenu of several programs (and the menu's entry, with 「…」).
TITLE = "外部ソフトで開く"


def tr(text: str) -> str:
    return QCoreApplication.translate("Mikage", text)


def one_text(app: ExternalApp) -> str:
    """The entry of a single program: 「ENVI で開く」."""
    return tr("{label} で開く").format(label=app.label)


def tip(apps: Sequence[ExternalApp], what: str) -> str:
    """The entries' tooltip: what is handed to which program (`what`: 「選んだ画像のファイル」…)."""
    names = "・".join(a.label for a in apps)
    return tr("{what}を {names} で開く（ファイルのパスを渡して起動。設定ファイルの externalApps）").format(what=what, names=names)


class ExternalEntry:
    """
    One place's entry for the programs: `action` (one program: 「ENVI で開く」) or `menu` (several: 「外部ソフトで開く ▸ ENVI…」),
    the other one hidden; both hidden without programs. `chosen(app)` is called with the program picked.
    """

    def __init__(self, parent: QWidget, chosen: Callable[[ExternalApp], object], what: str):
        self.chosen = chosen
        self.what = what
        self.apps: list[ExternalApp] = []
        self.action = QAction(tr(TITLE), parent)
        self.action.setObjectName("MikageExternalApp")
        self.action.triggered.connect(lambda _on=False: self.apps and self.chosen(self.apps[0]))
        self.menu = QMenu(tr(TITLE), parent)
        self.menu.menuAction().setObjectName("MikageExternalApps")
        self.offer([])

    def offer(self, apps: Sequence[ExternalApp], shown: bool = True) -> None:
        """The programs of the settings file (`shown` False: none offered here now, as for a catalog without files)."""
        self.apps = list(apps)
        self.menu.clear()
        for app in self.apps:
            entry = self.menu.addAction(app.label)
            entry.triggered.connect(lambda _on=False, a=app: self.chosen(a))
        if len(self.apps) == 1:
            self.action.setText(one_text(self.apps[0]))
        if self.apps:
            self.action.setToolTip(tip(self.apps, self.what))
            self.menu.menuAction().setToolTip(tip(self.apps, self.what))
        self.action.setVisible(shown and len(self.apps) == 1)
        self.menu.menuAction().setVisible(shown and len(self.apps) > 1)

    def actions(self) -> list:
        """The two entries, to put in a menu (the one in use is the visible one)."""
        return [self.action, self.menu.menuAction()]

    def set_enabled(self, on: bool) -> None:
        for a in self.actions():
            a.setEnabled(on)


class LinkBoxes(QWidget):
    """
    「開き方と表示」's 「ENVI と連携」 (tsudo 2026-12-22, qgis_io/external_auto.py), one for each program of `externalApps`:
    ticked, the images MIKAGE opens are handed to it as well. Hidden without programs. `changed` when one is ticked or not.
    """
    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.boxes: list[QCheckBox] = []
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(2)
        self.setVisible(False)

    def offer(self, apps: Sequence[ExternalApp]) -> None:
        """The programs of the settings file, ticked as kept on this PC."""
        texts = [link_text(a) for a in apps]
        if [b.text() for b in self.boxes] == texts:
            return
        for box in self.boxes:
            self._rows.removeWidget(box)
            box.setParent(None)
            delete_later(box)
        self.boxes = []
        ticked = image_prefs.linked_apps()
        for app, text in zip(apps, texts):
            box = QCheckBox(text)
            box.setToolTip(plain_tip(tr(
                "MIKAGE で画像を開くとき、元の画像のファイルを {label} でも開く（ブラウザの新着画像などから開いたときも。PC ごとに記憶）\n"
                "一度に {m} ファイルまで。サーバー上（URL）の画像とファイルのない画像は対象外\n"
                "開いている窓に加わるか新しい窓になるかは {label} しだい。「前の画像を閉じる」でも {label} の画像は閉じない"
            ).format(label=app.label, m=MOST_AT_ONCE)))
            box.setChecked(app.label in ticked)
            box.toggled.connect(lambda on, label=app.label: self._ticked(label, on))
            self._rows.addWidget(box)
            self.boxes.append(box)
        self.setVisible(bool(self.boxes))
        self.changed.emit()

    def _ticked(self, label: str, on: bool) -> None:
        image_prefs.set_linked_app(label, on)
        self.changed.emit()

    def on_texts(self) -> list[str]:
        """Those ticked, for the closed heading."""
        return [b.text() for b in self.boxes if b.isChecked()]


def link_text(app: ExternalApp) -> str:
    """The option of a program: 「ENVI と連携」."""
    return tr("{label} と連携").format(label=app.label)


def pick_app(apps: Sequence[ExternalApp], parent: Optional[QWidget] = None) -> Optional[ExternalApp]:
    """The program to use: the only one, or the one picked in a small menu at the mouse (None when none was)."""
    if len(apps) <= 1:
        return apps[0] if apps else None
    menu = QMenu(parent)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    menu.setToolTipsVisible(True)
    title = menu.addAction(tr("どの外部ソフトで開くか"))
    title.setEnabled(False)
    menu.addSeparator()
    entries = {menu.addAction(a.label): a for a in apps}
    picked = menu.exec(QCursor.pos())
    return entries.get(picked)


def pick_file(app: ExternalApp, parent: Optional[QWidget] = None, start: str = "") -> Optional[str]:
    """The file to hand to the program, chosen in the file window (opened where the last one was; that folder kept)."""
    folder = start or image_prefs.external_folder()
    path, _filter = QFileDialog.getOpenFileName(
        parent, tr("{label} で開くファイルの選択").format(label=app.label), folder if folder and os.path.isdir(folder) else "",
        tr("すべてのファイル (*);;画像 (*.tif *.tiff *.ntf *.nitf *.jp2 *.img *.h5 *.he5 *.nc *.dat *.vrt *.png *.jpg *.jpeg)"))
    if not path:
        return None
    image_prefs.set_external_folder(os.path.dirname(path))
    return path


def said(app: ExternalApp, handed: list[str], problems: list[str], more: bool = False) -> str:
    """What was done, for a status line or the message bar ("" for nothing)."""
    if len(handed) == 1:
        text = tr("{label} で開く: {name}").format(label=app.label, name=os.path.basename(handed[0]))
    elif handed:
        text = tr("{label} で {n} 件を開く").format(label=app.label, n=len(handed))
    else:
        text = ""
    if text and more:
        text += tr("（先頭の {m} 件）").format(m=MOST_AT_ONCE)
    if problems:
        why = problems[-1] if len(problems) == 1 else tr("{n} 件は開けない（{p}）").format(n=len(problems), p=problems[-1])
        text = "　".join(t for t in (text, why) if t)
    return text
