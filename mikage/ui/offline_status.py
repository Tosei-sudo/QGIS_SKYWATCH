"""
一時的なオフライン作業 on screen (core/offline.py): a button in QGIS's
status bar that says when work is offline and how much waits to be sent, a
note in the message bar when a server stops answering, a check every
`offlineWork.probeSeconds` whether it answers again, and then the question:
send what waits (with how many of each), throw it away, or later.

What waits is one list, 「送信待ち」 (ui/outbox_dialog.py): the work kept
offline and the observation records whose save did not go through (drafts,
shown here even with `offlineWork` off).
"""
from __future__ import annotations

import random
from typing import Callable, Optional

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtCore import QCoreApplication, QObject, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import QAction, QMenu, QMessageBox, QToolButton, QWidget

from ..qgis_io.closing import delete_later
from . import theme
from ..core import time_display
from ..core import audit
from ..core.obs.api import OutboxDrafts
from ..core.offline import KINDS, OfflineWork, UploadReport
from ..core.offline_upload import upload_all
from ..qgis_io import settings
from ..qgis_io.network import qgis_transport
from ..qgis_io.tasks import LOG_TAG, run_task
from .docks import ask_no, plain_tip
from .list_views import MenuToolButton

#: What is kept to be sent while offline (core/offline.KINDS); anything else saved then is refused.
KEPT = "観測記録・不可範囲・撮像依頼"


def tr(text: str) -> str:
    return QCoreApplication.translate("OfflineWork", text)


def _when(ms: Optional[int]) -> str:
    return time_display.text(ms, "%m/%d %H:%M") if ms else ""


def counts_text(work: OfflineWork) -> str:
    """What waits, a line per kind and store (「観測記録 3 件（共有）」)."""
    return "\n".join(f"・{kind} {n} 件（{store}）" for kind, store, n in work.summary())


#: Asks what to do with the work waiting: "upload", "discard" or "later" (replaced in the tests).
def ask_upload(parent: Optional[QWidget], work: OfflineWork, back: bool) -> str:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(tr("オフライン中の作業"))
    head = (tr("接続が回復。") if back else tr("オフライン中の作業がまだ送信待ち。"))
    box.setText(head + tr("送信待ちの変更を送信"))
    box.setInformativeText(counts_text(work) + "\n\n" + tr(
        "送信: 送信待ちの変更を保存（他の人が先に変更した観測記録は「要確認」として残る）\n破棄: 送らずに消去（復元不可）\n後で: このまま残し、ステータスバーの「送信待ち」からいつでも送信可能"))
    upload = box.addButton(tr("送信"), QMessageBox.ButtonRole.AcceptRole)
    discard = box.addButton(tr("破棄"), QMessageBox.ButtonRole.DestructiveRole)
    box.addButton(tr("あとで"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(upload)
    box.exec()
    clicked = box.clickedButton()
    return "upload" if clicked is upload else "discard" if clicked is discard else "later"


def ask_discard(parent: Optional[QWidget], work: OfflineWork) -> bool:
    return ask_no(parent, tr("送信待ちの破棄"), tr("次の送信待ちをすべて送らずに破棄（復元不可）") + "\n\n" + counts_text(work),
                  yes=tr("破棄"))


def slow_text(slowness) -> str:
    """「応答が遅い（12 秒待ち）」 of OfflineWork.slowness(); "" when the servers answer quickly."""
    if not slowness:
        return ""
    _host, seconds, waiting = slowness
    return tr("応答が遅い（{s} 秒待ち）").format(s=int(seconds)) if waiting else tr("応答が遅い（{s} 秒かかった）").format(s=int(seconds))


def slow_tip() -> str:
    return tr("サーバーの返事に時間がかかっている（つながってはいる。オフラインには切り替えない）。"
              "\n観測記録は確定するとすぐ「送信中」（水色）で表示し、裏で送る。そのまま作業を継続可能")

#: After a server comes back with nothing to send, the docks read again within this (ms), at a moment of
#: each PC's own: everyone's PC sees it back within the same probe, and all reading at once slowed it again.
BACK_SPREAD_MS = 30_000


class OfflineController(QObject):
    """The status-bar button, the checks while offline and the question when a server is back."""

    #: Something changed (a server down or back, the work waiting); emitted on the main thread.
    changed = pyqtSignal()
    #: The work waiting was sent or thrown away: the docks read again.
    finished = pyqtSignal()

    def __init__(self, iface, context, reload_docks: Callable[[], None], parent: Optional[QObject] = None,
                 refresh_docks: Optional[Callable[[], None]] = None):
        super().__init__(parent)
        self.iface = iface
        self.context = context
        self.work: OfflineWork = context.offline
        self.reload_docks = reload_docks
        #: A server back with nothing sent or thrown away: the docks read what changed meanwhile (else reload_docks).
        self.refresh_docks = refresh_docks or reload_docks
        self._was_down = False
        #: The servers down whose cause is in the log already.
        self._logged_down: set[str] = set()
        self._probing = False
        self._uploading = False
        self._asked_at_start = False
        #: 「送信待ち」 (ui/outbox_dialog.py), kept while the plugin lives.
        self.dialog = None
        #: Opens a draft (store, record id) in the 観測記録 dock's form (set by the plugin); True when it did.
        self.open_form: Optional[Callable[[str, str], bool]] = None
        #: Whether the question is on screen (not asked twice).
        self._asking = False
        self.work.listeners.append(self._from_any_thread)
        self.changed.connect(self._update)
        self.finished.connect(self.reload_docks)
        self.button = MenuToolButton()
        self.button.setAutoRaise(True)
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.button.setObjectName("MikageOfflineButton")
        self.menu = QMenu(self.button)
        self.act_list = self.menu.addAction(tr("送信待ちの一覧…"), self.open_list)
        self.act_check = self.menu.addAction(tr("今すぐ接続を確認"), self.probe)
        self.act_upload = self.menu.addAction(tr("送信待ちを送信…"), lambda: self.ask(back=False))
        self.act_discard = self.menu.addAction(tr("送信待ちをすべて破棄…"), self.discard)
        self.menu.addSeparator()
        self.act_forced = QAction(tr("オフラインで作業（手動）"), self.menu)
        self.act_forced.setCheckable(True)
        self.act_forced.toggled.connect(self._forced)
        self.menu.addAction(self.act_forced)
        self.act_cache = self.menu.addAction("", lambda: None)
        self.act_cache.setEnabled(False)
        self.button.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._menu_shown)
        try:
            iface.mainWindow().statusBar().addPermanentWidget(self.button)
        except AttributeError:
            pass
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.probe)
        #: The question about work left from an earlier session, a little after the start; stopped with the plugin
        #: (a QTimer.singleShot would still fire after unload(), and ask for a plugin that is gone).
        self.start_timer = QTimer(self)
        self.start_timer.setSingleShot(True)
        self.start_timer.timeout.connect(self._ask_left_over)
        #: A server back, nothing to send: the docks read again a little later (BACK_SPREAD_MS).
        self.back_timer = QTimer(self)
        self.back_timer.setSingleShot(True)
        self.back_timer.timeout.connect(lambda: self.refresh_docks() if not self._unloaded else None)
        #: 「応答が遅い」: how the servers answer, looked at every second (core/offline.py slowness; tsudo 2026-11-28).
        self._slow_text = ""
        self.slow_timer = QTimer(self)
        self.slow_timer.timeout.connect(self._look_at_slowness)
        self.slow_timer.start(1000)
        self._unloaded = False
        context.configChanged.connect(self._config_changed)
        self._update()

    # ---- state ----------------------------------------------------------

    def _from_any_thread(self) -> None:
        try:
            self.changed.emit()  # queued to the main thread when emitted from a task
        except RuntimeError:
            pass

    def _config_changed(self) -> None:
        self.timer.setInterval(int(self.context.config.offline_work.probe_seconds * 1000))
        self._take_left_over()
        self._update()
        if not self._asked_at_start:
            # Work left from an earlier session: asked once, a little after the start.
            self._asked_at_start = True
            self.start_timer.start(3000)

    @property
    def uploading(self) -> bool:
        return self._uploading

    def _take_left_over(self) -> None:
        """Records an earlier session was sending when QGIS ended: drafts now (core/obs/drafts.py left_over)."""
        try:
            OutboxDrafts(self.work).left_over()
        except Exception:  # noqa: BLE001 (left; taken next time)
            pass

    def _ask_left_over(self) -> None:
        if not self._unloaded and self.work.enabled and self.work.sendable() and not self.work.offline:
            self.ask(back=False)

    def _look_at_slowness(self) -> None:
        text = slow_text(self.work.slowness())
        if text != self._slow_text:
            self._slow_text = text
            self._update()

    def _log_causes(self) -> None:
        """
        Why each server was taken as down, once an outage, in QGIS's log and so the audit log (ui/audit_status.py): a
        read answered from the cache shows no error anywhere, and the cause could only be guessed from the server's log.
        """
        causes = self.work.causes()
        for host, why in causes.items():
            if host not in self._logged_down:
                QgsMessageLog.logMessage(tr("オフラインに切り替え: {why}").format(why=why or host), LOG_TAG,
                                         Qgis.MessageLevel.Warning, notifyUser=False)
        self._logged_down = set(causes)

    def _update(self) -> None:
        work = self.work
        down = work.offline
        self._log_causes()
        # The drafts wait here even with the offline work off.
        total = work.total()
        slow = self._slow_text if not down else ""
        if down:
            self.button.setText(tr("⚠ オフライン作業中") + (tr("（送信待ち {n} 件）").format(n=total) if total else ""))
            theme.tint(self.button, "QToolButton { color: #b45309; font-weight: bold; }")
            since = _when(work.since())
            self.button.setToolTip(tr("つながらないため、最後に取得した内容で作業中{since}。"
                                      "\n{kept}の変更は送信待ちとして保管し、つながったら送信を確認（ほかの保存は不可）\n{why}").format(
                kept=tr(KEPT),
                since=tr("（{t} から）").format(t=since) if since else "", why="\n".join(work.reasons())))
        elif total:
            self.button.setText(tr("送信待ち {n} 件").format(n=total) + (f"・{slow}" if slow else ""))
            theme.tint(self.button, "QToolButton { color: #b45309; }")
            self.button.setToolTip(tr("まだ送っていない変更あり。クリックで一覧・送信・破棄") + (f"\n{slow_tip()}" if slow else ""))
        elif slow:
            self.button.setText(slow)
            theme.tint(self.button, "QToolButton { color: #a16207; }")
            self.button.setToolTip(slow_tip())
        else:
            self.button.setText("")
        self.button.setVisible(bool(down or total or slow))
        if self.dialog is not None and self.dialog.isVisible():
            self.dialog.render()
        if down and not work.forced and not self.timer.isActive():
            self.timer.start(self._probe_ms())
        elif not down:
            self.timer.stop()
        if down and not self._was_down:
            self.iface.messageBar().pushWarning(
                tr("オフライン作業"),
                (tr("つながらないので、最後に取得した内容で作業を続行") if not work.forced else tr("手動でオフラインに切り替え"))
                + tr("。{kept}の変更は送信待ちとして保管（ほかの保存は不可）").format(kept=tr(KEPT)))
        back = self._was_down and not down
        self._was_down = down
        if back:
            if work.sendable():
                self.ask(back=True)
            else:
                self.iface.messageBar().pushSuccess(tr("オフライン作業"), tr("接続が回復"))
                self.back_timer.start(random.randint(0, BACK_SPREAD_MS))

    def _menu_shown(self) -> None:
        total = self.work.total()
        self.act_list.setEnabled(bool(total))
        self.act_upload.setEnabled(bool(self.work.sendable()) and not self.work.offline and not self._uploading)
        self.act_discard.setEnabled(bool(total) and not self._uploading)
        self.act_check.setEnabled(self.work.offline and not self.work.forced)
        self.act_forced.blockSignals(True)
        self.act_forced.setChecked(self.work.forced)
        self.act_forced.blockSignals(False)
        n, size, at = self.work.cache_info()
        self.act_cache.setText(tr("控え: {n} 件・{mb:.0f} MB（最新 {at}）").format(n=n, mb=size / 1048576, at=_when(at) or "-"))

    def _forced(self, on: bool) -> None:
        self.work.set_forced(on)

    # ---- checking whether servers answer again --------------------------

    def _probe_ms(self) -> int:
        """
        The wait before the next check: probeSeconds, more or less by half at
        random. Servers usually stop for everyone at once, and checks started
        then at the same pace would all find it back in the same second.
        """
        return int(self.context.config.offline_work.probe_seconds * 1000 * random.uniform(0.5, 1.5))

    def probe(self) -> None:
        if self.timer.isActive():
            self.timer.setInterval(self._probe_ms())
        if self._probing or not self.work.probes():
            return
        self._probing = True
        send = qgis_transport(settings.auth_for)

        def done(_back) -> None:
            self._probing = False

        def failed(_message: str) -> None:
            self._probing = False

        run_task(tr("接続の確認"), lambda task: self.work.probe(send), done, failed, hidden=True)

    # ---- sending or throwing away ---------------------------------------

    # ---- the list ------------------------------------------------------------

    def open_list(self):
        """「送信待ち」: everything not on the server yet; send, open in the form, throw away."""
        from .outbox_dialog import OutboxDialog

        if self.dialog is None:
            self.dialog = OutboxDialog(self, self.iface.mainWindow())
        self.dialog.render()
        self.dialog.show()
        self.dialog.raise_()
        return self.dialog

    def open_draft(self, store: str, record_id: str) -> bool:
        return bool(self.open_form(store, record_id)) if self.open_form is not None else False

    def drop(self, keys) -> int:
        """Throws away the items (kind, store, item id) chosen in the list; the docks read again."""
        by: dict[tuple[str, str], list[str]] = {}
        for kind, store, item_id in keys:
            by.setdefault((kind, store), []).append(item_id)
        n = 0
        for (kind, store), ids in by.items():
            dropped = self.work.drop(kind, store, ids)
            n += dropped
            if dropped:
                audit.record("offline", "discard", store, count=dropped, ids=ids, detail={"kind": kind})
        if n:
            self.finished.emit()
        self._update()
        return n

    def ask(self, back: bool) -> None:
        if self._asking or self._uploading or not self.work.sendable():
            return
        self._asking = True
        try:
            choice = ask_upload(self.iface.mainWindow(), self.work, back)
        finally:
            self._asking = False
        if choice == "upload":
            self.upload()
        elif choice == "discard":
            self.discard()

    def discard(self) -> None:
        if not self.work.total() or not ask_discard(self.iface.mainWindow(), self.work):
            return
        n = self.work.discard()
        audit.record("offline", "discard", count=n, detail={"kind": "all"})
        self.iface.messageBar().pushInfo(tr("オフライン作業"), tr("送信待ち {n} 件を破棄").format(n=n))
        self.finished.emit()

    def upload(self, then: Optional[Callable[[UploadReport], None]] = None, only: Optional[set] = None) -> None:
        """Sends what waits (all that goes without being chosen, or the items in `only`), in a task."""
        if self._uploading:
            return
        self._uploading = True
        context = self.context
        config = context.config
        def work(task) -> UploadReport:
            return upload_all(config, context.esri, context.gpkg, only=only, outbox=self.work)

        def done(report: UploadReport) -> None:
            self._uploading = False
            bar = self.iface.messageBar()
            (bar.pushWarning if report.kept or report.drafts else bar.pushSuccess)(tr("送信待ちの送信"), plain_tip(report.text()))
            self._update()
            self.finished.emit()
            if then is not None:
                then(report)

        def failed(message: str) -> None:
            self._uploading = False
            self.iface.messageBar().pushWarning(tr("送信待ちの送信"), plain_tip(tr("送信に失敗: {m}（送信待ちのまま）").format(m=message)))
            self._update()

        run_task(tr("送信待ちの送信"), work, done, failed)

    def unload(self) -> None:
        self._unloaded = True
        self.timer.stop()
        self.start_timer.stop()
        self.back_timer.stop()
        self.slow_timer.stop()
        try:
            self.work.listeners.remove(self._from_any_thread)
        except ValueError:
            pass
        try:
            self.iface.mainWindow().statusBar().removeWidget(self.button)
        except (AttributeError, RuntimeError):
            pass
        delete_later(self.button)


__all__ = ["OfflineController", "KINDS", "ask_upload", "ask_discard", "counts_text"]
