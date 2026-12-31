"""
「組織」 (組織台帳, tsudo 2026-11-30): the other side's organisations in their
tree (core/organizations.py, qgis_io/organizations_io.OrgLedger), each one's
attributes, and what is linked to it, by kind of item (既知の個体・対象物・観測記録・
地名・建物・イベント・参考情報), with those of the organisations under it when
asked, and those that ended (「以前の紐付けも」).

Everyone adds and edits (as the named areas). An organisation with links or
organisations under it is not deleted: 有効 is taken off instead.

A linked item opens in its own dock through the other features' ports
(ui/ports.py): an individual in 「分類体系の編集」, a thing or a record in
「観測記録」, a building in 「建物」, an event in 「イベント」, an info in
「参考情報」; a named area is shown on the map.
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Callable, Optional

from qgis.core import QgsRectangle, QgsWkbTypes
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core import buildings as bl
from ..core.organizations import (
    BUILDING, CLASS, EVENT, ITEM_LABELS, ITEM_TYPES, MEMBER, NAMED_AREA, OBSERVATION, REFERENCE, THING, OrgLink, Organization, day_text,
    delete_problems, link_sort_key,
)
from ..qgis_io.geometry import from_wgs84, rings_geometry
from ..qgis_io.tasks import run_task
from .docks import PluginDock, ask_no, plain_label, plain_tip
from .empty_note import EmptyNote, quoted, why_empty
from .flow_layout import FlowLayout
from .org_widgets import OrgForm, OrgLinkDialog, faint, names_in_full
from .ports import Ports

LINK_COLUMNS = ("項目", "関係", "組織", "開始", "終了", "出典")
#: The longest name the form's heading shows whole (a longer one is cut there, whole in its tooltip: the dock stays narrow).
TITLE_CHARS = 16
SHOWN_COLOR = "#7c3aed"


class OrganizationsDock(PluginDock):
    """「組織」."""

    def __init__(self, iface, context, open_settings: Callable[[], None], ledger, ports: Ports, parent=None):
        super().__init__("SatObsOrganizations", "組織", context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.ledger = ledger
        #: The other features' ports: where a linked item opens.
        self.ports = ports
        self._want = ""
        #: The organisation in the form: its id, "" a new one (under `_new_parent`), None none (a hint). Kept while the tree
        #: is drawn again (a search, a filter, the ledger read again), so what is typed there stays.
        self._form_id: Optional[str] = None
        #: Counts the organisations put in the form: whether it still shows the one being saved when the answer comes.
        self._form_turn = 0
        self._new_parent = ""
        self._tasks: list = []

        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        top = FlowLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("名前・英語名・よみがな・別名・種類・ID で絞り込み"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.render())
        self.country_filter = QComboBox()
        self.country_filter.addItem(self.tr("すべての国"), "")
        self.country_filter.currentIndexChanged.connect(lambda _i: self.render())
        self.all = QCheckBox(self.tr("廃止済みの組織も"))
        self.all.setToolTip(self.tr("有効でない組織（解隊・再編）も表示"))
        self.all.toggled.connect(lambda _on: self.render())
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.ledger.load())
        self.body.addWidget(self.search)
        top.addWidget(self.country_filter)
        top.addWidget(self.all)
        top.addWidget(self.reload_button)
        holder = QWidget()
        holder.setLayout(top)
        self.body.addWidget(holder)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([self.tr("名前"), self.tr("種類"), self.tr("国"), self.tr("紐付け")])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        names_in_full(self.tree)
        self.tree.setMinimumHeight(160)
        self.tree.itemSelectionChanged.connect(self._chosen_changed)
        self.body.addWidget(self.tree, 1)
        self.empty = EmptyNote(self.tree)
        self.buttons: dict[str, QPushButton] = {}
        flow = FlowLayout()
        for key, text, tip, slot in [
            ("new", self.tr("追加"), self.tr("最上位に新しい組織を追加"), lambda: self.create(below=False)),
            ("child", self.tr("下位に追加"), self.tr("選択した組織の下に新しい組織を追加"), lambda: self.create(below=True)),
            ("delete", self.tr("削除"), self.tr("選択した組織を台帳から削除（紐付けや下の組織があるときは削除せず「有効」を解除）"), self.delete),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            flow.addWidget(b)
            self.buttons[key] = b
        holder = QWidget()
        holder.setLayout(flow)
        self.body.addWidget(holder)

        # The organisation chosen (or a new one): its attributes.
        self.form_box = QGroupBox(self.tr("組織"))
        fb = QVBoxLayout(self.form_box)
        # None chosen: what to do, the form not typed in (an empty form looked like one being edited, tsudo 2026-11-30).
        self.form_hint = plain_label(QLabel(self.tr("上の一覧で組織を選択（新しい組織は「追加」）")))
        self.form_hint.setWordWrap(True)
        fb.addWidget(self.form_hint)
        # Tabs 基本・詳細・紐付いた項目 (tsudo 2026-12-01, 同時に出る UI を減らす, as 観測記録).
        self.form = OrgForm(ledger, self.countries, self.form_box, tabs=True)
        self.form.tabs.currentChanged.connect(lambda _i: self._tab_changed())
        fb.addWidget(self.form)
        self.save_row = QWidget()
        row = QHBoxLayout(self.save_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.save_button = QPushButton(self.tr("保存"))
        self.save_button.clicked.connect(lambda: self.save())
        self.revert_button = QPushButton(self.tr("元に戻す"))
        self.revert_button.setToolTip(self.tr("未保存の変更を破棄"))
        self.revert_button.clicked.connect(lambda: self._show_form(self._form_org(), self._new_parent, new=self._form_id == ""))
        # What 保存 says (a missing name, saved, failed), beside it rather than at the dock's foot out of view.
        self.form_status = plain_label(QLabel())
        self.form_status.setWordWrap(True)
        fb.addWidget(self.form_status)
        row.addStretch(1)
        row.addWidget(self.revert_button)
        row.addWidget(self.save_button)
        fb.addWidget(self.save_row)
        self.body.addWidget(self.form_box)

        # What is linked to it: the form's third tab 「紐付いた項目 3」.
        self.links_box = QWidget()
        lb = QVBoxLayout(self.links_box)
        lb.setContentsMargins(0, 6, 0, 0)
        checks = FlowLayout()
        self.below = QCheckBox(self.tr("下位の組織を含む"))
        self.below.toggled.connect(lambda _on: self.render_links())
        self.past = QCheckBox(self.tr("過去の紐付けも表示"))
        self.past.setToolTip(self.tr("「終了」を過ぎた紐付け（異動・終了）も表示"))
        self.past.toggled.connect(lambda _on: self.render_links())
        checks.addWidget(self.below)
        checks.addWidget(self.past)
        holder = QWidget()
        holder.setLayout(checks)
        lb.addWidget(holder)
        self.links = QTreeWidget()
        self.links.setHeaderLabels([self.tr(c) for c in LINK_COLUMNS])
        self.links.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # The names in full (a narrow dock scrolls sideways).
        self.links.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.links.header().setStretchLastSection(False)
        self.links.setMinimumHeight(140)
        self.links.setToolTip(self.tr("ダブルクリックでその項目を開く（個体は分類体系の編集、対象物と記録は観測記録、地名は地図、建物・イベント・参考情報はそのドック）"))
        self.links.itemDoubleClicked.connect(lambda item, _c: self.open_item(item))
        self.links.itemSelectionChanged.connect(self._update_buttons)
        lb.addWidget(self.links)
        flow = FlowLayout()
        for key, text, tip, slot in [
            ("open", self.tr("開く"), self.tr("選択した項目をそのドックで開く"), lambda: self.open_item(self.links.currentItem())),
            ("edit_link", self.tr("編集…"), self.tr("選択した紐付けの関係・開始・終了・出典・メモを編集"), self.edit_link),
            ("unlink", self.tr("解除"), self.tr("選択した紐付けを解除（項目と組織は残る）"), self.unlink),
            ("map", self.tr("地図に表示"), self.tr("紐付いた地名と建物の範囲を地図に表示して拡大（再度押すと消去）"), self.show_on_map),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            flow.addWidget(b)
            self.buttons[key] = b
        self.buttons["map"].setCheckable(True)
        holder = QWidget()
        holder.setLayout(flow)
        lb.addWidget(holder)
        self.form.tabs.addTab(self.links_box, self.tr("紐付いた項目"))
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)

        self.band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.band.setStrokeColor(QColor(SHOWN_COLOR))
        fill = QColor(SHOWN_COLOR)
        fill.setAlpha(40)
        self.band.setFillColor(fill)
        self.band.setWidth(2)
        self.band.setZValue(950)
        self.visibilityChanged.connect(lambda on: on and self.ledger.want())
        ledger.changed.connect(self.render)
        context.configChanged.connect(self._settings_read)
        self.render()

    # ---- state ---------------------------------------------------------------------------------

    def _settings_read(self) -> None:
        if self.isVisible():  # (open since QGIS started: before the settings file said where the ledger is)
            self.ledger.want()
        self.render()

    def countries(self) -> list:
        """The countries of the named area layer's table (code, name), when read."""
        port = self.ports.org_areas() if self.ports is not None else None
        return list(getattr(port, "countries", None) or [])

    def chosen(self) -> Optional[Organization]:
        item = self.tree.currentItem()
        book = self.ledger.book
        if item is None or book is None or not item.isSelected():
            return None
        return book.find(item.data(0, Qt.ItemDataRole.UserRole))

    def _form_org(self) -> Optional[Organization]:
        """The organisation in the form (None: a new one, or none)."""
        book = self.ledger.book
        return book.find(self._form_id) if book is not None and self._form_id else None

    def say(self, text: str) -> None:
        self.status.setText(text)

    def say_form(self, text: str) -> None:
        self.form_status.setText(text)
        self.form_status.setVisible(bool(text))

    def _start(self, description: str, work, done, failed=None) -> None:
        task = run_task(description, work, done, failed or self.say)
        self._tasks.append(task)
        for signal in (task.taskCompleted, task.taskTerminated):
            signal.connect(lambda task=task: self._tasks.remove(task) if task in self._tasks else None)

    # ---- the tree ------------------------------------------------------------------------------

    def render(self) -> None:
        led, s = self.ledger, self.ledger.settings
        self.note.setVisible(s is None or s.links is None)
        if s is None:
            self.note.setText(self.tr("設定ファイルに組織台帳（organizations）なし。管理者に連絡"))
        elif s.links is None:
            self.note.setText(self.tr("組織の紐付けの表（organizations.links）がないため、組織に項目の紐付け不可"))
        book = led.book
        keep = self._want or (self.chosen().id if self.chosen() is not None else "") or (self._form_id or "")
        self.tree.blockSignals(True)
        self.tree.clear()
        if book is None:
            self.tree.blockSignals(False)
            self.say(led.status_text())
            self.empty.say(self._why_empty("", ""))
            if self._form_id is None:
                self._show_form(None)
            self._update_buttons()
            self.render_links()
            return
        countries = sorted({o.country for o in book.orgs if o.country})
        chosen_country = self.country_filter.currentData() or ""
        self.country_filter.blockSignals(True)
        self.country_filter.clear()
        self.country_filter.addItem(self.tr("すべての国"), "")
        for c in countries:
            self.country_filter.addItem(c, c)
        self.country_filter.setCurrentIndex(max(0, self.country_filter.findData(chosen_country)))
        self.country_filter.blockSignals(False)
        text, country = self.search.text(), self.country_filter.currentData() or ""

        def wanted(o: Organization) -> bool:
            return (o.active or self.all.isChecked()) and (not country or o.country == country) and o.matches(text)

        parents: list[QTreeWidgetItem] = []
        select = None
        for depth, o in book.tree(wanted):
            n = book.link_count(o.id)
            item = QTreeWidgetItem([o.name + ("" if o.active else self.tr("（廃止）")), o.kind, o.country, str(n) if n else ""])
            item.setData(0, Qt.ItemDataRole.UserRole, o.id)
            item.setToolTip(0, plain_tip("\n".join(t for t in (o.name_en, o.kana, "、".join(o.aliases), o.id, o.note) if t)))
            if not wanted(o):  # there as above one found
                faint(item, 4)
            del parents[depth:]
            (parents[-1].addChild(item) if parents else self.tree.addTopLevelItem(item))
            parents.append(item)
            if keep and o.id.casefold() == keep.casefold():
                select = item
        self.tree.expandAll()
        if select is not None:
            self.tree.setCurrentItem(select)
            select.setSelected(True)
            self.tree.scrollToItem(select)
        self.tree.blockSignals(False)
        if self._want and select is not None:
            self._want = ""
        self.say(self._count_text(book, wanted, bool(text.strip() or country)))
        self.empty.say(self._why_empty(text, country))
        self._sync_form()

    def _why_empty(self, text: str, country: str) -> str:
        """Why the tree shows no organisation: said in it (EmptyNote)."""
        led, book = self.ledger, self.ledger.book
        if book is None:
            return why_empty(self.tr("組織台帳"), missing=led.status_text() if led.settings is None else "", read=False, loading=led.loading,
                             failure=led.failure)
        retired = self.tr("廃止済みを除く") if not self.all.isChecked() and any(not o.active for o in book.orgs) else ""
        return why_empty(self.tr("組織"), total=len(book.orgs), narrowed=(quoted(text), self.tr("国 {c}").format(c=country) if country else "", retired),
                         none=self.tr("組織の登録なし（「追加」で登録）"))

    def _count_text(self, book, wanted, filtered: bool) -> str:
        """How many are shown of how many, and the last reading's trouble."""
        n = len(book.orgs)
        m = sum(1 for o in book.orgs if wanted(o))
        if filtered:
            text = self.tr("{m} 組織が該当（全 {n} 組織）").format(m=m, n=n) if m else self.tr("該当する組織なし（全 {n} 組織）").format(n=n)
        else:
            hidden = n - m
            text = self.tr("{m} 組織").format(m=m) + (self.tr("（廃止済みの {k} 組織は非表示）").format(k=hidden) if hidden else "")
        if self.ledger.loading:
            text += self.tr("。最新を取得中…")
        elif self.ledger.failure:
            text += self.tr("。最新の取得に失敗: {why}").format(why=self.ledger.failure)
        return text

    def _sync_form(self) -> None:
        """The form follows the chosen organisation, but is not drawn again (what is typed lost) for the same one."""
        o, book = self.chosen(), self.ledger.book
        if o is not None and (self._form_id is None or o.id.casefold() != self._form_id.casefold()):
            self._show_form(o)
        elif self._form_id is None or (self._form_id and book is not None and book.find(self._form_id) is None):
            self._show_form(None)  # none, or the one in the form deleted
        else:
            stored = self._form_org()
            if stored is not None and stored != self.form.original and not self.form.edited():
                self._show_form(stored)  # changed elsewhere (made 今はない, read again), nothing typed here: as it is now
            else:
                self._update_buttons()
        self.render_links()

    def _chosen_changed(self) -> None:
        # One clicked in the tree: its form (none clicked: the form stays as it is).
        o = self.chosen()
        if o is not None and (self._form_id is None or o.id.casefold() != self._form_id.casefold()):
            self._show_form(o)
        self.render_links()

    def _show_form(self, o: Optional[Organization], parent_id: str = "", new: bool = False) -> None:
        """`o` in the form; None: a new one with `new` (under `parent_id`), else none (the hint, nothing to type in)."""
        ready = self.ledger.book is not None
        self._form_turn += 1
        self._form_id = o.id if o is not None else ("" if new else None)
        self._new_parent = parent_id if o is None and new else ""
        none = self._form_id is None
        self.form_box.setEnabled(ready)
        self.form_hint.setVisible(none)
        self.form.setEnabled(not none)
        self.save_button.setEnabled(not none)
        self.revert_button.setEnabled(not none)
        # Another one opens on 基本 (its links stay in front while going through them).
        if self.form.tabs.currentWidget() is not self.links_box or o is None:
            self.form.tabs.setCurrentIndex(0)
        name = o.name if o is not None else ""
        short = name if len(name) <= TITLE_CHARS else name[:TITLE_CHARS - 1] + "…"
        self.form_box.setTitle(self.tr("組織「{n}」").format(n=short) if o is not None else (
            self.tr("組織") if none else self.tr("新しい組織")))
        self.form_box.setToolTip(plain_tip(name) if short != name else "")
        self.form.set_org(o, parent_id)
        self.say_form("")
        self.render_links()  # the links of the one in the form (none for a new one)

    def _update_buttons(self) -> None:
        ready = self.ledger.book is not None
        o = self.chosen()
        self.buttons["new"].setEnabled(ready)
        self.buttons["child"].setEnabled(ready and o is not None)
        self.buttons["delete"].setEnabled(ready and o is not None)
        has_links = ready and self.ledger.has_links and self._form_org() is not None
        self.form.tabs.setTabVisible(self.form.tabs.indexOf(self.links_box), has_links)
        picked = self._picked_links()
        self.buttons["open"].setEnabled(len(picked) == 1)
        self.buttons["edit_link"].setEnabled(len(picked) == 1)
        self.buttons["unlink"].setEnabled(bool(picked))

    def show_org(self, org_id: str) -> None:
        """An organisation shown and chosen (an item's 「組織を開く」), the dock in front."""
        self.show()
        self.raise_()
        self.search.clear()
        self.all.setChecked(self.all.isChecked() or (self.ledger.book is not None and self.ledger.book.find(org_id) is not None
                                                     and not self.ledger.book.find(org_id).active))
        self._want = org_id
        if self.ledger.book is None:
            self.ledger.load()
        else:
            self.render()

    # ---- editing -------------------------------------------------------------------------------

    def create(self, below: bool = False) -> None:
        """A new organisation in the form (under the chosen one with `below`), saved with 「保存」."""
        o = self.chosen()
        self.tree.clearSelection()
        self._show_form(None, o.id if below and o is not None else "", new=True)
        self.form.name.setFocus()
        self.reveal(self.form_box)

    def save(self) -> None:
        if self._form_id is None:
            return
        problems = self.form.problems()
        if problems:
            self.say_form("・".join(problems))
            return
        value, turn = self.form.value(), self._form_turn
        self.save_button.setEnabled(False)
        self.say_form(self.tr("保存中…"))

        def done(saved: Organization) -> None:
            self.save_button.setEnabled(self._form_id is not None)
            said = self.tr("「{n}」を保存").format(n=saved.name)
            if turn != self._form_turn:  # another one opened meanwhile: it stays, with what is typed there
                self.say(said)
                return
            typed = self.form.value()
            self._want = saved.id
            # (A new one is that one now: saved again, it is updated.)
            self._form_id, self.form.original = saved.id, saved
            self.render()
            if typed == value:
                self._show_form(saved)  # what was saved (the same one is not drawn again by render)
            else:  # typed on while it was saved: kept
                said += self.tr("（そのあとの入力は未保存）")
            self.say_form(said)

        def failed(message: str) -> None:
            self.save_button.setEnabled(self._form_id is not None)
            if turn != self._form_turn:
                self.say(self.tr("「{n}」の保存に失敗: {m}").format(n=value.name, m=message))
                return
            self.say_form(message)

        self.ledger.save_org(value, done, failed, self.form.original)

    def delete(self, confirm: bool = True) -> None:
        o, book = self.chosen(), self.ledger.book
        if o is None or book is None:
            return
        problems = delete_problems(o, book)
        if problems:
            if o.active and (not confirm or ask_no(self, self.tr("組織の削除"), self.tr(
                    "「{n}」は{why}ため削除不可。「有効」を外して廃止済みにしますか？").format(n=o.name, why="・".join(problems)),
                    self.tr("有効を外す"))):
                self.ledger.save_org(_inactive(o), lambda _s: self.say(self.tr("「{n}」の「有効」を解除").format(n=o.name)), self.say, o)
            else:
                self.say(self.tr("「{n}」は{why}ため削除不可").format(n=o.name, why="・".join(problems)))
            return
        if confirm and not ask_no(self, self.tr("組織の削除"), self.tr("「{n}」を台帳から削除しますか？").format(n=o.name), self.tr("削除")):
            return
        self.ledger.delete_org(o, lambda: self.say(self.tr("「{n}」を削除").format(n=o.name)), self.say)

    # ---- the links -----------------------------------------------------------------------------

    def _shown_links(self) -> list[OrgLink]:
        o, book = self._form_org(), self.ledger.book
        if o is None or book is None:
            return []
        now = time.time() * 1000
        return [x for x in book.links_of_org(o.id, below=self.below.isChecked()) if self.past.isChecked() or not x.is_past(now)]

    def render_links(self) -> None:
        self.links.clear()
        book = self.ledger.book
        shown = self._shown_links()
        o = self._form_org()
        if book is None or o is None:
            self._links_title(0, 0)
            self._update_buttons()
            return
        now = time.time() * 1000
        by_type: dict[str, list[OrgLink]] = {}
        for x in shown:
            by_type.setdefault(x.type, []).append(x)
        for t in ITEM_TYPES:
            rows = by_type.get(t)
            if not rows:
                continue
            group = QTreeWidgetItem([self.tr("{what}（{n}）").format(what=ITEM_LABELS[t], n=len(rows))])
            group.setFirstColumnSpanned(True)
            self.links.addTopLevelItem(group)
            for x in sorted(rows, key=lambda x: (x.label or x.item, link_sort_key(x))):
                item = QTreeWidgetItem([x.label or x.item, x.kind, "" if x.org.casefold() == o.id.casefold() else book.label(x.org),
                                        day_text(x.start), day_text(x.end), x.source])
                item.setData(0, Qt.ItemDataRole.UserRole, x.oid if x.oid is not None else x.id)
                item.setToolTip(0, plain_tip("\n".join(t for t in (x.item, x.note) if t)))
                if x.is_past(now):
                    faint(item, len(LINK_COLUMNS))
                group.addChild(item)
            group.setExpanded(True)
        total = len(book.links_of_org(o.id, below=self.below.isChecked()))
        self._links_title(len(shown), total - len(shown))
        self._update_buttons()

    def _links_title(self, shown: int, hidden: int) -> None:
        """The tab 「紐付いた項目 3」, and the past ones not shown on 「過去の紐付けも表示（2）」."""
        i = self.form.tabs.indexOf(self.links_box)
        self.form.tabs.setTabText(i, self.tr("紐付いた項目 {n}").format(n=shown) if shown else self.tr("紐付いた項目"))
        self.past.setText(self.tr("過去の紐付けも表示（{k}）").format(k=hidden) if hidden else self.tr("過去の紐付けも表示"))

    def _tab_changed(self) -> None:
        """「保存」「元に戻す」 under 基本・詳細 only."""
        self.save_row.setVisible(self.form.tabs.currentWidget() is not self.links_box)

    def _picked_links(self) -> list[OrgLink]:
        book = self.ledger.book
        if book is None:
            return []
        keys = {i.data(0, Qt.ItemDataRole.UserRole) for i in self.links.selectedItems() if i.parent() is not None}
        return [x for x in self._shown_links() if (x.oid if x.oid is not None else x.id) in keys]

    def _link_of(self, item: Optional[QTreeWidgetItem]) -> Optional[OrgLink]:
        if item is None or item.parent() is None:
            return None
        key = item.data(0, Qt.ItemDataRole.UserRole)
        return next((x for x in self._shown_links() if (x.oid if x.oid is not None else x.id) == key), None)

    def edit_link(self) -> Optional[OrgLinkDialog]:
        picked = self._picked_links()
        if len(picked) != 1:
            return None
        dialog = OrgLinkDialog(self.ledger, picked[0], self, self.tr("組織の紐付けの編集"), self.countries)
        dialog.setModal(True)
        dialog.open()
        return dialog

    def unlink(self, confirm: bool = True) -> None:
        picked = self._picked_links()
        if not picked:
            return
        if confirm and not ask_no(self, self.tr("紐付けを解除"), self.tr("選択した {n} 件の紐付けを解除（項目と組織は残る。所属が変わったときは「編集…」で「終了」を入力）").format(
                n=len(picked)), self.tr("解除")):
            return
        self.ledger.delete_links(picked, lambda n: self.say(self.tr("{n} 件の紐付けを解除").format(n=n)), self.say)

    # ---- opening the items ------------------------------------------------------------------------

    def open_item(self, item: Optional[QTreeWidgetItem]) -> bool:
        """A linked item opened where it lives; False when it cannot be (that feature not here)."""
        x = self._link_of(item)
        if x is None:
            return False
        what = x.label or x.item
        port = None
        if x.type in (MEMBER, CLASS, THING, OBSERVATION):
            port = self.ports.observations()
            opener = {MEMBER: "open_member", CLASS: "open_class", THING: "open_thing", OBSERVATION: "open_record_id"}[x.type]
            if port is not None and getattr(port, opener, None) is not None:
                getattr(port, opener)(x.item)
                return True
        elif x.type == BUILDING:
            port = self.ports.buildings()
            if port is not None:
                port.show_building(x.item)
                return True
        elif x.type == EVENT:
            port = self.ports.events()
            if port is not None and getattr(port, "show_event", None) is not None:
                port.show_event(x.item)
                return True
        elif x.type == REFERENCE:
            port = self.ports.references()
            if port is not None and getattr(port, "show_info_ids", None) is not None:
                port.show_info_ids([x.item], what)
                return True
        elif x.type == NAMED_AREA:
            return self._show_areas([x.item], fit=True)
        self.say(self.tr("「{w}」は表示不可（{what}の機能なし）").format(w=what, what=ITEM_LABELS.get(x.type, x.type)))
        return False

    def _show_areas(self, area_ids: list, fit: bool, buildings: Optional[list] = None) -> bool:
        port = self.ports.org_areas()
        areas = [a for a in (port.find_id(i) for i in area_ids) if a is not None] if port is not None else []
        if not areas and not buildings:
            if area_ids:
                self.say(self.tr("地名が見つからない（共有の関心地域の地名のレイヤーが未取得か、該当する地名なし）"))
            return False

        def drawn(with_shapes: list) -> None:
            rings = [r for a in with_shapes for r in (a.rings or [])] + [r for b in buildings or [] for r in bl.clean_rings(b.rings)]
            self._draw(rings, fit)

        if port is not None and areas:
            port.shapes(areas, drawn, self.say)
        else:
            drawn([])
        return True

    def _draw(self, rings: list, fit: bool) -> None:
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if not rings:
            self.say(self.tr("地図に表示する範囲なし"))
            return
        crs = self.canvas.mapSettings().destinationCrs()
        xf = from_wgs84(crs)
        box: Optional[QgsRectangle] = None
        for ring in rings:
            g = rings_geometry([ring])
            if g is None or g.isEmpty():
                continue
            g.transform(xf)
            self.band.addGeometry(g, None)
            b = g.boundingBox()
            box = b if box is None else _union(box, b)
        if fit and box is not None:
            pad = max(box.width(), box.height()) * 0.15 or 200
            self.canvas.setExtent(QgsRectangle(box.xMinimum() - pad, box.yMinimum() - pad, box.xMaximum() + pad, box.yMaximum() + pad))
            self.canvas.refresh()

    def show_on_map(self) -> None:
        """「地図に表示」: the named areas and buildings linked (as listed) outlined, the map fitted to them."""
        if not self.buttons["map"].isChecked():
            self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
            return
        shown = self._shown_links()
        area_ids = list(dict.fromkeys(x.item for x in shown if x.type == NAMED_AREA))
        building_ids = list(dict.fromkeys(x.item for x in shown if x.type == BUILDING))
        s = self.context.config.buildings
        if building_ids and s is not None:
            client = self.context.esri()
            self._start(self.tr("建物の外形の取得"), lambda task: bl.load_by_ids(client, s, building_ids, cancelled=task.isCanceled),
                        lambda found: self._show_areas(area_ids, True, found))
        elif not self._show_areas(area_ids, True):
            self.buttons["map"].setChecked(False)

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().hideEvent(event)
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        self.buttons["map"].setChecked(False)

    def close_down(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for signal, slot in ((self.ledger.changed, self.render), (self.context.configChanged, self._settings_read)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        try:
            self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
            scene = self.band.scene()
            if scene is not None:
                scene.removeItem(self.band)
        except RuntimeError:
            pass


def _inactive(o: Organization) -> Organization:
    return replace(o, active=False)


def _union(a: QgsRectangle, b: QgsRectangle) -> QgsRectangle:
    out = QgsRectangle(a)
    out.combineExtentWith(b)
    return out
