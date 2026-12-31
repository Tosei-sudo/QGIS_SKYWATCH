"""
組織台帳's pieces (core/organizations.py, qgis_io/organizations_io.OrgLedger):

- `OrgForm`: an organisation's attributes (the 「組織」 dock's, and a new one's
  from 「新しい組織…」);
- `OrgPickDialog`: an organisation chosen by its name, English name, よみがな or
  other name, in its tree (or a new one made);
- `OrgLinkDialog`: one link's organisation and 関係, with いつから・いつまで・
  出典・メモ folded under 「詳細」;
- `OrgField`: an item's 「組織」 row (既知の個体・対象物・観測記録・共有の関心地域・
  建物・イベント・参考情報): its links now (and before, when asked), what it takes
  from above it when it has none (a thing its individual's, a record its
  thing's or individual's at the image's time), and ＋・直す・外す.
"""
from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QDate, Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from ..core.organizations import (
    ITEM_LABELS, KINDS_FOR, MEMBER, OrgBook, OrgLink, Organization, alias_text, aliases_of, check_org, link_sort_key, link_text,
    new_link_id, new_org_id, resolve,
)
from ..core.util import js_string
from .docks import name_cancel, plain_label, plain_tip
from .fit import fit_text
from .flow_layout import FlowLayout
from .more_menu import MoreMenu
from .fold import Fold

#: The most organisations listed while nothing is typed (the rest are found by typing).
MOST = 500
#: Rows that are there for context (an organisation above the ones found, a link ended or not at the time): grey.
FAINT_COLOR = "#6b7280"


def names_in_full(tree) -> None:
    """A tree's columns as wide as their texts (a deep or long name in full; a narrow window scrolls sideways), the last one filling the rest."""
    header = tree.header()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setStretchLastSection(True)


def faint(item, columns: int = 1) -> None:
    """A row (a tree's, its `columns`; a list's) drawn grey (there for context)."""
    if isinstance(item, QListWidgetItem):
        item.setForeground(QColor(FAINT_COLOR))
        return
    for c in range(columns):
        item.setForeground(c, QColor(FAINT_COLOR))


def _day_ms(d: QDate) -> int:
    """A day as this PC's midnight (ms)."""
    return int(time.mktime((d.year(), d.month(), d.day(), 0, 0, 0, 0, 0, -1)) * 1000)


def _qdate(ms: Optional[int]) -> QDate:
    if ms is None:
        return QDate.currentDate()
    t = time.localtime(ms / 1000)
    return QDate(t.tm_year, t.tm_mon, t.tm_mday)


# ---- an organisation's attributes --------------------------------------------------------------------


def _order_of(text: str) -> Optional[float]:
    """表示順 as typed; None for an empty one or one that is not a number (`OrgForm.problems` says so)."""
    try:
        n = float(text.strip())
    except ValueError:
        return None
    return n if math.isfinite(n) else None


class OrgForm(QWidget):
    """An organisation's attributes; `value()` the organisation as typed (its id kept, or a new one)."""

    def __init__(self, ledger, countries: Callable[[], list] = lambda: [], parent: Optional[QWidget] = None,
                 tabs: bool = False):
        super().__init__(parent)
        self.ledger = ledger
        self.countries = countries
        self.original: Optional[Organization] = None
        self._parent_id = ""
        self._new_id = ""
        #: With `tabs` (the 「組織」 dock, tsudo 2026-12-01 同時に出る UI を減らす): the rows on tabs 基本・詳細, 「詳細 2」
        #: saying how many are filled in there; the dock may add tabs of its own.
        self.tabs: Optional[QTabWidget] = None
        if tabs:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            self.tabs = QTabWidget()
            self.tabs.setDocumentMode(True)
            outer.addWidget(self.tabs)
            pages = []
            for name in (self.tr("基本"), self.tr("詳細")):
                page = QWidget()
                f = QFormLayout(page)
                f.setContentsMargins(0, 6, 0, 0)
                f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
                self.tabs.addTab(page, name)
                pages.append(f)
            basic, detail = pages
        else:
            basic = detail = QFormLayout(self)
            basic.setContentsMargins(0, 0, 0, 0)
        self.name = QLineEdit()
        self.name.setPlaceholderText(self.tr("第1支援群"))
        self.name_en = QLineEdit()
        self.kana = QLineEdit()
        self.aliases = QLineEdit()
        self.aliases.setPlaceholderText(self.tr("略称・旧名など（読点かカンマで区切る）"))
        parent_row = QWidget()
        pl = QHBoxLayout(parent_row)
        pl.setContentsMargins(0, 0, 0, 0)
        self.parent_text = plain_label(QLabel())
        self.parent_text.setWordWrap(True)
        self.parent_button = QPushButton(self.tr("選択…"))
        self.parent_button.setToolTip(self.tr("この組織の上位の組織を選択（艦隊 ▸ 群 ▸ 隊 のようにツリーで表示）"))
        self.parent_button.clicked.connect(self._choose_parent)
        self.parent_clear = QToolButton()
        self.parent_clear.setText("×")
        self.parent_clear.setToolTip(self.tr("上位の組織を解除（最上位の組織に変更）"))
        self.parent_clear.clicked.connect(lambda: self.set_parent(""))
        pl.addWidget(self.parent_text, 1)
        pl.addWidget(self.parent_button)
        pl.addWidget(self.parent_clear)
        self.kind = QComboBox()
        self.kind.setEditable(True)
        self.country = QComboBox()
        self.country.setEditable(True)
        self.country.setToolTip(self.tr("国のコード（地名の国の表 TBL_COUNTRY と同じ）"))
        self.active = QCheckBox(self.tr("有効"))
        self.active.setToolTip(self.tr("解隊・再編でなくなった組織はオフにする（台帳には残り、紐付けもそのまま）"))
        self.order = QLineEdit()
        self.order.setPlaceholderText(self.tr("同じ上位の中の順（空欄: 名前の順）"))
        self.note = QPlainTextEdit()
        self.note.setMaximumHeight(60)
        self.id_text = plain_label(QLabel())
        self.id_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for form, label, widget in [
            (basic, self.tr("名前"), self.name), (detail, self.tr("英語名"), self.name_en), (basic, self.tr("よみがな"), self.kana),
            (detail, self.tr("別名"), self.aliases), (basic, self.tr("上位の組織"), parent_row), (basic, self.tr("種類"), self.kind),
            (basic, self.tr("国"), self.country), (basic, "", self.active), (detail, self.tr("表示順"), self.order),
            (detail, self.tr("メモ"), self.note), (detail, self.tr("組織ID"), self.id_text),
        ]:
            form.addRow(label, widget)
        if self.tabs is not None:
            for w in (self.name_en, self.aliases, self.order):
                w.textChanged.connect(lambda _t: self._count_detail())
            self.note.textChanged.connect(self._count_detail)
        self.set_org(None)

    def _count_detail(self) -> None:
        """「詳細」 named with how many are filled in there."""
        n = sum(bool(t.strip()) for t in (self.name_en.text(), self.aliases.text(), self.order.text(), self.note.toPlainText()))
        self.tabs.setTabText(1, self.tr("詳細 {n}").format(n=n) if n else self.tr("詳細"))

    def _book(self) -> Optional[OrgBook]:
        return self.ledger.book if self.ledger is not None else None

    def set_org(self, o: Optional[Organization], parent_id: str = "", name: str = "") -> None:
        """Shows an organisation (None: a new one, under `parent_id`, named `name`)."""
        self.original = o
        self._new_id = "" if o is not None else new_org_id()
        book = self._book()
        self.kind.clear()
        self.kind.addItems((book.kinds_in_use() if book is not None else []) or [])
        self.country.clear()
        self.country.addItem("")
        for code, label in self.countries() or []:
            self.country.addItem(f"{code}（{label}）" if label else code, code)
        # A new one under another starts with its kind and country (a unit under a unit: the same, tsudo 2026-11-30).
        above = book.find(parent_id) if o is None and parent_id and book is not None else None
        self.name.setText(o.name if o else name)
        self.name_en.setText(o.name_en if o else "")
        self.kana.setText(o.kana if o else "")
        self.aliases.setText(alias_text(o.aliases) if o else "")
        self.kind.setCurrentText(o.kind if o else (above.kind if above else ""))
        self._set_country(o.country if o else (above.country if above else ""))
        self.active.setChecked(o.active if o else True)
        self.order.setText("" if o is None or o.order is None else js_string(o.order))
        self.note.setPlainText(o.note if o else "")
        self.id_text.setText(o.id if o else self.tr("（保存時に付番）"))
        self.set_parent(o.parent if o else parent_id)
        for edit in (self.name, self.name_en, self.kana, self.aliases, self.order):
            edit.setCursorPosition(0)  # a long name from its start, not its end

    def _set_country(self, code: str) -> None:
        i = self.country.findData(code) if code else 0
        if i >= 0:
            self.country.setCurrentIndex(i)
        else:
            self.country.setCurrentText(code)

    def set_parent(self, org_id: str) -> None:
        self._parent_id = org_id or ""
        book = self._book()
        self.parent_text.setText(book.label(org_id) if book is not None and org_id else self.tr("なし（最上位）"))
        self.parent_clear.setEnabled(bool(org_id))

    def _choose_parent(self) -> None:
        book = self._book()
        if book is None:
            return
        mine = self.original.id if self.original else ""
        exclude = ({mine.casefold()} | {o.id.casefold() for o in book.descendants(mine)}) if mine else set()
        dialog = OrgPickDialog(self.ledger, self, self.tr("上位の組織の選択"), exclude=exclude, allow_new=False)
        if dialog.exec() and dialog.chosen() is not None:
            self.set_parent(dialog.chosen().id)

    def _country_value(self) -> str:
        data = self.country.currentData()
        text = self.country.currentText().strip()
        if data and self.country.itemText(self.country.currentIndex()) == text:
            return str(data)
        return text.split("（", 1)[0].strip()

    def value(self) -> Organization:
        """The organisation as typed (its id: the original's, or the new one)."""
        o = self.original
        order = _order_of(self.order.text())
        values = dict(name=self.name.text().strip(), name_en=self.name_en.text().strip(), kana=self.kana.text().strip(),
                      aliases=aliases_of(self.aliases.text()), parent=self._parent_id, kind=self.kind.currentText().strip(),
                      country=self._country_value(), active=self.active.isChecked(), order=order,
                      note=self.note.toPlainText().strip())
        return replace(o, **values) if o is not None else Organization(id=self._new_id, **values)

    def problems(self) -> list[str]:
        book = self._book()
        if book is None:
            return [self.tr("組織台帳が未取得")]
        wrong = [self.tr("表示順は数値で指定")] if self.order.text().strip() and _order_of(self.order.text()) is None else []
        return check_org(self.value(), book, self.original) + wrong

    def edited(self) -> bool:
        """Something typed in the form of an organisation (not yet saved)."""
        return self.original is not None and self.value() != self.original


class NewOrgDialog(QDialog):
    """「新しい組織…」: the form, saved with OK; `saved` once it is."""

    def __init__(self, ledger, parent=None, name: str = "", parent_id: str = "", countries: Callable[[], list] = lambda: []):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(self.tr("新しい組織"))
        self.ledger = ledger
        self.saved: Optional[Organization] = None
        layout = QVBoxLayout(self)
        self.form = OrgForm(ledger, countries, self)
        self.form.set_org(None, parent_id, name)
        layout.addWidget(self.form)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("保存"))
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def _save(self) -> None:
        problems = self.form.problems()
        if problems:
            self.status.setText("・".join(problems))
            return
        self.buttons.setEnabled(False)
        self.status.setText(self.tr("保存中…"))

        def done(o: Organization) -> None:
            self.saved = o
            self.accept()

        def failed(message: str) -> None:
            self.buttons.setEnabled(True)
            self.status.setText(message)

        self.ledger.save_org(self.form.value(), done, failed)


# ---- choosing one -----------------------------------------------------------------------------------


class OrgPickDialog(QDialog):
    """Chooses an organisation of the ledger: `chosen()` once accepted."""

    def __init__(self, ledger, parent=None, title: str = "", exclude: set = frozenset(), allow_new: bool = True,
                 countries: Callable[[], list] = lambda: []):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(title or self.tr("組織の選択"))
        self.resize(520, 480)
        self.ledger = ledger
        self.exclude = set(exclude)
        self.countries = countries
        self._chosen: Optional[Organization] = None
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("名前・英語名・よみがな・別名・ID で検索（複数の語はすべてを含むもの）"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.render())
        self.all = QCheckBox(self.tr("廃止済みの組織も"))
        self.all.setToolTip(self.tr("有効でない組織（解隊・再編）も表示"))
        self.all.toggled.connect(lambda _on: self.render())
        top.addWidget(self.search, 1)
        top.addWidget(self.all)
        layout.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([self.tr("名前"), self.tr("種類"), self.tr("国"), self.tr("組織ID")])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        names_in_full(self.tree)
        self.tree.itemDoubleClicked.connect(lambda _i, _c: self._accept())
        self.tree.itemSelectionChanged.connect(self._update)
        layout.addWidget(self.tree, 1)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("選択"))  # what it does (tsudo 2026-11-30)
        self.new_button = None
        if allow_new:
            self.new_button = self.buttons.addButton(self.tr("新しい組織…"), QDialogButtonBox.ButtonRole.ActionRole)
            self.new_button.setToolTip(self.tr("台帳にない組織を追加して選択（検索した語を名前に入力。選択中の組織の下に追加）"))
            self.new_button.clicked.connect(self._new)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        ledger.changed.connect(self.render)
        self.finished.connect(lambda _r: self._disconnect())
        ledger.want()
        self.render()
        self.search.setFocus()

    def _disconnect(self) -> None:
        try:
            self.ledger.changed.disconnect(self.render)
        except (TypeError, RuntimeError):
            pass

    def render(self) -> None:
        book = self.ledger.book
        self.tree.clear()
        if book is None:
            self.status.setText(self.ledger.status_text())
            self._update()
            return
        text = self.search.text()
        wanted = lambda o: (o.active or self.all.isChecked()) and o.id.casefold() not in self.exclude and o.matches(text)  # noqa: E731
        rows = book.tree(wanted)
        parents: list[QTreeWidgetItem] = []
        for depth, o in rows[:MOST]:
            item = QTreeWidgetItem([o.name + ("" if o.active else self.tr("（廃止）")), o.kind, o.country, o.id])
            item.setData(0, Qt.ItemDataRole.UserRole, o.id)
            if not wanted(o):  # shown only as above one found
                faint(item, 4)
            del parents[depth:]
            (parents[-1].addChild(item) if parents else self.tree.addTopLevelItem(item))
            parents.append(item)
        self.tree.expandAll()
        found = sum(1 for _d, o in rows if wanted(o))
        more = self.tr("（{n} 件まで表示。語を追加して絞り込み）").format(n=MOST) if len(rows) > MOST else ""
        self.status.setText(self.tr("{n} 組織").format(n=found) + more if found else self.tr("該当なし（「新しい組織…」で追加）"))
        self._update()

    def _current(self) -> Optional[Organization]:
        item = self.tree.currentItem()
        book = self.ledger.book
        if item is None or book is None or not item.isSelected():
            return None
        return book.find(item.data(0, Qt.ItemDataRole.UserRole))

    def _update(self) -> None:
        o = self._current()
        ok = o is not None and o.id.casefold() not in self.exclude
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)
        if self.new_button is not None:
            self.new_button.setEnabled(self.ledger.book is not None)

    def _accept(self) -> None:
        o = self._current()
        if o is None or o.id.casefold() in self.exclude:
            return
        self._chosen = o
        self.accept()

    def _new(self) -> None:
        under = self._current()
        dialog = NewOrgDialog(self.ledger, self, name=self.search.text().strip(), parent_id=under.id if under else "",
                              countries=self.countries)
        if dialog.exec() and dialog.saved is not None:
            self._chosen = dialog.saved
            self.accept()

    def chosen(self) -> Optional[Organization]:
        return self._chosen


# ---- one link ---------------------------------------------------------------------------------------


class OrgLinkDialog(QDialog):
    """A link's organisation and 関係, いつから・いつまで・出典・メモ under 「詳細」; saved with OK (`saved` once it is)."""

    def __init__(self, ledger, link: OrgLink, parent=None, title: str = "", countries: Callable[[], list] = lambda: [],
                 ensure_id: Optional[Callable[[Callable[[str], None], Callable[[str], None]], None]] = None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(title or self.tr("組織の紐付け"))
        self.ledger = ledger
        # Its id given here, so 保存 again after an answer lost on the way finds it (core save_links) rather than adding another.
        self.link = link if link.id else replace(link, id=new_link_id())
        self.countries = countries
        self.ensure_id = ensure_id
        self.saved: list[OrgLink] = []
        self._org = link.org
        layout = QVBoxLayout(self)
        form = QFormLayout()
        item = plain_label(QLabel(f"{ITEM_LABELS.get(link.type, link.type)}「{link.label or link.item}」"))
        item.setWordWrap(True)
        form.addRow(self.tr("項目"), item)
        org_row = QWidget()
        ol = QHBoxLayout(org_row)
        ol.setContentsMargins(0, 0, 0, 0)
        self.org_text = plain_label(QLabel())
        self.org_text.setWordWrap(True)
        choose = QPushButton(self.tr("選択…"))
        choose.clicked.connect(self._choose)
        ol.addWidget(self.org_text, 1)
        ol.addWidget(choose)
        form.addRow(self.tr("組織"), org_row)
        self.kind = QComboBox()
        self.kind.setEditable(True)
        self.kind.addItems(list(KINDS_FOR.get(link.type, ("関連",))))
        self.kind.setCurrentText(link.kind or KINDS_FOR.get(link.type, ("関連",))[0])
        form.addRow(self.tr("関係"), self.kind)
        layout.addLayout(form)
        # いつから・いつまで・出典・メモ: folded (most links are 「今」).
        self.more = Fold(self.tr("詳細（開始・終了・出典・メモ）"))
        more = QFormLayout(self.more.body)
        more.setContentsMargins(0, 0, 0, 0)
        self.start_on, self.start = QCheckBox(), QDateEdit()
        self.end_on, self.end = QCheckBox(), QDateEdit()
        for on, edit, ms, text, tip in ((self.start_on, self.start, link.start, self.tr("開始"), self.tr("オフにすると「前から」")),
                                         (self.end_on, self.end, link.end, self.tr("終了"), self.tr("オフにすると「今も」"))):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            edit.setDate(_qdate(ms))
            on.setChecked(ms is not None)
            edit.setEnabled(ms is not None)
            on.setToolTip(tip)
            on.toggled.connect(edit.setEnabled)
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.addWidget(on)
            rl.addWidget(edit, 1)
            more.addRow(text, row)
        self.source = QLineEdit(link.source)
        self.source.setPlaceholderText(self.tr("情報の出どころ（画像・報道・名簿など）"))
        self.note = QLineEdit(link.note)
        more.addRow(self.tr("出典"), self.source)
        more.addRow(self.tr("メモ"), self.note)
        for edit in (self.source, self.note):
            edit.setCursorPosition(0)
        if link.start is not None or link.end is not None or link.source or link.note:
            self.more.set_open(True)
        layout.addWidget(self.more)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("保存"))
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._render_org()

    def _render_org(self) -> None:
        book = self.ledger.book
        self.org_text.setText(book.label(self._org) if book is not None and self._org else self.tr("（選択）"))

    def _choose(self) -> None:
        dialog = OrgPickDialog(self.ledger, self, countries=self.countries)
        if dialog.exec() and dialog.chosen() is not None:
            self._org = dialog.chosen().id
            self._render_org()

    def value(self) -> OrgLink:
        start = _day_ms(self.start.date()) if self.start_on.isChecked() else None
        end = _day_ms(self.end.date()) if self.end_on.isChecked() else None
        return replace(self.link, org=self._org, kind=self.kind.currentText().strip(), start=start, end=end,
                       source=self.source.text().strip(), note=self.note.text().strip())

    def problems(self) -> list[str]:
        x = self.value()
        out = []
        if not x.org:
            out.append(self.tr("組織の選択"))
        if x.start is not None and x.end is not None and x.end < x.start:
            out.append(self.tr("終了が開始より前"))
        return out

    def _save(self) -> None:
        problems = self.problems()
        if problems:
            self.status.setText("・".join(problems))
            return
        self.buttons.setEnabled(False)
        self.status.setText(self.tr("保存中…"))

        def failed(message: str) -> None:
            self.buttons.setEnabled(True)
            self.status.setText(message)

        def done(saved: list) -> None:
            self.saved = saved
            self.accept()

        def save(item_id: str) -> None:
            self.ledger.save_links([replace(self.value(), item=item_id)], done, failed)

        if self.link.item or self.ensure_id is None:
            save(self.link.item)
        else:
            # An individual saved before it had an id (2026-11-12): one given first.
            self.ensure_id(save, failed)


# ---- an item's 「組織」 ------------------------------------------------------------------------------


class _RowsList(QListWidget):
    """A list that asks to be fitted again when its width changes (its wrapped rows change height)."""

    def __init__(self, fit: Callable[[], None]):
        super().__init__()
        # Fitted after the resize, not inside it (a height set within the list's own resize left its viewport short).
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(0)
        self._later.timeout.connect(fit)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._later.start()


class OrgField(QWidget):
    """
    An item's 「組織」 row: its links (now; before too with 「過去分も」), what it
    takes from above when it has none, and 「＋」「直す…」「外す」. Hidden
    without the ledger's link table.
    """

    def __init__(self, ledger: Callable[[], object], parent: Optional[QWidget] = None, add_text: str = "",
                 add_tip: str = "", countries: Callable[[], list] = lambda: []):
        super().__init__(parent)
        self.ledger_of = ledger
        self.countries = countries
        self.item_type = ""
        self.item_id = ""
        self.label = ""
        self.levels: list[tuple[str, str, str]] = []
        self.at: Optional[float] = None
        self.ensure_id = None
        self._connected = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.list = _RowsList(lambda: self._fit_list())
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        # A long link wraps (no sideways scroll bar over the last row).
        self.list.setWordWrap(True)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setToolTip(self.tr("ダブルクリックで編集。組織は「組織」ドックで表示可能"))
        self.list.itemDoubleClicked.connect(lambda _i: self.edit())
        self.list.itemSelectionChanged.connect(self._update)
        layout.addWidget(self.list)
        self.text = plain_label(QLabel())
        self.text.setWordWrap(True)
        layout.addWidget(self.text)
        row = FlowLayout()
        self.add_button = QPushButton(add_text or self.tr("＋ 組織…"))
        self.add_button.setToolTip(add_tip or self.tr("組織を選択して紐付ける（台帳になければ新しく追加）"))
        self.add_button.clicked.connect(lambda: self.add())
        self.edit_button = QPushButton(self.tr("編集…"))
        self.edit_button.setToolTip(self.tr("選択した紐付けの組織・関係・開始・終了・出典・メモを編集（所属が変わったときは「終了」を入力して新しく追加）"))
        self.edit_button.clicked.connect(lambda: self.edit())
        self.remove_button = QPushButton(self.tr("解除"))
        self.remove_button.setToolTip(self.tr("選択した紐付けを解除（間違いのとき。所属が変わったときは「編集…」で「終了」を入力）"))
        self.remove_button.clicked.connect(lambda: self.remove())
        self.open_button = QPushButton(self.tr("組織を開く"))
        self.open_button.setToolTip(self.tr("選択した紐付けの組織を「組織」ドックで開く"))
        self.open_button.clicked.connect(lambda: self.open_org())
        self.past = QCheckBox(self.tr("過去分も"))
        self.past.setToolTip(self.tr("「終了」を過ぎた紐付けも表示"))
        self.past.toggled.connect(lambda _on: self.render())
        # On the row 「＋ 組織…」 only; 編集・解除・組織を開く・過去分も in 「その他 ▾」 and the list's right-click (tsudo 2026-12-01).
        self.more = MoreMenu(self, [self.edit_button, self.remove_button, self.open_button, None, self.past])
        self.more.add_to(self.list)
        row.addWidget(self.add_button)
        row.addWidget(self.more.button)
        holder = QWidget()
        holder.setLayout(row)
        layout.addWidget(holder)
        self.setVisible(False)

    def ledger(self):
        return self.ledger_of() if self.ledger_of is not None else None

    def usable(self) -> bool:
        led = self.ledger()
        return led is not None and led.has_links

    def _connect(self, led) -> None:
        if self._connected is led:
            return
        if self._connected is not None:
            try:
                self._connected.changed.disconnect(self.render)
            except (TypeError, RuntimeError):
                pass
        self._connected = led
        if led is not None:
            led.changed.connect(self.render)

    def set_item(self, item_type: str, item_id: str, label: str, levels: Sequence[tuple[str, str, str]] = (),
                 at: Optional[float] = None, ensure_id=None) -> None:
        """
        The item shown: its type and id ("" for an individual without one yet:
        `ensure_id(then, failed)` gives one before it is linked), its name, the
        levels it takes from when it has no link of its own (after itself) and
        the time they are looked at (None: now).
        """
        self.item_type, self.item_id, self.label = item_type, item_id or "", label or ""
        self.levels, self.at, self.ensure_id = list(levels), at, ensure_id
        led = self.ledger()
        self._connect(led)
        self.setVisible(self.usable() and bool(item_type))
        if led is not None and self.isVisibleTo(self.parentWidget() or self):
            led.want()
        self.render()

    def clear(self) -> None:
        self.item_type, self.item_id, self.label, self.levels = "", "", "", []
        self.list.clear()
        self.text.setText("")

    def _links(self) -> list[OrgLink]:
        led = self.ledger()
        book = led.book if led is not None else None
        if book is None or not self.item_id:
            return []
        return book.links_of(self.item_type, self.item_id)

    def render(self) -> None:
        led = self.ledger()
        self.list.clear()
        if led is None or not self.item_type:
            return
        book = led.book
        if book is None:
            self.list.hide()
            self.text.setText(led.status_text())
            self.text.setVisible(True)
            self._update()
            return
        own = self._links()
        now = time.time() * 1000
        current = [x for x in own if not x.is_past(now)]
        past = [x for x in own if x.is_past(now)]
        shown = current + (past if self.past.isChecked() else [])
        for x in sorted(shown, key=link_sort_key):
            item = QListWidgetItem(link_text(book, x) + (self.tr("（以前）") if x.is_past(now) else ""))
            item.setData(Qt.ItemDataRole.UserRole, x.oid if x.oid is not None else x.id)
            tip = [book.path_text(x.org)] + [t for t in (x.source and self.tr("出典 {s}").format(s=x.source), x.note) if t]
            item.setToolTip(plain_tip("\n".join(t for t in tip if t)))
            if x.is_past(now) or self.at is not None and not x.covers(self.at):
                faint(item)
            self.list.addItem(item)
        self.list.setVisible(bool(shown))
        self.past.setVisible(bool(past))
        self.past.setText(self.tr("過去分も（{n}）").format(n=len(past)))
        lines = []
        if self.at is not None and own and not any(x.covers(self.at) for x in own):
            lines.append(self.tr("この時点の紐付けなし"))
        if self.levels and not any(x.covers(self.at) for x in own):
            r = resolve(book, self.levels, self.at)
            if r.links:
                lines.append(self.tr("{source}から: {orgs}").format(
                    source=r.source, orgs="、".join(link_text(book, x, with_dates=False) for x in r.links)))
        if not shown and not lines:
            lines.append(self.tr("なし"))
        self.text.setText("\n".join(lines))
        self.text.setVisible(bool(lines))
        self._fit_list()
        self._update()

    def _fit_list(self) -> None:
        """The list as high as its rows (up to 4, wrapped ones too), not a fixed box with blank rows under one link."""
        n = min(self.list.count(), 4)
        # The rows' width the same with or without a scroll bar: none for 4 rows or fewer, always one for more.
        self.list.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn if self.list.count() > 4 else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if n:
            self.list.doItemsLayout()  # the rows as wrapped at the list's width now
            rows = sum(max(self.list.visualItemRect(self.list.item(i)).height(), self.list.sizeHintForRow(i)) for i in range(n))
        else:
            rows = self.list.fontMetrics().height() + 4
        height = rows + 2 * self.list.frameWidth() + 4
        if self.list.height() != height:
            self.list.setFixedHeight(height)

    def _chosen(self) -> Optional[OrgLink]:
        item = self.list.currentItem()
        if item is None or not item.isSelected():
            return None
        key = item.data(Qt.ItemDataRole.UserRole)
        for x in self._links():
            if (x.oid if x.oid is not None else x.id) == key:
                return x
        return None

    def _update(self) -> None:
        led = self.ledger()
        ready = led is not None and led.book is not None
        chosen = self._chosen() is not None
        self.add_button.setEnabled(ready and bool(self.item_type))
        self.edit_button.setEnabled(ready and chosen)
        self.remove_button.setEnabled(ready and chosen)
        self.open_button.setVisible(led is not None and led.show_org is not None)
        self.open_button.setEnabled(chosen)

    def add(self, org: Optional[Organization] = None) -> Optional[OrgLinkDialog]:
        """「＋」: an organisation chosen (or `org`), then its 関係 and dates; saved with OK."""
        led = self.ledger()
        if led is None or led.book is None:
            return None
        if org is None:
            picker = OrgPickDialog(led, self, countries=self.countries)
            if not picker.exec() or picker.chosen() is None:
                return None
            org = picker.chosen()
        link = OrgLink(org.id, self.item_type, self.item_id, label=self.label, kind=KINDS_FOR.get(self.item_type, ("関連",))[0])
        return self._dialog(link, self.tr("組織を紐付ける"))

    def edit(self) -> Optional[OrgLinkDialog]:
        x = self._chosen()
        if x is None:
            return None
        return self._dialog(replace(x, label=self.label or x.label), self.tr("組織の紐付けの編集"))

    def _dialog(self, link: OrgLink, title: str) -> OrgLinkDialog:
        dialog = OrgLinkDialog(self.ledger(), link, self, title, self.countries,
                               ensure_id=self.ensure_id if self.item_type == MEMBER else None)
        dialog.setModal(True)
        dialog.open()
        return dialog

    def remove(self) -> None:
        x = self._chosen()
        led = self.ledger()
        if x is None or led is None:
            return
        self.text.setText(self.tr("解除中…"))
        led.delete_links([x], lambda _n: self.render(), lambda m: self.text.setText(m))

    def open_org(self) -> None:
        x = self._chosen()
        led = self.ledger()
        if x is not None and led is not None and led.show_org is not None:
            led.show_org(x.org)
