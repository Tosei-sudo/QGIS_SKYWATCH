"""
「関心地域・地点」 (tsudo, 2026-11-14: 「このレイヤーを編集するドックが欲しい」): the
person's own points and areas of interest (core/interests.py; in Esri, the
settings file's `interests`), which the 新着画像 cards name in 「写っている地物」
when an image covers them.

The dock lists them (名前・種類・色・メモ・更新日時; narrowed by a word).
「地点を追加」 is a click on the map, 「地域を追加」 a polygon drawn on it (a
click a corner, a double or right click closes it, Esc starts again),
「選択した地物から」 the shape of the feature selected in the current layer (several
polygons: one area of their parts). The
new item waits in the form below the list (its shape drawn on the map) until
it has a name and is saved. A chosen item is edited in the same form: name,
colour, note, 「形を描き直す」, and for an area 「部分を追加」 / 「部分を削除」 (an area of
several parts apart, tsudo 2026-12-03: a polygon drawn added, merged with the
parts it overlaps; a part clicked taken away). 「削除」 deletes the chosen ones (asked first),
「移動」 (or a double click) shows them on the map. 「地図に表示」 keeps them as
two layers 「関心地点」「関心地域」, each item in its colour (remembered: shown
again when QGIS starts or another project opens, once the person has items).

The tab 「共有」 (2026-11-24; 「組織」 until 2026-11-30) is the organisation's areas of interest
(ui/org_areas_panel.py); 「共有の地域にする…」 hands a person's own area to it.

Each tab marks the map (its chosen items selected, the form's shape drawn)
only while it is in view (tsudo 2026-12-05 「選択が残る」): the other tab or the
dock closed takes them off (a selection the person made since is left) and
lets go of the tab's map tools; they come back with the tab.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional

from qgis.core import QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer, QgsWkbTypes
from qgis.gui import QgsColorButton, QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ..core import time_display
from ..core.interests import AREA, KIND_LABELS, POINT, Interest, matches, new_interest
from ..core.shapes import part_at, polygons_of, without_part
from ..qgis_io import map_tools, qsettings
from ..qgis_io.area_parts import add_parts, joined
from ..qgis_io.geometry import clicked_place, from_wgs84, no_click_text, place_of, shape_of, shape_rings, shows_nothing, to_wgs84
from ..qgis_io.interests_io import (
    InterestBook, box_of, geometry_of, layers_of, remove_layers, select_on_map, show_layers, unselect_on_map,
)
from ..qgis_io.org_areas_io import OrgAreaBook
from .catalog_overlay import DrawTool
from .docks import PluginDock, ask_no, plain_label, plain_tip
from .empty_note import EmptyNote, quoted, why_empty
from .flow_layout import FlowLayout
from .list_views import column_menus
from .org_areas_panel import OrgAreasPanel
from .table_fill import filling

#: Whether the items are kept on the map (the person's choice; on until turned off).
ON_MAP_KEY = "interestsOnMap"
#: The tab shown last (0 「自分」, 1 「共有」).
TAB_KEY = "interestsTab"
#: A map at a larger scale than this went to a layer of no width (one point), not to a place someone chose.
COLLAPSED = 10


def _local(ms: Optional[int]) -> str:
    return time_display.text(ms) if ms else ""


class InterestsDock(PluginDock):
    """「関心地域・地点」."""

    def __init__(self, iface, context, open_settings: Callable[[], None], book: InterestBook, parent=None,
                 org_book: Optional[OrgAreaBook] = None):
        super().__init__("SatObsInterests", "関心地域・地点", context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.book = book
        self.shown: list[Interest] = []
        #: The item in the form (a copy: a new one, or the chosen one as edited), None when the form is empty.
        self.draft: Optional[Interest] = None
        self._saving = False
        #: The layers are being taken away by the plugin itself (not the person turning them off).
        self._removing = False
        #: Whether the map was blank when the layers were put on it (QGIS moves it to them: _first_view).
        self._awaiting_view = False

        # 「自分」 (the person's own items) and 「共有」 (the organisation's areas of interest, ui/org_areas_panel.py) as tabs.
        outer = self.body
        self.tabs = QTabWidget()
        mine = QWidget()
        self.body = QVBoxLayout(mine)
        self.body.setContentsMargins(0, 4, 0, 0)
        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("名前・メモで絞り込み"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.render())
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.setToolTip(self.tr("最新の関心地域と地点を取得（他の PC での変更も）"))
        self.reload_button.clicked.connect(lambda: self.book.load())
        top.addWidget(self.search, 1)
        top.addWidget(self.reload_button)
        self.body.addLayout(top)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([self.tr("名前"), self.tr("種類"), self.tr("色"), self.tr("メモ"), self.tr("更新日時")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._chosen_changed)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self.zoom())
        self.body.addWidget(self.table, 1)
        self.empty = EmptyNote(self.table)
        self.table_columns = column_menus("interests", self.table, self)

        self.buttons: dict[str, QPushButton] = {}
        flow = FlowLayout()
        for key, text, tip, slot, checkable in [
            ("point", self.tr("地点を追加"), self.tr("地図をクリックした位置に新しい地点（名前を入力して保存）"), self._point_mode, True),
            ("area", self.tr("地域を追加"), self.tr("地図に範囲を描いて新しい地域。クリックで頂点、ダブルクリックか右クリックで確定（ドラッグなら四角）、Esc でやり直し"),
             self._area_mode, True),
            ("selection", self.tr("選択した地物から"), self.tr("作業中のレイヤーで選択した地物の形から新しく作成（点は地点、面は地域）"), self.from_selection, False),
            ("delete", self.tr("削除"), self.tr("選択したものを削除"), self.delete, False),
            ("zoom", self.tr("範囲へ移動"), self.tr("選択したものへ地図を移動（ダブルクリックも可）"), self.zoom, False),
            ("map", self.tr("地図に表示"), self.tr("「関心地点」「関心地域」のレイヤーとして地図に表示（次に QGIS を開いたときも表示）"), self._map_toggled, True),
            ("org", self.tr("共有の地域に登録…"), self.tr("選択した地域を共有の関心地域として登録（「共有」のタブで名前・カテゴリーなどを入力して保存。自分の地域は残る）"),
             self.to_org, False),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            if checkable:
                b.toggled.connect(lambda on, slot=slot: slot(on))
            else:
                b.clicked.connect(lambda _on=False, slot=slot: slot())
            flow.addWidget(b)
            self.buttons[key] = b
        holder = QWidget()
        holder.setLayout(flow)
        self.body.addWidget(holder)

        # The form: the new item, or the chosen one.
        self.form = QGroupBox()
        form = QFormLayout(self.form)
        self.name = QLineEdit()
        self.name.setPlaceholderText(self.tr("名前（カードの「写っている地物」に表示）"))
        self.name.textEdited.connect(lambda _t: self._form_edited())
        self.name.returnPressed.connect(self.save)
        self.color = QgsColorButton()
        self.color.setAllowOpacity(False)
        self.color.setShowNoColor(False)
        self.color.colorChanged.connect(lambda _c: self._form_edited())
        self.memo = QPlainTextEdit()
        self.memo.setMaximumHeight(64)
        self.memo.textChanged.connect(self._form_edited)
        # The shape in words above its buttons, which wrap in a narrow dock (as 「共有」's).
        shape_row = QVBoxLayout()
        shape_row.setContentsMargins(0, 0, 0, 0)
        self.shape = plain_label(QLabel())
        self.reshape_button = QPushButton(self.tr("形を描き直す"))
        self.reshape_button.setCheckable(True)
        self.reshape_button.setToolTip(self.tr("地点はクリックした位置へ、地域は描き直した多角形に変更（保存で確定）"))
        self.reshape_button.toggled.connect(self._reshape_mode)
        self.add_part_button = QPushButton(self.tr("部分を追加"))
        self.add_part_button.setCheckable(True)
        self.add_part_button.setToolTip(self.tr("離れた位置に多角形を描いて、この地域の部分として追加（重なる部分は 1 つに結合。保存で確定）"))
        self.add_part_button.toggled.connect(lambda on: self._use_tool("add" if on and self.draft is not None else None))
        self.remove_part_button = QPushButton(self.tr("部分を削除"))
        self.remove_part_button.setCheckable(True)
        self.remove_part_button.setToolTip(self.tr("地図で削除する部分をクリック（部分が 2 つ以上のとき。保存で確定）"))
        self.remove_part_button.toggled.connect(lambda on: self._use_tool("remove" if on and self.draft is not None else None))
        shape_row.addWidget(self.shape)
        shape_buttons = FlowLayout()
        for b in (self.reshape_button, self.add_part_button, self.remove_part_button):
            shape_buttons.addWidget(b)
        shape_row.addLayout(shape_buttons)
        form.addRow(self.tr("名前"), self.name)
        form.addRow(self.tr("色"), self.color)
        form.addRow(self.tr("メモ"), self.memo)
        form.addRow(self.tr("形"), shape_row)
        actions = QHBoxLayout()
        self.save_button = QPushButton(self.tr("保存"))
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(lambda _on=False: self.save())
        self.cancel_button = QPushButton(self.tr("取消"))
        self.cancel_button.setToolTip(self.tr("新しいものは破棄、選択したものは保存した状態に戻す"))
        self.cancel_button.clicked.connect(lambda _on=False: self.cancel())
        actions.addStretch(1)
        actions.addWidget(self.save_button)
        actions.addWidget(self.cancel_button)
        form.addRow(actions)
        self.body.addWidget(self.form)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        #: The drawing hint shown there now, "" for none (`_hint`).
        self._hinted = ""
        self.body.addWidget(self.status)
        self.body = outer
        self.tabs.addTab(mine, self.tr("自分"))
        self.org: Optional[OrgAreasPanel] = None
        if org_book is not None:
            self.org = OrgAreasPanel(iface, context, org_book, self.reveal)
            self.tabs.addTab(self.org, self.tr("共有"))
            self.tabs.setCurrentIndex(1 if qsettings.value(TAB_KEY, 0, type=int) == 1 else 0)
            org_book.changed.connect(self._update_buttons)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.body.addWidget(self.tabs, 1)

        # Map tools: a click for a point, a polygon for an area; the item in the form drawn meanwhile.
        self.point_tool = QgsMapToolEmitPoint(self.canvas)
        self.point_tool.canvasClicked.connect(self._clicked)
        self.draw_tool = DrawTool(self.canvas, self._drawn)
        self._tool_for: Optional[str] = None  # "point", "area" or "reshape"
        self.draft_band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.draft_band.setStrokeColor(QColor("#f97316"))
        self.draft_band.setFillColor(QColor(249, 115, 22, 40))
        self.draft_band.setWidth(2)
        self.draft_band.setLineStyle(Qt.PenStyle.DashLine)
        self.draft_band.setZValue(955)
        self.draft_point = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PointGeometry)
        self.draft_point.setColor(QColor("#f97316"))
        self.draft_point.setIconSize(12)
        self.draft_point.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
        self.draft_point.setWidth(3)
        self.draft_point.setZValue(955)

        project = QgsProject.instance()
        self._hooks = [(project.layersWillBeRemoved, self._layers_going), (project.readProject, self._project_changed),
                       (iface.newProjectCreated, self._project_changed), (self.canvas.mapToolSet, self._tool_changed)]
        for signal, slot in self._hooks:
            signal.connect(slot)
        book.changed.connect(self._book_changed)
        self.visibilityChanged.connect(self._visibility)
        context.configChanged.connect(self._config_changed)
        self._config_changed()
        # Shown on the map again at QGIS's start (read in a task, which waits until QGIS is up).
        if self.wanted_on_map() and book.settings is not None:
            book.want()

    # ---- state ---------------------------------------------------------------------------------

    @property
    def settings(self):
        return self.book.settings

    def say(self, text: str) -> None:
        self.status.setText(text)

    def chosen(self) -> list[Interest]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.shown[r] for r in rows if 0 <= r < len(self.shown)]

    def choose(self, item_id: str) -> None:
        for i, item in enumerate(self.shown):
            if item.id == item_id:
                self.table.selectRow(i)
                return

    @staticmethod
    def wanted_on_map() -> bool:
        return qsettings.value(ON_MAP_KEY, True, type=bool)

    def _config_changed(self) -> None:
        s = self.settings
        user = self.book.user()
        if s is None:
            self.note.setText(self.tr("関心地域・地点は使用不可（管理者に連絡: interests）［E703］"))
        elif not user:
            self.note.setText(self.tr("利用者名が不明なため使用不可（管理者に連絡: editTracking.user）［E205］"))
        else:
            self.note.setText(self.tr("{user} さんの関心地域・地点（共有の保存先に保存。どの PC でも同じ）").format(user=user))
        self.note.setVisible(True)
        self._clear_form()
        self.render()
        if s is not None and self.isVisible():
            self.book.want()

    def _visibility(self, on: bool) -> None:
        if on:
            self._shown()
            return
        # Closed (or behind another dock): neither tab leaves its marks or map tools on the map.
        self._mine_hidden()
        if self.org is not None:
            self.org.hidden_now()

    def _shown(self) -> None:
        self.book.want()
        self.render()
        if self.org is not None and self.tabs.currentWidget() is self.org:
            self.org.shown_now()
        else:
            self._mine_shown()

    def _tab_changed(self, index: int) -> None:
        qsettings.set_value(TAB_KEY, index)
        if self.org is not None and self.tabs.widget(index) is self.org:
            self._mine_hidden()
            self.org.shown_now()
        else:
            if self.org is not None:
                self.org.hidden_now()
            self._mine_shown()

    def _mine_shown(self) -> None:
        """The 「自分」 tab in view: its chosen items selected on the map and the form's shape drawn again."""
        chosen = [i.id for i in self.chosen()]
        if chosen:
            select_on_map(chosen)
        self._show_shape(shown=True)

    def _mine_hidden(self) -> None:
        """The 「自分」 tab out of view: its map tools let go, its selection (when still its own) and the form's shape off the map."""
        self._use_tool(None)
        unselect_on_map([i.id for i in self.chosen()])
        self.draft_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        self.draft_point.reset(QgsWkbTypes.GeometryType.PointGeometry)

    def show_shared(self) -> bool:
        """
        In front with its 「共有」 tab (基礎情報 ▸ 地名・共有の関心地域, 2026-12-01); False when it has none.
        The tab read when not read yet, as when chosen by hand.
        """
        if self.org is None:
            return False
        self.show()
        self.raise_()
        if self.tabs.currentWidget() is self.org:
            self.org.shown_now()
        else:
            self.tabs.setCurrentWidget(self.org)  # (_tab_changed reads it)
        return True

    def to_org(self) -> None:
        """The chosen area as a new organisation's area of interest, in the 「共有」 tab's form (the person's own kept)."""
        chosen = self.chosen()
        if self.org is None or len(chosen) != 1 or chosen[0].kind != AREA or not chosen[0].has_shape:
            return
        item = chosen[0]
        self.tabs.setCurrentWidget(self.org)
        self.org.start_new(name=item.name, rings=[list(r) for r in item.rings or []], color=item.color, note=item.note)

    def _book_changed(self) -> None:
        if self.draft is not None and self.draft.oid is not None and self.book.items is not None and self.book.find(self.draft.id) is None:
            self._clear_form()  # deleted meanwhile
        self.render()
        self._place_layers(True)

    # ---- the list ------------------------------------------------------------------------------

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the list drawn again in it (ui/docks.py)."""
        super().zone_changed()
        self.render()

    def render(self) -> None:
        book = self.book
        keep = [i.id for i in self.chosen()]
        self.shown = [i for i in book.items or [] if matches(i, self.search.text())]
        self.table.blockSignals(True)
        self.table.clearSelection()
        with filling(self.table):
            self.table.setRowCount(len(self.shown))
            for r, item in enumerate(self.shown):
                for c, text in enumerate([item.name, KIND_LABELS[item.kind], item.color, item.note.replace("\n", " "), _local(item.updated_at)]):
                    cell = QTableWidgetItem(text)
                    if c == 2:
                        colour = QColor(item.color)
                        if colour.isValid():
                            cell.setBackground(colour)
                            light = 0.299 * colour.red() + 0.587 * colour.green() + 0.114 * colour.blue() >= 140
                            cell.setForeground(QColor("#111111" if light else "#ffffff"))
                    if c == 3 and item.note:
                        cell.setToolTip(plain_tip(item.note))
                    self.table.setItem(r, c, cell)
        selection = self.table.selectionModel()
        flags = selection.SelectionFlag.Select | selection.SelectionFlag.Rows
        for r, item in enumerate(self.shown):
            if item.id in keep:
                selection.select(self.table.model().index(r, 0), flags)
        self.table.blockSignals(False)
        if book.settings is None:
            self.say("")
        elif book.loading:
            self.say(self.tr("取得中…"))
        elif book.items is None and book.failure:
            self.say(self.tr("取得に失敗: {m}").format(m=book.failure))
        elif book.items is not None and not self._saving:
            points = sum(1 for i in book.items if i.kind == POINT)
            self.say(self.tr("地点 {p} 件・地域 {a} 件").format(p=points, a=len(book.items) - points))
        self.empty.say(why_empty(self.tr("関心地域"), missing=self.tr("関心地域は使用不可（管理者に連絡）") if book.settings is None else "",
                                 read=book.items is not None, loading=book.loading, failure=book.failure, total=len(book.items or []),
                                 narrowed=[quoted(self.search.text())], none=self.tr("関心地域の登録なし（「地点を追加」「地域を追加」で登録）")))
        self._update_buttons()

    def _update_buttons(self) -> None:
        s = self.settings
        ready = s is not None and self.book.items is not None and bool(self.book.user())
        chosen = self.chosen()
        self.buttons["point"].setEnabled(ready and POINT in s.kinds if s else False)
        self.buttons["area"].setEnabled(ready and AREA in s.kinds if s else False)
        self.buttons["selection"].setEnabled(ready)
        self.buttons["delete"].setEnabled(ready and bool(chosen) and not self._saving)
        self.buttons["zoom"].setEnabled(bool(chosen) or (self.draft is not None and self.draft.has_shape))
        self.buttons["map"].setEnabled(s is not None)
        self.buttons["map"].blockSignals(True)
        self.buttons["map"].setChecked(bool(layers_of()))
        self.buttons["map"].blockSignals(False)
        self.reload_button.setEnabled(s is not None and not self.book.loading)
        org = self.org
        self.buttons["org"].setVisible(org is not None and org.settings is not None and (org.book.list is None or org.editable()))
        self.buttons["org"].setEnabled(org is not None and len(chosen) == 1 and chosen[0].kind == AREA and chosen[0].has_shape)
        self.form.setVisible(self.draft is not None)
        self.save_button.setEnabled(self.draft is not None and not self._saving and self._changed())
        self.reshape_button.setEnabled(self.draft is not None and not self._saving)
        area = self.draft is not None and self.draft.kind == AREA
        for b in (self.add_part_button, self.remove_part_button):
            b.setVisible(area)
        self.add_part_button.setEnabled(area and self.draft.has_shape and not self._saving)
        self.remove_part_button.setEnabled(area and not self._saving and len(polygons_of(self.draft.rings or [])) > 1)

    def _chosen_changed(self) -> None:
        chosen = self.chosen()
        if self.table.isVisible():
            select_on_map([i.id for i in chosen])
        if len(chosen) == 1:
            self._fill(replace(chosen[0]))
        elif self.draft is not None and self.draft.oid is not None:
            self._clear_form()
        self._update_buttons()

    # ---- the form ------------------------------------------------------------------------------

    def _fill(self, item: Interest) -> None:
        if self._tool_for in ("reshape", "add", "remove"):
            self._use_tool(None)  # the tool was for the item in the form before
        self.draft = item
        saved = item.oid is not None
        self.form.setTitle(self.tr("「{name}」の編集").format(name=item.name) if saved else self.tr("新しい{kind}").format(kind=KIND_LABELS[item.kind]))
        for w in (self.name, self.color, self.memo):
            w.blockSignals(True)
        self.name.setText(item.name)
        self.color.setColor(QColor(item.color) if QColor(item.color).isValid() else QColor(self.settings.color if self.settings else "#f97316"))
        self.memo.setPlainText(item.note)
        for w in (self.name, self.color, self.memo):
            w.blockSignals(False)
        self._show_shape()
        self._update_buttons()
        if not saved:
            self.reveal(self.form)
            self.name.setFocus()

    def _clear_form(self) -> None:
        self.draft = None
        self._use_tool(None)
        self._show_shape()
        self._update_buttons()

    def _form_edited(self) -> None:
        if self.draft is None:
            return
        self.draft = replace(self.draft, name=self.name.text().strip(), color=self.color.color().name(), note=self.memo.toPlainText().strip())
        self._update_buttons()

    def _changed(self) -> bool:
        """Whether the form differs from what is saved (a new item always does)."""
        d = self.draft
        saved = self.book.find(d.id) if d is not None else None
        if d is None:
            return False
        if saved is None:
            return True
        return (d.name, d.color, d.note, d.x, d.y, d.rings) != (saved.name, saved.color, saved.note, saved.x, saved.y, saved.rings)

    def _show_shape(self, shown: bool = False) -> None:
        """What the form has and is not saved as it is, on the map while the tab is in view (`shown`: being brought up)."""
        d = self.draft
        self.shape.setText(d.shape_text() if d is not None else "")
        self.draft_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        self.draft_point.reset(QgsWkbTypes.GeometryType.PointGeometry)
        if not (shown or self.table.isVisible()):
            return
        # Only what is not saved as it is shows here (the layer has the rest).
        if d is None or not d.has_shape or not self._changed():
            return
        g = geometry_of(d)
        if g is None:
            return
        g = QgsGeometry(g)
        g.transform(from_wgs84(self.canvas.mapSettings().destinationCrs()))
        if d.kind == POINT:
            self.draft_point.addPoint(g.asPoint())
        else:
            self.draft_band.setToGeometry(g, None)

    def save(self) -> None:
        d = self.draft
        if d is None or self._saving:
            return
        if not d.name.strip():
            self.say(self.tr("名前を入力してから保存"))
            self.name.setFocus()
            return
        if not d.has_shape:
            self.say(self.tr("形なし（「形を描き直す」で地図に描く）"))
            return
        self._saving = True
        self.say(self.tr("保存中…"))
        self._update_buttons()

        def done(saved: Interest) -> None:
            self._saving = False
            if self.draft is not d:
                # Another one chosen, or typed in again, while it was saved: what the form has now is left as it is.
                self.render()
                self._update_buttons()
                self.say(self.tr("「{name}」を保存").format(name=saved.name))
                return
            self.draft = None
            self.render()
            self.choose(saved.id)
            kept = self.book.find(saved.id)
            if kept is not None and [i.id for i in self.chosen()] == [saved.id]:
                self._fill(replace(kept))  # the form goes on showing it, as saved
            self._show_shape()
            self.say(self.tr("「{name}」を保存").format(name=saved.name))

        def failed(message: str) -> None:
            self._saving = False
            self._update_buttons()
            self.say(self.tr("保存に失敗: {m}").format(m=message))

        self.book.save(d, done, failed)

    def cancel(self) -> None:
        d = self.draft
        saved = self.book.find(d.id) if d is not None else None
        self._use_tool(None)
        if saved is None:
            self._clear_form()
            self.say(self.tr("新しい{kind}を取り消し").format(kind=KIND_LABELS[d.kind]) if d else "")
        else:
            self._fill(replace(saved))

    # ---- drawing -------------------------------------------------------------------------------

    def _use_tool(self, which: Optional[str]) -> None:
        """One of the map tools on (the other buttons off), or none."""
        self._tool_for = which
        for key, button in (("point", self.buttons["point"]), ("area", self.buttons["area"]), ("reshape", self.reshape_button),
                            ("add", self.add_part_button), ("remove", self.remove_part_button)):
            if button.isChecked() != (key == which):
                button.blockSignals(True)
                button.setChecked(key == which)
                button.blockSignals(False)
        if which is None:
            for tool in (self.point_tool, self.draw_tool):
                if self.canvas.mapTool() is tool:
                    self.canvas.unsetMapTool(tool)
            if self._hinted and self.status.text() == self._hinted:
                self.say("")  # what to click goes with the tool (it stayed after the button was let go)
            self._hinted = ""
            return
        if which == "remove":
            map_tools.take(self.canvas, self.point_tool)
            self._hint(self.tr("削除する部分を地図でクリック（Esc かボタンで終了）"))
            return
        kind = self.draft.kind if which == "reshape" and self.draft is not None else (POINT if which == "point" else AREA)
        map_tools.take(self.canvas, self.point_tool if kind == POINT else self.draw_tool)
        self._hint(self.tr("地図をクリック（Esc かボタンで終了）") if kind == POINT
                 else self.tr("追加する部分を地図に描く。頂点をクリック、ダブルクリックか右クリックで確定。ドラッグなら四角（Esc でやり直し）") if which == "add"
                 else self.tr("地図で頂点をクリック、ダブルクリックか右クリックで確定。ドラッグなら四角（Esc でやり直し）"))

    def _hint(self, text: str) -> None:
        """What to do on the map with the tool taken: said until the tool is let go."""
        self._hinted = text
        self.say(text)

    def _point_mode(self, on: bool) -> None:
        self._new_mode("point", on)

    def _area_mode(self, on: bool) -> None:
        self._new_mode("area", on)

    def _new_mode(self, which: str, on: bool) -> None:
        if on and self.draft is not None and self.draft.oid is not None and not self._changed():
            # The item chosen out of the form: a name typed for the new one before its place was given renamed the one chosen.
            self.table.clearSelection()
            self._clear_form()
        self._use_tool(which if on else None)

    def _reshape_mode(self, on: bool) -> None:
        self._use_tool("reshape" if on and self.draft is not None else None)

    def _tool_changed(self, new_tool, _old=None) -> None:
        # Another tool taken (QGIS's pan, another dock's): the buttons let go.
        if new_tool not in (self.point_tool, self.draw_tool) and self._tool_for is not None:
            self._use_tool(None)

    def _clicked(self, point, _button=None) -> None:
        p = clicked_place(self.canvas, point)
        if p is None:
            self.say(no_click_text(self.canvas))
            return
        which = self._tool_for
        if which == "remove":
            self._remove_part_at(point, p)
            return
        self._use_tool(None)
        if which == "reshape" and self.draft is not None:
            self.draft = replace(self.draft, x=p.x(), y=p.y())
            self._show_shape()
            self._update_buttons()
            return
        self.table.clearSelection()
        self._fill(new_interest(POINT, self.settings, x=p.x(), y=p.y()))
        self.say(self.tr("名前を入力して保存"))

    def _drawn(self, corners: list) -> None:
        rings = [[list(p) for p in corners] + [list(corners[0])]]
        which = self._tool_for
        self._use_tool(None)
        if which in ("reshape", "add") and self.draft is not None:
            before = len(polygons_of(self.draft.rings or []))
            self.draft = replace(self.draft, rings=add_parts(self.draft.rings, rings) if which == "add" else rings)
            self._show_shape()
            self._update_buttons()
            if which == "add":
                after = len(polygons_of(self.draft.rings))
                self.say(self.tr("部分を追加（{n} か所。保存で確定）").format(n=after) if after > before
                         else self.tr("重なる部分と結合（{n} か所。保存で確定）").format(n=after))
            return
        self.table.clearSelection()
        self._fill(new_interest(AREA, self.settings, rings=rings))
        self.say(self.tr("名前を入力して保存"))

    def _remove_part_at(self, point, p) -> None:
        """「部分を削除」: the part clicked taken away (not the last one); the button stays on for another."""
        d = self.draft
        if d is None or d.kind != AREA or not d.has_shape:
            self._use_tool(None)
            return
        # A click a few pixels beside a part still takes it.
        edge = place_of(self.canvas.mapSettings().destinationCrs(), QgsPointXY(point.x() + self.canvas.mapUnitsPerPixel() * 8, point.y())) or p
        index = part_at(d.rings, p.x(), p.y(), abs(edge.x() - p.x()) + abs(edge.y() - p.y()))
        if index is None:
            self.say(self.tr("その位置に部分なし。削除する部分の中をクリック"))
            return
        if len(polygons_of(d.rings)) < 2:
            self._use_tool(None)
            self.say(self.tr("最後の部分は削除不可（形を変更するときは「形を描き直す」）"))
            return
        self.draft = replace(d, rings=without_part(d.rings, index))
        self._show_shape()
        left = len(polygons_of(self.draft.rings))
        if left < 2:
            self._use_tool(None)
        self._update_buttons()
        self.say(self.tr("部分を削除（残り {n} か所。保存で確定）").format(n=left))

    def from_selection(self) -> None:
        """
        A new item of the shape of the features selected in the current layer: a polygon a 地域 (several: one 地域
        of their parts, the overlapping ones merged), else a point a 地点 (the first one).
        """
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer) or not layer.selectedFeatureCount():
            self.say(self.tr("先に作業中のレイヤーで地物を選択"))
            return
        transform = to_wgs84(layer.crs())
        taken = [(f, shape_of(f.geometry(), transform)) for f in layer.getSelectedFeatures()]
        taken = [(f, shape) for f, shape in taken if shape is not None]
        if not taken:
            self.say(self.tr("選択した地物に形なし"))
            return
        kinds = self.settings.kinds
        areas = [(f, shape) for f, shape in taken if shape.polygons]
        points = [(f, shape) for f, shape in taken if not shape.polygons and len(shape.vertices) == 1]
        if areas and AREA in kinds:
            used = areas
            rings = [shape_rings(shape) for _f, shape in areas]
            item = new_interest(AREA, self.settings, rings=rings[0] if len(rings) == 1 else joined(rings))
        elif points and POINT in kinds:
            used = points[:1]
            vertex = points[0][1].vertices[0]
            item = new_interest(POINT, self.settings, x=vertex[0], y=vertex[1])
        else:
            self.say(self.tr("点（地点）か面（地域）の地物を選択（線は使用不可）"))
            return
        names = [str(f[n]) for f, _s in used for n in ("name", "NAME", "名前", "名称") if n in f.fields().names() and f[n]]
        item.name = names[0] if names else ""
        self.table.clearSelection()
        self._fill(item)
        if item.kind == AREA and len(used) > 1:
            more = self.tr("（選択 {n} 件を 1 つの地域に: {p} か所）").format(n=len(used), p=len(polygons_of(item.rings)))
        elif len(taken) > len(used):
            more = self.tr("（選択 {n} 件のうち {m} 件）").format(n=len(taken), m=len(used))
        else:
            more = ""
        self.say(self.tr("名前を確認して保存") + more)

    # ---- deleting, moving, the map ---------------------------------------------------------------

    def delete(self, confirm: bool = True) -> None:
        chosen = self.chosen()
        if not chosen:
            return
        names = "、".join(i.name for i in chosen[:5]) + (self.tr(" 他 {n} 件").format(n=len(chosen) - 5) if len(chosen) > 5 else "")
        if confirm and not ask_no(self, self.tr("関心地域・地点の削除"), self.tr("{names} を削除（復元不可）").format(names=names), yes=self.tr("削除")):
            return
        self._saving = True
        self.say(self.tr("削除中…"))
        self._update_buttons()

        def done(gone: list, not_gone: list) -> None:
            self._saving = False
            self.render()
            self.say(self.tr("{n} 件を削除").format(n=len(gone)) + ("。" + self.tr("削除に失敗: ") + " / ".join(not_gone) if not_gone else ""))

        def failed(message: str) -> None:
            self._saving = False
            self._update_buttons()
            self.say(self.tr("削除に失敗: {m}").format(m=message))

        self.book.delete(chosen, done, failed)

    def zoom(self) -> None:
        self._go_to(self.chosen() or ([self.draft] if self.draft is not None else []))

    def _go_to(self, items: list) -> None:
        box = box_of(items)
        if box is None:
            return
        g = QgsGeometry.fromRect(box)
        g.transform(from_wgs84(self.canvas.mapSettings().destinationCrs()))
        extent = g.boundingBox()
        extent.scale(1.3)
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    def _map_toggled(self, on: bool) -> None:
        qsettings.set_value(ON_MAP_KEY, on)
        if on:
            self._place_layers(False)
        else:
            self._removing = True
            try:
                remove_layers()
            finally:
                self._removing = False
        self._update_buttons()

    def _place_layers(self, auto: bool) -> None:
        """
        The items as the 「関心地点」「関心地域」 layers, when wanted: updated
        when there, else added (`auto`: by the plugin itself, as on QGIS's
        start or another project, only for a person with items, leaving the
        project unchanged).
        """
        s, items = self.settings, self.book.items
        if s is None or not self.wanted_on_map():
            self._update_buttons()
            return
        if items is None:
            self.book.want()
            return
        there = bool(layers_of())
        if auto and not there and not items:
            self._update_buttons()
            return
        project = QgsProject.instance()
        clean = not project.isDirty()
        if not there and shows_nothing(self.canvas):
            self._await_view(True)
        show_layers(items, s, add=True)
        if self.table.isVisible():  # (filled again: the selection went with the old features)
            select_on_map([i.id for i in self.chosen()])
        if auto and clean:
            # Made or filled again by the plugin itself (as a project kept them empty): the project not changed by it.
            from ..qgis_io.startup_layers import leave_unchanged
            leave_unchanged()
        self._update_buttons()

    def _await_view(self, on: bool) -> None:
        if on != self._awaiting_view:
            self._awaiting_view = on
            (self.canvas.extentsChanged.connect if on else self.canvas.extentsChanged.disconnect)(self._first_view)

    def _first_view(self) -> None:
        """
        QGIS moves a blank map to its first layer: of one point alone, to 1:1 (a click anywhere is the same place, a
        search of the view finds nothing). Such a map is moved around the items instead, as 「範囲へ移動」 does.
        """
        if shows_nothing(self.canvas):
            return
        self._await_view(False)
        if self.canvas.scale() < COLLAPSED:
            QTimer.singleShot(0, lambda: None if sip.isdeleted(self) else self._go_to(self.book.items or []))

    def _project_changed(self, *_args) -> None:
        # Once QGIS has set the project up: the layers back (or filled again, when the project kept them empty).
        QTimer.singleShot(0, lambda: None if sip.isdeleted(self) else self._place_layers(True))

    def _layers_going(self, ids) -> None:
        """The person took the layers away in the layer panel: not shown again until 「地図に表示」 (a whole project closing aside)."""
        mine = {layer.id() for layer in layers_of().values()}
        if self._removing or not mine or not mine & set(ids):
            return
        if len(ids) < len(QgsProject.instance().mapLayers()):
            qsettings.set_value(ON_MAP_KEY, False)
        QTimer.singleShot(0, self._update_buttons)

    def close_down(self) -> None:
        if self.org is not None:
            self.org.close_down()
        for signal, slot in self._hooks:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._use_tool(None)
        self._await_view(False)
        for band in (self.draft_band, self.draft_point):
            self.canvas.scene().removeItem(band)
        self.draw_tool.remove()
