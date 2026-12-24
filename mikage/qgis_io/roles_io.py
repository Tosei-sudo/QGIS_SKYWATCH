"""
担当 (core/roles.py) in QGIS: the roles the person ticked, kept in the profile
(QgsSettings `<plugin id>/roles`, so the menus are right at once on the next
start) and as their membership of the roles' groups on the ArcGIS portal
(the settings file's `roleGroups`, so they follow the person to any PC).

* Ticked in 「最初の設定」/「担当と個人設定…」 (`choose`): the profile at once,
  then the groups joined and left in a task. Until the portal has them (it
  did not answer) they wait (`<plugin id>/rolesPortal` is WAITING) and are
  sent again on the next start.
* On each start (a read ahead, after QGIS has started): what is waiting is
  sent; else the person's groups are read and used (a manager of the groups
  may add or remove people on the portal).
* The first time with a portal (`rolesPortal` is not that portal: the groups
  were just set up), the roles kept in the profile are joined, and no group
  is left.

The portal not answering never takes roles away: the ones kept in the profile
stay in use.
"""
from __future__ import annotations

import json
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core import edit_stamp, portal_groups, roles, users
from ..core.esri import EsriError
from . import qsettings, training_io
from .tasks import run_task

KEY = "roles"
#: The portal whose groups the roles kept here agree with, or WAITING (chosen here, not there yet).
PORTAL_KEY = "rolesPortal"
WAITING = "waiting"


def stored_codes() -> list[str]:
    """The roles kept in this profile."""
    raw = qsettings.value(KEY, None)
    if isinstance(raw, str) and raw:
        try:
            value = json.loads(raw)
        except ValueError:
            value = []
        return roles.clean_codes(value if isinstance(value, list) else [])
    return []


def store_codes(codes: Sequence[str]) -> None:
    qsettings.set_value(KEY, json.dumps(roles.clean_codes(codes)))


def chosen_before() -> bool:
    """Whether roles were ever chosen in this profile (none ticked counts)."""
    return qsettings.contains(KEY)


def sent_to() -> str:
    """The portal the roles kept here were last sent to or read from; WAITING; "" for none."""
    value = qsettings.value(PORTAL_KEY, "")
    return value if isinstance(value, str) else ""


def set_sent_to(portal: str) -> None:
    qsettings.set_value(PORTAL_KEY, portal)


class RoleKeeper(QObject):
    """The person's roles (`codes`), what they allow, and their groups on the portal."""

    #: The roles in use changed (chosen here, or read from the portal).
    changed = pyqtSignal()
    #: A message for the person (a group could not be joined or left).
    said = pyqtSignal(str)

    def __init__(self, context, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.context = context
        self._codes = stored_codes()
        #: Why the portal could not be read or sent to last ("" when it could).
        self.failure = ""
        self.busy = False
        #: One sending at a time: chosen again meanwhile, that choice is sent when it has ended.
        self._sending = False
        self._tasks: list = []

    # ---- what is in use --------------------------------------------------------------------------------

    @property
    def codes(self) -> list[str]:
        return list(self._codes)

    @property
    def names(self) -> list[str]:
        return roles.names_of(self._codes)

    @property
    def key(self) -> str:
        """The roles as one name (「撮像計画の担当 ＋ 管理者」; "" for none): what the toolbar's own choice is kept under."""
        return " ＋ ".join(self.names)

    def allows(self, feature: str) -> bool:
        return roles.allows(feature, self._codes)

    @property
    def linked(self) -> Optional[tuple[roles.RoleGroups, str]]:
        """
        The settings file's groups and the portal they are on; None without them (the roles stay on this PC), and
        in 練習モード (the roles used for a course are not the person's work).
        """
        if training_io.active() is not None:
            return None
        config = self.context.config
        groups = getattr(config, "role_groups", None)
        portal = roles.portal_for(groups, getattr(config, "sign_in", None) or [])
        return (groups, portal) if portal else None

    @property
    def waiting(self) -> bool:
        """Whether the roles in use are not in the portal's groups yet."""
        linked = self.linked
        return linked is not None and sent_to() != linked[1]

    def user(self) -> str:
        """The person's name on the portal (as last read), else the user name."""
        linked = self.linked
        return (portal_groups.user_of(linked[1]) if linked else "") or edit_stamp.user_name()

    def where_kept(self) -> str:
        """
        For the setup page: where the choice is kept, and whether it is there yet (no settings file key on the
        screen, tsudo 2026-11-28; roleGroups is in docs/admin).
        """
        if self.linked is None:
            return "この PC だけに保存（組織の担当のグループがないため）"
        if self.waiting:
            return "担当のグループへの参加は未送信（次の起動か「適用」で送る）"
        return f"「{self.user()}」さんとして、担当ごとのポータルのグループに参加（どの PC でも同じ担当）"

    def _use(self, codes: Sequence[str]) -> None:
        codes = roles.clean_codes(codes)
        same = codes == self._codes
        self._codes = codes
        store_codes(codes)
        if not same:
            self.changed.emit()

    def use_stored(self) -> None:
        """The roles kept in the profile in use again (練習モード ended: those chosen while practising are gone)."""
        self._use(stored_codes())

    # ---- choosing --------------------------------------------------------------------------------------

    def choose(self, codes: Sequence[str]) -> None:
        """The roles ticked: in use at once, kept here, and sent to the portal."""
        self._use(codes)
        # (Without groups yet, nothing is marked: once there are some, these are joined as on a first time.)
        set_sent_to(WAITING if self.linked is not None else "")
        self.push()

    def _start(self, description: str, work, done, failed) -> None:
        task = run_task(description, work, done, failed)
        self._tasks.append(task)
        for signal in (task.taskCompleted, task.taskTerminated):
            signal.connect(lambda task=task: self._tasks.remove(task) if task in self._tasks else None)

    def push(self, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> bool:
        """
        Joins the groups of the roles in use and, when they were chosen here, leaves the others' (a task); False
        without groups, and while they are being sent.
        """
        linked = self.linked
        if linked is None or self._sending:
            return False
        groups, portal = linked
        client, codes, leave = self.context.esri(), self.codes, sent_to() == WAITING
        people, name = getattr(self.context.config, "users", None), edit_stamp.user_name()
        self.busy = self._sending = True

        def work(_task):
            saved = roles.save_roles(client, groups, portal, codes, leave)
            if people is not None and saved.codes:
                try:
                    # Their row in 利用者 (with what it has): who works here, offered as a team's members.
                    users.save_user(client, people, name, {})
                except EsriError:
                    pass
            return saved

        def again() -> bool:
            """Whether other roles were chosen meanwhile, sent now instead."""
            self.busy = self._sending = False
            return (codes, leave) != (self.codes, sent_to() == WAITING) and self.push(then, failed)

        def done(saved) -> None:
            if again():
                return
            if codes == self.codes and self.linked == linked:
                set_sent_to(portal)
                self.failure = ""
                self._use(saved.codes)
                if saved.refused:
                    self.said.emit("。".join(saved.refused))
            if then is not None:
                then()

        def not_done(message: str) -> None:
            if again():
                return
            self.failure = message
            self.said.emit(f"担当のグループへの参加に失敗（この PC では選んだ担当で動作。次の起動で送り直し）: {message}")
            if failed is not None:
                failed(message)

        self._start("担当の保存", work, done, not_done)
        return True

    # ---- reading ---------------------------------------------------------------------------------------

    def load(self, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> bool:
        """
        The roles whose groups the person is in, in use (a task); what is waiting is
        sent instead. False without groups (a read ahead: nothing to read).
        """
        linked = self.linked
        if linked is None:
            return False
        if self.waiting and (self._codes or sent_to() == WAITING):
            return self.push(then, failed)
        groups, portal = linked
        client, codes = self.context.esri(), self.codes
        self.busy = True

        def work(_task):
            return roles.load_roles(client, groups, portal, codes)

        def done(found) -> None:
            self.busy = False
            # (Another settings file, or chosen meanwhile: that choice is the one to keep.)
            if self.linked == linked and codes == self._codes and sent_to() != WAITING:
                set_sent_to(portal)
                self.failure = ""
                self._use(found)
            if then is not None:
                then()

        def not_done(message: str) -> None:
            self.busy = False
            self.failure = message
            if failed is not None:
                failed(message)

        self._start("担当の取得", work, done, not_done)
        return True
