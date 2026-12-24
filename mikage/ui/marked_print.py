"""
A document printed (or made a PDF) with its 機密区分 at the top of every page
(core/classification.py). QTextDocument.print has no page header, so the
pages are drawn here as it draws them: 2 cm margins, the page number at the
bottom right, and the level in the top margin.
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import QCoreApplication, QRectF, QSizeF, Qt
from qgis.PyQt.QtGui import QAbstractTextDocumentLayout, QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPalette, QTextDocument

from ..core.classification import Marking

#: The page's margins (cm).
MARGIN = 2.0


def print_document(document: QTextDocument, printer, level: Optional[Marking]) -> int:
    """Prints it with the level on every page (as QTextDocument.print does without one shown); how many pages (0: not counted)."""
    if level is None or not level.shown:
        document.print(printer)
        return 0
    painter = QPainter(printer)
    if not painter.isActive():
        return 0
    try:
        doc = document.clone()
        doc.documentLayout().setPaintDevice(painter.device())
        per_cm = printer.logicalDpiY() / 2.54
        margin = MARGIN * per_cm
        frame = doc.rootFrame().frameFormat()
        frame.setMargin(MARGIN / 2.54 * _source_dpi())  # (the layout itself scales a frame's margins to the printer)
        doc.rootFrame().setFrameFormat(frame)
        page = QRectF(0, 0, printer.width(), printer.height())
        doc.setPageSize(QSizeF(page.size()))
        pages = doc.pageCount()
        for i in range(pages):
            if i:
                printer.newPage()
            painter.save()
            painter.translate(0, -i * page.height())
            view = QRectF(0, i * page.height(), page.width(), page.height())
            painter.setClipRect(view)
            context = QAbstractTextDocumentLayout.PaintContext()
            context.clip = view
            context.palette.setColor(QPalette.ColorRole.Text, QColor("black"))
            doc.documentLayout().draw(painter, context)
            painter.restore()
            _mark(painter, page, margin, per_cm, level)
            painter.setPen(QColor("black"))
            painter.setFont(QFont(doc.defaultFont()))
            painter.drawText(QRectF(0, page.height() - margin * 0.75, page.width() - margin, margin * 0.5),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, str(i + 1))
        return pages
    finally:
        painter.end()


def _source_dpi() -> float:
    """The dots per inch a document's own lengths are in: the screen's, as Qt takes them."""
    screen = QGuiApplication.primaryScreen()
    return 96.0 if screen is None or QCoreApplication.testAttribute(Qt.ApplicationAttribute.AA_Use96Dpi) else round(screen.logicalDotsPerInchY())


def _mark(painter: QPainter, page: QRectF, margin: float, per_cm: float, level: Marking) -> None:
    """The level's name on its colour and how to handle it, in the middle of the top margin."""
    bold, plain = QFont(painter.font()), QFont(painter.font())
    for font in (bold, plain):
        font.setPointSizeF(10)
    bold.setBold(True)
    wide = QFontMetricsF(bold, painter.device()).horizontalAdvance(level.name) + 0.5 * per_cm
    gap = 0.25 * per_cm if level.note else 0
    note = QFontMetricsF(plain, painter.device()).horizontalAdvance(level.note) if level.note else 0
    x, y, height = (page.width() - wide - gap - note) / 2, margin * 0.4, 0.6 * per_cm
    box = QRectF(x, y, wide, height)
    painter.setFont(bold)
    painter.fillRect(box, QColor(level.color))
    painter.setPen(QColor(level.ink))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, level.name)
    if level.note:
        painter.setFont(plain)
        painter.setPen(QColor("black"))
        painter.drawText(QRectF(x + wide + gap, y, note + per_cm, height), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, level.note)
