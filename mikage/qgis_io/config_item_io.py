"""
設定ファイルのポータル配布 (`configItem`, core/config_item.py) in QGIS: the copies of the portal's settings file in the
user profile (`<profile>/mikage/portal_config`), asked for as MIKAGE starts and every hour.

- PluginContext.reload asks `settle` which copy to work by; the settings file it read first (the *base*: the shipped
  one, or the one chosen in 「設定…」) stays `context.source`, so what is written relative to it is found as before.
- The first time a settings file with `configItem` is read, the portal is asked at once: a newer version that comes
  within ADOPT_SECONDS is worked by at once (`updated`). One found later only waits for the next start, told by `newer`
  (its message has 「今すぐ読み込み」, `reload_now`): reading the settings anew empties the docks' lists and forms (画像
  カタログ's list stays, put to the new settings: ui/catalog_dock.py `_list_now`).
- The portal not answering is no warning: the copy goes on being used, and 「設定…」 says so (`lines`).
"""
from __future__ import annotations

import os
import time
from dataclasses import replace
from typing import Optional

from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal

from ..core import errors, portal_groups, time_display
from ..core.config_item import ConfigItem, Copies, Copy, Published, Taken, Version, portal_for, take
from ..core.job_tools import plugin_version
from . import settings
from .network import get_bytes
from .tasks import run_task

#: How often the portal is asked while MIKAGE runs (ms).
CHECK_MS = 60 * 60 * 1000
#: A newer version found this soon after the settings were first read is worked by at once (seconds).
ADOPT_SECONDS = 60
FOLDER = "portal_config"


#: The copy the settings are read from now (for who reads a 付属ファイル without the context: request_io.load_schema).
_in_use: Optional[Copy] = None


def copies() -> Copies:
    """The copies of this user profile."""
    return Copies(os.path.join(settings.profile_folder(), FOLDER))


def in_use() -> Optional[Copy]:
    """The portal's settings file MIKAGE works by now, None when it works by the settings file itself (or practises)."""
    return _in_use


def _use(copy: Optional[Copy]) -> Optional[Copy]:
    global _in_use
    _in_use = copy
    return copy


class ConfigItemKeeper(QObject):
    """The portal's settings file of a PluginContext: which copy it works by, and what the portal has since."""

    #: What 「設定…」 says of it changed.
    changed = pyqtSignal()
    #: A newer version (Version) is worked by now (found as MIKAGE started, or 「今すぐ読み込み」).
    updated = pyqtSignal(object)
    #: A newer version (Version) is on this PC, used from the next start.
    newer = pyqtSignal(object)
    #: The portal's newest version is not for this MIKAGE (why): the copy stays.
    refused = pyqtSignal(str)
    #: From the page's server, on a thread of its own (config_item_web.py): `found`, `published` on the main thread.
    told_found = pyqtSignal(object)
    told_published = pyqtSignal(object, object, object)

    def __init__(self, context):
        super().__init__(context)
        self.context = context
        self.copies = copies()
        #: The item the settings file names (its portal filled in), None: none (or 練習モード).
        self.link: Optional[ConfigItem] = None
        #: The version worked by, None: the settings file itself (no copy yet).
        self.copy: Optional[Copy] = None
        #: The newer version waiting for the next start.
        self.waiting: Optional[Version] = None
        #: Why the portal could not be asked, or its version not be used ("" when all is well).
        self.problem = ""
        #: When the portal last answered (as the screens show it).
        self.asked = ""
        self.asking = False
        #: The portal's version found of no use to this MIKAGE: when it was changed there (ms; 0: none), and why.
        self._refused, self._why = 0, ""
        #: The item already asked for at once in this session.
        self._first: Optional[ConfigItem] = None
        self._generation = 0
        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_MS)
        self._timer.timeout.connect(self.check)
        context.configChanged.connect(self._config_read)
        self.told_found.connect(self.found, Qt.ConnectionType.QueuedConnection)
        self.told_published.connect(self.published, Qt.ConnectionType.QueuedConnection)

    # ---- the reading of the settings ---------------------------------------------------------------------

    def settle(self, base: str, config, read: bool) -> Optional[Copy]:
        """
        The copy to work by for the settings file `base`, None: `base` itself. `config`: what `base` says; `read`:
        whether it could be read (else the item it named the last time counts: a shared folder that is away).
        """
        before = self.link
        try:
            if read:
                link = config.config_item
                portal = portal_for(link, config.sign_in)
                self.link = self.copies.remember(base, replace(link, portal=portal) if link is not None and portal else None)
            else:
                self.link = self.copies.link(base)
            self.copy = self.copies.use() if self.link is not None and self.link.item else None
        except OSError as error:
            self.problem = f"控えは書き込み不可（{error.strerror or error}）"
            self.link = self.copy = None
        self.waiting = None
        if self.link != before:
            self.problem = self.asked = self._why = ""
            self._refused = 0
        return _use(self.copy)

    def leave(self) -> None:
        """練習モード (or no settings file): the portal's is not asked for."""
        self.link = self.copy = self.waiting = None
        _use(None)

    def _config_read(self) -> None:
        if self.context.loading:
            return
        if self.link is None:
            self._timer.stop()
        else:
            if not self._timer.isActive():
                self._timer.start()
            if self._first != self.link:
                self._first = self.link
                self.check(adopt=True)
        self.changed.emit()

    # ---- the portal --------------------------------------------------------------------------------------

    def check(self, adopt: bool = False, reload: bool = False) -> bool:
        """
        Asks the portal for a newer version, and for the person's groups (who sees 「設定ファイル作成ツール…」), in a
        task; False when there is nothing to ask. `adopt`: work by it at once when it comes within ADOPT_SECONDS.
        `reload`: read the settings again once it is done, whatever came of it (「設定…」's 「読み込み」).
        """
        link = self.link
        if link is None or self.asking:
            return False
        self.asking = True
        self._generation += 1
        generation, started, refused = self._generation, time.monotonic(), self._refused
        client = self.context.esri(background=True)

        def work(task) -> Taken:
            if link.group:
                portal_groups.refresh(client, link.portal)  # (not read: those known before stay)
            if not link.item:
                return Taken()
            return take(self.copies, client.ask, lambda url: get_bytes(url, settings.auth_for(url)),
                        link, plugin_version(), refused)

        def over() -> bool:
            """The task's end: whether its answer still counts."""
            self.asking = False
            return generation == self._generation and link == self.link

        def done(taken: Taken) -> None:
            if over():
                self.asked = time_display.now_text()
                self._take(taken, reload or adopt and time.monotonic() - started < ADOPT_SECONDS, reload)

        def failed(message: str) -> None:
            if over():
                self.problem = errors.untagged(message)
                self.changed.emit()
                if reload:
                    self.reload_now()

        def start() -> None:
            if generation == self._generation:
                run_task("設定ファイルの確認（ポータル）", work, done, failed)

        self.context.sign_in.when_ready([link.portal], start)
        return True

    def _take(self, taken: Taken, adopt: bool, always: bool = False) -> None:
        if always and taken.copy is None:
            self.reload_now()
        if taken.why:
            self._refused, self._why = taken.modified, taken.why
            self.problem = taken.why
            self.changed.emit()
            self.refused.emit(taken.why)
            return
        if taken.copy is None:
            self.problem = self._why
            self.changed.emit()
            return
        self._refused, self._why, self.problem = 0, "", ""
        if adopt:
            self.reload_now()
            return
        self.waiting = taken.copy.version
        self.changed.emit()
        self.newer.emit(self.waiting)

    def reload_now(self) -> None:
        """The settings read again, by the newest version on this PC (「今すぐ読み込み」)."""
        before = self.copy.version if self.copy is not None else None
        self.context.reload()
        if self.copy is not None and self.copy.version != before:
            self.updated.emit(self.copy.version)

    def found(self, link: ConfigItem) -> None:
        """The item's ID, which the settings file did not say: found by its group, or just made."""
        self.link = self._first = self.copies.remember(self.context.source, link)
        self.changed.emit()

    def published(self, link: ConfigItem, version: Published, modified: int) -> None:
        """What was just published from this PC: kept as the newer version (the item's ID too, when it was made now)."""
        self.copies.remember(self.context.source, link)
        self._generation += 1  # (an answer on its way is older)
        self.asking = False
        self.link = self._first = link
        self.asked, self.problem, self._why, self._refused = time_display.now_text(), "", "", 0
        self.waiting = self.copies.keep(version, modified).version
        if not self._timer.isActive():
            self._timer.start()
        self.changed.emit()
        self.newer.emit(self.waiting)

    # ---- the screens -------------------------------------------------------------------------------------

    def is_developer(self) -> bool:
        """Whether the signed-in person is in 「開発者グループ」, who publish the settings and see ログ分析 (as the portal last said)."""
        groups = {link.group for link in (self.link, self.context.config.config_item) if link is not None and link.group}
        return self.link is not None and any(portal_groups.is_member(g) for g in groups)

    def text(self) -> str:
        """The line of 「設定…」 on the portal's settings file ("" when the settings name none)."""
        if self.link is None:
            return ""
        if not self.link.item:
            return "ポータルに未公開（「設定ファイル作成ツール…」の「公開…」で配布を開始）"
        now = f"ポータルの{self.copy.version.shown}で動作中" if self.copy is not None else "この PC の設定ファイルで動作中（ポータルの版は未取得）"
        if self.problem:
            return f"{now}。{self.problem}"
        if self.waiting is not None:
            return f"{now}。新しい版あり（{self.waiting.when}。次の起動か「読み込み」で反映）"
        if self.asking and not self.asked:
            return f"{now}。ポータルに確認中…"
        return now

    def close(self) -> None:
        self._generation += 1
        self._timer.stop()
        _use(None)
