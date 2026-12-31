"""
「依頼グループ」 (tsudo, 2026-11-23: 「撮像依頼のグループをミカゲから追加、編集できる機能が欲しい」):
the groups of the 撮像依頼 store's table (`requestStores[].groups`, TBL_REQUEST_GROUP,
core/request/groups.py) in a list, and their form.

The list shows each group's members, how many requests of the ledger are
in it, whether it is in use and its note; the user's own groups in bold.
新規・編集・上へ・下へ・削除 are for those who ask for images or plan
(`request_groups.edit`, as adding requests); the others only look.

- A new group starts with the user as its member.
- A group no longer used is stopped (使用停止) in its form, not deleted: new
  requests can no longer choose it, the filters still list it. Only a
  group no request of the ledger is in can be deleted.
- Renaming a group carries the new name to the ledger's requests of it
  (the history keeps the name it was written with).
- Each save goes to the table in a task; the groups read again are handed
  to the docks that filter by group (`changed`), so that their filters and
  the request form offer them at once.
- Since 2026-12-05 (撮像依頼の承認制): a group may have a 親グループ (the list
  shows the groups as a tree; 上へ・下へ move a group among its siblings;
  a group with groups under it is not deleted; renaming carries the name to
  its children), and, when the groups table's server belongs to a portal
  of `signIn`, be linked to a group of the portal (ポータルのグループ): its
  people are then the portal group's (shown, read only, when the portal
  lets the user read them), MEMBERS is not used (core/portal_groups.py).
- まとめ役 (who approve the group's requests: those of a group with まとめ役,
  or under one, are 申請中 until approved): the people of a まとめ役用 portal
  group, or user names. Set by those who plan only
  (`request_groups.coordinators`); the list shows them, or the group above
  whose まとめ役 approve.
"""
from __future__ import annotations

import re
import time
from dataclasses import replace
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QPushButton, QTableView, QToolButton, QVBoxLayout, QWidget,
)

from . import theme
from ..core import edit_stamp, portal_groups
from ..core.errors import Coded
from ..core.portal_groups import PortalGroup
from ..core.request.api import (
    GROUP_NAME_MAX, GROUP_NOTE_MAX, MEMBERS_MAX, RequestGroup, RequestRepository, RequestStoreConfig, approvers, below, double_checks,
    ancestors, check_group, children_of, find_group, group_tree, members_text, move_in_tree, same, users_of,
)
from ..qgis_io.tasks import Cancelled, run_task
from .docks import ask_no, menu_text, plain_label, plain_tip
from .fit import fit_text
from .list_views import MenuToolButton, column_menus

COLUMNS = ("チーム名", "メンバー", "まとめ役", "二重確認", "結合ルール", "依頼", "状態", "メモ")
IN_USE, STOPPED = "使用中", "使用停止"
#: The indent of a group under another in the list and the choices (one per level).
INDENT = "\u3000"
#: The feature of 新規・編集・上へ・下へ・削除 (core/roles.FEATURES).
EDIT = "request_groups.edit"
#: The feature of setting a group's まとめ役 (撮像依頼の承認制: those who plan, core/roles.FEATURES).
COORDINATORS = "request_groups.coordinators"
#: The feature of turning a team's 二重確認 on or off (観測記録の二重確認, 2026-12-07: those who plan, core/roles.FEATURES).
DOUBLE_CHECK = "request_groups.double_check"
#: The feature of choosing a team's 結合ルール (2026-12-09: those who plan, as 二重確認).
JOIN_RULES = "request_groups.join_rules"
_MAP_SERVICE = re.compile(r"/MapServer/\d+/?$", re.IGNORECASE)


def can_edit_table(url: Optional[str]) -> bool:
    """Whether the groups table can be written (a feature service's, not a map service's)."""
    return bool(url) and not _MAP_SERVICE.search(url.split("?", 1)[0])


class RequestGroupForm(QDialog):
    """
    One group: its name, its 親グループ, its members (or the portal group whose
    members they are), whether it is in use, and its note.
    `portal`: the portal its groups can be linked to (None: no linking);
    `portal_choices`: the portal's groups to choose from; `read_members(id,
    then)`: reads a portal group's members in a task and hands `then` their
    text (or why not).
    """

    def __init__(self, groups: list, group: Optional[RequestGroup] = None, count: Optional[int] = None,
                 users: Optional[list] = None, parent=None, portal: Optional[str] = None,
                 portal_choices: Sequence[PortalGroup] = (),
                 read_members: Optional[Callable[[str, Callable[[str], None]], None]] = None,
                 coordinators_editable: bool = True, double_check: Optional[bool] = None,
                 join_rules: Optional[bool] = None, rule_names: Sequence[str] = ()):
        super().__init__(parent)
        fit_text(self)
        self.groups = list(groups)
        self.original = group
        self.count = count
        self.portal = portal
        self.read_members = read_members
        self.user = edit_stamp.user_name()
        self.setWindowTitle(self.tr("新しいチーム") if group is None else self.tr("チームの編集"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.name = QLineEdit(group.name if group else "")
        self.name.setMaxLength(GROUP_NAME_MAX)
        self.name.setPlaceholderText(self.tr("第1班、港湾チーム など"))
        self.name.setToolTip(self.tr("依頼の入力画面と一覧の絞り込みに出る名前"))
        self.name.textChanged.connect(lambda _t: self._renamed_note())
        form.addRow(self.tr("チーム名"), self.name)
        self.parent_group = QComboBox()
        self.parent_group.setToolTip(self.tr("このチームの上のチーム（部の下の課など）。このチームの人は上のチームの人でもあり、"
                                             "上のチームで絞り込むとこのチームの依頼も出る"))
        self._fill_parents(group)
        form.addRow(self.tr("親チーム"), self.parent_group)
        self.portal_group = QComboBox()
        self.portal_group.setToolTip(self.tr("ポータルのグループにつなぐと、そのグループの人がこのチームのメンバーになる"
                                             "（人の出入りはポータルで行う。下のメンバー欄は使わない）"))
        self._fill_portal(group, portal_choices)
        self.portal_group.currentIndexChanged.connect(lambda _i: self._linked_changed())
        if portal:
            form.addRow(self.tr("ポータルのグループ"), self.portal_group)
        else:
            self.portal_group.hide()
        members = QHBoxLayout()
        start = group.users if group else ((self.user,) if self.user else ())
        self.members = QLineEdit(members_text(start))
        self.members.setMaxLength(MEMBERS_MAX)
        self.members.setPlaceholderText(self.tr("tsudo, yamada"))
        self.members.setToolTip(self.tr("メンバーのユーザー名（Windows のサインイン名）をカンマ区切りで入力。"
                                        "メンバーには、このチームが「自分のチーム」として出る"))
        members.addWidget(self.members, 1)
        self.me_button = QPushButton(self.tr("自分を追加"))
        self.me_button.setToolTip(self.tr("自分のユーザー名（{u}）をメンバーに追加").format(u=self.user or self.tr("不明")))
        self.me_button.setEnabled(bool(self.user))
        self.me_button.clicked.connect(lambda: self.add_member(self.user))
        members.addWidget(self.me_button)
        self.pick_button = MenuToolButton()
        self.pick_button.setText(self.tr("候補"))
        self.pick_button.setToolTip(self.tr("担当を選んだ人のユーザー名から追加"))
        self.pick_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.pick_menu = QMenu(self.pick_button)
        self.pick_button.setMenu(self.pick_menu)
        self.pick_menu.aboutToShow.connect(self._fill_picks)
        self.users = list(users or [])
        self.pick_button.setVisible(bool(self.users))
        members.addWidget(self.pick_button)
        holder = QWidget()
        holder.setLayout(members)
        members.setContentsMargins(0, 0, 0, 0)
        self.members_holder = holder
        form.addRow(self.tr("メンバー"), holder)
        self.portal_members = plain_label(QLabel())
        self.portal_members.setWordWrap(True)
        self.portal_members.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow("", self.portal_members)
        self._asked_members = ""
        self._build_coordinators(form, group, portal_choices, coordinators_editable)
        # 観測記録の二重確認 (tsudo 2026-12-07, opt-in; `double_check`: None without the table's DOUBLE_CHECK, else
        # whether one may change it: those who plan).
        self.double_check = QCheckBox(self.tr("観測記録を二重確認する"))
        self.double_check.setChecked(bool(group and group.double_check))
        self.double_check.setToolTip(self.tr(
            "オンにすると、このチームと下のチームの人が担当を完了した記録は「確認待ち」になり、ほかの人が確認する。"
            "オフ（上のチームもオフ）なら、完了した記録はそのまま「確認済み」"))
        above = double_checks(self.groups, group.parent) if group and group.parent.strip() else ""
        self.double_check_note = plain_label(QLabel(self.tr("上のチーム「{t}」がオンなので、このチームの人も二重確認").format(t=above)
                                                    if above else ""))
        theme.tint(self.double_check_note, "color: #6b7280")
        self.double_check_note.setVisible(bool(above))
        if double_check is None:
            self.double_check.hide()
            self.double_check_note.hide()
        else:
            form.addRow(self.tr("二重確認"), self.double_check)
            form.addRow("", self.double_check_note)
            if not double_check:
                self.double_check.setEnabled(False)
                self.double_check.setToolTip(self.tr("二重確認は撮像計画の担当が設定する"))
        self._build_join_rules(form, group, join_rules, rule_names)
        self.active = QCheckBox(self.tr("使用中（新しい依頼で選択可能）"))
        self.active.setToolTip(self.tr("外すと使用停止。新しい依頼では選べなくなる。一覧の絞り込みには残る"))
        self.active.setChecked(group.active if group else True)
        form.addRow(self.tr("状態"), self.active)
        self.note = QLineEdit(group.note if group else "")
        self.note.setMaxLength(GROUP_NOTE_MAX)
        self.note.setPlaceholderText(self.tr("担当する依頼の内容など"))
        form.addRow(self.tr("メモ"), self.note)
        self.renamed = plain_label(QLabel())
        self.renamed.setWordWrap(True)
        theme.tint(self.renamed, "color: #b45309")
        layout.addWidget(self.renamed)
        self.problem = plain_label(QLabel())
        theme.tint(self.problem, "color: #b91c1c")
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("保存"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("取消"))
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._renamed_note()
        self._linked_changed()
        #: The group as the form was filled: what someone else changes of it meanwhile stays (groups.merged).
        self.first = self.group() if group is not None else None
        self.resize(560, self.sizeHint().height())

    def _build_join_rules(self, form: QFormLayout, group: Optional[RequestGroup], editable: Optional[bool],
                          names: Sequence[str]) -> None:
        """
        結合ルール (2026-12-09; `editable`: None without the table's JOIN_RULES, else whether one may change them: those
        who plan): the rules of 「結合ルール…」 ticked; one the table names that is no longer a rule kept, marked.
        """
        self.join_rules = QListWidget()
        self.join_rules.setToolTip(self.tr("チェックした結合ルールに合うシーンは、このチームと下のチームの人が開くと自動で 1 枚の画像（結合画像）になる。"
                                           "主たるチームを決めた人は、主たるチームとその上のチームのルールを使う"))
        chosen = list(group.join_rules) if group else []
        offered = list(names) + [n for n in chosen if not any(same(n, x) for x in names)]
        for n in offered:
            item = QListWidgetItem(n if any(same(n, x) for x in names) else self.tr("{n}（ルールの表になし）").format(n=n))
            item.setData(Qt.ItemDataRole.UserRole, n)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if any(same(n, c) for c in chosen) else Qt.CheckState.Unchecked)
            self.join_rules.addItem(item)
        self.join_rules.setMaximumHeight(max(48, min(6, len(offered) or 1) * 22 + 8))
        above: list = []
        if group and group.parent.strip():
            p = find_group(self.groups, group.parent)
            above = list(p.join_rules) if p is not None else []
            above += [n for a in ancestors(self.groups, group.parent) for g in [find_group(self.groups, a)] if g is not None
                      for n in g.join_rules]
        self.join_rules_note = plain_label(QLabel())
        self.join_rules_note.setWordWrap(True)
        theme.tint(self.join_rules_note, "color: #6b7280")
        notes = []
        if above:
            notes.append(self.tr("上のチームのルールも使う: {r}").format(r="、".join(dict.fromkeys(above))))
        if not offered:
            notes.append(self.tr("結合ルールなし（管理者が「結合ルール…」で作る）"))
        self.join_rules_note.setText("\n".join(notes))
        self.join_rules_note.setVisible(bool(notes))
        if editable is None:
            self.join_rules.hide()
            self.join_rules_note.hide()
            return
        form.addRow(self.tr("結合ルール"), self.join_rules)
        form.addRow("", self.join_rules_note)
        if not editable:
            self.join_rules.setEnabled(False)
            self.join_rules.setToolTip(self.tr("チームの結合ルールは撮像計画の担当が設定する"))

    def chosen_rules(self) -> tuple:
        out = []
        for i in range(self.join_rules.count()):
            item = self.join_rules.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return tuple(out)

    def _build_coordinators(self, form: QFormLayout, group: Optional[RequestGroup], choices: Sequence[PortalGroup],
                            editable: bool) -> None:
        """
        まとめ役 (撮像依頼の承認制): a まとめ役用 portal group (with a portal), or
        user names. Only those who plan set them (`editable`).
        """
        self.coordinator_group = QComboBox()
        self.coordinator_group.setToolTip(self.tr("このポータルのグループの人がまとめ役（依頼を承認する人）。人の出入りはポータルで行う"))
        self.coordinator_group.addItem(self.tr("（使わない: まとめ役を下に入力）"), "")
        for g in choices:
            self.coordinator_group.addItem(g.shown, g.id)
        now = group.coordinator_group.strip() if group else ""
        if now:
            at = self.coordinator_group.findData(now)
            if at < 0:
                self.coordinator_group.addItem(self.tr("（ID: {id}）").format(id=now), now)
                at = self.coordinator_group.count() - 1
            self.coordinator_group.setCurrentIndex(at)
        self.coordinator_group.currentIndexChanged.connect(lambda _i: self._coordinators_changed())
        if self.portal:
            form.addRow(self.tr("まとめ役のグループ"), self.coordinator_group)
        else:
            self.coordinator_group.hide()
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.coordinators = QLineEdit(members_text(group.coordinators) if group else "")
        self.coordinators.setMaxLength(MEMBERS_MAX)
        self.coordinators.setPlaceholderText(self.tr("なし（承認なし）"))
        row.addWidget(self.coordinators, 1)
        self.coordinator_me = QPushButton(self.tr("自分を追加"))
        self.coordinator_me.setEnabled(bool(self.user))
        self.coordinator_me.clicked.connect(lambda: self.add_coordinator(self.user))
        row.addWidget(self.coordinator_me)
        holder = QWidget()
        holder.setLayout(row)
        self.coordinators_holder = holder
        form.addRow(self.tr("まとめ役"), holder)
        self.coordinators_note = plain_label(QLabel())
        self.coordinators_note.setWordWrap(True)
        theme.tint(self.coordinators_note, "color: #6b7280")
        form.addRow("", self.coordinators_note)
        self.coordinators_editable = editable
        if not editable:
            for w in (self.coordinator_group, self.coordinators, self.coordinator_me):
                w.setEnabled(False)
                w.setToolTip(self.tr("まとめ役は撮像計画の担当が設定する"))
        self._coordinators_changed()

    def coordinator_id(self) -> str:
        return str(self.coordinator_group.currentData() or "").strip()

    def add_coordinator(self, user: str) -> None:
        user = (user or "").strip()
        now = users_of(self.coordinators.text())
        if user and not any(same(user, u) for u in now):
            self.coordinators.setText(members_text(now + (user,)))

    def _coordinators_changed(self) -> None:
        linked = bool(self.coordinator_id())
        if self.coordinators_editable:
            self.coordinators_holder.setEnabled(not linked)
            self.coordinators.setToolTip(self.tr("まとめ役のグループを選んでいるので使わない") if linked else self.tr(
                "まとめ役（依頼を承認する人）のユーザー名をカンマ区切りで入力。空なら承認なし（上のチームにまとめ役がいれば、その人が承認）"))
        self.coordinators_note.setText(self.tr(
            "まとめ役がいると、このチームと下のチームの依頼は、まとめ役が承認するまで「申請中」（撮像計画ファイルに出ない）。"
            "まとめ役の依頼はそのまま有効"))

    def _fill_parents(self, group: Optional[RequestGroup]) -> None:
        """（なし） and every group but this one and those under it, as a tree."""
        self.parent_group.addItem(self.tr("（なし: いちばん上）"), "")
        mine = group.name if group else ""
        under = below(self.groups, mine) if group else []
        for g, depth in group_tree(self.groups):
            if (group and same(g.name, mine)) or any(same(g.name, u) for u in under):
                continue
            self.parent_group.addItem(INDENT * depth + g.name + ("" if g.active else self.tr("（使用停止）")), g.name)
        now = group.parent.strip() if group else ""
        if now:
            at = next((i for i in range(self.parent_group.count()) if same(self.parent_group.itemData(i), now)), -1)
            if at < 0:
                self.parent_group.addItem(self.tr("{name}（一覧になし）").format(name=now), now)
                at = self.parent_group.count() - 1
            self.parent_group.setCurrentIndex(at)

    def _fill_portal(self, group: Optional[RequestGroup], choices: Sequence[PortalGroup]) -> None:
        """（つながない） and the portal's groups (by title); the group's own id even when not among them."""
        self.portal_group.addItem(self.tr("（連携なし: メンバーを下に入力）"), "")
        own = {g.id for g in portal_groups.known(self.portal)} if self.portal else set()
        for g in choices:
            self.portal_group.addItem(g.shown + (self.tr("（自分も入っている）") if g.id in own else ""), g.id)
        now = group.portal_group.strip() if group else ""
        if now:
            at = self.portal_group.findData(now)
            if at < 0:
                self.portal_group.addItem(self.tr("（ID: {id}）").format(id=now), now)
                at = self.portal_group.count() - 1
            self.portal_group.setCurrentIndex(at)

    def linked_id(self) -> str:
        return str(self.portal_group.currentData() or "").strip()

    def _linked_changed(self) -> None:
        """A portal group chosen: its members are the group's (shown, read from the portal); the members field is not used."""
        linked = self.linked_id()
        self.members_holder.setEnabled(not linked)
        self.members.setToolTip(self.tr("ポータルのグループにつないでいるので使わない") if linked else self.tr(
            "メンバーのユーザー名（Windows のサインイン名）をカンマ区切りで入力。メンバーには、このチームが「自分のチーム」として出る"))
        if not linked:
            self.portal_members.setText("")
            self.portal_members.setVisible(False)
            return
        title = self.portal_group.currentText()
        self.portal_members.setVisible(True)
        if self._asked_members == linked:
            return
        self._asked_members = linked
        head = self.tr("メンバーはポータルのグループ「{t}」の人（ポータルで変える）").format(t=title)
        if self.read_members is None:
            self.portal_members.setText(head)
            return
        self.portal_members.setText(head + self.tr("。メンバーを取得中…"))

        def show(text: str, asked=linked) -> None:
            try:
                if self._asked_members == asked:
                    self.portal_members.setText(f"{head}。{text}")
            except RuntimeError:
                pass

        self.read_members(linked, show)

    def add_member(self, user: str) -> None:
        """Adds a user name to the members (once)."""
        user = (user or "").strip()
        now = users_of(self.members.text())
        if user and not any(same(user, u) for u in now):
            self.members.setText(members_text(now + (user,)))

    def _fill_picks(self) -> None:
        self.pick_menu.clear()
        now = users_of(self.members.text())
        for u in self.users:
            action = self.pick_menu.addAction(menu_text(u))
            action.setEnabled(not any(same(u, x) for x in now))
            action.triggered.connect(lambda _on=False, u=u: self.add_member(u))

    def renaming(self) -> bool:
        """Whether the group edited is given another name."""
        return self.original is not None and not same(self.original.name, self.name.text())

    def _renamed_note(self) -> None:
        text = ""
        if self.renaming() and self.name.text().strip():
            if self.count:
                text = self.tr("保存すると、このチームの依頼 {n} 件のチーム名も「{new}」に変更（出力履歴は書き出したときの名前のまま）").format(
                    n=self.count, new=self.name.text().strip())
            else:
                text = self.tr("出力履歴は書き出したときの名前のまま")
        self.renamed.setText(text)
        self.renamed.setVisible(bool(text))

    def group(self) -> RequestGroup:
        """The group as the form says (with the rows and order of the one edited)."""
        o = self.original
        return RequestGroup(name=self.name.text().strip(), users=users_of(self.members.text()),
                            order=o.order if o else None, active=self.active.isChecked(), note=self.note.text().strip(),
                            object_ids=o.object_ids if o else (), parent=str(self.parent_group.currentData() or "").strip(),
                            portal_group=self.linked_id(), coordinator_group=self.coordinator_id(),
                            coordinators=() if self.coordinator_id() else users_of(self.coordinators.text()),
                            double_check=self.double_check.isChecked() if self.double_check.isVisibleTo(self) else
                            bool(o and o.double_check),
                            join_rules=self.chosen_rules() if self.join_rules.isVisibleTo(self) and self.join_rules.isEnabled()
                            else (o.join_rules if o else ()))

    def _accept(self) -> None:
        problems = check_group(self.group(), self.groups)
        if problems:
            self.problem.setText("、".join(problems))
            return
        self.accept()


class RequestGroupDialog(QDialog):
    """The groups of a 撮像依頼 store's table: the list, and 新規・編集・上へ・下へ・削除 for those who ask for images or plan."""

    def __init__(self, context, store_of: Callable[[], Optional[RequestStoreConfig]],
                 changed: Callable[[RequestStoreConfig, list, bool], None] = lambda _s, _g, _r: None,
                 allows: Callable[[str], bool] = lambda _f: True, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.context = context
        self.store_of = store_of
        self.changed = changed
        self.allows = allows
        self.task = None
        #: The store read last (the 撮像依頼 dock's), its groups, the requests in each (None: not read) and the users known.
        self.store: Optional[RequestStoreConfig] = None
        self.groups: list[RequestGroup] = []
        self.counts: Optional[dict] = None
        self.users: list[str] = []
        #: Whether the table has the 表示順 attribute (上へ・下へ).
        self.can_order = False
        #: Whether the table has DOUBLE_CHECK (観測記録の二重確認, 2026-12-07): without it everyone is reviewed.
        self.has_double_check = False
        #: Whether the table has JOIN_RULES (結合ルール, 2026-12-09), and the rules' names (None: no rules table or not read).
        self.has_join_rules = False
        self.rule_names: Optional[list] = None
        #: The groups in the list's rows (the tree's order).
        self.rows: list[RequestGroup] = []
        #: The portal the groups can be linked to (None: no linking), its groups to choose from, and why they could not be read.
        self.portal: Optional[str] = None
        self.portal_choices: list[PortalGroup] = []
        self.portal_note = ""
        #: What was just saved, said again once read again.
        self.note = ""
        #: Requests of the ledger were put in a renamed group: told to the docks once the groups are read again.
        self._requests_moved = False
        self.form: Optional[RequestGroupForm] = None
        self.setWindowTitle(self.tr("チーム"))
        self.resize(820, 440)
        self._build()
        self.render()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.model = QStandardItemModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        self.table.doubleClicked.connect(lambda _i: self.edit())
        layout.addWidget(self.table, 1)
        self.columns = column_menus("request_groups", self.table, self)
        row = QHBoxLayout()
        self.add_button = QPushButton(self.tr("新規…"))
        self.add_button.setToolTip(self.tr("チームを作成（自分がメンバーに入った状態で開始）"))
        self.add_button.clicked.connect(lambda: self.add())
        self.edit_button = QPushButton(self.tr("編集…"))
        self.edit_button.setToolTip(self.tr("選んだチームの名前・親チーム・メンバー（ポータルのグループ）・まとめ役・使用中か・メモを変更"))
        self.edit_button.clicked.connect(lambda: self.edit())
        self.up_button = QPushButton(self.tr("上へ"))
        self.up_button.setToolTip(self.tr("選んだチームを、同じ親チームの中で 1 つ上に表示"))
        self.up_button.clicked.connect(lambda: self.move_group(-1))
        self.down_button = QPushButton(self.tr("下へ"))
        self.down_button.setToolTip(self.tr("選んだチームを、同じ親チームの中で 1 つ下に表示"))
        self.down_button.clicked.connect(lambda: self.move_group(1))
        self.delete_button = QPushButton(self.tr("削除…"))
        self.delete_button.setToolTip(self.tr("依頼が 1 件もなく、配下のチームもないチームを削除（使わなくなったチームは「編集…」で使用停止に変更）"))
        self.delete_button.clicked.connect(lambda: self.delete())
        for b in (self.add_button, self.edit_button, self.up_button, self.down_button, self.delete_button):
            row.addWidget(b)
        row.addStretch(1)
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.run())
        row.addWidget(self.reload_button)
        close = QPushButton(self.tr("閉じる"))
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        self._update_buttons()

    def repository(self) -> RequestRepository:
        return RequestRepository(self.context.esri(), self.store, None)

    def _missing(self) -> str:
        """Why there is no list to show (no store or no groups table); "" when there is."""
        if self.store is None:
            return self.tr("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］")
        if not self.store.groups:
            return self.tr("チームの表が未設定（管理者に連絡: requestStores[].groups）［E703］")
        return ""

    # --- Reading ----------------------------------------------------------------------------------

    def run(self) -> None:
        """Gets the groups again (of the 撮像依頼 dock's store as it is now), with the requests in each."""
        if self.task is not None:
            return
        store = self.store_of()
        if store is not self.store:
            self.groups, self.counts, self.users = [], None, []
        self.store = store
        if self._missing():
            self.render()
            return
        repo = self.repository()
        people = self.context.config.users
        rules_source = getattr(self.context.config, "image_join_rules", None)
        client = self.context.esri()
        portal = portal_groups.portal_of(store.groups)
        choose = self.allows(EDIT)
        self.status.setText(self.tr("チームを取得中…"))

        def portal_work():
            """The portal's groups to choose from (the user's own read again too), and why not."""
            if not portal:
                return [], ""
            try:
                user, own, org = portal_groups.own_groups(client, portal)
                portal_groups.set_known(portal, user, own, time.time())
            except Exception as error:  # noqa: BLE001 (the list without them)
                return list(portal_groups.known(portal)), f"ポータルのグループは取得不可: {error}"
            if not choose:
                return list(own), ""
            try:
                found = portal_groups.search_groups(client, portal, org)
            except Exception as error:  # noqa: BLE001 (one's own groups only)
                return list(own), f"ポータルのグループは検索不可（自分の入っているグループだけ選択可能）: {error}"
            ids = {g.id for g in found}
            return found + [g for g in own if g.id not in ids], ""

        def work(task):
            choices, portal_note = portal_work()
            groups = repo.load_groups(task.isCanceled)
            fields = repo.group_table_fields()
            try:
                counts = repo.group_counts(task.isCanceled)
            except Cancelled:
                raise
            except Exception:  # noqa: BLE001 (the list without the counts; deleting then asks the ledger)
                counts = None
            users = []
            if people is not None:
                from ..core.users import known_users

                try:
                    users = known_users(client, people)
                except Exception:  # noqa: BLE001 (only hints)
                    users = []
            rule_names, rules_note = None, ""
            if rules_source is not None:
                from ..core.image_join_rules import load_rules

                try:
                    rule_names = [r.name for r in load_rules(client, rules_source, None, task.isCanceled)]
                except Cancelled:
                    raise
                except Exception as error:  # noqa: BLE001 (the list without them)
                    rules_note = f"結合ルールは取得不可: {error}"
            return groups, fields, counts, users, choices, portal_note, rule_names, rules_note

        def done(result):
            self.task = None
            groups, fields, counts, users, choices, portal_note, rule_names, rules_note = result
            self.rule_names = rule_names
            portal_note = "。".join(t for t in (portal_note, rules_note) if t)
            self.groups, self.counts, self.users = list(groups), counts, list(users)
            self.portal, self.portal_choices, self.portal_note = portal, list(choices), portal_note
            self.can_order = store.group_fields.get("order", "") in fields
            self.has_double_check = bool(store.group_fields.get("doubleCheck")) and store.group_fields["doubleCheck"] in fields
            self.has_join_rules = bool(store.group_fields.get("joinRules")) and store.group_fields["joinRules"] in fields
            self.render()
            moved, self._requests_moved = self._requests_moved, False
            self.changed(store, self.groups, moved)

        def failed(message):
            self.task = None
            self.note = ""
            self.status.setText(self.tr("取得に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("チームの取得"), work, done, failed)
        self._update_buttons()

    # --- Showing ----------------------------------------------------------------------------------

    def count_of(self, g: RequestGroup) -> Optional[int]:
        return None if self.counts is None else self.counts.get(g.name.strip().casefold(), 0)

    def render(self) -> None:
        chosen = {g.name.casefold() for g in self.selected()}
        self.model.clear()
        self.model.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        me = edit_stamp.user_name()
        bold = QFont()
        bold.setBold(True)
        titles = portal_groups.titles(self.portal_choices)
        self.rows = []
        for g, depth in group_tree(self.groups):
            count = self.count_of(g)
            members = (self.tr("ポータル: {t}").format(t=titles.get(g.portal_group.strip(), g.portal_group.strip())) if g.linked
                       else members_text(g.users))
            cells = [INDENT * depth + g.name, members, self.coordinators_text(g, titles), self.double_check_text(g),
                     self.join_rules_text(g), "?" if count is None else str(count), IN_USE if g.active else STOPPED, g.note]
            items = [QStandardItem(c) for c in cells]
            if g.has(me):
                items[0].setFont(bold)
                items[0].setToolTip(plain_tip(self.tr("自分（{u}）がメンバーのチーム").format(u=me)))
            elif g.parent.strip():
                items[0].setToolTip(plain_tip(self.tr("親チーム: {p}").format(p=g.parent.strip())))
            items[1].setToolTip(plain_tip(self.tr("ポータルのグループ「{t}」の人（ポータルで変える）").format(
                t=titles.get(g.portal_group.strip(), g.portal_group.strip())) if g.linked else cells[1]))
            items[2].setToolTip(self.tr("依頼を承認する人（まとめ役がいると、依頼はまとめ役が承認するまで申請中）"))
            items[3].setToolTip(self.tr("観測記録の二重確認（オンのチームと下のチームの人が完了した記録は確認待ち。"
                                        "どこもオフなら、そのまま確認済み）") if self.has_double_check else
                                self.tr("チームの表に DOUBLE_CHECK がないので、全員の記録を確認に回す（管理者に連絡: create_tables.py をもう一度実行）"))
            items[4].setToolTip(self.tr("このチームと下のチームの人が開くと、自動で結合画像にする結合ルール") if self.has_join_rules else
                                self.tr("チームの表に JOIN_RULES がないので、結合ルールは使わない（管理者に連絡: create_tables.py をもう一度実行）"))
            items[5].setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            items[5].setToolTip(self.tr("台帳でこのチームに入っている依頼の件数") if count is not None
                                else self.tr("依頼の件数は取得不可"))
            if not g.active:
                for item in items:
                    item.setForeground(QBrush(QColor("#6b7280")))
            items[7].setToolTip(plain_tip(cells[7]))
            self.model.appendRow(items)
            self.rows.append(g)
        for r, g in enumerate(self.rows):
            if g.name.casefold() in chosen:
                self.table.selectRow(r)
        missing = self._missing()
        if missing:
            text = missing
        else:
            used = sum(1 for g in self.groups if g.active)
            text = self.tr("チーム {n} 件（使用中 {m} 件）").format(n=len(self.groups), m=used)
            if self.store is not None and len(self.context.config.request_stores) > 1:
                text = f"{self.store.label}: {text}"
            if self.allows(EDIT) and not can_edit_table(self.store.groups):
                text += self.tr("。チームの表がマップサービスなので変更不可（管理者に連絡: requestStores[].groups）")
            if self.portal_note:
                text += "。" + self.portal_note
        self.status.setText("。".join(t for t in (self.note, text) if t))
        self.note = ""
        self._update_buttons()

    def coordinators_text(self, g: RequestGroup, titles: dict) -> str:
        """「ポータル: 第1課まとめ役」「yamada」, or 「（上: 企画部）」 when the まとめ役 of a group above approve."""
        if g.coordinator_group.strip():
            return self.tr("ポータル: {t}").format(t=titles.get(g.coordinator_group.strip(), g.coordinator_group.strip()))
        if g.coordinators:
            return members_text(g.coordinators)
        above = approvers(self.groups, g.name)
        return self.tr("（上: {g}）").format(g=above[0]) if above else ""

    def double_check_text(self, g: RequestGroup) -> str:
        """「する」, 「（上: 企画部）」 when a team above double-checks, else "" (「（全員）」 without the table's DOUBLE_CHECK)."""
        if not self.has_double_check:
            return self.tr("（全員）")
        if g.double_check:
            return self.tr("する")
        by = double_checks(self.groups, g.name)
        return self.tr("（上: {g}）").format(g=by) if by else ""

    def join_rules_text(self, g: RequestGroup) -> str:
        """The team's rules, and 「（上: 企画部）」 when it uses only those of a team above; "" without JOIN_RULES."""
        if not self.has_join_rules:
            return ""
        if g.join_rules:
            return "、".join(g.join_rules)
        for a in ancestors(self.groups, g.name):
            p = find_group(self.groups, a)
            if p is not None and p.join_rules:
                return self.tr("（上: {g}）").format(g=p.name)
        return ""

    def selected(self) -> list[RequestGroup]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.rows[r] for r in rows if 0 <= r < len(self.rows)]

    def editing(self) -> bool:
        """Whether this user may change the groups here (their role, and a table that takes writes)."""
        return self.allows(EDIT) and not self._missing() and can_edit_table(self.store.groups if self.store else None)

    def _update_buttons(self) -> None:
        editing = self.editing()
        for b in (self.add_button, self.edit_button, self.up_button, self.down_button, self.delete_button):
            b.setVisible(editing)
        idle = self.task is None
        chosen = self.selected()
        one = len(chosen) == 1
        self.reload_button.setEnabled(idle and not self._missing())
        self.add_button.setEnabled(idle)
        self.edit_button.setEnabled(idle and one)
        self.up_button.setEnabled(idle and self.can_order and one and bool(move_in_tree(self.groups, chosen[0].name, -1)))
        self.down_button.setEnabled(idle and self.can_order and one and bool(move_in_tree(self.groups, chosen[0].name, 1)))
        self.delete_button.setEnabled(idle and bool(chosen))
        if not self.can_order and self.groups:
            for b in (self.up_button, self.down_button):
                b.setToolTip(self.tr("チームの表に表示順の項目がないので並べ替え不可（管理者に連絡: SORT_ORDER）"))

    # --- 新規・編集・上へ・下へ・削除 -------------------------------------------------------------

    def _form(self, group: Optional[RequestGroup] = None) -> RequestGroupForm:
        form = RequestGroupForm(self.groups, group, self.count_of(group) if group else None, self.users, self,
                                portal=self.portal, portal_choices=self.portal_choices, read_members=self.read_members,
                                coordinators_editable=self.allows(COORDINATORS),
                                double_check=self.allows(DOUBLE_CHECK) if self.has_double_check else None,
                                join_rules=self.allows(JOIN_RULES) if self.has_join_rules and self.rule_names is not None else None,
                                rule_names=self.rule_names or ())
        self.form = form
        return form

    def read_members(self, group_id: str, then: Callable[[str], None]) -> None:
        """Reads a portal group's members in a task; `then` gets them as text, or why not."""
        portal, client = self.portal, self.context.esri()
        if not portal:
            then(self.tr("ポータルが不明"))
            return

        def work(_task):
            return portal_groups.group_members(client, portal, group_id)

        def done(members):
            names = "、".join(m.shown for m in members)
            then(self.tr("{n} 人: {names}").format(n=len(members), names=names) if members else self.tr("メンバーなし"))

        def failed(message):
            then(self.tr("メンバーの一覧は読み込み不可（そのグループのメンバーとポータルの管理者だけが読み込み可能）: {m}").format(m=message))

        run_task(self.tr("ポータルのグループのメンバーの取得"), work, done, failed)

    def add(self) -> Optional[RequestGroupForm]:
        if not self.editing() or self.task is not None:
            return None
        form = self._form()
        # Put after the others (表示順 one past the last) when the table keeps an order.
        last = max((g.order for g in self.groups if g.order is not None), default=0.0)

        def save():
            g = form.group()
            if self.can_order:
                g = replace(g, order=float(int(last) + 1), object_ids=())
            self._save(g, None, self.tr("「{name}」を作成").format(name=g.name), form)

        form.accepted.connect(save)
        form.open()
        return form

    def edit(self) -> Optional[RequestGroupForm]:
        chosen = self.selected()
        if len(chosen) != 1 or not self.editing() or self.task is not None:
            return None
        before = chosen[0]
        form = self._form(before)

        def save():
            g = form.group()
            what = (self.tr("「{old}」を「{new}」に変更").format(old=before.name, new=g.name) if form.renaming()
                    else self.tr("「{name}」を更新").format(name=g.name))
            self._save(g, before, what, form)

        form.accepted.connect(save)
        form.open()
        return form

    def move_group(self, step: int) -> None:
        """Moves the group chosen up (-1) or down (+1) in the order."""
        chosen = self.selected()
        if len(chosen) != 1 or not self.editing() or not self.can_order or self.task is not None or chosen[0] not in self.groups:
            return
        changes = move_in_tree(self.groups, chosen[0].name, step)
        if not changes:
            return
        repo, name = self.repository(), chosen[0].name

        def work(task):
            return repo.save_group_orders(changes)

        def done(result):
            self.task = None
            saved, problems = result
            if saved == len(changes):
                # Shown in the new order at once (read again below), the same group still chosen.
                by = {g.name.casefold(): g for g in changes}
                self.groups = sorted((by.get(g.name.casefold(), g) for g in self.groups),
                                     key=lambda g: (g.order is None, g.order or 0, g.name.casefold()))
                self.render()
                self._choose(name)
            self.note = "、".join(problems[:3]) if problems else ""
            self.run()

        def failed(message):
            self.task = None
            self.status.setText(self.tr("並べ替えに失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("チームの並べ替え"), work, done, failed)
        self._update_buttons()

    def _choose(self, name: str) -> None:
        for r, g in enumerate(self.rows):
            if same(g.name, name):
                self.table.selectRow(r)

    def delete(self, ask: bool = True) -> None:
        chosen = self.selected()
        if not chosen or not self.editing() or self.task is not None:
            return
        parents = [g for g in chosen if any(not any(same(c, x.name) for x in chosen) for c in children_of(self.groups, g.name))]
        if parents:
            names = "、".join(f"{g.name}（配下: {'、'.join(children_of(self.groups, g.name)[:3])}）" for g in parents[:5])
            self.status.setText(self.tr("配下のチームがあるチームは削除不可: {names}。先に配下のチームの親チームを変えるか、いっしょに選んで削除").format(
                names=names))
            return
        used = [g for g in chosen if (self.count_of(g) or 0) > 0]
        if used:
            names = "、".join(f"{g.name}（{self.count_of(g)} 件）" for g in used[:5])
            self.status.setText(self.tr("依頼があるチームは削除不可: {names}。使わなくなったチームは「編集…」で「使用中」を外して使用停止に変更").format(
                names=names))
            return
        names = "、".join(g.name for g in chosen[:5]) + (self.tr(" 他 {n} 件").format(n=len(chosen) - 5) if len(chosen) > 5 else "")
        if ask and not ask_no(self, self.tr("チームの削除"), self.tr(
                "選んだ {n} 件のチーム（{names}）を削除（取り消し不可）").format(n=len(chosen), names=names), yes=self.tr("削除")):
            return
        repo = self.repository()
        unknown = self.counts is None

        def work(task):
            if unknown:
                # The counts could not be got with the list: asked now, so that a group in use is never deleted.
                counts = repo.group_counts(task.isCanceled)
                in_use = [g for g in chosen if counts.get(g.name.strip().casefold(), 0) > 0]
                if in_use:
                    return [], [f"{g.name}: 依頼があるので削除不可" for g in in_use]
            return repo.delete_groups(chosen)

        def done(result):
            self.task = None
            gone, problems = result
            self.note = "。".join(t for t in (self.tr("{n} 件を削除").format(n=len(gone)) if gone else "", "、".join(problems[:3])) if t)
            self.run()

        def failed(message):
            self.task = None
            self.status.setText(self.tr("削除に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("チームの削除"), work, done, failed)
        self._update_buttons()

    def _rename_shared(self, old: str, new: str) -> str:
        """A renamed team in the 統合データ分析 dashboards shared with it (core/dashboard_sharing.py; in the task): what to say of it."""
        from ..core.dashboard_sharing import rename_team

        config = self.context.config
        try:
            n = rename_team(self.context.esri(), getattr(config, "dashboards", None), old, new)
        except (Coded, ValueError) as error:
            return self.tr("ダッシュボードの共有の相手は変更できず: {m}").format(m=error)
        return self.tr("ダッシュボード {n} 件の共有の相手も変更").format(n=n) if n else ""

    def _save(self, group: RequestGroup, before: Optional[RequestGroup], what: str, form: Optional[RequestGroupForm] = None) -> None:
        """Saves the group of the `form`; not saved, the form is shown again as it was typed, with why."""
        if self.task is not None or self._missing():
            return
        repo = self.repository()
        renamed = before is not None and not same(before.name, group.name)
        first = form.first if form is not None else None

        def work(task):
            saved = repo.save_group(group, first)
            moved, problems = repo.rename_group(before.name, saved.name) if renamed else ({}, [])
            return moved, problems, self._rename_shared(before.name, saved.name) if renamed else ""

        def done(result):
            self.task = None
            moved, problems, shared = result
            parts = [what]
            if moved:
                parts.append(self.tr("{tables}に新しい名前を反映").format(tables="、".join(f"{t} {n} 件" for t, n in moved.items())))
            if problems:
                parts.append(self.tr("新しい名前の反映に失敗: {m}").format(m="、".join(problems)))
            if shared:
                parts.append(shared)
            self.note = "・".join(parts)
            self._requests_moved = self._requests_moved or bool(moved)
            self.run()

        def failed(message):
            self.task = None
            text = self.tr("保存に失敗: {m}").format(m=message)
            self.status.setText(text)
            self._update_buttons()
            if form is not None:
                form.problem.setText(text)
                form.open()

        self.task = run_task(self.tr("チームの保存"), work, done, failed)
        self._update_buttons()

    def close_all(self) -> None:
        if self.form is not None:
            try:
                self.form.close()
            except RuntimeError:
                pass
        self.close()
