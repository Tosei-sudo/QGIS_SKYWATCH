"""
画像カタログドックの範囲「管理番号リスト」 (ui/catalog_parts, docs/architecture.md; core/area_lists.py): a list of named
areas' 管理番号 made beforehand (the window 「管理番号リスト」, ui/area_list_dialog.py) searched over, every area of it
at once, and the images found shown by area (「地域ごと」: ui/catalog_area_tree.py, with each image's rating of the
area). A part of CatalogDock (ui/catalog_dock.py): its methods, on the dock's widgets and state.

The lists are the plugin's book's (qgis_io/area_lists_io.AreaListBook, `area_list_book`, set by the images feature).
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.core import QgsRectangle
from qgis.PyQt.QtCore import QItemSelection, QItemSelectionModel, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QMenu, QToolButton, QTreeView, QWidget,
)

from ...core.area_lists import problems_text
from ...core.catalog.api import areas_of
from ...core.shapes import polygons_of
from ...qgis_io.geometry import map_box, rings_geometry
from ..catalog_area_tree import AreaRowDelegate, AreaTreeModel
from ..elided_column import ElidedColumn
from ..list_views import MenuToolButton
from .common import _Listed

#: The area kind of the 範囲 box.
LIST_KIND = "list"


class AreaListsPart:
    """画像カタログドックの範囲「管理番号リスト」と地域つきの一覧."""

    #: The plugin's 管理番号リスト (qgis_io/area_lists_io.AreaListBook; set by the images feature), None without it.
    area_list_book = None
    #: Opens the window 「管理番号リスト」 with a list chosen (its id; None: the first) (set by the images feature).
    open_area_list_window: Optional[Callable[[Optional[str]], None]] = None

    # ---- the row under 範囲 ---------------------------------------------------------------------------

    def _build_area_list_row(self) -> QWidget:
        """The row shown for 範囲「管理番号リスト」: the list to search over and what can be done with it."""
        self.list_box = QComboBox()
        self.list_box.setToolTip(self.tr("作成済みの管理番号リスト。選択するとその地域を地図に表示（表示範囲の外ならそこへ移動）"))
        self.list_box.activated.connect(lambda *_: self._area_list_chosen(move=True))
        self.list_box.currentIndexChanged.connect(lambda *_: self._area_list_chosen(move=False))
        self.list_menu_button = MenuToolButton()
        self.list_menu_button.setText(self.tr("編集"))
        self.list_menu_button.setToolTip(self.tr("リストの地域へ移動・リストの作成と編集（管理番号リストの画面）"))
        self.list_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.list_menu = QMenu(self.list_menu_button)
        self.list_menu.addAction(self.tr("範囲へ移動"), self.zoom_to_area_list)
        self.list_menu.addAction(self.tr("リストの管理…"), self.manage_area_lists)
        self.list_menu_button.setMenu(self.list_menu)
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.list_box, 1)
        layout.addWidget(self.list_menu_button)
        row.hide()
        self.list_row = row
        self._fill_area_lists()
        return row

    def set_area_list_book(self, book, open_window: Optional[Callable[[Optional[str]], None]] = None) -> None:
        """The plugin's lists (and the window that makes them): the 範囲 box offers 「管理番号リスト」 when they are set up."""
        self.area_list_book = book
        self.open_area_list_window = open_window
        if book is not None:
            book.changed.connect(self._area_lists_changed)
        self._area_lists_changed()

    def _area_lists_changed(self) -> None:
        self._offer_area_lists()
        self._fill_area_lists()

    def _offer_area_lists(self) -> None:
        """「管理番号リスト」 in the 範囲 box while the settings file has the lists' tables (after 保存した範囲)."""
        book = self.area_list_book
        wanted = book is not None and book.sources is not None
        at = self.area_box.findData(LIST_KIND)
        if wanted and at < 0:
            self.area_box.insertItem(self.area_box.findData("saved") + 1, self.tr("管理番号リスト"), LIST_KIND)
        elif not wanted and at >= 0:
            if self.area_box.currentIndex() == at:
                self.area_box.setCurrentIndex(0)
            self.area_box.removeItem(at)

    def area_lists(self) -> list:
        book = self.area_list_book
        return list(book.lists or []) if book is not None else []

    def area_list(self):
        """The list chosen (core/area_lists.AreaIdList), or None."""
        book = self.area_list_book
        return book.find(self.list_box.currentData()) if book is not None else None

    def _fill_area_lists(self, chosen: Optional[str] = None) -> None:
        """The lists read again into the box, `chosen` (an id; else the one chosen before) chosen."""
        if getattr(self, "list_box", None) is None:
            return
        chosen = chosen if chosen is not None else self.list_box.currentData()
        book = self.area_list_book
        lists = self.area_lists()
        self.list_box.blockSignals(True)
        self.list_box.clear()
        for lst in lists:
            self.list_box.addItem(self.tr("{name}（{n} 件）").format(name=lst.name, n=len(lst.ids)), lst.id)
            tip = self.tr("{name}\n公開: {share}・作成: {owner}").format(name=lst.name, share=lst.share_text(), owner=lst.owner or "-")
            if lst.note:
                tip += "\n" + lst.note
            self.list_box.setItemData(self.list_box.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
        if not lists:
            text = (self.tr("（取得中…）") if book is not None and book.loading else
                    self.tr("（取得に失敗）") if book is not None and book.failure else self.tr("（リストなし）"))
            self.list_box.addItem(text, None)
        i = self.list_box.findData(chosen) if chosen else -1
        self.list_box.setCurrentIndex(i if i >= 0 else 0)
        self.list_box.setEnabled(bool(lists))
        self.list_box.blockSignals(False)
        self._show_area()

    def _no_area_list(self) -> str:
        book = self.area_list_book
        if book is not None and book.failure:
            return self.tr("管理番号リストの取得に失敗: {m}").format(m=book.failure)
        return self.tr("管理番号リストなし。「編集 ▸ リストの管理…」で作成")

    def _area_list_chosen(self, move: bool = False) -> None:
        """A list chosen: its areas read (once) and shown on the map; the map moved to them (`move`) when none is in view."""
        if self.area_box.currentData() != LIST_KIND:
            return
        book, lst = self.area_list_book, self.area_list()
        if book is None:
            return
        if lst is None:
            book.want()
            self._show_area()
            if move and book.lists is not None:
                self.status.setText(self._no_area_list())
            return
        known = book.known_areas(lst)
        if known is not None:
            self._show_area()
            if move and known.rings and not self._in_view(known.rings):
                self.zoom_to_area_list()
            return
        if not lst.ids:
            self._show_area()
            return

        def done(_got) -> None:
            if self.area_list() is not lst or self.area_box.currentData() != LIST_KIND:
                return
            self._show_area()
            if move and _got.rings and not self._in_view(_got.rings):
                self.zoom_to_area_list()

        book.areas(lst, done, lambda m: self.status.setText(self.tr("リストの地域の取得に失敗: {m}").format(m=m)))

    def area_list_rings(self) -> Optional[list]:
        """The rings of the list chosen (all its areas as one) when read, else None."""
        book, lst = self.area_list_book, self.area_list()
        known = book.known_areas(lst) if book is not None and lst is not None else None
        return known.rings if known is not None and known.rings else None

    def zoom_to_area_list(self) -> None:
        """The map moved to the list's areas, with a margin (read first when not read yet)."""
        book, lst = self.area_list_book, self.area_list()
        if book is None or lst is None or not lst.ids:
            return
        rings = self.area_list_rings()
        if rings is None:
            book.areas(lst, lambda _got: self.zoom_to_area_list() if self.area_list_rings() else None, lambda _m: None)
            return
        box = rings_geometry(rings).boundingBox()
        extent = map_box(self.canvas.mapSettings().destinationCrs(), QgsRectangle(box))
        if extent is None:
            return
        if extent.isEmpty():
            extent = extent.buffered(max(self.canvas.mapUnitsPerPixel() * 200, 1e-6))
        extent.scale(1.2)
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    def manage_area_lists(self) -> None:
        """「リストの管理…」: the window 「管理番号リスト」 with the list chosen here."""
        if self.open_area_list_window is not None:
            self.open_area_list_window(self.list_box.currentData())

    # ---- searching ------------------------------------------------------------------------------------

    def search_area_list_id(self, list_id: str) -> None:
        """The dock in front, 範囲「管理番号リスト」 the list `list_id`, searched (「管理番号リスト」's 「画像カタログで検索」)."""
        self._offer_area_lists()
        at = self.area_box.findData(LIST_KIND)
        if at < 0:
            return
        self._fill_area_lists(list_id)
        self.area_box.setCurrentIndex(at)
        self.show()
        self.raise_()
        self.search()

    def _search_area_list(self, entry, search) -> None:
        """
        A search over the list chosen: its areas read (their shapes), then searched over as one polygon (overlapping
        areas merged); the 管理番号 that cannot be searched over (見つからない・停止中・形なし) named under the count.
        """
        book, lst = self.area_list_book, self.area_list()
        if book is None or lst is None:
            self.status.setText(self._no_area_list())
            return
        if not lst.ids:
            self.status.setText(self.tr("リスト「{name}」に管理番号なし。「編集 ▸ リストの管理…」で追加").format(name=lst.name))
            return
        self.search_button.setEnabled(False)
        self.status.setText(self.tr("リストの地域を取得中"))

        def done(got) -> None:
            self.search_button.setEnabled(True)
            self._show_area()
            if not got.usable:
                self.status.setText(self.tr("リスト「{name}」に検索可能な地域なし（{why}）").format(name=lst.name, why=got.problems()))
                return
            box = areas_of([], polygons_of(got.rings))[0]
            self._read(_Listed(entry, search, box, areas=got, list_name=lst.name))

        def failed(message: str) -> None:
            self.search_button.setEnabled(True)
            self.status.setText(self.tr("リストの地域の取得に失敗: {m}").format(m=message))

        book.areas(lst, done, failed)

    # ---- the images by area ---------------------------------------------------------------------------

    def _build_area_tree(self) -> None:
        """
        The list with each image's areas (under the list, in its place while 「地域を表示」 is on; tsudo 2026-12-04
        「地域が親じゃなくて、画像が親」) and the check box that switches them.
        """
        self.area_tree_model = AreaTreeModel(self.model, self)
        tree = QTreeView()
        tree.setModel(self.area_tree_model)
        tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tree.setUniformRowHeights(True)
        tree.setSortingEnabled(True)
        tree.header().setSortIndicatorShown(True)
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(lambda at: self._list_menu(at, self.area_tree))
        tree.doubleClicked.connect(self._tree_activated)
        tree.selectionModel().selectionChanged.connect(self._tree_chosen)
        self.area_tree_model.modelReset.connect(self._tree_reset)
        # The ratings come after the list (「…」 until read): the column 評価 made as wide as they are then.
        self._tree_widen = QTimer(self)
        self._tree_widen.setSingleShot(True)
        self._tree_widen.setInterval(0)
        self._tree_widen.timeout.connect(self._widen_tree_ratings)
        self.area_tree_model.dataChanged.connect(lambda *_: self._tree_widen.start())
        tree.hide()
        self.area_tree = tree
        self.tree_fit = ElidedColumn(tree, self.id_column)
        # The areas' rows over the whole row: their names not cut to the column 画像 ID (tsudo 2026-12-06
        # 「画像IDにつられて省略されてる」), their ratings in the column 評価.
        self.area_rows = AreaRowDelegate(tree, self.area_tree_model, self._review_column)
        tree.setItemDelegate(self.area_rows)
        self._syncing = False
        self.body.insertWidget(self.body.indexOf(self.table) + 1, tree, 1)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._chosen_to_tree())
        self.by_area = QCheckBox(self.tr("地域を表示"))
        self.by_area.setChecked(True)
        self.by_area.setToolTip(self.tr("画像の下に、その画像に掛かるリストの地域と、その地域の評価を表示"
                                        "（地域ごとの評価がなければ画像全体の評価）"))
        self.by_area.toggled.connect(lambda _on: self._show_tree())
        self.by_area.hide()

    def _listed_areas(self):
        listed = self._listed
        return listed.areas if listed is not None and listed.areas is not None else None

    def _show_tree(self) -> None:
        """The list with the areas in the list's place while the search listed was over a list and 「地域を表示」 is on."""
        areas = self._listed_areas()
        self.by_area.setVisible(areas is not None)
        on = areas is not None and self.by_area.isChecked()
        self.area_tree.setVisible(on)
        self.table.setVisible(not on)
        if on:
            self._chosen_to_tree()

    def _tree_areas_for(self, listed) -> None:
        """The tree's areas: those of the search listed (none for another list)."""
        areas = listed.areas.areas if listed is not None and listed.areas is not None else []
        self.area_tree_model.set_areas(areas)
        self._show_tree()

    def _tree_reset(self) -> None:
        """The tree read again: every image open, the rows hidden as the list's, the choice kept."""
        tree, model = self.area_tree, self.area_tree_model
        tree.expandAll()
        # (before the columns are measured: an area's row, spanned, is not of the column 画像 ID)
        self.area_rows.span()
        self._hide_tree_rows()
        header = tree.header()
        for c in range(model.columnCount()):
            tree.resizeColumnToContents(c)
        header.setMinimumSectionSize(40)
        self._widen_tree_ratings(shown=False)
        self.tree_fit.fit()
        self._chosen_to_tree()

    def _review_column(self) -> int:
        """The list's column 評価 (-1 for none)."""
        return next((n for n, c in enumerate(self.model.columns) if c.key == "review"), -1)

    def _widen_tree_ratings(self, shown: bool = True) -> None:
        """The column 評価 as wide as the images' ratings and the areas' (these drawn by the areas' rows)."""
        column = self._review_column()
        if column < 0 or (shown and not self.area_tree.isVisible()):
            return
        tree = self.area_tree
        tree.header().resizeSection(column, max(tree.sizeHintForColumn(column), tree.header().sectionSizeHint(column),
                                                self.area_rows.ratings_width()))

    def _hide_tree_rows(self) -> None:
        """「未着手のみ」: the images hidden in the list hidden in the tree."""
        if getattr(self, "area_tree", None) is None:
            return
        root = self.area_tree.rootIndex()
        for r in range(self.area_tree_model.rowCount()):
            self.area_tree.setRowHidden(r, root, self.table.isRowHidden(r))

    def _tree_rows_chosen(self) -> list[int]:
        """The list's rows chosen in the tree: the images chosen, and those whose areas are chosen."""
        model = self.area_tree_model
        rows = {model.record_row(i) for i in self.area_tree.selectionModel().selectedRows()}
        return sorted(r for r in rows if r is not None)

    def _tree_chosen(self, *_args) -> None:
        """Images chosen in the tree: chosen in the list (the map and the buttons follow it)."""
        if self._syncing:
            return
        rows = self._tree_rows_chosen()
        self._syncing = True
        try:
            self.choose([self.model.records[r] for r in rows])
        finally:
            self._syncing = False

    def _chosen_to_tree(self) -> None:
        """The images chosen in the list (on the map, say) chosen in the tree."""
        if self._syncing or getattr(self, "area_tree", None) is None or not self.area_tree.isVisible():
            return
        model = self.area_tree_model
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if set(rows) == set(self._tree_rows_chosen()):
            return
        selection = QItemSelection()
        last = max(0, model.columnCount() - 1)
        for r in rows:
            index = model.index(r, 0)
            selection.select(index, index.siblingAtColumn(last))
        self._syncing = True
        try:
            flags = QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
            self.area_tree.selectionModel().select(selection, flags)
            if len(rows) == 1:
                self.area_tree.scrollTo(model.index(rows[0], 0))
        finally:
            self._syncing = False

    def _tree_activated(self, index) -> None:
        row = self.area_tree_model.record_row(index)
        if row is not None:
            self._activated(self.model.records[row])

    def tree_count_text(self) -> str:
        """Under the count: the 管理番号 not searched over."""
        areas = self._listed_areas()
        why = problems_text(areas.areas) if areas is not None else ""
        return self.tr("検索の対象外 {why}").format(why=why) if why else ""


__all__ = ["AreaListsPart", "LIST_KIND"]
