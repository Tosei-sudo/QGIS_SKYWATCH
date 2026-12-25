"""
A band across the top of the map (機密区分の帯, 練習モードの帯): QGIS's message
bar lies over the top of the map, so while it shows a message the bands are
just below it, one below the other by their `ORDER`.
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import QEvent, QObject, QPoint, QTimer
from qgis.PyQt.QtWidgets import QFrame, QWidget

from ..qgis_io.closing import delete_later


class MapBand(QFrame):
    """A band on the map `canvas`; `cover`: QGIS's message bar."""

    #: Its place among the map's bands (the lowest on top).
    ORDER = 0

    def __init__(self, canvas: QWidget, cover: Optional[QWidget] = None):
        super().__init__(canvas)
        self.canvas = canvas
        self.cover = cover
        self._removed = False
        for w in (canvas, cover):
            if w is not None:
                w.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt's name)
        if watched is self.canvas and event.type() == QEvent.Type.Resize:
            self.place()
        elif watched is self.cover and event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Resize, QEvent.Type.Move):
            # (after the message bar has its size and place)
            QTimer.singleShot(0, self.place)
        return False

    @property
    def removed(self) -> bool:
        return self._removed

    def _others(self) -> list["MapBand"]:
        """The map's other bands, from the top."""
        found = [w for w in self.canvas.children() if isinstance(w, MapBand) and w is not self and not w.removed]
        return sorted(found, key=lambda w: w.ORDER)

    def top(self) -> int:
        """Below the message bar while it shows a message over the map and below the bands before this one, else 0."""
        return max([self._cover_bottom(), *(w.y() + w.height() for w in self._others() if w.ORDER < self.ORDER and not w.isHidden())])

    def _cover_bottom(self) -> int:
        cover = self.cover
        try:
            if cover is None or not cover.isVisible():
                return 0
            bottom = self.canvas.mapFromGlobal(cover.mapToGlobal(QPoint(0, 0))).y() + cover.height()
        except RuntimeError:  # (QGIS closing)
            return 0
        return bottom if 0 < bottom < self.canvas.height() // 2 else 0

    def place(self) -> None:
        if self._removed:
            return
        self.setGeometry(0, self.top(), self.canvas.width(), self.sizeHint().height())
        self.raise_()
        self.show()
        self._place_below()

    def _place_below(self) -> None:
        below = next((w for w in self._others() if w.ORDER > self.ORDER), None)
        if below is not None:
            below.place()

    def remove(self) -> None:
        if self._removed:
            return
        self._removed = True
        for w in (self.canvas, self.cover):
            try:
                if w is not None:
                    w.removeEventFilter(self)
            except RuntimeError:
                pass
        self.hide()
        self._place_below()
        delete_later(self)
