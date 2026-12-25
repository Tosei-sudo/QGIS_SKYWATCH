"""
機密区分の表示's marks on QGIS's screen (core/classification.py): the band
across the top of the map (the level's name, its kinds of information and how
to handle it, one line; clicks go through it to the map) and the name at the
right of the status bar, which stays when the map is hidden and says on a
click which table or open image is of which 区分. Painted in the settings
file's colour as it is, whatever the look (標準・スマート).
"""
from __future__ import annotations

from typing import Optional

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QFont, QFontMetrics, QPainter
from qgis.PyQt.QtWidgets import QLabel, QToolTip, QWidget

from ..core import classification
from ..core.analysis import KINDS
from ..core.classification import Marking
from ..qgis_io.closing import delete_later
from ..qgis_io.obs_images import image_level
from .docks import plain_tip
from .map_band import MapBand

#: The marks' names (the tests and the help's pictures find them by these).
BAND_NAME = "MikageLevelBand"
STATUS_NAME = "MikageLevelStatus"
#: Between the name and how to handle it, between the name and its kinds of information, and inside a kind's box (px).
GAP, NEAR, PAD = 14, 6, 5
#: The tables' names as a person knows them.
_TITLES = dict(KINDS.values())


def _bold(font: QFont) -> QFont:
    out = QFont(font)
    out.setBold(True)
    return out


def made_of(level: Marking) -> str:
    """The 区分, and under it what each table and open image or record is."""
    lines = [f"{_TITLES.get(what, what)}: {m.name}" for what, m in classification.parts()]
    return "\n".join([f"機密区分: {level.line}", *(["内訳:", *(f"　{x}" for x in lines)] if lines else [])])


class LevelBand(MapBand):
    """The band across the top of the map: the highest level of the tables this MIKAGE reads."""

    ORDER = 0

    def __init__(self, canvas: QWidget, level: Marking, cover: Optional[QWidget] = None):
        super().__init__(canvas, cover)
        self.setObjectName(BAND_NAME)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.level = level
        self.set_level(level)

    def set_level(self, level: Marking) -> None:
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
        metrics = QFontMetrics(plain)
        name = self.level.level.name
        kinds = [(c.name, metrics.horizontalAdvance(c.name) + 2 * PAD) for c in self.level.categories]
        name_width = QFontMetrics(bold).horizontalAdvance(name)
        wide = name_width + sum(NEAR + w for _k, w in kinds)
        room = max(0, self.width() - wide - GAP - 12)
        note = metrics.elidedText(self.level.note, Qt.TextElideMode.ElideRight, room) if self.level.note else ""
        note_width = metrics.horizontalAdvance(note)
        x = max(6, (self.width() - wide - (GAP + note_width if note else 0)) // 2)
        painter.setFont(bold)
        painter.drawText(QRect(x, 0, name_width + 2, self.height()), Qt.AlignmentFlag.AlignVCenter, name)
        x += name_width
        # Its kinds of information, each in a box of the text's colour.
        painter.setFont(plain)
        for kind, w in kinds:
            box = QRect(x + NEAR, 2, w, self.height() - 5)
            painter.drawRect(box)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, kind)
            x += NEAR + w
        if note:
            painter.setFont(plain)
            painter.drawText(QRect(x + GAP, 0, note_width + 2, self.height()), Qt.AlignmentFlag.AlignVCenter, note)
        painter.end()


class LevelBadge(QLabel):
    """A 区分's name on its colour (the status bar's right); a click says what it is made of."""

    def __init__(self, level: Marking, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFont(_bold(self.font()))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.level = level
        self.set_level(level)

    def set_level(self, level: Marking) -> None:
        self.level = level
        self.setText(level.name)
        self.setToolTip(plain_tip(made_of(level)))
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        # (What is open changes without the level changing: said as it is now.)
        self.setToolTip(plain_tip(made_of(self.level)))
        QToolTip.showText(self.mapToGlobal(QPoint(0, 0)), self.toolTip(), self)
        event.accept()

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


def status_mark(level: Marking) -> LevelBadge:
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

    def show(self, level: Optional[Marking]) -> None:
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
                delete_later(self.mark)
            except RuntimeError:  # (QGIS closing)
                pass
            self.mark = None
