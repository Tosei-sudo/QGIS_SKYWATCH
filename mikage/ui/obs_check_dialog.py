"""
担当の点検と、閉じていない担当 (tsudo 2026-12-05, 観測記録の品質保証):

- CheckDialog: what 「点検して完了」 found on one's work on an image (shown only when
  something was found or left unchecked, or for 「点検のみ」)
  (core/obs/self_check.py), each finding shown on the map when chosen. No
  finding: 「完了」 (Enter); some: 「このまま完了」 with why (kept with the
  完了), or 「取消」 to put them right first (Esc, and Enter: a key pressed by
  habit does not let them through). First the things the AI's results settle
  (`aiContinuation.checkScore`, tsudo 2026-12-24 「一覧を見てから継続」), the least
  sure first, each shown on the map when chosen: 継続 with the 完了 unless
  taken out (then 未処理, a finding again).
- OpenWorkDialog: one's 担当 not closed (作業中・保留) — asked before
  recording on another image (each closed first: 点検して完了・ほかの人に
  渡す・手放す; 保留 is not closing), and at the start (QGIS closed half way:
  開いて続ける too). 手放す only for an image with none of one's records left
  (they would be left 作業中 with nobody to finish them). And before going
  to another image from a 担当 with one's records on it (tsudo 2026-12-05
  「担当をとって記録した場合はそこから離れられないような仕組みに」: the dock
  stays on it until it is 完了 or handed over).
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout, QWidget,
)

from ..core import time_display
from . import theme
from .docks import CANCEL, plain_label, plain_tip
from .fit import fit_text

#: The 点検 button's look, on the 分担 line and here (tsudo 2026-12-05: 「点検ボタンはちょっと目立たせよう」).
CHECK_STYLE = ("QToolButton, QPushButton { background: #2e7d32; color: white; font-weight: bold; border: 1px solid #1b5e20;"
               " border-radius: 3px; padding: 2px 10px; } QToolButton:disabled, QPushButton:disabled { background: #a5d6a7; }")

#: Why an OpenWorkDialog is shown (LEAVE: about to go to another image from a 担当 with one's records; tsudo 2026-12-05).
GATE, START, BACK_ONLINE, LEAVE = "gate", "start", "online", "leave"


def _when(ms: Optional[int]) -> str:
    return time_display.text(ms, "%m-%d %H:%M") if ms else ""


def _bold(label: QLabel) -> QLabel:
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    label.setWordWrap(True)
    return label


class CheckDialog(QDialog):
    """「点検: <画像>」: what goes 継続 by the AI's results, the findings, then 完了 / このまま完了 / 取消."""

    def __init__(self, result, parent: Optional[QWidget] = None, show: Optional[Callable] = None, look_only: bool = False):
        super().__init__(parent)
        #: 「点検のみ」 (the 分担 row's right-click): Enter closes it (完了 is still there, not the default).
        self.look_only = look_only
        fit_text(self)
        self.result = result
        self._show = show
        self.setWindowTitle(self.tr("点検: {name}").format(name=result.image_name or result.image_id))
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        self.matches_label = _bold(plain_label(QLabel()))
        self.matches_all = QCheckBox(self.tr("すべて"))
        self.matches_all.setToolTip(self.tr("一覧のすべてを継続にする・すべて外す"))
        head = QHBoxLayout()
        head.addWidget(self.matches_label, 1)
        head.addWidget(self.matches_all)
        layout.addLayout(head)
        self.matches = QListWidget()
        self.matches.setToolTip(self.tr("前後の画像の対象物と、確信度の高い AI の結果が一致したもの。選択すると地図に表示。\n"
                                        "チェックを外したものは継続にせず、未処理のまま残る"))
        for m in result.matches:
            item = QListWidgetItem(m.text)
            item.setData(Qt.ItemDataRole.UserRole, m)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.matches.addItem(item)
        for w in (self.matches_label, self.matches_all, self.matches):
            w.setVisible(bool(result.matches))
        layout.addWidget(self.matches, 2)
        self.lead = _bold(plain_label(QLabel()))
        layout.addWidget(self.lead)
        self.findings = QListWidget()
        # A long finding (ありえない移動 says when and who) wraps rather than runs off to the right.
        self.findings.setWordWrap(True)
        self.findings.currentItemChanged.connect(lambda item, _before: self._chosen(item))
        layout.addWidget(self.findings, 1)
        if result.skipped:
            skipped = plain_label(QLabel(self.tr("点検できなかったもの: {s}").format(s="、".join(result.skipped))))
            skipped.setWordWrap(True)
            theme.tint(skipped, "color: #6b7280;")
            layout.addWidget(skipped)
        reason_row = QHBoxLayout()
        self.reason_label = QLabel(self.tr("理由"))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText(self.tr("このまま完了する理由（任意。確認者向けに記録）"))
        reason_row.addWidget(self.reason_label)
        reason_row.addWidget(self.reason, 1)
        layout.addLayout(reason_row)
        buttons = QDialogButtonBox()
        self.done_button = QPushButton()
        self.done_button.setAutoDefault(False)
        buttons.addButton(self.done_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.cancel_button = buttons.addButton(self.tr("閉じる") if look_only else CANCEL, QDialogButtonBox.ButtonRole.RejectRole)
        self.cancel_button.setAutoDefault(False)
        # Enter: 完了 when nothing was found; else 取消 (neither the findings nor the AI's matches are let through by habit);
        # 点検だけ: closed.
        (self.done_button if result.clean and not look_only else self.cancel_button).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        #: What the 点検 comes to as the list is checked now.
        self.settled = result
        self._settle()
        if result.matches:
            self.resize(640, 480)  # (two lists)
        self.matches.itemChanged.connect(lambda _item: self._settle())
        self.matches.currentItemChanged.connect(lambda item, _before: self._chosen(item))
        self.matches_all.clicked.connect(lambda _on=False: self._check_all())

    def _match_items(self) -> list[QListWidgetItem]:
        return [self.matches.item(i) for i in range(self.matches.count())]

    def _check_all(self) -> None:
        """「すべて」: all of the matches in the list, or none when all are."""
        items = self._match_items()
        on = any(i.checkState() != Qt.CheckState.Checked for i in items)
        self.matches.blockSignals(True)
        try:
            for i in items:
                i.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        finally:
            self.matches.blockSignals(False)
        self._settle()

    def _settle(self) -> None:
        """The findings, the words and the buttons as the matches are checked now."""
        checked = [i.data(Qt.ItemDataRole.UserRole).object_id for i in self._match_items() if i.checkState() == Qt.CheckState.Checked]
        self.settled = result = self.result.settle(checked)
        n, k = len(result.findings), len(result.matches)
        self.matches_label.setText(self.tr("AI の一致で継続にする {k} 件（確信度の低い順）。選択すると地図に表示。異なるものはチェックを外す").format(k=k))
        self.matches_all.setCheckState(Qt.CheckState.Checked if k == self.matches.count() else
                                       Qt.CheckState.PartiallyChecked if k else Qt.CheckState.Unchecked)
        if n:
            lead = self.tr("注意 {n} 件。選択すると地図に表示。修正してから完了するか、理由を入力してこのまま完了").format(n=n)
        elif self.result.matches:
            lead = self.tr("他に注意なし（自分の記録 {n} 件を点検）").format(n=result.own_records)
        elif self.look_only and not result.skipped:
            lead = self.tr("注意なし（自分の記録 {n} 件を点検）").format(n=result.own_records)
        else:
            lead = self.tr("注意なし（自分の記録 {n} 件を点検）。完了可能").format(n=result.own_records)
        self.lead.setText(lead)
        self.findings.blockSignals(True)
        try:
            self.findings.clear()
            for f in result.findings:
                item = QListWidgetItem(f"［{f.label}］ {f.text}")
                item.setToolTip(plain_tip(f.text))
                item.setData(Qt.ItemDataRole.UserRole, f)
                item.setForeground(QColor("#b45309"))
                self.findings.addItem(item)
        finally:
            self.findings.blockSignals(False)
        for w in (self.findings, self.reason_label, self.reason):
            w.setVisible(bool(n))
        if k:
            self.done_button.setText((self.tr("{k} 件を継続して、このまま完了") if n else self.tr("{k} 件を継続して完了")).format(k=k))
        else:
            self.done_button.setText(self.tr("このまま完了") if n else self.tr("完了"))
        theme.tint(self.done_button, CHECK_STYLE if not n and not self.look_only else "")

    def _chosen(self, item: Optional[QListWidgetItem]) -> None:
        if item is not None and self._show is not None:
            self._show(item.data(Qt.ItemDataRole.UserRole))

    @property
    def note(self) -> str:
        """What the 完了 keeps: the findings counted, and why it went 完了 with them."""
        reason = self.reason.text().strip()
        return self.settled.summary() + (self.tr("。理由: {r}").format(r=reason) if reason else "")


class OpenWorkDialog(QDialog):
    """
    One's 担当 not closed. `rows`: their Assignment; `own_count(image_id)`:
    one's records on an image (None: not read, 手放す waits); `act(what, x,
    then)`: 'check', 'hand', 'release', 'open' done by the dock, `then()`
    once written (the row is then gone from here; none left: accepted).
    """

    def __init__(self, rows: Sequence, why: str, act: Callable, own_count: Callable[[str], Optional[int]],
                 target: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        fit_text(self)
        self.rows = list(rows)
        self.why = why
        self._act = act
        self._own_count = own_count
        self.busy = False
        self.setWindowTitle(self.tr("作業中の担当"))
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        if why == GATE:
            lead = self.tr("{target} で記録する前に、作業中の担当を閉じる（点検して完了・他の人に渡す・担当を解除）").format(target=target)
        elif why == LEAVE:
            lead = self.tr("{target} に移動する前に、自分の記録がある担当を閉じる（点検して完了・他の人に渡す）。閉じるまでこの画像から移動不可").format(
                target=target or self.tr("他の画像"))
        elif why == BACK_ONLINE:
            lead = self.tr("オフライン中に記録した画像を担当に設定。点検して完了するか、続ける場合は開く")
        else:
            lead = self.tr("前回から作業中の担当あり（QGIS が途中で終了した可能性）。開いて続けるか、点検して完了・他の人に渡す")
        self.lead = _bold(plain_label(QLabel(lead)))
        layout.addWidget(self.lead)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(lambda _r: self._update())
        self.list.itemDoubleClicked.connect(lambda _i: self.open_chosen())
        layout.addWidget(self.list, 1)
        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        row = QHBoxLayout()
        self.check_button = QPushButton(self.tr("点検して完了"))
        theme.tint(self.check_button, CHECK_STYLE)
        self.check_button.setToolTip(self.tr("自分の記録を点検して完了（注意がなければそのまま完了。注意があれば画面で表示）"))
        self.hand_button = QPushButton(self.tr("他の人に渡す…"))
        self.hand_button.setToolTip(self.tr("担当者を変更（記録はそのまま。続きは新しい担当者が点検して完了）"))
        self.release_button = QPushButton(self.tr("担当を解除"))
        self.release_button.setToolTip(self.tr("担当を解除（自分の記録がない画像のみ）"))
        self.open_button = QPushButton(self.tr("開く") if why in (GATE, LEAVE) else self.tr("開いて続ける"))
        self.open_button.setToolTip(self.tr("その画像を表示（担当はそのまま）"))
        for b in (self.check_button, self.hand_button, self.release_button, self.open_button):
            b.setAutoDefault(False)
            row.addWidget(b)
        row.addStretch(1)
        self.cancel_button = QPushButton(CANCEL if why == GATE else self.tr("この画像に残る") if why == LEAVE else self.tr("閉じる"))
        self.cancel_button.setAutoDefault(False)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.check_button.clicked.connect(lambda _on=False: self._do("check"))
        self.hand_button.clicked.connect(lambda _on=False: self.hand_chosen())
        self.release_button.clicked.connect(lambda _on=False: self._do("release"))
        self.open_button.clicked.connect(lambda _on=False: self.open_chosen())
        self.cancel_button.clicked.connect(lambda _on=False: self.reject())
        self.render()

    def render(self) -> None:
        at = max(0, self.list.currentRow())
        self.list.clear()
        for x in self.rows:
            n = self._own_count(x.image_id)
            count = self.tr("自分の記録 {n} 件").format(n=n) if n is not None else self.tr("記録を取得中…")
            item = QListWidgetItem(f"{x.label}    {x.status}    {self.tr('担当')} {_when(x.taken_at)}    {count}")
            self.list.addItem(item)
        if self.rows:
            self.list.setCurrentRow(min(at, len(self.rows) - 1))
        self._update()

    def chosen(self):
        r = self.list.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _update(self) -> None:
        x = self.chosen()
        for b in (self.check_button, self.hand_button, self.open_button):
            b.setEnabled(x is not None and not self.busy)
        n = self._own_count(x.image_id) if x is not None else None
        self.release_button.setEnabled(x is not None and not self.busy and n == 0)
        if x is not None and n:
            self.release_button.setToolTip(self.tr("自分の記録が {n} 件あるため解除不可（点検して完了か、他の人に渡す）").format(n=n))
        else:
            self.release_button.setToolTip(self.tr("担当を解除（自分の記録がない画像のみ）"))

    def say(self, text: str) -> None:
        self.note.setText(text)

    def _do(self, what: str, *args) -> None:
        x = self.chosen()
        if x is None or self.busy:
            return
        self.busy = True
        self._update()

        def then(ok: bool = True) -> None:
            if sip.isdeleted(self):  # (closed meanwhile: nothing waits for it any more)
                return
            self.busy = False
            if ok:
                self.rows = [r for r in self.rows if r.image_id != x.image_id]
            self.render()
            if not self.rows:
                self.accept()

        self._act(what, x, then, *args)

    def hand_chosen(self, to: Optional[str] = None) -> None:
        x = self.chosen()
        if x is None:
            return
        if to is None:
            to, ok = QInputDialog.getText(self, self.tr("他の人に渡す"), self.tr("{name} の新しい担当者（ユーザー名）").format(name=x.label))
            if not ok:
                return
        to = (to or "").strip()
        if to:
            self._do("hand", to)

    def open_chosen(self) -> None:
        x = self.chosen()
        if x is None:
            return
        self._act("open", x, lambda _ok=True: None)
        # The work goes on there: what was asked before (another image) is given up.
        self.reject()
