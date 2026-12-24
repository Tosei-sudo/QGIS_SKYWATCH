"""
利用者 (core/users.py) in QGIS: the person's 主たるチーム and 記録者名, each kept in the profile (QgsSettings
`<plugin id>/primaryTeam`, `<plugin id>/recorder`: at hand at once on the next start) and in their row of the settings
file's `users` (the same on any PC, and known to the others: 二重確認). Their 担当 are roles_io.py's (groups on
the portal, `roleGroups`).

As 担当: chosen → the profile at once, then the table in a task; until the table has it (no `users`, or the server did
not answer) it is marked to be sent (`primaryTeamPending`, `recorderPending`) and sent again on the next start. On each
start (a read ahead, `load_user`: the person's row read once for all): what waits is sent, else what the table holds is
used (an administrator may change a person's row there). The table not answering keeps the profile's.

Read from the profile each time (練習モード puts the profile's back when it ends: training_io.SAVED_KEYS).
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core import edit_stamp, users
from . import qsettings
from .tasks import run_task

KEY = "primaryTeam"
PENDING_KEY = "primaryTeamPending"
RECORDER_KEY = "recorder"
RECORDER_PENDING_KEY = "recorderPending"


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


class ItemKeeper(QObject):
    """One item of the person's row (`ITEM`, core/users.ITEMS): in the profile under KEY, sent to the table."""

    #: The item (core/users.ITEMS), its profile key and the key marking it to be sent (set by each kind).
    ITEM: str
    KEY: str
    PENDING_KEY: str
    #: What it is called in the messages.
    LABEL: str
    #: The setup page's line on where it is kept (the table / this PC only).
    SHARED: str
    LOCAL: str

    #: The value in use changed (chosen here, or read from the table).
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

    # ---- the profile ---------------------------------------------------------------------------------------

    def stored(self) -> str:
        value = qsettings.value(self.KEY, "")
        return value.strip() if isinstance(value, str) else ""

    def pending(self) -> bool:
        return qsettings.value(self.PENDING_KEY, "") == "1"

    def set_pending(self, on: bool) -> None:
        qsettings.set_value(self.PENDING_KEY, "1" if on else "")

    @property
    def value(self) -> str:
        return self.stored()

    @property
    def source(self):
        return getattr(getattr(self.context, "config", None), "users", None)

    @staticmethod
    def user() -> str:
        return edit_stamp.user_name()

    def where_kept(self) -> str:
        """For the setup page: where the choice is kept, and whether it is there yet."""
        if self.source is None:
            return self.LOCAL
        if self.pending():
            return "未送信（次の起動か「適用」で送る）"
        return self.SHARED

    def _use(self, value: str) -> None:
        value = (value or "").strip()
        same = value == self.stored()
        qsettings.set_value(self.KEY, value)
        if not same:
            self.changed.emit()

    def choose(self, value: str) -> None:
        """Chosen: in use at once, kept here, and sent to the table."""
        if (value or "").strip() == self.stored() and not self.pending():
            return
        self._use(value)
        self.set_pending(True)
        self.push()

    def take(self, row: "users.UserRow") -> None:
        """The person's row as read (`load_user`): its value in use, unless this PC's choice waits to be sent."""
        if self.pending() or self.ITEM not in row.kept:
            return
        self.failure = ""
        self._use(getattr(row, self.ITEM))

    # ---- the table -----------------------------------------------------------------------------------------

    def _start(self, description: str, work, done, failed) -> None:
        task = run_task(description, work, done, failed)
        self._tasks.append(task)
        for signal in (task.taskCompleted, task.taskTerminated):
            signal.connect(lambda task=task: self._tasks.remove(task) if task in self._tasks else None)

    def push(self, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> bool:
        """Sends the value in use to the table (a task); False without a table."""
        source = self.source
        if source is None:
            return False
        client, user, value = self.context.esri(), self.user(), self.value
        self.busy = True

        def work(_task):
            return users.save_user(client, source, user, {self.ITEM: value})

        def done(_result) -> None:
            self.busy = False
            if value == self.value:
                self.set_pending(False)
                self.failure = ""
            else:  # chosen again meanwhile: that choice is on its way
                self.push()
            if then is not None:
                then()

        def not_done(message: str) -> None:
            self.busy = False
            self.failure = message
            self.said.emit(f"{self.LABEL}の保存に失敗（この PC では選んだ値で動作。次の起動で送り直し）: {message}")
            if failed is not None:
                failed(message)

        self._start(f"{self.LABEL}の保存", work, done, not_done)
        return True

    def load(self, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> bool:
        """What the table holds for the person, in use (a task); what waits is sent instead. False without a table."""
        source = self.source
        if source is None:
            return False
        if self.pending():
            return self.push(then, failed)
        client, user = self.context.esri(), self.user()
        self.busy = True

        def done(row) -> None:
            self.busy = False
            if source is self.source:
                self.take(row)
            if then is not None:
                then()

        def not_done(message: str) -> None:
            self.busy = False
            self.failure = message
            if failed is not None:
                failed(message)

        self._start(f"{self.LABEL}の取得", lambda _task: users.load_user(client, source, user), done, not_done)
        return True


class TeamKeeper(ItemKeeper):
    """The person's 主たるチーム (`primary`)."""

    ITEM, KEY, PENDING_KEY, LABEL = "team", KEY, PENDING_KEY, "主たるチーム"
    SHARED = "どの PC でも同じ。記録の二重確認と新しい撮像依頼のチームに使う"
    LOCAL = "この PC だけに保存（組織の利用者の表がないため、ほかの人の記録の二重確認には効かない）"

    @property
    def primary(self) -> str:
        return self.stored()

    def read_teams(self, done: Callable[[list], None], failed: Callable[[str], None]) -> bool:
        """The teams table (TBL_REQUEST_GROUP of the first 撮像依頼 store with one) read in a task; False without one."""
        config = getattr(self.context, "config", None)
        store_ = next((s for s in getattr(config, "request_stores", None) or [] if getattr(s, "groups", None)), None)
        if store_ is None:
            return False
        from ..core.request.api import load_groups

        client = self.context.esri()
        self._start("チームの取得", lambda task: load_groups(client, store_.groups, store_.group_fields, None, task.isCanceled),
                    done, failed)
        return True


class RecorderKeeper(ItemKeeper):
    """The person's 記録者名 (`value`; "" follows the user name: settings.recorder_shown)."""

    ITEM, KEY, PENDING_KEY, LABEL = "recorder", RECORDER_KEY, RECORDER_PENDING_KEY, "記録者名"
    SHARED = "どの PC でも同じ記録者名"
    LOCAL = "この PC だけに保存"

    def choose(self, value: str) -> None:
        """The name typed; the user name itself (or nothing) is kept as none typed (it follows the user name)."""
        value = (value or "").strip()
        super().choose("" if value == edit_stamp.user_name().strip() else value)


def _keeper(context, attribute: str, kind):
    keeper = getattr(context, attribute, None)
    if keeper is None:
        keeper = kind(context, context if isinstance(context, QObject) else None)
        setattr(context, attribute, keeper)
    return keeper


def team_keeper_of(context) -> TeamKeeper:
    """The person's 主たるチーム (one keeper per PluginContext, made at first use)."""
    return _keeper(context, "_team_keeper", TeamKeeper)


def recorder_keeper_of(context) -> RecorderKeeper:
    """The person's 記録者名 (one keeper per PluginContext, made at first use)."""
    return _keeper(context, "_recorder_keeper", RecorderKeeper)


def load_person(context, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> bool:
    """
    The read ahead of the person's row (once for all its items): each keeper takes its value, or sends what waits.
    False without `users`.
    """
    keepers = [team_keeper_of(context), recorder_keeper_of(context)]
    source = getattr(getattr(context, "config", None), "users", None)
    if source is None:
        return False
    waiting = [k for k in keepers if k.pending()]
    reading = [k for k in keepers if not k.pending()]
    client, user = context.esri(), edit_stamp.user_name()
    left = [len(waiting) + (1 if reading else 0)]
    problems: list[str] = []

    def one_done(message: str = "") -> None:
        if message:
            problems.append(message)
        left[0] -= 1
        if left[0] > 0:
            return
        if problems and failed is not None:
            failed(problems[0])
        elif then is not None:
            then()

    for k in waiting:
        k.push(lambda: one_done(), lambda m: one_done(m))
    if reading:
        def done(row) -> None:
            for k in reading:
                k.busy = False
                if source is getattr(getattr(context, "config", None), "users", None):
                    k.take(row)
            one_done()

        def not_done(message: str) -> None:
            for k in reading:
                k.busy, k.failure = False, message
            one_done(message)

        for k in reading:
            k.busy = True
        reading[0]._start("利用者の取得", lambda _task: users.load_user(client, source, user), done, not_done)
    return True
