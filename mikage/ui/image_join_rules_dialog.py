"""
「結合ルール…」 (tsudo 2026-12-09, core/image_join_rules.py): the rules of `imageJoinRules` (TBL_IMAGE_JOIN_RULE) in a
list, their form, and 「試す」 (a rule laid on the image catalog's list as it is: which scenes it joins). Changed by the
administrators (the menu entry is theirs); the teams pick the rules they use in 「チーム…」 (計画担当).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableView, QVBoxLayout,
)

from . import theme
from ..core.esri import EsriError
from ..core.image_join_rules import (
    NAME_MAX, WITHIN_MAX, JoinRule, check_rule, delete_rules, load_rules, names_of, order_changes, rule_joins,
    rename_rule, same_keys_of, save_rule,
)
from ..core.request.api import load_groups
from ..qgis_io.catalog_io import footprints_overlap
from ..qgis_io.tasks import run_task
from .docks import ask_no, plain_label, plain_tip
from .fit import fit_text

COLUMNS = ("名前", "カタログ", "センサー", "同じ属性", "連続", "間隔", "範囲", "状態", "使うチーム", "メモ")
IN_USE, STOPPED = "使用中", "使用停止"


class JoinRuleForm(QDialog):
    """One rule: its name, where it applies, what the scenes share, what goes up, how close in time, in use, note."""

    def __init__(self, rules: Sequence[JoinRule], rule: Optional[JoinRule] = None, catalogs: Sequence[str] = (), parent=None):
        super().__init__(parent)
        fit_text(self)
        self.rules = list(rules)
        self.original = rule
        self.setWindowTitle(self.tr("新しい結合ルール") if rule is None else self.tr("結合ルールの編集"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.name = QLineEdit(rule.name if rule else "")
        self.name.setMaxLength(NAME_MAX)
        self.name.setPlaceholderText(self.tr("ALOS-2 ストリップ など"))
        self.name.setToolTip(self.tr("チームの「結合ルール」に出る名前"))
        form.addRow(self.tr("名前"), self.name)
        self.catalog = QComboBox()
        self.catalog.setEditable(True)
        self.catalog.addItem(self.tr("（すべてのカタログ）"), "")
        for c in catalogs:
            self.catalog.addItem(c, c)
        current = rule.catalog if rule else ""
        if current and self.catalog.findData(current) < 0:
            self.catalog.addItem(current, current)
        self.catalog.setCurrentIndex(max(0, self.catalog.findData(current)))
        self.catalog.setToolTip(self.tr("このルールを当てる画像カタログ（設定ファイルの名前）。すべてなら空"))
        form.addRow(self.tr("カタログ"), self.catalog)
        self.sensors = QLineEdit(", ".join(rule.sensors) if rule else "")
        self.sensors.setPlaceholderText(self.tr("空ならすべて。ALOS-2, ASNARO-2 のようにカンマ区切り"))
        form.addRow(self.tr("センサー"), self.sensors)
        self.same = QLineEdit(rule.same_text() if rule else "sensor")
        self.same.setPlaceholderText(self.tr("sensor, id:20"))
        self.same.setToolTip(self.tr("同じ撮像のシーンで同じになる属性をカンマ区切りで。sensor（センサー）・id（画像 ID）か属性名。"
                                     "「id:20」は前の 20 文字だけ比べる"))
        form.addRow(self.tr("同じ属性"), self.same)
        self.consecutive = QLineEdit(rule.consecutive if rule else "")
        self.consecutive.setPlaceholderText(self.tr("FRAME_NO（空なら見ない）"))
        self.consecutive.setToolTip(self.tr("シーンごとに決まった数ずつ増える属性（フレーム番号など）。隣のシーンとの差が下の数のときだけつなぐ"))
        self.step = QDoubleSpinBox()
        self.step.setDecimals(3)
        self.step.setRange(0.001, 1_000_000)
        self.step.setValue(rule.step if rule else 1.0)
        self.step.setToolTip(self.tr("連続とみなす差"))
        row = QHBoxLayout()
        row.addWidget(self.consecutive, 1)
        row.addWidget(QLabel(self.tr("差")))
        row.addWidget(self.step)
        form.addRow(self.tr("連続する属性"), row)
        self.within = QDoubleSpinBox()
        self.within.setDecimals(1)
        self.within.setRange(0.1, WITHIN_MAX)
        self.within.setSuffix(self.tr(" 分"))
        self.within.setValue(rule.within_min if rule else 10.0)
        self.within.setToolTip(self.tr("隣り合うシーンの撮像日時の差がこれ以下ならつなぐ"))
        form.addRow(self.tr("隣のシーンとの差"), self.within)
        self.overlap = QCheckBox(self.tr("範囲が重なるシーンだけつなぐ"))
        self.overlap.setChecked(rule.overlap if rule else False)
        self.overlap.setToolTip(self.tr("前のシーンと範囲（フットプリント）が重なる部分があるときだけつなぐ。接するだけ・範囲のないシーンは対象外"))
        form.addRow(self.tr("範囲"), self.overlap)
        self.active = QCheckBox(self.tr("使用中（チームで選べ、画像を開くときに当てる）"))
        self.active.setChecked(rule.active if rule else True)
        form.addRow(self.tr("状態"), self.active)
        self.note = QPlainTextEdit(rule.note if rule else "")
        self.note.setFixedHeight(56)
        form.addRow(self.tr("メモ"), self.note)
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
        self.resize(520, self.sizeHint().height())

    def catalog_text(self) -> str:
        text = self.catalog.currentText().strip()
        data = self.catalog.currentData()
        if data is not None and self.catalog.itemText(self.catalog.currentIndex()) == text:
            return str(data)
        return "" if text == self.tr("（すべてのカタログ）") else text

    def rule(self) -> tuple[JoinRule, list[str]]:
        """The rule as the form says, and what is wrong with what was typed."""
        o = self.original
        same, problems = same_keys_of(self.same.text())
        rule = JoinRule(name=self.name.text().strip(), same=same, catalog=self.catalog_text(), sensors=names_of(self.sensors.text()),
                        consecutive=self.consecutive.text().strip(), step=float(self.step.value()),
                        within_min=float(self.within.value()), overlap=self.overlap.isChecked(), active=self.active.isChecked(),
                        order=o.order if o else None, note=self.note.toPlainText().strip(),
                        object_ids=o.object_ids if o else ())
        return rule, problems

    def _accept(self) -> None:
        rule, problems = self.rule()
        problems += check_rule(rule, [r for r in self.rules if r is not self.original])
        if problems:
            self.problem.setText("、".join(problems))
            return
        self.accept()


class JoinRulesDialog(QDialog):
    """The rules: the list, 新規・編集・上へ・下へ・削除 and 試す."""

    def __init__(self, context, listed: Callable[[], list] = lambda: [], changed: Callable[[], None] = lambda: None, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.context = context
        #: The image catalog's list as it is (「試す」).
        self.listed = listed
        #: The teams (「使うチーム」 of each rule), read with the rules; [] when there is no teams table.
        self.groups: list = []
        #: Told when the rules changed (the rules in use read again).
        self.changed = changed
        self.rules: list[JoinRule] = []
        self.rows: list[JoinRule] = []
        self.task = None
        self.note = ""
        self.setWindowTitle(self.tr("結合ルール"))
        self.resize(900, 420)
        layout = QVBoxLayout(self)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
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
        self.result = plain_label(QLabel())
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result)
        row = QHBoxLayout()
        self.add_button = QPushButton(self.tr("新規…"))
        self.add_button.clicked.connect(lambda: self.add())
        self.edit_button = QPushButton(self.tr("編集…"))
        self.edit_button.clicked.connect(lambda: self.edit())
        self.up_button = QPushButton(self.tr("上へ"))
        self.up_button.setToolTip(self.tr("先に当てる（1 つのシーンは先に当てたルールでまとまる）"))
        self.up_button.clicked.connect(lambda: self.move(-1))
        self.down_button = QPushButton(self.tr("下へ"))
        self.down_button.clicked.connect(lambda: self.move(1))
        self.delete_button = QPushButton(self.tr("削除…"))
        self.delete_button.clicked.connect(lambda: self.delete())
        self.try_button = QPushButton(self.tr("試す"))
        self.try_button.setToolTip(self.tr("選んだルール（選んでいなければ使用中のすべて）を、画像カタログの今の一覧に当てて、まとまるシーンを表示"))
        self.try_button.clicked.connect(lambda: self.try_rules())
        for b in (self.add_button, self.edit_button, self.up_button, self.down_button, self.delete_button, self.try_button):
            row.addWidget(b)
        row.addStretch(1)
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.run())
        row.addWidget(self.reload_button)
        close = QPushButton(self.tr("閉じる"))
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        self.render()

    @property
    def source(self):
        return getattr(self.context.config, "image_join_rules", None)

    def catalogs(self) -> list[str]:
        names: list[str] = []
        for c in getattr(self.context.config, "image_catalogs", None) or []:
            for n in (getattr(c, "group", None), getattr(c, "label", None)):
                if n and n not in names:
                    names.append(n)
        return names

    # ---- reading and showing ----

    def run(self) -> None:
        if self.task is not None:
            return
        source = self.source
        if source is None:
            self.render()
            return
        client = self.context.esri()
        store = next((st for st in getattr(self.context.config, "request_stores", None) or [] if getattr(st, "groups", None)), None)
        self.status.setText(self.tr("結合ルールを取得中…"))

        def work(task):
            rules = load_rules(client, source, None, task.isCanceled)
            try:
                groups = load_groups(client, store.groups, store.group_fields, None, task.isCanceled) if store is not None else []
            except EsriError:
                groups = None
            return rules, groups

        def done(read) -> None:
            self.task = None
            self.rules, groups = list(read[0]), read[1]
            self.groups = groups or []
            if groups is None:
                self.note = self.tr("チームの表は読み込み不可（使うチームは出ない）")
            self.render()

        def failed(message: str) -> None:
            self.task = None
            self.note = ""
            self.status.setText(self.tr("取得に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("結合ルールの取得"), work, done, failed)
        self._update_buttons()

    def users_of(self, rule: JoinRule) -> list[str]:
        return [g.name for g in self.groups if any(n.strip().casefold() == rule.name.strip().casefold() for n in g.join_rules)]

    def render(self) -> None:
        chosen = {r.name.casefold() for r in self.selected()}
        self.model.clear()
        self.model.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.rows = list(self.rules)
        for r in self.rows:
            cells = [r.name, r.catalog or self.tr("すべて"), ", ".join(r.sensors) or self.tr("すべて"), r.same_text(),
                     self.tr("{f} が {s} ずつ").format(f=r.consecutive, s=f"{r.step:g}") if r.consecutive else "",
                     self.tr("{m} 分以内").format(m=f"{r.within_min:g}"), self.tr("重なるものだけ") if r.overlap else "",
                     IN_USE if r.active else STOPPED, "、".join(self.users_of(r)), r.note]
            items = [QStandardItem(c) for c in cells]
            items[0].setToolTip(plain_tip(r.text()))
            items[9].setToolTip(plain_tip(r.note))
            if not r.active:
                for item in items:
                    item.setForeground(QBrush(QColor("#6b7280")))
            self.model.appendRow(items)
        for n, r in enumerate(self.rows):
            if r.name.casefold() in chosen:
                self.table.selectRow(n)
        if self.source is None:
            text = self.tr("結合ルールの表が未設定（管理者に連絡: imageJoinRules）［E703］")
        else:
            text = self.tr("結合ルール {n} 件（使用中 {m} 件）。チームごとに使うルールは「撮像依頼 ▸ チーム…」で選ぶ").format(
                n=len(self.rules), m=sum(1 for r in self.rules if r.active))
        self.status.setText("。".join(t for t in (self.note, text) if t))
        self.note = ""
        self._update_buttons()

    def selected(self) -> list[JoinRule]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.rows[n] for n in rows if 0 <= n < len(self.rows)]

    def _update_buttons(self) -> None:
        idle, ready = self.task is None, self.source is not None
        chosen = self.selected()
        one = len(chosen) == 1
        at = self.rows.index(chosen[0]) if one else -1
        self.add_button.setEnabled(idle and ready)
        self.edit_button.setEnabled(idle and one)
        self.up_button.setEnabled(idle and one and at > 0)
        self.down_button.setEnabled(idle and one and 0 <= at < len(self.rows) - 1)
        self.delete_button.setEnabled(idle and bool(chosen))
        self.try_button.setEnabled(bool(self.rules))
        self.reload_button.setEnabled(idle and ready)

    # ---- 試す ----

    def try_rules(self) -> str:
        """The chosen rules (else every one in use) laid on the catalog's list: which scenes they join, in words."""
        rules = [replace(r, active=True) for r in self.selected()] or [r for r in self.rules if r.active]
        records = list(self.listed() or [])
        if not records:
            text = self.tr("画像カタログの一覧が空（先に検索して、試したいシーンを一覧に出す）")
        else:
            joins = rule_joins(rules, records, overlaps=footprints_overlap)
            if not joins:
                text = self.tr("一覧の {n} 件のうち、まとまるシーンなし").format(n=len(records))
            else:
                lines = [self.tr("一覧の {n} 件から {k} 組（一覧にあるシーンだけで数える。開くとカタログから残りのシーンも読む）").format(
                    n=len(records), k=len(joins))]
                for j in joins[:20]:
                    lines.append(self.tr("・{r}: {s}（{n} シーン、先頭 {t}）").format(r=j.rule, s="、".join(j.scenes), n=len(j.scenes), t=j.id))
                if len(joins) > 20:
                    lines.append(self.tr("ほか {n} 組").format(n=len(joins) - 20))
                text = "\n".join(lines)
        self.result.setText(text)
        return text

    # ---- 新規・編集・上へ・下へ・削除 ----

    def _form(self, rule: Optional[JoinRule] = None) -> JoinRuleForm:
        self.form = JoinRuleForm(self.rules, rule, self.catalogs(), self)
        return self.form

    def _save(self, rule: JoinRule, what: str, original: Optional[JoinRule] = None) -> None:
        """Saves a rule; `original`: as it was read into the form (its name then, for the teams that use it)."""
        source, client = self.source, self.context.esri()
        before = original.name if original is not None else ""

        def work(_task):
            saved = save_rule(client, source, rule, original=original)
            return (saved, *(rename_rule(client, source, before, saved.name) if before and before != saved.name else ({}, [])))

        def done(result) -> None:
            self.task = None
            saved, moved, problems = result
            parts = [what.format(n=saved.name)]
            if moved:
                parts.append(self.tr("{n} チームに新しい名前を反映").format(n=sum(moved.values())))
            if problems:
                parts.append(self.tr("新しい名前を反映できず: {m}").format(m="、".join(problems)))
            self.note = "・".join(parts)
            self.changed()
            self.run()

        def failed(message: str) -> None:
            self.task = None
            self.status.setText(self.tr("保存に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("結合ルールの保存"), work, done, failed)
        self._update_buttons()

    def add(self) -> Optional[JoinRuleForm]:
        if self.task is not None or self.source is None:
            return None
        form = self._form()

        def save() -> None:
            rule, _p = form.rule()
            last = max([r.order for r in self.rules if r.order is not None] or [0.0])
            self._save(replace(rule, order=last + 1), self.tr("「{n}」を追加"))

        form.accepted.connect(save)
        form.open()
        return form

    def edit(self) -> Optional[JoinRuleForm]:
        chosen = self.selected()
        if len(chosen) != 1 or self.task is not None:
            return None
        form = self._form(chosen[0])

        def save() -> None:
            rule, _p = form.rule()
            self._save(rule, self.tr("「{n}」を保存"), chosen[0])

        form.accepted.connect(save)
        form.open()
        return form

    def move(self, step: int) -> None:
        chosen = self.selected()
        if len(chosen) != 1:
            return
        rules = list(self.rows)
        at = rules.index(chosen[0])
        to = at + step
        if not 0 <= to < len(rules):
            return
        rules[at], rules[to] = rules[to], rules[at]
        changes = order_changes(rules)
        # (Only the order written: the rest may have been changed on another PC since.)
        before = {r.object_ids: r for r in rules}
        source, client = self.source, self.context.esri()

        def work(_task):
            return [save_rule(client, source, r, original=before[r.object_ids]) for r in changes]

        def done(_saved) -> None:
            self.task = None
            self.changed()
            self.run()

        def failed(message: str) -> None:
            self.task = None
            self.status.setText(self.tr("並べ替えに失敗: {m}").format(m=message))
            self._update_buttons()

        self.rules = rules
        self.task = run_task(self.tr("結合ルールの並べ替え"), work, done, failed)
        self.render()

    def delete(self, ask: bool = True) -> None:
        chosen = self.selected()
        if not chosen:
            return
        used = [g for r in chosen for g in self.users_of(r)]
        text = self.tr("結合ルール {n} 件（{names}）を削除する。").format(n=len(chosen), names="、".join(r.name for r in chosen))
        if used:
            text += self.tr("チーム（{t}）が使っている。削除するとそのチームでは結合しなくなる（使用停止なら「編集…」）").format(
                t="、".join(dict.fromkeys(used)))
        if ask and not ask_no(self, self.tr("結合ルールの削除"), text, yes=self.tr("削除")):
            return
        source, client = self.source, self.context.esri()

        def done(_n) -> None:
            self.task = None
            self.note = self.tr("{n} 件を削除").format(n=len(chosen))
            self.changed()
            self.run()

        def failed(message: str) -> None:
            self.task = None
            self.status.setText(self.tr("削除に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("結合ルールの削除"), lambda _task: delete_rules(client, source, chosen), done, failed)
        self._update_buttons()
