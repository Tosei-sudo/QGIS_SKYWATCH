"""
「最初の設定」 (tsudo, 2026-11-08): the first time the plugin starts in a QGIS
user profile (not after an update), a page asks for the person's roles (担当,
as many as they like: 2026-11-15), which decide the features shown in the
menus, the toolbar and the docks (core/roles.py) and which docks open (the
roles' examples of 「ドックのレイアウト」 together), and the things each person
may set for themselves:

* how the docks open: joined to the main window (as tabs) or each in its own
  window (floating, tsudo's wish);
* the recorder's name, the clicks a record takes, the 主たるチーム (core/users.py), the cursor
  position's notation, the look of the plugin's screens (標準 / スマート, ui/theme.py), the zone times are
  shown and typed in (時刻の表示: 日本時間 / UTC, core/time_display.py), the browser web pages open in (ブラウザ:
  the settings file's, the default browser or Google Chrome, core/browser.py).

The same page is in the menu (「担当と個人設定…」) to choose again.

First start or not: a mark in QgsSettings (`firstSetupDone`). A profile that
already holds any of the plugin's settings (it was used before this page came)
counts as set up, so updating never shows it.
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import QCoreApplication, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFormLayout, QGridLayout, QGroupBox, QLabel, QLineEdit,
    QMainWindow, QPushButton, QRadioButton, QVBoxLayout, QWidget,
)

from ..core import browser, roles as role_list, time_display
from ..core.coords import NOTATIONS
from ..qgis_io import browser_io, qsettings, roles_io, settings
from ..qgis_io.prefs import observations as obs_prefs
from . import theme
from .dock_layouts import DockLayoutStore, apply as apply_layout, float_docks, merged
from .docks import CANCEL
from .fit import fit_text

DONE_KEY = "firstSetupDone"
FLOATING_KEY = "docksFloating"
#: Off in the tests (conftest), where a page popping up in every plugin test would get in the way.
ENABLED = True

POINT_CHOICES = [(1, "1 点（位置だけ）"), (2, "2 点（後端 → 前端で長さ・向き）"), (3, "3 点（＋片側の側面で幅）"), (4, "4 点（＋両側の側面で幅）")]


def tr(text: str) -> str:
    return QCoreApplication.translate("Mikage", text)


# ---- what is kept --------------------------------------------------------

def is_first_start() -> bool:
    """
    Whether the page is to be shown now: not yet set up in this profile. A
    profile with any of the plugin's settings already (used before) is marked
    set up instead. Called before the plugin writes anything at start.
    """
    if qsettings.value(DONE_KEY, "") == "1":
        return False
    if qsettings.any_kept():
        mark_done()
        return False
    return True


def mark_done() -> None:
    qsettings.set_value(DONE_KEY, "1")


def docks_floating() -> bool:
    """「ドックを別ウィンドウで開く」: each dock in a window of its own instead of joined to the main window."""
    return qsettings.value(FLOATING_KEY, "") == "1"


def set_docks_floating(on: bool) -> None:
    qsettings.set_value(FLOATING_KEY, "1" if on else "0")


def roles() -> list[str]:
    """The roles (担当) ticked here last, by name ([] for none)."""
    return role_list.names_of(roles_io.stored_codes())


def set_roles(names: list[str]) -> None:
    """Keeps roles in this profile only (scripts and tests; the page sends them to the table too)."""
    roles_io.store_codes(role_list.codes_of(names))


# ---- the docks -----------------------------------------------------------

def use_roles(window: QMainWindow, docks: dict[str, QDockWidget], names: list[str], floating: bool) -> bool:
    """
    Opens the docks of the roles' layouts (「ドックのレイアウト」 of their names,
    together: dock_layouts.merged); with `floating`, each in a window of its
    own unless the layout is one saved with its own floating windows. Without
    any layout (管理者 only, or none), only `floating` applies.
    """
    store = DockLayoutStore()
    layouts = store.all()
    found = [n for n in names if n in layouts]
    layout = merged([layouts[n] for n in found]) if found else None
    if layout is not None:
        apply_layout(window, docks, layout)
        store.last = found[0] if len(found) == 1 else ""
    if floating and not (layout and layout.get("floating")):
        float_docks(window, docks)
    return layout is not None


def _saved_floating(names: list[str]) -> bool:
    """Whether a layout of the roles is one saved with its own floating windows (kept as saved)."""
    layouts = DockLayoutStore().all()
    return any((layouts.get(n) or {}).get("floating") for n in names)


# ---- the page ------------------------------------------------------------

class FirstSetupDialog(QDialog):
    """
    「最初の設定」 / 「担当と個人設定」: the role, how the docks open, and the
    person's own settings. `docks` gives the plugin's docks (name → dock).
    """

    def __init__(self, window: QMainWindow, docks: Callable[[], dict], first: bool = False,
                 observation_dock: Callable[[], Optional[QWidget]] = lambda: None,
                 coordinates: Callable[[], Optional[object]] = lambda: None,
                 open_settings: Optional[Callable[[], None]] = None, keeper: Optional[roles_io.RoleKeeper] = None,
                 all_docks: Optional[Callable[[], dict]] = None, text_assist: Optional[object] = None,
                 practise: Optional[Callable[[], None]] = None, team_keeper: Optional[object] = None,
                 recorder_keeper: Optional[object] = None, parent: QWidget | None = None):
        super().__init__(parent or window)
        fit_text(self)
        self.setObjectName("SatObsFirstSetup")
        self.window_ = window
        self.docks = docks
        #: Every dock, the ones of features put away too (`docks`: those the roles have; the same by default).
        self.all_docks = all_docks or docks
        self.first = first
        self.observation_dock = observation_dock
        self.coordinates = coordinates
        #: 生成 AI (qgis_io/text_assist_io.TextAssistant), for its switch (opt-in).
        self.text_assist = text_assist
        #: The roles in use and their table (None: kept in this profile only).
        self.keeper = keeper
        #: 主たるチーム (qgis_io/users_io.TeamKeeper; None: not offered).
        self.team_keeper = team_keeper
        #: 記録者名 (qgis_io/users_io.RecorderKeeper; None: kept in this profile only).
        self.recorder_keeper = recorder_keeper
        self.setWindowTitle(tr("最初の設定") if first else tr("担当と個人設定"))
        layout = QVBoxLayout(self)
        intro = QLabel(tr("MIKAGE へようこそ。担当と使い方を選択\nあとでメニュー「担当と個人設定…」から変更可能") if first else
                       tr("担当を変えると、メニュー・ツールバー・ドックに出る機能が変わる"))
        # (Its lines broken by hand: see the roles below.)
        layout.addWidget(intro)

        # 担当: as many as the person works in (core/roles.ROLES).
        roles_box = QGroupBox(tr("担当（複数選択）"))
        box = QVBoxLayout(roles_box)
        # One row a role: the box, and what the role is for beside it. No text here wraps: a dialog
        # (a window of its own) is not made taller for wrapped lines, which then draw over one another.
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        box.addLayout(grid)
        self.role_checks: dict[str, QCheckBox] = {}
        layouts = DockLayoutStore().all()
        titles = {n: d.windowTitle() for n, d in self.all_docks().items()}
        for role in role_list.ROLES:
            check = QCheckBox(role.name)
            entry = layouts.get(role.name) or {}
            opened = [titles[e["name"]] for g in entry.get("groups", []) for e in g.get("docks", []) if e.get("name") in titles and e.get("visible", True)]
            opened += [titles[e["name"]] for e in entry.get("floating", []) if e.get("name") in titles and e.get("visible", True)]
            check.setToolTip(tr("開くドック: {0}").format("、".join(opened)) if opened else "")
            check.toggled.connect(self._touched)
            hint = QLabel(tr(role.hint))
            hint.setToolTip(check.toolTip())
            row = len(self.role_checks)
            grid.addWidget(check, row, 0)
            grid.addWidget(hint, row, 1)
            self.role_checks[role.name] = check
        self._show_roles(self._current_names())
        self.touched = False
        rule = QLabel(tr("チェックした担当で使う機能だけを、メニュー・ツールバー・ドックのボタンに表示\nどれも選ばないときは、管理者の機能のほかはすべて表示"))
        box.addSpacing(6)
        box.addWidget(rule)
        self.where = QLabel()
        box.addWidget(self.where)
        self.relayout = QCheckBox(tr("チェックした担当のドックで開き直す（ツールバーのボタンは担当に合わせて変わる）"))
        self.relayout.setChecked(True)
        box.addWidget(self.relayout)
        layout.addWidget(roles_box)
        if keeper is not None:
            # Read from the table while the page is open (another PC's choice): shown unless already changed here.
            keeper.changed.connect(self._roles_read)
        self._show_where()

        # How the docks open.
        docks_box = QGroupBox(tr("ドックの表示"))
        docks_layout = QVBoxLayout(docks_box)
        self.joined = QRadioButton(tr("メイン画面に連結（タブでまとめる）"))
        self.floating = QRadioButton(tr("別ウィンドウで表示（ドックごとに独立したウィンドウ。別の画面にも配置可能）"))
        group = QButtonGroup(self)
        group.addButton(self.joined)
        group.addButton(self.floating)
        (self.floating if docks_floating() else self.joined).setChecked(True)
        docks_layout.addWidget(self.joined)
        docks_layout.addWidget(self.floating)
        layout.addWidget(docks_box)

        # The person's own settings.
        own_box = QGroupBox(tr("個人の設定"))
        form = QFormLayout(own_box)
        self.recorder = QLineEdit(settings.recorder_shown())
        self.recorder.setPlaceholderText(tr("空欄なら Windows のユーザー名"))
        where = recorder_keeper.where_kept() if recorder_keeper is not None else ""
        self.recorder.setToolTip(tr("観測記録に付ける名前。既定は Windows のユーザー名") + (f"\n{tr(where)}" if where else ""))
        form.addRow(tr("記録者名"), self.recorder)
        self.points = QComboBox()
        for n, label in POINT_CHOICES:
            self.points.addItem(tr(label), n)
        self.points.setCurrentIndex(max(0, obs_prefs.point_count_setting() - 1))
        form.addRow(tr("観測記録のクリック数"), self.points)
        # 主たるチーム (tsudo 2026-12-09, core/users.py): one of one's teams, in a shared table.
        self.team = QComboBox()
        self.team.setToolTip(tr("自分が主に入っているチーム。観測記録の二重確認（担当を完了したとき確認待ちにするか）は"
                                "このチームとその上のチームの設定で決まる。新しい撮像依頼のチームの初期値にもなる"))
        self.team_note = QLabel()
        self._team_groups: Optional[list] = None
        self._show_teams()
        if team_keeper is not None:
            form.addRow(tr("主たるチーム"), self.team)
            form.addRow("", self.team_note)
            self._read_teams()
            config_changed = getattr(team_keeper.context, "configChanged", None)
            if config_changed is not None:
                # The first start: the settings file read while the page is open.
                config_changed.connect(self._read_teams)
        self.notation = QComboBox()
        for id_, label, _ in NOTATIONS:
            self.notation.addItem(tr(label), id_)
        from .coordinate_box import cursor_notation

        self.notation.setCurrentIndex(max(0, self.notation.findData(cursor_notation())))
        form.addRow(tr("カーソル位置の表記"), self.notation)
        # 画面の見た目 (tsudo 2026-12-08 「標準/スマートにしようか」): 標準 unless chosen.
        self.look = QComboBox()
        for id_, label in theme.LOOKS:
            self.look.addItem(tr(label), id_)
        self.look.setCurrentIndex(max(0, self.look.findData(theme.look())))
        self.look.setToolTip(tr("このプラグインのドックと画面の見た目。標準: これまでどおり。スマート: 見出しを紺に、"
                                "一覧や入力欄を白いカードにした見た目。QGIS の暗いテーマにも合わせる。QGIS の画面は変えない"))
        form.addRow(tr("画面の見た目"), self.look)
        # 時刻の表示 (tsudo 2026-12-15 「日本時間とUTCで個人で切り替えられるように」): 日本時間 unless chosen.
        self.time_zone = QComboBox()
        for id_, label in time_display.CHOICES:
            self.time_zone.addItem(tr(label), id_)
        self.time_zone.setCurrentIndex(max(0, self.time_zone.findData(settings.time_zone_choice())))
        self.time_zone.setToolTip(tr("画面の日時と、日時の入力欄の時刻。UTC では日時の後ろに「UTC」が付く。"
                                     "ファイル・通報の書式・Esri に書く値と、撮像依頼の時間帯（日本時間）は変わらない"))
        form.addRow(tr("時刻の表示"), self.time_zone)
        # ブラウザ (tsudo 2026-12-19: Windows' default browser cannot be changed from Edge, and dashboards are wanted in Chrome):
        # the settings file's unless chosen.
        self.browser = QComboBox()
        here = bool(browser_io.find_chrome())
        for id_, label in browser.CHOICES:
            if not id_:
                label = f"{label}（{browser.label_of(browser_io.config_choice())}）"
            elif id_ == browser.CHROME and not here:
                label = f"{label}（この PC になし）"
            self.browser.addItem(tr(label), id_)
        self.browser.setCurrentIndex(max(0, self.browser.findData(browser_io.person_choice())))
        self.browser.setToolTip(tr("統合データ分析・ダッシュボード・新着画像、ヘルプの「ブラウザで開く」、参考情報や分類体系のリンクを開くブラウザ。"
                                   "Google Chrome は Windows の既定のブラウザが Edge のままでも MIKAGE が起動して開く（この PC にないときは"
                                   "既定のブラウザ）。メールとフォルダは Windows のまま"))
        form.addRow(tr("ブラウザ"), self.browser)
        # 生成 AI (tsudo 2026-11-21: 「生成AIの機能はオプトインにしよう」): off until turned on here.
        self.ai = QCheckBox(tr("使う（文章の手伝い・ミカゲと話す。この PC で動く生成 AI）"))
        self.ai.setChecked(text_assist is not None and text_assist.enabled)
        self._ai_offered()
        if text_assist is not None:
            # The settings file read while the page is open (the first start): offered once it has a model.
            text_assist.changed.connect(self._ai_offered)
        form.addRow(tr("生成 AI の機能"), self.ai)
        layout.addWidget(own_box)

        if open_settings is not None:
            source = QPushButton(tr("設定ファイルの指定・接続の認証…"))
            source.setToolTip(tr("メニュー「設定…」と同じ画面"))
            source.clicked.connect(lambda: open_settings())
            layout.addWidget(source, 0, Qt.AlignmentFlag.AlignLeft)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("この設定で開始") if first else tr("適用"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("あとで") if first else CANCEL)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        if first and practise is not None:
            # 練習モード (features/training.py): the roles chosen, then the practice data before the production's.
            self.practise = buttons.addButton(tr("この設定で練習を開始"), QDialogButtonBox.ButtonRole.ActionRole)
            self.practise.setToolTip(tr("練習用のデータで MIKAGE を試用（本番には書き込まない）"))
            self.practise.clicked.connect(lambda: (self.accept(), QTimer.singleShot(0, practise)))
        layout.addWidget(buttons)
        self.finished.connect(lambda _r: mark_done())

    # ---- 主たるチーム ----------------------------------------------------------------------

    def _read_teams(self, *_args) -> None:
        keeper = self.team_keeper
        if keeper is None:
            return
        if keeper.read_teams(self._teams_read, self._teams_failed):
            self.team_note.setText(tr("チームを読み込み中…"))
        else:
            self._team_groups = None
            self._show_teams(tr("チームの表が未設定のため、チームは選択不可"))

    def _teams_read(self, groups: list) -> None:
        try:
            self._team_groups = list(groups)
            self._show_teams()
        except RuntimeError:  # the page closed meanwhile
            pass

    def _teams_failed(self, message: str) -> None:
        try:
            self._show_teams(tr("チームは読み込み不可（今の主たるチームのまま）: {0}").format(message))
        except RuntimeError:
            pass

    def _show_teams(self, problem: str = "") -> None:
        """The choices: 決めない and one's teams (those one is in and those above), the current one kept even when not among them."""
        from ..core.request.api import find_group, mine, same

        chosen = self.team.currentData() if self.team.count() else (self.team_keeper.primary if self.team_keeper is not None else "")
        groups = self._team_groups
        names = [] if groups is None else [n for n in mine(groups, self.team_keeper.user()) if find_group(groups, n).active]
        self.team.blockSignals(True)
        self.team.clear()
        self.team.addItem(tr("（決めない）"), "")
        for n in names:
            self.team.addItem(n, n)
        if chosen and not any(same(chosen, n) for n in names):
            self.team.addItem(tr("{0}（所属していない・表になし）").format(chosen) if groups is not None else chosen, chosen)
        self.team.setCurrentIndex(next((i for i in range(1, self.team.count()) if same(self.team.itemData(i), chosen)), 0)
                                  if chosen else 0)
        self.team.blockSignals(False)
        self.team.setEnabled(groups is not None)
        if problem:
            text = problem
        elif groups is None:
            text = ""
        elif not names:
            text = tr("自分が入っているチームなし（撮像依頼 ▸ チーム… でメンバーに追加）")
        else:
            text = tr("決めないときは、入っているチームのどれかが二重確認なら確認待ち")
        where = self.team_keeper.where_kept() if self.team_keeper is not None else ""
        self.team_note.setText("\n".join(t for t in (text, tr(where)) if t))
        self.team_note.setToolTip(tr("前回送れなかった理由: {0}").format(self.team_keeper.failure)
                                  if self.team_keeper is not None and self.team_keeper.failure else "")

    def chosen_team(self) -> str:
        return (self.team.currentData() or "").strip()

    def _ai_offered(self) -> None:
        """「生成 AI の機能」 can be turned on only when the settings give a task a model."""
        configured = self.text_assist is not None and self.text_assist.configured
        self.ai.setEnabled(configured)
        self.ai.setToolTip(tr("使うと、備考を整える・依頼文から下書き・ミカゲと話すなどが出る（モデルは使うときに読み込む）")
                           if configured else tr("生成 AI のモデルが未設定（管理者に連絡: textAssist）［E703］"))

    def _current_names(self) -> list[str]:
        return self.keeper.names if self.keeper is not None else roles()

    def _show_roles(self, names: list[str]) -> None:
        for name, check in self.role_checks.items():
            check.blockSignals(True)
            check.setChecked(name in names)
            check.blockSignals(False)

    def _touched(self, *_args) -> None:
        self.touched = True

    def _roles_read(self) -> None:
        if not self.touched:
            self._show_roles(self._current_names())
        self._show_where()

    def _show_where(self) -> None:
        if self.keeper is not None:
            self.where.setText(tr(self.keeper.where_kept()))
            # Why it could not be sent (a server's message can be long): on the mouse.
            self.where.setToolTip(tr("前回送れなかった理由: {0}").format(self.keeper.failure) if self.keeper.failure else "")
            self.where.setVisible(True)
        else:
            self.where.setVisible(False)

    def chosen_roles(self) -> list[str]:
        """The roles ticked, by name, in the order offered."""
        return [n for n, b in self.role_checks.items() if b.isChecked()]

    def accept(self) -> None:
        self.save()
        super().accept()

    def save(self) -> None:
        """Keeps the choices and applies them: the docks, the recorder, the clicks, the notation, the look, the zone and the browser."""
        names = self.chosen_roles()
        floating = self.floating.isChecked()
        was_floating = docks_floating()
        # The roles first: the docks they do not use are put away before the others are laid out.
        if self.keeper is not None:
            self.keeper.choose(role_list.codes_of(names))
        else:
            set_roles(names)
        set_docks_floating(floating)
        every = self.all_docks()
        if was_floating and not floating:
            # Back from windows: each joined to the main window again (where it was docked last).
            for dock in every.values():
                dock.setFloating(False)
        laid_out = self.relayout.isChecked() and names and use_roles(self.window_, self.docks(), names, False)
        if floating and not (laid_out and _saved_floating(names)):
            # Every dock (the ones put away too, so they open as windows when the roles have them again).
            float_docks(self.window_, every)
        # The recorder and the clicks, also in an open 「観測記録」.
        obs = self.observation_dock()
        recorder = self.recorder.text().strip()
        if obs is not None and hasattr(obs, "set_observer"):
            obs.set_observer(recorder)
        elif self.recorder_keeper is not None:
            self.recorder_keeper.choose(recorder)
        else:
            settings.set_recorder(recorder)
        if self.team_keeper is not None and self.team.isEnabled():
            self.team_keeper.choose(self.chosen_team())
        if self.text_assist is not None and self.ai.isEnabled():
            self.text_assist.set_enabled(self.ai.isChecked())
        n = int(self.points.currentData())
        obs_prefs.set_point_count(n)
        if obs is not None and hasattr(obs, "use_points"):
            obs.use_points(n)
        notation = self.notation.currentData()
        coordinates = self.coordinates()
        if coordinates is not None and hasattr(coordinates, "set_notation"):
            coordinates.set_notation(notation)
        else:
            from .coordinate_box import set_cursor_notation

            set_cursor_notation(notation)
        theme.set_look(self.look.currentData())
        settings.set_time_zone_choice(self.time_zone.currentData())
        browser_io.set_person_choice(self.browser.currentData())
        mark_done()
