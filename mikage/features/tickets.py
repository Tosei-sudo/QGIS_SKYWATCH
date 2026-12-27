"""
不具合・要望の連絡 (tsudo 2026-12-27: 「不具合要望連絡ドックを全員に出して、そこから入れたらチケットに起こるのはどうかな」): the dock
everyone has whatever their 担当, while the settings file's `tickets` names its project (`feedbackProject`); 「報告…」 on the
errors shown (ui/error_help.py), which opens it with the error's words; 通知 ▸ チケット's tickets opened in it; and the look
at チケット管理 now and then: the notices, and `tick`, by which 繰り返し and 自動化 run without anyone's page open.
"""
from __future__ import annotations

import random

from qgis.core import QgsApplication, Qgis
from qgis.PyQt.QtCore import QTimer

from ..core import audit
from ..core.feedback import ErrorReport
from ..qgis_io import tickets_io
from ..ui import error_help
from ..ui.audit_status import plugin_version
from ..ui.ticket_dock.dock import NAME, TITLE, TicketDock
from .base import DockSpec, Feature, disconnect, tr

#: The notices are looked at this often with the 通知 dock closed (some ten reads each, by everyone); every TICK_EVERY-th time
#: `tick` runs too (30 minutes).
LOOK_MINUTES, TICK_EVERY = 15, 2
#: The first look after QGIS has started: at random within these (s), so that a whole office's start is not one wave.
FIRST_SECONDS = (60, 420)


class Tickets(Feature):
    COMMANDS = ("report_error",)

    def __init__(self, host):
        super().__init__(host)
        self._looks = 0
        self._timer = None

    def start(self) -> None:
        self.host.hidden_entries = self.host.hidden_entries | {tr(TITLE)}
        self.context.configChanged.connect(self._settings_read)
        QgsApplication.messageLog().messageReceived[str, str, Qgis.MessageLevel].connect(self._logged)

    def dock_specs(self) -> dict:
        return {NAME: DockSpec(TITLE, "tickets", lambda: TicketDock(self.iface, self.context, lambda: self.host.open_settings(), plugin_version,
                                                                    self.window()))}

    def connect(self) -> None:
        dock, notices = self.docks[NAME], self.ports.notices()
        dock.open_in_browser = self.open_in_browser
        if notices is not None:
            notices.tickets.open_ticket = self.open_ticket
            notices.tickets.open_list = self.open_notices
            dock.read_one = notices.tickets.was_read

    def qgis_started(self) -> None:
        self._timer = QTimer(self.window())
        self._timer.timeout.connect(self._look)
        self._timer.start(random.randint(*FIRST_SECONDS) * 1000)

    # ---- who has it ----------------------------------------------------------------------------------------------

    def offered(self) -> bool:
        return bool(tickets_io.feedback_project(self.context))

    def _settings_read(self) -> None:
        """The dock and 「報告…」 while the settings file names the project (not while practising)."""
        if self.context.loading:
            return
        on = self.offered()
        error_help.set_reporter(self._report if on else None)
        hidden = self.host.hidden_entries
        wanted = hidden - {tr(TITLE)} if on else hidden | {tr(TITLE)}
        if wanted != hidden:
            self.host.hidden_entries = wanted
            self.host.apply_roles()

    # ---- opened --------------------------------------------------------------------------------------------------

    def _shown(self) -> TicketDock:
        dock = self.docks[NAME]
        dock.show()
        dock.raise_()
        return dock

    def report_error(self, error: ErrorReport) -> None:
        """「報告…」: the dock with the error's words; QGIS's window as it was before the dock opened."""
        if self.offered():
            picture = tickets_io.picture_of(self.window())
            self._shown().report_error(error, picture)

    def _report(self, error: ErrorReport) -> None:
        # (Once the click is over: the message bar's button is not still drawn pressed in the picture.)
        QTimer.singleShot(0, lambda: self.report_error(error) if self.context is not None else None)

    def _logged(self, message: str, _tag: str, _level) -> None:
        """QGIS's log: a Python error in the plugin's code, kept for the 「報告…」 of the message QGIS shows next."""
        if audit.TRACEBACK in message:
            error_help.python_error(message)

    def open_ticket(self, ticket: str, no: str = "") -> None:
        """A ticket of 通知: in the dock, else (no project of 「不具合・要望の連絡」) in the browser."""
        if self.offered():
            self._shown().open_ticket(ticket)
        else:
            self.open_in_browser(no or ticket)

    def open_in_browser(self, no: str = "") -> None:
        page = self.ports.analysis_web()
        if page is not None:
            page.open_page(f"tickets/{no}" if no else "tickets")

    def open_notices(self) -> None:
        """通知 ▸ チケット; the dock's 自分の報告 for who has no 「通知」 (担当)."""
        if self.host.allows(tr("通知")):
            self.ports.notices().show_tickets()
        elif self.offered():
            self._shown().show_list()

    # ---- now and then --------------------------------------------------------------------------------------------

    def _look(self) -> None:
        self._timer.setInterval(LOOK_MINUTES * 60_000)
        notices = self.ports.notices()
        if self.context is None or self.context.loading or notices is None or self.context.offline.offline:
            return
        notices.tickets.look(tick=self._looks % TICK_EVERY == 0)
        self._looks += 1

    def unload(self) -> None:
        error_help.set_reporter(None)
        disconnect(self.context.configChanged, self._settings_read)
        disconnect(QgsApplication.messageLog().messageReceived[str, str, Qgis.MessageLevel], self._logged)
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
