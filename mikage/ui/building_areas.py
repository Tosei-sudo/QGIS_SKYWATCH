"""
建物と地域の紐付け in the 「建物」 dock (core/building_areas.py; tsudo 2026-12-03
「建物ドックに追加しよう。ジオメトリ的に関係があるところを簡単に紐付けられるように。
ただ、重なってなくてもできるようにして」):

- `AreaLinkField`: the chosen building's 欄「地域」: the areas it is linked to and
  how (所属・隣接・関連), 「＋ 地域…」, and 「編集…」「解除」 in 「その他 ▾」 (those
  who edit buildings); saved at once.
- `AreaLinkDialog` (「＋ 地域…」): the areas near the building by how far its
  outline is from theirs (meeting it first; up to the distance asked, 500 m by
  default), each under its 上位の地域 when that is listed too, with the 関係
  offered (所属 when the building's centre is in it, else 隣接); others found
  by their name or by a click on the map. Several at once.
- `AreaKindDialog` (「編集…」): a link's 関係 and note.
- `BulkAreaLinkDialog` (「地域にまとめて紐付け…」): one area, the buildings in
  it (ticked) and around it (not ticked), linked at once.

The two lists stay open beside the map (not modal), so that the map can be
clicked (「地図で選択」).
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.gui import QgsMapToolEmitPoint
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core import building_areas as ba
from ..core import buildings as bl
from ..core.named_areas import area_tree, category_names
from ..qgis_io import map_tools
from ..qgis_io.geometry import clicked_place
from ..qgis_io.tasks import run_task
from .area_pick_dialog import AreaPickDialog
from .docks import name_cancel, plain_label, plain_tip
from .fit import fit_text
from .flow_layout import FlowLayout
from .more_menu import MoreMenu

#: Rows drawn grey (linked already, pulled down, no 管理番号).
FAINT = QColor("#6b7280")
#: Areas found by their name, at most (the rest by typing more).
MOST_NAMED = 50
#: Farther than this an area is not measured (a name found far away: its distance only told).
FAR_M = 10_000_000.0


def suggested(near: Optional[ba.Near], limit: float) -> str:
    """The 関係 offered: 所属 with the building's centre in the area, 隣接 within the distance asked, else 関連."""
    if near is None:
        return ba.RELATED
    if near.relation.inside:
        return ba.IN
    return ba.NEXT if near.distance <= limit else ba.RELATED


def area_path(book, area_id: str) -> str:
    """「神奈川県 ▸ 横須賀市 ▸ 横須賀本港」: an area and those above it (PARENT_ID) as far as the book has them."""
    names, seen = [], set()
    a = book.find_id(area_id) if book is not None and area_id else None
    while a is not None and a.key not in seen:
        seen.add(a.key)
        names.append(a.name)
        a = book.find_id(a.parent) if a.parent else None
    return " ▸ ".join(reversed(names)) if names else area_id


def save_in_task(client, settings, edits: ba.LinkEdits, building_ids: Sequence[str], done: Callable, failed: Callable[[str], None],
                 description: str = "建物と地域の紐付けの保存"):
    """The edits written, then the rows of `building_ids` read again: done((Saved, {id: rows})) on the main thread."""
    ids = sorted(set(building_ids))

    def work(_task):
        saved = ba.save_links(client, settings, edits)
        return saved, ba.load_links(client, settings, ids)

    return run_task(description, work, done, failed)


def saved_text(saved: ba.Saved) -> str:
    parts = [t for t in (f"追加 {saved.added} 件" if saved.added else "", f"変更 {saved.updated} 件" if saved.updated else "",
                         f"削除 {saved.deleted} 件" if saved.deleted else "") if t]
    text = "紐付けを保存（" + "・".join(parts) + "）" if parts else "紐付けに変更なし"
    return f"{text}。{saved.problem}" if saved.problem else text


# ---- the dock's 欄「地域」 ---------------------------------------------------------------------------


class AreaLinkField(QWidget):
    """
    The chosen building's links to areas. `host` is the 「建物」 dock: its
    `settings` (the ledger's), `area_book()`, `area_name(id)`, `context`,
    `canvas`, `allows(feature)`, `say(text)` and `links_read(id, rows)`.
    """

    def __init__(self, host, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.host = host
        self.building: Optional[bl.LedgerBuilding] = None
        #: The building's rows (外した too); None while they are read.
        self.rows: Optional[list[ba.AreaLink]] = None
        self.dialog: Optional[AreaLinkDialog] = None
        self.task = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setToolTip(self.tr("紐付けた地域と関係（ダブルクリックで編集）"))
        self.list.itemDoubleClicked.connect(lambda _i: self.edit())
        self.list.itemSelectionChanged.connect(self._update)
        layout.addWidget(self.list)
        self.text = plain_label(QLabel())
        self.text.setWordWrap(True)
        layout.addWidget(self.text)
        row = FlowLayout()
        self.add_button = QPushButton(self.tr("＋ 地域…"))
        self.add_button.setToolTip(self.tr("建物の近くの地域（重ならないものも含む）を距離の近い順に表示して紐付け。名前や地図のクリックでも選択可能"))
        self.add_button.clicked.connect(lambda: self.add())
        self.edit_button = QPushButton(self.tr("編集…"))
        self.edit_button.setToolTip(self.tr("選択した紐付けの関係（所属・隣接・関連）とメモを編集"))
        self.edit_button.clicked.connect(lambda: self.edit())
        self.remove_button = QPushButton(self.tr("解除"))
        self.remove_button.setToolTip(self.tr("選択した紐付けを解除（取り込みで作成された紐付けは、次の取り込みで再作成されない）"))
        self.remove_button.clicked.connect(lambda: self.remove())
        self.more = MoreMenu(self, [self.edit_button, self.remove_button])
        self.more.add_to(self.list)
        row.addWidget(self.add_button)
        row.addWidget(self.more.button)
        self.buttons = QWidget()
        self.buttons.setLayout(row)
        layout.addWidget(self.buttons)

    # ---- state ---------------------------------------------------------------------------------

    def usable(self) -> bool:
        s = self.host.settings
        return s is not None and s.area_links is not None

    def editable(self) -> bool:
        return self.usable() and self.host.allows(bl.EDIT)

    def set_building(self, building: Optional[bl.LedgerBuilding], rows: Optional[Sequence[ba.AreaLink]]) -> None:
        same = self.building is not None and building is not None and self.building.id == building.id
        self.building = building
        self.rows = None if rows is None else list(rows)
        if not same and self.dialog is not None and not sip.isdeleted(self.dialog) and self.dialog.isVisible():
            self.dialog.reject()
        self.render()

    def links(self) -> list[ba.AreaLink]:
        """The building's links (not those 外した)."""
        return [x for x in self.rows or [] if not x.removed]

    def render(self) -> None:
        keep = self._chosen()
        self.list.clear()
        book = self.host.area_book()
        links = self.links()
        for x in links:
            item = QListWidgetItem(ba.link_text(x, self.host.area_name))
            item.setData(Qt.ItemDataRole.UserRole, x.oid)
            tips = [area_path(book, x.area), self.tr("管理番号 {i}").format(i=x.area)]
            tips += [t for t in (x.source and self.tr("出典 {s}").format(s=x.source), x.note,
                                 x.updated_by and self.tr("更新 {w}").format(w=x.updated_by)) if t]
            item.setToolTip(plain_tip("\n".join(tips)))
            self.list.addItem(item)
            if keep is not None and keep.oid == x.oid:
                item.setSelected(True)
                self.list.setCurrentItem(item)
        self.list.setVisible(bool(links))
        n = min(len(links), 4)
        if n:
            self.list.doItemsLayout()
            rows = sum(max(self.list.visualItemRect(self.list.item(i)).height(), self.list.sizeHintForRow(i)) for i in range(n))
            self.list.setFixedHeight(rows + 2 * self.list.frameWidth() + 4)
        if self.building is None:
            text = ""
        elif self.rows is None:
            text = self.tr("読み込み中…")
        elif not links:
            text = self.tr("なし")
        else:
            text = ""
        self.text.setText(text)
        self.text.setVisible(bool(text))
        self.buttons.setVisible(self.editable())
        self._update()

    def update_buttons(self) -> None:
        """The buttons shown to those who edit buildings (the roles changed), enabled as now."""
        self.buttons.setVisible(self.editable())
        self._update()

    def _chosen(self) -> Optional[ba.AreaLink]:
        item = self.list.currentItem()
        if item is None or not item.isSelected():
            return None
        oid = item.data(Qt.ItemDataRole.UserRole)
        return next((x for x in self.links() if x.oid == oid), None)

    def _update(self) -> None:
        ready = self.building is not None and self.rows is not None and self.task is None
        chosen = self._chosen() is not None
        book = self.host.area_book()
        self.add_button.setEnabled(ready and book is not None and book.settings is not None)
        self.edit_button.setEnabled(ready and chosen)
        self.remove_button.setEnabled(ready and chosen)

    # ---- changing ------------------------------------------------------------------------------

    def add(self) -> Optional["AreaLinkDialog"]:
        """「＋ 地域…」: the areas near the building (beside the map), saved when 「紐付け」 is pressed."""
        b = self.building
        book = self.host.area_book()
        if b is None or self.rows is None or book is None or book.settings is None or not self.editable():
            return None
        if self.dialog is not None and not sip.isdeleted(self.dialog) and self.dialog.isVisible():
            self.dialog.raise_()
            return self.dialog
        dialog = AreaLinkDialog(b, self.rows, book, self.host.context.esri, self.host.canvas, self)
        dialog.accepted.connect(lambda: self.save(dialog.edits()))
        self.dialog = dialog
        dialog.show()
        return dialog

    def edit(self) -> Optional["AreaKindDialog"]:
        x = self._chosen()
        if x is None or not self.editable() or self.task is not None:
            return None
        dialog = AreaKindDialog(x, self.host.area_name(x.area), self)
        dialog.setModal(True)
        dialog.accepted.connect(lambda: self.save(ba.plan_change(x, dialog.kind(), dialog.note())))
        dialog.show()
        return dialog

    def remove(self) -> bool:
        x = self._chosen()
        if x is None or not self.editable() or self.task is not None:
            return False
        self.save(ba.plan_remove(x))
        return True

    def save(self, edits: ba.LinkEdits) -> None:
        b, s = self.building, self.host.settings
        if b is None or s is None or not edits:
            return
        client = self.host.context.esri()

        def done(result) -> None:
            self.task = None
            saved, rows = result
            if sip.isdeleted(self):
                return
            self.host.links_read(b.id, rows.get(b.id, []))
            self.host.say(self.tr(saved_text(saved)))
            self._update()

        def failed(message: str) -> None:
            self.task = None
            if sip.isdeleted(self):
                return
            self.host.say(self.tr("紐付けの保存に失敗: {m}").format(m=message))
            self._update()

        self.task = save_in_task(client, s, edits, [b.id], done, failed)
        self._update()


class AreaKindDialog(QDialog):
    """A link's 関係 and note."""

    def __init__(self, link: ba.AreaLink, area_name: str, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(self.tr("地域との紐付けの編集"))
        form = QFormLayout(self)
        form.addRow(self.tr("地域"), plain_label(QLabel(area_name)))
        self.kind_select = QComboBox()
        for k in ba.KINDS:
            self.kind_select.addItem(self.tr(k), k)
        self.kind_select.setCurrentIndex(max(0, self.kind_select.findData(link.kind)))
        self.kind_select.setToolTip(self.tr("所属: その地域の施設の建物・隣接: 隣にある・関連: その他"))
        form.addRow(self.tr("関係"), self.kind_select)
        self.note_edit = QLineEdit(link.note)
        form.addRow(self.tr("メモ"), self.note_edit)
        if link.source:
            form.addRow(self.tr("出典"), plain_label(QLabel(link.source)))
        buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("保存"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def kind(self) -> str:
        return self.kind_select.currentData()

    def note(self) -> str:
        return self.note_edit.text().strip()


# ---- the lists ----------------------------------------------------------------------------------------


class _PickOnMap:
    """「地図で選択」 of a list beside the map: a click there gives (lon, lat) to `clicked`; off with Esc or the button."""

    def __init__(self, canvas, button: QPushButton, clicked: Callable[[float, float], None]):
        self.canvas = canvas
        self.button = button
        self.clicked = clicked
        self.tool = QgsMapToolEmitPoint(canvas) if canvas is not None else None
        if self.tool is not None:
            self.tool.canvasClicked.connect(self._clicked)
            canvas.mapToolSet.connect(self._tool_changed)
        button.setCheckable(True)
        button.setEnabled(self.tool is not None)
        button.toggled.connect(self._toggled)

    def _toggled(self, on: bool) -> None:
        if self.tool is None:
            return
        if on:
            map_tools.take(self.canvas, self.tool)
        else:
            map_tools.give_back(self.canvas, self.tool)

    def _tool_changed(self, new_tool, _old=None) -> None:
        if new_tool is not self.tool and not sip.isdeleted(self.button) and self.button.isChecked():
            self.button.setChecked(False)

    def _clicked(self, point, _button=None) -> None:
        p = clicked_place(self.canvas, point)
        if p is not None:  # (off the earth a wide UTM view shows, or a map showing nothing: nothing there to choose)
            self.clicked(p.x(), p.y())

    def stop(self) -> None:
        if self.tool is None:
            return
        if not sip.isdeleted(self.button):
            self.button.setChecked(False)
        map_tools.give_back(self.canvas, self.tool)
        try:
            self.canvas.mapToolSet.disconnect(self._tool_changed)
        except (TypeError, RuntimeError):
            pass


def _limit_box(parent: QWidget) -> QSpinBox:
    spin = QSpinBox(parent)
    spin.setRange(ba.NEAR_MIN_M, ba.NEAR_MAX_M)
    spin.setSingleStep(100)
    spin.setValue(ba.NEAR_M)
    spin.setSuffix(" m")
    spin.setToolTip(parent.tr("この距離までの地域・建物を表示（外形どうしの距離。重なる場合は 0）"))
    return spin


def _kind_box(parent: QWidget) -> QComboBox:
    box = QComboBox(parent)
    for k in ba.KINDS:
        box.addItem(parent.tr(k), k)
    box.setToolTip(parent.tr("選択した行の関係（所属: その地域の施設の建物・隣接: 隣にある・関連: その他）"))
    return box


#: The rows of 「＋ 地域…」 offered: every area, the areas of interest (関心地域・両方) or the place names (地名・両方).
EVERY, INTEREST, PLACE = "all", "interest", "place"
AREA_COLUMNS = ("地域", "距離", "関係", "用途", "カテゴリー")
_NAME, _DISTANCE, _KIND, _USE, _CATEGORY = range(len(AREA_COLUMNS))


class AreaLinkDialog(QDialog):
    """
    「＋ 地域…」: the areas near a building to link it to. `edits()` once
    accepted. `client_of()` gives an EsriClient (read in tasks).
    """

    def __init__(self, building: bl.LedgerBuilding, rows: Sequence[ba.AreaLink], book, client_of: Callable, canvas=None, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.building = building
        self.rows = list(rows)
        self.book = book
        self.client_of = client_of
        #: The areas near the building (by key) as read for `limit_read`; None while read.
        self.near: Optional[dict[str, ba.Near]] = None
        self.limit_read = 0
        #: Areas found by their name or by a click (key → Near or None: not measured).
        self.found: dict[str, tuple[object, Optional[ba.Near]]] = {}
        #: The rows ticked: key → 関係.
        self.ticked: dict[str, str] = {}
        self.failure = ""
        self._round = 0
        self._items: dict[str, QTreeWidgetItem] = {}
        self._areas: dict[str, object] = {}
        self.setWindowTitle(self.tr("地域に紐付ける: {b}").format(b=building.label))
        layout = QVBoxLayout(self)
        intro = plain_label(QLabel(self.tr("「{b}」の近くの地域（外形どうしの距離の近い順。重ならない地域も表示）。チェックした地域に紐付け")
                                       .format(b=building.label)))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        top = FlowLayout()
        top.addWidget(QLabel(self.tr("距離")))
        self.limit = _limit_box(self)
        self._limit_timer = QTimer(self)
        self._limit_timer.setSingleShot(True)
        self._limit_timer.setInterval(500)
        self._limit_timer.timeout.connect(self.read)
        self.limit.valueChanged.connect(lambda _v: self._limit_timer.start())
        top.addWidget(self.limit)
        self.use_select = QComboBox()
        for key, text in ((EVERY, "すべて"), (INTEREST, "共有の関心地域"), (PLACE, "地名")):
            self.use_select.addItem(self.tr(text), key)
        self.use_select.setToolTip(self.tr("用途で絞り込み（「両方」の地域はどちらにも表示）"))
        self.use_select.currentIndexChanged.connect(lambda _i: self.render())
        top.addWidget(self.use_select)
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("名前・よみがな・別名・管理番号（遠くの地域も）"))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(200)
        self.search.textChanged.connect(lambda _t: self.render())
        top.addWidget(self.search)
        self.pick_button = QPushButton(self.tr("地図で選択"))
        self.pick_button.setToolTip(self.tr("地図をクリックした地点の地域を表示（Esc か再度押すと終了）"))
        top.addWidget(self.pick_button)
        holder = QWidget()
        holder.setLayout(top)
        layout.addWidget(holder)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(AREA_COLUMNS))
        self.tree.setHeaderLabels([self.tr(c) for c in AREA_COLUMNS])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setStretchLastSection(True)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.tree, 1)
        kind_row = QHBoxLayout()
        kind_row.addWidget(QLabel(self.tr("選択した行の関係")))
        self.kind_select = _kind_box(self)
        self.kind_select.activated.connect(lambda _i: self.set_kind(self.kind_select.currentData()))
        kind_row.addWidget(self.kind_select)
        kind_row.addStretch(1)
        layout.addLayout(kind_row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.picker = _PickOnMap(canvas, self.pick_button, self.picked)
        self.finished.connect(lambda _r: self.picker.stop())
        self.resize(620, 480)
        self.read()

    # ---- reading -------------------------------------------------------------------------------

    def read(self) -> None:
        """The areas within the distance asked, read and measured in a task."""
        s = self.book.settings
        limit = self.limit.value()
        box = ba.around_box(self.building.rings, limit)
        if s is None or box is None:
            self.near, self.failure = {}, (self.tr("地名のレイヤーが未設定") if s is None else self.tr("建物に外形なし"))
            self.render()
            return
        self._round += 1
        n = self._round
        client, token = self.client_of(), None
        rings = self.building.rings
        self.near, self.failure = None, ""
        self.render()

        def work(task):
            from ..core.named_areas import areas_near

            found = areas_near(client, s, box, token, task.isCanceled)
            return ba.nearby_areas(rings, found, limit, task.isCanceled)

        def done(found) -> None:
            if sip.isdeleted(self) or n != self._round:
                return
            self.near, self.limit_read = {x.item.key: x for x in found}, limit
            for x in found:
                self._areas[x.item.key] = x.item
            self.render()

        def failed(message: str) -> None:
            if sip.isdeleted(self) or n != self._round:
                return
            self.near, self.failure = {}, message
            self.render()

        run_task(self.tr("近くの地域の取得"), work, done, failed, hidden=True)

    def picked(self, lon: float, lat: float) -> None:
        """A click on the map: the areas holding it, measured, the smallest ticked."""
        rings = self.building.rings

        def done(areas: list) -> None:
            if sip.isdeleted(self):
                return
            if not areas:
                self.status.setText(self.tr("この地点に地域なし"))
                return
            for i, a in enumerate(areas):
                r = ba.relation(rings, a.rings, FAR_M)
                self.found[a.key] = (a, ba.Near(a, r) if r is not None else None)
                self._areas[a.key] = a
                if i == 0 and a.id and not self._linked(a):
                    self.ticked[a.key] = suggested(self.found[a.key][1], self.limit_read or self.limit.value())
            self.render()
            item = self._items.get(areas[0].key)
            if item is not None:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)

        if not self.book.at_point(lon, lat, done, lambda m: self.status.setText(self.tr("地点の地域の取得に失敗: {m}").format(m=m))):
            self.status.setText(self.tr("地名のレイヤーが未設定"))

    # ---- showing -------------------------------------------------------------------------------

    def _linked(self, area) -> Optional[ba.AreaLink]:
        return next((x for x in self.rows if not x.removed and area.id and x.same(self.building.id, area.id)), None)

    def _wanted(self, area) -> bool:
        use = self.use_select.currentData()
        if use == INTEREST and not area.is_interest or use == PLACE and not area.is_place:
            return False
        return True

    def _named(self) -> list:
        """The book's areas found by the words (not those near): measured when their shape is read."""
        text = self.search.text().strip()
        if not text or self.book.areas is None:
            return []
        near = self.near or {}
        out = [a for a in self.book.areas if a.active and a.key not in near and a.matches(text) and self._wanted(a)]
        return out[:MOST_NAMED]

    def candidates(self) -> list[tuple[object, Optional[ba.Near]]]:
        """The areas listed (near ones first, by distance; then those clicked or found by name), each with how it stands."""
        text = self.search.text()
        out: list[tuple[object, Optional[ba.Near]]] = [(x.item, x) for x in (self.near or {}).values()
                                                       if self._wanted(x.item) and x.item.matches(text)]
        keys = {a.key for a, _n in out}
        for key, (a, near) in self.found.items():
            if key not in keys and self._wanted(a):
                out.append((a, near))
                keys.add(key)
        for a in self._named():
            if a.key in keys:
                continue
            near = None
            if a.rings:
                r = ba.relation(self.building.rings, a.rings, FAR_M)
                near = ba.Near(a, r) if r is not None else None
            out.append((a, near))
            self._areas[a.key] = a
            keys.add(a.key)
        return out

    def render(self) -> None:
        names = category_names(getattr(self.book, "categories", None) or [])
        listed = self.candidates()
        nears = {a.key: n for a, n in listed}
        self.tree.blockSignals(True)
        self.tree.clear()
        self._items = {}
        stack: list[QTreeWidgetItem] = []
        limit = self.limit_read or self.limit.value()
        nested = False
        for depth, a in area_tree([a for a, _n in listed]):
            near = nears.get(a.key)
            linked = self._linked(a)
            kind = linked.kind if linked is not None else self.ticked.get(a.key, suggested(near, limit))
            cells = [a.name, ba.distance_text(near.distance) if near is not None else "—",
                     self.tr("紐付け済み（{k}）").format(k=linked.kind) if linked is not None else self.tr(kind), a.use,
                     names.get(a.category.casefold(), a.category)]
            item = QTreeWidgetItem(cells)
            item.setData(0, Qt.ItemDataRole.UserRole, a.key)
            tips = [area_path(self.book, a.id) if a.id else a.name, self.tr("管理番号 {i}").format(i=a.id) if a.id else self.tr("管理番号なし")]
            if near is not None and near.relation.inside:
                tips.append(self.tr("建物の中心がこの地域の中"))
            item.setToolTip(0, plain_tip("\n".join(tips)))
            if linked is not None or not a.id:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                for c in range(len(AREA_COLUMNS)):
                    item.setForeground(c, FAINT)
                if not a.id:
                    item.setToolTip(_KIND, self.tr("管理番号のない地域は紐付け不可（共有の関心地域で番号を付ける）"))
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Checked if a.key in self.ticked else Qt.CheckState.Unchecked)
            del stack[depth:]
            if depth and stack:
                stack[-1].addChild(item)
                nested = True
            else:
                self.tree.addTopLevelItem(item)
            stack.append(item)
            self._items[a.key] = item
        self.tree.setRootIsDecorated(nested)
        self.tree.expandAll()
        self.tree.blockSignals(False)
        if self.near is None:
            self.status.setText(self.tr("近くの地域を取得中…"))
        elif self.failure:
            self.status.setText(self.tr("近くの地域は取得不可: {m}").format(m=self.failure))
        elif not listed:
            self.status.setText(self.tr("{d} 以内に地域なし（距離を広げるか、名前・地図で選択）").format(d=ba.distance_text(limit)))
        else:
            self.status.setText(self.tr("{d} 以内 {n} 件").format(d=ba.distance_text(limit), n=len(self.near)))
        self._update()

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if item.checkState(0) == Qt.CheckState.Checked:
            if key not in self.ticked:
                near = self._near_of(key)
                self.ticked[key] = suggested(near, self.limit_read or self.limit.value())
        else:
            self.ticked.pop(key, None)
        self.tree.blockSignals(True)
        item.setText(_KIND, self.tr(self.ticked.get(key) or suggested(self._near_of(key), self.limit_read or self.limit.value())))
        self.tree.blockSignals(False)
        self._update()

    def _near_of(self, key: str) -> Optional[ba.Near]:
        if self.near and key in self.near:
            return self.near[key]
        found = self.found.get(key)
        return found[1] if found else None

    def _selection_changed(self) -> None:
        keys = self._selected_keys()
        kinds = {self.ticked[k] for k in keys if k in self.ticked}
        if len(kinds) == 1:
            self.kind_select.setCurrentIndex(self.kind_select.findData(kinds.pop()))
        self._update()

    def _selected_keys(self) -> list[str]:
        out = []
        for item in self.tree.selectedItems():
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                out.append(item.data(0, Qt.ItemDataRole.UserRole))
        return out

    def tick(self, key: str, kind: Optional[str] = None) -> bool:
        """A row ticked (with its 関係, else the one offered); False when it is not listed or cannot be."""
        item = self._items.get(key)
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            return False
        item.setCheckState(0, Qt.CheckState.Checked)
        if kind is not None:
            self.ticked[key] = kind
            item.setText(_KIND, self.tr(kind))
        return True

    def set_kind(self, kind: str) -> None:
        """「選択した行の関係」: the selected rows ticked with it."""
        for key in self._selected_keys():
            self.tick(key, kind)
        self.kind_select.setCurrentIndex(max(0, self.kind_select.findData(kind)))
        self._update()

    def _update(self) -> None:
        n = len(self.ticked)
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText(self.tr("紐付け（{n}）").format(n=n) if n else self.tr("紐付け"))
        ok.setEnabled(n > 0)
        self.kind_select.setEnabled(bool(self._selected_keys()))

    def edits(self) -> ba.LinkEdits:
        out = ba.LinkEdits()
        for key, kind in self.ticked.items():
            a = self._areas.get(key) or (self.book.find(key) if self.book is not None else None)
            if a is None or not a.id:
                continue
            out += ba.plan_add(self.rows, self.building.id, a.id, kind)
        return out


BUILDING_COLUMNS = ("建物", "距離", "関係", "状態", "建物 ID")
_B_NAME, _B_DISTANCE, _B_KIND, _B_STATE, _B_ID = range(len(BUILDING_COLUMNS))


class BulkAreaLinkDialog(QDialog):
    """
    「地域にまとめて紐付け…」: the buildings in one area (ticked; not those
    pulled down) and around it (not ticked), linked to it at once. `edits()`
    once accepted. `building_settings_of()` the ledger's settings.
    """

    def __init__(self, book, building_settings_of: Callable, client_of: Callable, canvas=None, area=None, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.book = book
        self.building_settings_of = building_settings_of
        self.client_of = client_of
        self.area = None
        #: The buildings near the area (Near of LedgerBuilding) and the area's rows, as read; None while read.
        self.near: Optional[list[ba.Near]] = None
        self.area_rows: list[ba.AreaLink] = []
        self.limit_read = 0
        self.cut = False
        self.failure = ""
        self.ticked: dict[str, str] = {}
        self._round = 0
        self._items: dict[str, QTreeWidgetItem] = {}
        self.setWindowTitle(self.tr("地域にまとめて紐付け"))
        layout = QVBoxLayout(self)
        intro = plain_label(QLabel(self.tr("選択した地域の中の建物（チェックあり）と周辺の建物（チェックなし）を表示。チェックした建物をこの地域に紐付け")))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        top = FlowLayout()
        top.addWidget(QLabel(self.tr("地域")))
        self.area_label = plain_label(QLabel(self.tr("（未選択）")))
        top.addWidget(self.area_label)
        self.choose_button = QPushButton(self.tr("選択…"))
        self.choose_button.setToolTip(self.tr("名前・よみがな・別名・管理番号で地域を選択"))
        self.choose_button.clicked.connect(lambda: self.choose())
        top.addWidget(self.choose_button)
        self.pick_button = QPushButton(self.tr("地図で選択"))
        self.pick_button.setToolTip(self.tr("地図をクリックした地点の地域（最も小さいもの）を選択（Esc か再度押すと終了）"))
        top.addWidget(self.pick_button)
        top.addWidget(QLabel(self.tr("周辺の距離")))
        self.limit = _limit_box(self)
        self._limit_timer = QTimer(self)
        self._limit_timer.setSingleShot(True)
        self._limit_timer.setInterval(500)
        self._limit_timer.timeout.connect(self.read)
        self.limit.valueChanged.connect(lambda _v: self._limit_timer.start())
        top.addWidget(self.limit)
        holder = QWidget()
        holder.setLayout(top)
        layout.addWidget(holder)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(BUILDING_COLUMNS))
        self.tree.setHeaderLabels([self.tr(c) for c in BUILDING_COLUMNS])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setStretchLastSection(True)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.all_button = QPushButton(self.tr("すべて選択"))
        self.all_button.clicked.connect(lambda: self.tick_all(True))
        self.none_button = QPushButton(self.tr("すべて解除"))
        self.none_button.clicked.connect(lambda: self.tick_all(False))
        row.addWidget(self.all_button)
        row.addWidget(self.none_button)
        row.addStretch(1)
        row.addWidget(QLabel(self.tr("選択した行の関係")))
        self.kind_select = _kind_box(self)
        self.kind_select.activated.connect(lambda _i: self.set_kind(self.kind_select.currentData()))
        row.addWidget(self.kind_select)
        layout.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.picker = _PickOnMap(canvas, self.pick_button, self.picked)
        self.finished.connect(lambda _r: self.picker.stop())
        self.resize(640, 520)
        if area is not None:
            self.set_area(area)
        else:
            self.render()

    # ---- the area ------------------------------------------------------------------------------

    def choose(self) -> Optional[AreaPickDialog]:
        picker = AreaPickDialog(self.book, self, title=self.tr("紐付ける地域"))
        picker.setModal(True)
        picker.accepted.connect(lambda: self.set_area(picker.chosen()) if picker.chosen() is not None else None)
        picker.show()
        return picker

    def picked(self, lon: float, lat: float) -> None:
        def done(areas: list) -> None:
            if sip.isdeleted(self):
                return
            if not areas:
                self.status.setText(self.tr("この地点に地域なし"))
                return
            self.picker.stop()
            self.set_area(areas[0])

        if not self.book.at_point(lon, lat, done, lambda m: self.status.setText(self.tr("地点の地域の取得に失敗: {m}").format(m=m))):
            self.status.setText(self.tr("地名のレイヤーが未設定"))

    def set_area(self, area) -> None:
        """The area whose buildings are listed (its shape read first when it has none yet)."""
        self.area = area
        self.ticked = {}
        self.area_label.setText(area.name + (f"（{area.id}）" if area.id else ""))
        if not area.id:
            self.near, self.failure = [], self.tr("管理番号のない地域は紐付け不可（共有の関心地域で番号を付ける）")
            self.render()
            return
        if area.rings is None:
            self.near = None
            self.render()
            self.book.shape(area, lambda a: self._shaped(a), lambda m: self._failed(m))
            return
        self.read()

    def _shaped(self, area) -> None:
        if sip.isdeleted(self) or self.area is None or area.key != self.area.key:
            return
        self.area = area
        self.read()

    def _failed(self, message: str) -> None:
        if sip.isdeleted(self):
            return
        self.near, self.failure = [], message
        self.render()

    def read(self) -> None:
        """The buildings in and around the area, read and measured in a task."""
        a, s = self.area, self.building_settings_of()
        if a is None or not a.id:
            return
        limit = self.limit.value()
        box = ba.around_box(a.rings, limit)
        if s is None or box is None:
            self._failed(self.tr("建物台帳が未設定") if s is None else self.tr("地域に形なし"))
            return
        self._round += 1
        n = self._round
        client = self.client_of()
        rings = a.rings
        self.near, self.failure = None, ""
        self.render()

        def work(task):
            buildings = bl.load_in_box(client, s, box, cancelled=task.isCanceled)
            rows = ba.load_area_rows(client, s, a.id)
            return ba.nearby_buildings(rings, buildings, limit, task.isCanceled), rows, len(buildings) >= bl.MOST

        def done(result) -> None:
            if sip.isdeleted(self) or n != self._round:
                return
            found, rows, cut = result
            self.near, self.area_rows, self.cut, self.limit_read = found, rows, cut, limit
            linked = {x.building.casefold() for x in rows if not x.removed}
            self.ticked = {x.item.id: ba.IN for x in found
                           if x.relation.inside and not x.item.demolished and x.item.id.casefold() not in linked}
            self.render()

        def failed(message: str) -> None:
            if sip.isdeleted(self) or n != self._round:
                return
            self._failed(message)

        run_task(self.tr("地域の建物の取得"), work, done, failed, hidden=True)

    # ---- showing -------------------------------------------------------------------------------

    def _linked(self, building_id: str) -> Optional[ba.AreaLink]:
        k = building_id.casefold()
        return next((x for x in self.area_rows if not x.removed and x.building.casefold() == k), None)

    def render(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        self._items = {}
        for x in self.near or []:
            b = x.item
            linked = self._linked(b.id)
            kind = self.ticked.get(b.id, x.kind)
            cells = [b.name or self.tr("（名前なし）"), ba.distance_text(x.distance) + (self.tr("・中") if x.relation.inside else ""),
                     self.tr("紐付け済み（{k}）").format(k=linked.kind) if linked is not None else self.tr(kind), b.state, b.id]
            item = QTreeWidgetItem(cells)
            item.setData(0, Qt.ItemDataRole.UserRole, b.id)
            if linked is not None:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Checked if b.id in self.ticked else Qt.CheckState.Unchecked)
            if linked is not None or b.demolished:
                for c in range(len(BUILDING_COLUMNS)):
                    item.setForeground(c, FAINT)
            self.tree.addTopLevelItem(item)
            self._items[b.id] = item
        self.tree.blockSignals(False)
        if self.area is None:
            self.status.setText(self.tr("地域を選択（「選択…」か「地図で選択」）"))
        elif self.failure:
            self.status.setText(self.failure)
        elif self.near is None:
            self.status.setText(self.tr("地域の建物を取得中…"))
        else:
            inside = sum(1 for x in self.near if x.relation.inside)
            text = self.tr("中 {i} 棟・周辺 {o} 棟（{d} 以内）").format(i=inside, o=len(self.near) - inside, d=ba.distance_text(self.limit_read))
            if self.cut:
                text += self.tr("。建物が多いため {n} 棟まで読み込み（地域を小さくすると全棟を表示可能）").format(n=bl.MOST)
            self.status.setText(text)
        self._update()

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        bid = item.data(0, Qt.ItemDataRole.UserRole)
        x = next((n for n in self.near or [] if n.item.id == bid), None)
        if item.checkState(0) == Qt.CheckState.Checked:
            self.ticked.setdefault(bid, x.kind if x is not None else ba.RELATED)
        else:
            self.ticked.pop(bid, None)
        self.tree.blockSignals(True)
        item.setText(_B_KIND, self.tr(self.ticked.get(bid) or (x.kind if x is not None else ba.RELATED)))
        self.tree.blockSignals(False)
        self._update()

    def tick_all(self, on: bool) -> None:
        for bid, item in self._items.items():
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                item.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self._update()

    def set_kind(self, kind: str) -> None:
        for item in self.tree.selectedItems():
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                bid = item.data(0, Qt.ItemDataRole.UserRole)
                item.setCheckState(0, Qt.CheckState.Checked)
                self.ticked[bid] = kind
                self.tree.blockSignals(True)
                item.setText(_B_KIND, self.tr(kind))
                self.tree.blockSignals(False)
        self.kind_select.setCurrentIndex(max(0, self.kind_select.findData(kind)))
        self._update()

    def _selection_changed(self) -> None:
        kinds = {self.ticked.get(i.data(0, Qt.ItemDataRole.UserRole)) for i in self.tree.selectedItems()
                 if i.flags() & Qt.ItemFlag.ItemIsUserCheckable}
        kinds.discard(None)
        if len(kinds) == 1:
            self.kind_select.setCurrentIndex(max(0, self.kind_select.findData(kinds.pop())))
        self._update()

    def _update(self) -> None:
        n = len(self.ticked)
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText(self.tr("紐付け（{n} 棟）").format(n=n) if n else self.tr("紐付け"))
        ok.setEnabled(n > 0 and self.area is not None and bool(self.area.id))
        self.kind_select.setEnabled(any(i.flags() & Qt.ItemFlag.ItemIsUserCheckable for i in self.tree.selectedItems()))
        ready = self.near is not None and bool(self.near)
        self.all_button.setEnabled(ready)
        self.none_button.setEnabled(ready)

    def edits(self) -> ba.LinkEdits:
        out = ba.LinkEdits()
        if self.area is None or not self.area.id:
            return out
        for bid, kind in self.ticked.items():
            rows = [x for x in self.area_rows if x.building.casefold() == bid.casefold()]
            out += ba.plan_add(rows, bid, self.area.id, kind)
        return out

    def building_ids(self) -> list[str]:
        return sorted(self.ticked)
