"""
画像カタログの地域ごとの一覧 (範囲「管理番号リスト」, core/area_lists.py; tsudo 2026-12-04: 「1枚が複数にかかる場合もある
ので、一覧に地域列は追加しないで。で、画像のツリーみたいにして、ネームドエリアを列挙しつつ、その画像のその地域の評価が
ある場合はそれを出す」): the images found, under each area of the list they cover.

A tree over the list's model (ui/catalog_model.CatalogModel, its rows and columns as they are): one top row per
管理番号 of the list, in the list's order (its name, how many images cover it and their ratings of it; an area no
image covers, or one not searched over, too), the images covering it under it, an image covering several areas
under each. Under an area the column 評価 is the image's rating of that area (画像の評価, core/image_reviews.py),
else its rating of the whole image (「可（画像全体）」).

Which images cover an area is worked out here: the footprint against the area's shape (as the server's search did,
over all the areas at once).
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from qgis.core import QgsGeometry
from qgis.PyQt.QtCore import QAbstractItemModel, QModelIndex, Qt
from qgis.PyQt.QtGui import QColor, QFont

from ..core.area_lists import ListedArea, area_rating, rating_tally
from ..core.image_reviews import COLORS, lines_of
from ..qgis_io.area_parts import area_geometry
from ..qgis_io.catalog_io import footprint
from .catalog_model import CatalogModel

#: An area no image covers, or one not searched over, is written in grey.
GREY = "#888888"
#: The top rows' internal id (an image row's is its area's row + 1).
_TOP = 0


class AreaTreeModel(QAbstractItemModel):
    """The listed images by area: the top rows the areas, the rows under each the images covering it."""

    def __init__(self, source: CatalogModel, parent=None):
        super().__init__(parent)
        self.source = source
        self.areas: list[ListedArea] = []
        #: Each area's images: rows of the list's model, in its order.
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
        """The list's areas (in its order); [] for none (the tree empty)."""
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
        """Each area's images worked out again (the list read, sorted or added to)."""
        self.beginResetModel()
        records = self.source.records
        alive = {id(r) for r in records}
        self._footprints = {k: v for k, v in self._footprints.items() if k in alive}
        prints = [self._footprint(r) for r in records]
        boxes = [g.boundingBox() if g is not None else None for g in prints]
        self.members = []
        for shape in self._shapes:
            rows: list[int] = []
            if shape is not None:
                box = shape.boundingBox()
                rows = [i for i, g in enumerate(prints) if g is not None and boxes[i].intersects(box) and g.intersects(shape)]
            self.members.append(rows)
        self.endResetModel()

    def _source_changed(self, top: QModelIndex, bottom: QModelIndex, roles=None) -> None:
        """Cells of the list changed (分担, 評価 read): the same cells under every area, and the areas' tallies."""
        if not self.areas:
            return
        last = max(0, self.columnCount() - 1)
        self.dataChanged.emit(self.index(0, 0), self.index(len(self.areas) - 1, last))
        for n, rows in enumerate(self.members):
            if rows:
                parent = self.index(n, 0)
                self.dataChanged.emit(self.index(0, 0, parent), self.index(len(rows) - 1, last, parent))

    # ---- what the views ask ---------------------------------------------------------------------------

    def record_row(self, index: QModelIndex) -> Optional[int]:
        """The list's row of an image row (None for an area's row)."""
        if not index.isValid() or index.internalId() == _TOP:
            return None
        area = index.internalId() - 1
        rows = self.members[area] if 0 <= area < len(self.members) else []
        return rows[index.row()] if 0 <= index.row() < len(rows) else None

    def area_of(self, index: QModelIndex) -> Optional[int]:
        """The area (its row) an index is of or under."""
        if not index.isValid():
            return None
        return index.row() if index.internalId() == _TOP else index.internalId() - 1

    def image_indexes(self, row: int) -> list[QModelIndex]:
        """The image rows of one of the list's rows, under every area holding it."""
        out = []
        for n, rows in enumerate(self.members):
            for k, r in enumerate(rows):
                if r == row:
                    out.append(self.index(k, 0, self.index(n, 0)))
        return out

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        if column < 0 or column >= self.columnCount() or row < 0:
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, _TOP) if row < len(self.areas) else QModelIndex()
        if parent.internalId() != _TOP:
            return QModelIndex()
        area = parent.row()
        if area >= len(self.members) or row >= len(self.members[area]):
            return QModelIndex()
        return self.createIndex(row, column, area + 1)

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: A003 (Qt's name)
        if not index.isValid() or index.internalId() == _TOP:
            return QModelIndex()
        return self.createIndex(index.internalId() - 1, 0, _TOP)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802 (Qt's name)
        if not parent.isValid():
            return len(self.areas)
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

    def area_text(self, n: int) -> str:
        """An area's row: 「横須賀港（NA-000101）　画像 3 件・可 2・未評価 1」."""
        a = self.areas[n]
        if not a.usable:
            return f"{a.label}　{a.problem}（検索の対象外）"
        rows = self.members[n] if n < len(self.members) else []
        if not rows:
            return f"{a.label}　画像なし"
        text = f"{a.label}　画像 {len(rows)} 件"
        reviews = self.source.reviews
        if reviews is not None:
            records = self.source.records
            if all(records[r].id in reviews for r in rows):
                tally = rating_tally(area_rating(reviews.get(records[r].id), a.id, a.name).rating for r in rows)
                if tally:
                    text += "・" + tally
        return text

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
        if index.internalId() == _TOP:
            n = index.row()
            if n >= len(self.areas):
                return None
            a = self.areas[n]
            if role == Qt.ItemDataRole.DisplayRole and index.column() == 0:
                return self.area_text(n)
            if role == Qt.ItemDataRole.FontRole:
                font = QFont()
                font.setBold(a.usable)
                return font
            if role == Qt.ItemDataRole.ForegroundRole and (not a.usable or not self.members[n]):
                return QColor(GREY)
            if role == Qt.ItemDataRole.ToolTipRole:
                lines = [a.label]
                if a.area is not None and getattr(a.area, "kind", ""):
                    lines.append(f"種類: {a.area.kind}")
                if a.problem:
                    lines.append(f"{a.problem}のため検索の対象外")
                return "\n".join(lines)
            return None
        row = self.record_row(index)
        if row is None:
            return None
        key = self.source.columns[index.column()].key
        if key == "review" and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.ForegroundRole):
            rated = self.rating(row, index.internalId() - 1)
            if rated is None:
                return "…" if role == Qt.ItemDataRole.DisplayRole else None
            if role == Qt.ItemDataRole.DisplayRole:
                return rated.text
            if role == Qt.ItemDataRole.ForegroundRole:
                return QColor(COLORS[rated.rating]) if rated.rating in COLORS else None
            rows = (self.source.reviews or {}).get(self.source.records[row].id) or []
            return "\n".join(lines_of(rows)) or None
        return self.source.data(self.source.index(row, index.column()), role)

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        """The images under each area in the order of a column (the list sorted by it: the areas keep their order)."""
        self.source.sort(column, order)


__all__ = ["AreaTreeModel"]
