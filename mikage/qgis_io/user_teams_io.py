"""
主たるチーム (core/user_teams.py) in QGIS: the team chosen in 「担当と個人設定」, kept in the profile
(QgsSettings `<plugin id>/primaryTeam`, at hand at once on the next start) and in the settings file's Esri
table `userTeams` under the person's user name (the same on any PC, and known to the others: 二重確認).

As 担当 (roles_io.py): chosen → the profile at once, then the table in a task; until the table has it (no
`userTeams`, or the server did not answer) it is marked to be sent (`primaryTeamPending`) and sent again on
the next start. On each start (a read ahead): what waits is sent, else what the table holds is used (an
administrator may change a person's row there). The table not answering keeps the profile's.

Read from the profile each time (練習モード puts the profile's back when it ends: training_io.SAVED_KEYS).
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core import edit_stamp, user_teams
from . import qsettings
from .tasks import run_task

KEY = "primaryTeam"
PENDING_KEY = "primaryTeamPending"


def stored() -> str:
    """The 主たるチーム kept in this profile ("" none)."""
    value = qsettings.value(KEY, "")
    return value.strip() if isinstance(value, str) else ""


def store(team: str) -> None:
    qsettings.set_value(KEY, (team or "").strip())


def pending() -> bool:
    return qsettings.value(PENDING_KEY, "") == "1"


def set_pending(on: bool) -> None:
    qsettings.set_value(PENDING_KEY, "1" if on else "")


class TeamKeeper(QObject):
    """The person's 主たるチーム (`primary`) and their row in the settings file's table."""

    #: The 主たるチーム in use changed (chosen here, or read from the table).
    changed = pyqtSignal()
    #: A message for the person (the table could not be written).
    said = pyqtSignal(str)

    def __init__(self, context, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.context = context
        #: Why the table could not be read or written last ("" when it could).
        self.failure = ""
        self.busy = False
        self._tasks: list = []

    @property
    def primary(self) -> str:
        return stored()

    @property
    def source(self):
        config = getattr(self.context, "config", None)
        return getattr(config, "user_teams", None)

    @staticmethod
    def user() -> str:
        return edit_stamp.user_name()

    def where_kept(self) -> str:
        """For the setup page: where the choice is kept, and whether it is there yet."""
        if self.source is None:
            return "この PC だけに保存（組織の主たるチームの表がないため、ほかの人の記録の二重確認には効かない）"
        if pending():
            return "未送信（次の起動か「適用」で送る）"
        return "どの PC でも同じ。記録の二重確認と新しい撮像依頼のチームに使う"

    def _use(self, team: str) -> None:
        team = (team or "").strip()
        same = team == stored()
        store(team)
        if not same:
            self.changed.emit()

    def choose(self, team: str) -> None:
        """The team chosen: in use at once, kept here, and sent to the table."""
        if (team or "").strip() == stored() and not pending():
            return
        self._use(team)
        set_pending(True)
        self.push()

    def _start(self, description: str, work, done, failed) -> None:
        task = run_task(description, work, done, failed)
        self._tasks.append(task)
        for signal in (task.taskCompleted, task.taskTerminated):
            signal.connect(lambda task=task: self._tasks.remove(task) if task in self._tasks else None)

    def push(self, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> bool:
        """Sends the team in use to the table (a task); False without a table."""
        source = self.source
        if source is None:
            return False
        client, user, team = self.context.esri(), self.user(), self.primary
        self.busy = True

        def work(_task):
            return user_teams.save_primary_team(client, source, user, team)

        def done(_team) -> None:
            self.busy = False
            if team == self.primary:
                set_pending(False)
                self.failure = ""
            else:  # chosen again meanwhile: that choice is on its way
                self.push()
            if then is not None:
                then()

        def not_done(message: str) -> None:
            self.busy = False
            self.failure = message
            self.said.emit(f"主たるチームの保存に失敗（この PC では選んだチームで動作。次の起動で送り直し）: {message}")
            if failed is not None:
                failed(message)

        self._start("主たるチームの保存", work, done, not_done)
        return True

    def load(self, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> bool:
        """What the table holds for the person, in use (a task); what waits is sent instead. False without a table."""
        source = self.source
        if source is None:
            return False
        if pending():
            return self.push(then, failed)
        client, user = self.context.esri(), self.user()
        self.busy = True

        def work(_task):
            return user_teams.load_primary_team(client, source, user)

        def done(team) -> None:
            self.busy = False
            if source is self.source and not pending():
                self.failure = ""
                self._use(team)
            if then is not None:
                then()

        def not_done(message: str) -> None:
            self.busy = False
            self.failure = message
            if failed is not None:
                failed(message)

        self._start("主たるチームの取得", work, done, not_done)
        return True


    def read_teams(self, done: Callable[[list], None], failed: Callable[[str], None]) -> bool:
        """The teams table (TBL_REQUEST_GROUP of the first 撮像依頼 store with one) read in a task; False without one."""
        config = getattr(self.context, "config", None)
        store = next((s for s in getattr(config, "request_stores", None) or [] if getattr(s, "groups", None)), None)
        if store is None:
            return False
        from ..core.request.api import load_groups

        client = self.context.esri()
        self._start("チームの取得", lambda task: load_groups(client, store.groups, store.group_fields, None, task.isCanceled),
                    done, failed)
        return True


def team_keeper_of(context) -> TeamKeeper:
    """The person's 主たるチーム (one keeper per PluginContext, made at first use)."""
    keeper = getattr(context, "_team_keeper", None)
    if keeper is None:
        keeper = TeamKeeper(context, context if isinstance(context, QObject) else None)
        context._team_keeper = keeper
    return keeper

