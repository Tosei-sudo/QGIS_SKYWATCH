"""
外部ソフトとの連携 (tsudo 2026-12-22: 「ミカゲで開いだ画像を自動的にそのままそっちにも入れたいらしいから、オプトインで」):
the images MIKAGE opens handed to the programs of `externalApps` ticked in the image catalog's 「開き方と表示」 (「ENVI と
連携」, off until ticked, kept on this PC), as 「外部ソフトで開く」 hands them (external_apps_io.py).

Wherever MIKAGE opens an image (the catalog, 画像 ID, 観測記録, イベント, ミカゲと話す, the page in the browser) it says so
once the image's new layers are in the project (catalog_io.tell_opened). The files are kept until what is being opened
is all open, and then handed over together: the first MOST_AT_ONCE. An image open already is only chosen again, and
is not handed over again; one closed and opened again is.
"""
from __future__ import annotations

from typing import Any, Callable, Sequence

from qgis.PyQt.QtCore import QObject, QTimer

from ..core.errors import Failed
from ..core.external_apps import MOST_AT_ONCE, ExternalApp, linked_apps
from . import catalog_io, layer_changes
from .external_apps_io import hand_over, layer_file
from .obs_images import IMAGE_ID
from .prefs import images as image_prefs


class ExternalLink(QObject):
    """
    Hands the images opened to the programs ticked. `said(app, handed, problems, left)` is told of each program's:
    the files handed over, why others were not, how many were left out (more than MOST_AT_ONCE).
    """

    def __init__(self, context: Any, said: Callable[[ExternalApp, list, list, int], None], parent: QObject):
        super().__init__(parent)
        self.context = context
        self.said = said
        #: The files opened and not handed over yet, with their image ids.
        self._waiting: dict[str, str] = {}
        #: The programs whose failure was told (once, until one starts or the settings file is read again).
        self._failed: set[ExternalApp] = set()
        # The hand-over after the images are shown: a program slow to start does not hold up the map.
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hand)
        catalog_io.opened_listeners.append(self.opened)

    def close_down(self) -> None:
        if self.opened in catalog_io.opened_listeners:
            catalog_io.opened_listeners.remove(self.opened)
        self._timer.stop()
        self._waiting = {}

    def apps(self) -> list[ExternalApp]:
        """The programs ticked, of those of the settings file (none while 練習モード's settings are in use: it has none)."""
        return linked_apps(self.context.config.external_apps, image_prefs.linked_apps())

    def settings_read(self) -> None:
        self._failed = set()

    def opened(self, layers: Sequence) -> None:
        """An image's new layers: their files handed over soon (one of a server or in an archive has none to hand over)."""
        if not self.apps():
            return
        for layer in layers:
            try:
                file = layer_file(layer)
            except Failed:
                continue
            self._waiting.setdefault(file, str(layer.customProperty(IMAGE_ID) or ""))
        # (Inside layer_changes.together(), several images opened at once: when all are open.)
        if self._waiting and not layer_changes.later(self, self._timer.start):
            self._timer.start()

    def hand(self) -> None:
        """What waits handed to each program ticked."""
        waiting, self._waiting = self._waiting, {}
        files = list(waiting)[:MOST_AT_ONCE]
        if not files:
            return
        ids = [waiting[f] for f in files if waiting[f]]
        for app in self.apps():
            handed, problems = hand_over(app, files, ids or None, linked=True)
            if handed:
                self._failed.discard(app)
            elif app in self._failed:
                continue  # (told already: not again for every image opened)
            else:
                self._failed.add(app)
            self.said(app, handed, problems, len(waiting) - len(files))
