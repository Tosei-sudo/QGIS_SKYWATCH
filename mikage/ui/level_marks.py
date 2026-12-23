"""
機密区分の表示's marks on QGIS's screen (core/classification.py): the band
across the top of the map (the level's name and how to handle it, one line;
clicks go through it to the map) and the name at the right of the status bar,
which stays when the map is hidden. Painted in the settings file's colour as
it is, whatever the look (標準・スマート).
"""
from __future__ import annotations

from typing import Optional

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QObject, QRect, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QFont, QFontMetrics, QPainter
from qgis.PyQt.QtWidgets import QLabel, QWidget

from ..core import classification
from ..core.classification import Level
from ..qgis_io.obs_images import image_level
from .map_band import MapBand

#: The marks' names (the tests and the help's pictures find them by these).
BAND_NAME = "MikageLevelBand"
STATUS_NAME = "MikageLevelStatus"
#: Between the name and how to handle it (px).
GAP = 14


def _bold(font: QFont) -> QFont:
    out = QFont(font)
    out.setBold(True)
    return out


class LevelBand(MapBand):
    """The band across the top of the map: the highest level of the tables this MIKAGE reads."""

    ORDER = 0

    def __init__(self, canvas: QWidget, level: Level, cover: Optional[QWidget] = None):
        super().__init__(canvas, cover)
        self.setObjectName(BAND_NAME)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.level = level
        self.set_level(level)

    def set_level(self, level: Level) -> None:
        self.level = level
        self.setAccessibleName(level.line)
        self.place()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        return QSize(200, QFontMetrics(_bold(self.font())).height() + 6)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self.level.color))
        painter.setPen(QColor(self.level.ink))
        bold, plain = _bold(self.font()), QFont(self.font())
        name_width = QFontMetrics(bold).horizontalAdvance(self.level.name)
        metrics = QFontMetrics(plain)
        room = max(0, self.width() - name_width - GAP - 12)
        note = metrics.elidedText(self.level.note, Qt.TextElideMode.ElideRight, room) if self.level.note else ""
        note_width = metrics.horizontalAdvance(note)
        x = max(6, (self.width() - name_width - (GAP + note_width if note else 0)) // 2)
        painter.setFont(bold)
        painter.drawText(QRect(x, 0, name_width + 2, self.height()), Qt.AlignmentFlag.AlignVCenter, self.level.name)
        if note:
            painter.setFont(plain)
            painter.drawText(QRect(x + name_width + GAP, 0, note_width + 2, self.height()), Qt.AlignmentFlag.AlignVCenter, note)
        painter.end()


class LevelBadge(QLabel):
    """A level's name on its colour (the status bar's right)."""

    def __init__(self, level: Level, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFont(_bold(self.font()))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.level = level
        self.set_level(level)

    def set_level(self, level: Level) -> None:
        self.level = level
        self.setText(level.name)
        self.setToolTip(f"機密区分: {level.line}")
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        metrics = QFontMetrics(self.font())
        return QSize(metrics.horizontalAdvance(self.level.name) + 18, metrics.height() + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        return self.sizeHint()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.level.color))
        painter.drawRoundedRect(self.rect().adjusted(0, 1, 0, -1), 3, 3)
        painter.setPen(QColor(self.level.ink))
        painter.setFont(self.font())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.level.name)
        painter.end()


def status_mark(level: Level) -> LevelBadge:
    """The mark at the right of the status bar."""
    mark = LevelBadge(level)
    mark.setObjectName(STATUS_NAME)
    return mark


class OpenImages(QObject):
    """The 機密区分 of the images in the project (opened from a catalog): the screen goes up to the highest of them."""

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        # Once after a change of the layers: their properties are set, a group's many layers are told of one by one.
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self.read)
        self.project = QgsProject.instance()
        self.project.layersAdded.connect(self._changed)
        self.project.layersRemoved.connect(self._changed)

    def _changed(self, *_args) -> None:
        self._soon.start()

    def read(self) -> None:
        classification.hold("画像", [image_level(layer) for layer in self.project.mapLayers().values()] if classification.current() else ())

    def stop(self) -> None:
        self._soon.stop()
        for signal in (self.project.layersAdded, self.project.layersRemoved):
            try:
                signal.disconnect(self._changed)
            except TypeError:
                pass


class ScreenMarks:
    """The band and the status bar's mark of a QGIS window, kept as the level changes (None, or one not shown: neither)."""

    def __init__(self, iface):
        self.iface = iface
        self.band: Optional[LevelBand] = None
        self.mark: Optional[LevelBadge] = None

    def show(self, level: Optional[Level]) -> None:
        if level is None or not level.shown:
            self.remove()
            return
        if self.band is None:
            self.band = LevelBand(self.iface.mapCanvas(), level, cover=self.iface.messageBar())
        else:
            self.band.set_level(level)
        if self.mark is None:
            self.mark = status_mark(level)
            self.iface.mainWindow().statusBar().addPermanentWidget(self.mark)
        else:
            self.mark.set_level(level)

    def remove(self) -> None:
        if self.band is not None:
            self.band.remove()
            self.band = None
        if self.mark is not None:
            try:
                self.iface.mainWindow().statusBar().removeWidget(self.mark)
                self.mark.deleteLater()
            except RuntimeError:  # (QGIS closing)
                pass
            self.mark = None
