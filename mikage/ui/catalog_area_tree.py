"""
画像カタログの地域つきの一覧 (範囲「管理番号リスト」, core/area_lists.py; tsudo 2026-12-04: 「1枚が複数にかかる場合もある
ので、一覧に地域列は追加しないで。で、画像のツリーみたいにして、ネームドエリアを列挙しつつ、その画像のその地域の評価が
ある場合はそれを出す」, then 「地域が親じゃなくて、画像が親」): the images found, each with the areas of the list it covers.

A tree over the list's model (ui/catalog_model.CatalogModel, its rows and columns as they are): one top row per image,
in the list's order and with its cells; under it one row per 管理番号 of the list the image covers (in the list's
order): the area's name in the first column and, in the column 評価, the image's rating of that area (画像の評価,
core/image_reviews.py), else its rating of the whole image (「可（画像全体）」), else 未評価.

Which areas an image covers is worked out here: the footprint against the area's shape (as the server's search did,
over all the areas at once).
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from qgis.core import QgsGeometry
from qgis.PyQt.QtCore import QAbstractItemModel, QModelIndex, Qt
from qgis.PyQt.QtGui import QColor

from ..core.area_lists import UNRATED, ListedArea, area_rating
from ..core.image_reviews import COLORS, lines_of
from ..qgis_io.area_parts import area_geometry
from ..qgis_io.catalog_io import footprint
from .catalog_model import CatalogModel

#: 未評価 is written in grey.
GREY = "#888888"
#: The top rows' internal id (an area row's is its image's row + 1).
_TOP = 0


class AreaTreeModel(QAbstractItemModel):
    """The listed images with their areas: the top rows the images, the rows under each the list's areas it covers."""

    def __init__(self, source: CatalogModel, parent=None):
        super().__init__(parent)
        self.source = source
        self.areas: list[ListedArea] = []
        #: Each image's areas (by the list's model's row): indexes into `areas`, in the list's order.
        self.members: list[list[int]] = []
        self._shapes: list[Optional[QgsGeometry]] = []
        #: The footprints worked out, by id(record).
        self._footprints: dict[int, Optional[QgsGeometry]] = {}
        source.modelReset.connect(self.regroup)
        source.layoutChanged.connect(self.regroup)
        source.rowsInserted.connect(lambda *_: self.regroup())
        source.dataChanged.connect(self._source_changed)

    # ---- grouping ------------------------------------------------------------------------------------

    def set_areas(self, areas: Sequence[ListedArea]) -> None:
        """The list's areas (in its order); [] for none (no rows)."""
        self.areas = list(areas)
        self._shapes = [area_geometry(a.area.rings) if a.usable else None for a in self.areas]
        self.regroup()

    def _footprint(self, record) -> Optional[QgsGeometry]:
        key = id(record)
        if key not in self._footprints:
            g = footprint(record.geometry)
            self._footprints[key] = g if g is not None and not g.isEmpty() else None
        return self._footprints[key]

    def regroup(self) -> None:
        """Each image's areas worked out again (the list read, sorted or added to)."""
        self.beginResetModel()
        records = self.source.records if self.areas else []
        alive = {id(r) for r in records}
        self._footprints = {k: v for k, v in self._footprints.items() if k in alive}
        shapes = [(n, s, s.boundingBox()) for n, s in enumerate(self._shapes) if s is not None]
        self.members = []
        for record in records:
            g = self._footprint(record)
            box = g.boundingBox() if g is not None else None
            self.members.append([n for n, s, b in shapes if g is not None and box.intersects(b) and g.intersects(s)])
        self.endResetModel()

    def empty_areas(self) -> list[ListedArea]:
        """The areas searched over that no image listed covers (in the list's order)."""
        covered = {n for rows in self.members for n in rows}
        return [a for n, a in enumerate(self.areas) if a.usable and n not in covered]

    def _source_changed(self, top: QModelIndex, bottom: QModelIndex, roles=None) -> None:
        """Cells of the list changed (分担, 評価 read): the same cells of the images, and their areas' ratings."""
        if not self.members:
            return
        last = max(0, self.columnCount() - 1)
        first, end = max(0, top.row()), min(len(self.members) - 1, bottom.row())
        if first > end:
            return
        self.dataChanged.emit(self.index(first, 0), self.index(end, last))
        for row in range(first, end + 1):
            if self.members[row]:
                parent = self.index(row, 0)
                self.dataChanged.emit(self.index(0, 0, parent), self.index(len(self.members[row]) - 1, last, parent))

    # ---- what the views ask ---------------------------------------------------------------------------

    def record_row(self, index: QModelIndex) -> Optional[int]:
        """The list's row of a row of the tree (an area's row: its image's)."""
        if not index.isValid():
            return None
        row = index.row() if index.internalId() == _TOP else index.internalId() - 1
        return row if 0 <= row < len(self.members) else None

    def area_of(self, index: QModelIndex) -> Optional[int]:
        """The area (its index in `areas`) of an area's row (None for an image's)."""
        if not index.isValid() or index.internalId() == _TOP:
            return None
        rows = self.members[index.internalId() - 1] if index.internalId() - 1 < len(self.members) else []
        return rows[index.row()] if 0 <= index.row() < len(rows) else None

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        if column < 0 or column >= self.columnCount() or row < 0:
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, _TOP) if row < len(self.members) else QModelIndex()
        if parent.internalId() != _TOP:
            return QModelIndex()
        image = parent.row()
        if image >= len(self.members) or row >= len(self.members[image]):
            return QModelIndex()
        return self.createIndex(row, column, image + 1)

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: A003 (Qt's name)
        if not index.isValid() or index.internalId() == _TOP:
            return QModelIndex()
        return self.createIndex(index.internalId() - 1, 0, _TOP)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802 (Qt's name)
        if not parent.isValid():
            return len(self.members)
        if parent.internalId() == _TOP and parent.column() == 0 and parent.row() < len(self.members):
            return len(self.members[parent.row()])
        return 0

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return len(self.source.columns)

    def headerData(self, section: int, orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # noqa: N802
        return self.source.headerData(section, orientation, role)

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def rating(self, row: int, area: int):
        """An image's rating of an area (core/area_lists.AreaRating); None while the ratings are not read."""
        reviews = self.source.reviews
        record = self.source.records[row]
        if reviews is None or record.id not in reviews:
            return None
        a = self.areas[area]
        return area_rating(reviews.get(record.id), a.id, a.name)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = self.record_row(index)
        if row is None:
            return None
        if index.internalId() == _TOP:
            return self.source.data(self.source.index(row, index.column()), role)
        area = self.area_of(index)
        if area is None:
            return None
        a = self.areas[area]
        key = self.source.columns[index.column()].key
        if index.column() == 0:
            if role == Qt.ItemDataRole.DisplayRole:
                return a.label
            if role == Qt.ItemDataRole.ToolTipRole:
                kind = getattr(a.area, "kind", "") if a.area is not None else ""
                return a.label + (f"\n種類: {kind}" if kind else "")
            return None
        if key != "review":
            return None
        rated = self.rating(row, area)
        if role == Qt.ItemDataRole.DisplayRole:
            return "…" if rated is None else rated.text or UNRATED
        if role == Qt.ItemDataRole.ForegroundRole and rated is not None:
            return QColor(COLORS[rated.rating]) if rated.rating in COLORS else QColor(GREY)
        if role == Qt.ItemDataRole.ToolTipRole and rated is not None:
            rows = (self.source.reviews or {}).get(self.source.records[row].id) or []
            return "\n".join(lines_of(rows)) or None
        return None

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        """The images in the order of a column (the list sorted by it; each image's areas keep the list's order)."""
        self.source.sort(column, order)


__all__ = ["AreaTreeModel"]
