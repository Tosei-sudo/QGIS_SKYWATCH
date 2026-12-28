"""
What a person sees of a window, as lines of text: every widget shown with its words, its value, whether it can be used
and its explanation (tooltip), the rows of its lists; and as a picture. Nothing of MIKAGE's own names is read (a
widget is told by the Qt class it is made from), so code moved to another class or module gives the same lines.
"""
import hashlib
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QImage
from qgis.PyQt.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QComboBox, QDateTimeEdit, QGroupBox, QLabel,
                                 QLineEdit, QPlainTextEdit, QProgressBar, QSlider, QTabBar, QTextEdit, QWidget)

ROWS = 200


def qt_class(widget) -> str:
    """The Qt or QGIS class a widget is made from (QPushButton, QgsMapCanvas…)."""
    meta = widget.metaObject()
    while meta is not None and not meta.className().startswith("Q"):
        meta = meta.superClass()
    return meta.className() if meta is not None else "QWidget"


def _brush(value) -> str:
    return value.color().name() if isinstance(value, QBrush) and value.style() != Qt.BrushStyle.NoBrush else ""


def _cell(index) -> str:
    text = index.data(Qt.ItemDataRole.DisplayRole)
    out = "" if text is None else str(text).replace("\n", "⏎")
    check = index.data(Qt.ItemDataRole.CheckStateRole)
    if check is not None:
        out = ("[x] " if int(getattr(check, "value", check)) == 2 else "[-] " if int(getattr(check, "value", check)) == 1 else "[ ] ") + out
    colors = [c for c in (_brush(index.data(Qt.ItemDataRole.ForegroundRole)), _brush(index.data(Qt.ItemDataRole.BackgroundRole))) if c]
    tip = index.data(Qt.ItemDataRole.ToolTipRole)
    return out + (f" {{{' '.join(colors)}}}" if colors else "") + (f" 〔{str(tip)}〕" if tip and str(tip) != str(text) else "").replace("\n", "⏎")


def _columns(model) -> int:
    try:
        return model.columnCount()
    except TypeError:  # (a list model's own is private: one column)
        return 1


def _rows(view) -> list:
    """A list's headers and rows (those of a tree under them), as shown."""
    model = view.model()
    if model is None:
        return []
    columns = [c for c in range(_columns(model)) if not (hasattr(view, "isColumnHidden") and view.isColumnHidden(c))]
    out = []
    header = [str(model.headerData(c, Qt.Orientation.Horizontal) or "") for c in columns]
    if any(header) and header != [str(c + 1) for c in columns]:
        out.append("見出し: " + " | ".join(header))
    _rows_under(view, model, columns, view.selectionModel(), view.rootIndex(), 0, out)
    out.append(f"全 {model.rowCount(view.rootIndex())} 行")
    return out


def _rows_under(view, model, columns, chosen, parent, depth, out) -> None:
    """
    (Not a function inside `_rows`: one that calls itself is thrown away by the garbage collector, and with it goes the
    Python side of the selection model it holds. PyQt then drops what MIKAGE connected to that model, or crashes.)
    """
    for r in range(model.rowCount(parent)):
        if len(out) > ROWS:
            return
        first = model.index(r, 0, parent)
        mark = "＞" if chosen is not None and any(chosen.isSelected(model.index(r, c, parent)) for c in columns) else "・"
        off = "" if first.flags() & Qt.ItemFlag.ItemIsEnabled else "（使えない）"
        hidden = "（隠れている）" if (hasattr(view, "isRowHidden") and not depth and _row_hidden(view, r, parent)) else ""
        out.append("  " * depth + mark + " | ".join(_cell(model.index(r, c, parent)) for c in columns) + off + hidden)
        _rows_under(view, model, columns, chosen, first, depth + 1, out)


def _row_hidden(view, row, parent) -> bool:
    try:
        return view.isRowHidden(row, parent)
    except TypeError:
        return view.isRowHidden(row)


def _words(w) -> str:
    if isinstance(w, QAbstractButton):
        return w.text() + ("" if not w.isCheckable() else "［入］" if w.isChecked() else "［切］")
    if isinstance(w, QLabel):
        return w.text() if w.text() or w.pixmap() is None or w.pixmap().isNull() else "（絵）"
    if isinstance(w, QGroupBox):
        return w.title() + ("" if not w.isCheckable() else "［入］" if w.isChecked() else "［切］")
    if isinstance(w, QTabBar):
        return " | ".join(("＞" if i == w.currentIndex() else "") + w.tabText(i) + ("" if w.isTabEnabled(i) else "（使えない）") for i in range(w.count()))
    if isinstance(w, QLineEdit):
        return f"「{w.text()}」 入力例「{w.placeholderText()}」" + ("（読むだけ）" if w.isReadOnly() else "")
    if isinstance(w, (QTextEdit, QPlainTextEdit)):
        return f"「{w.toPlainText()}」 入力例「{w.placeholderText()}」"
    if isinstance(w, QComboBox):
        items = [w.itemText(i) + ("" if w.model().index(i, w.modelColumn()).flags() & Qt.ItemFlag.ItemIsEnabled else "（使えない）") for i in range(w.count())]
        return f"「{w.currentText()}」 選べるもの " + " / ".join(items)
    if isinstance(w, QDateTimeEdit):
        return f"「{w.text()}」"
    if isinstance(w, QAbstractSpinBox):
        limits = f" {w.minimum()}〜{w.maximum()}" if hasattr(w, "minimum") else ""
        return f"「{w.text()}」{limits}"
    if isinstance(w, QProgressBar):
        return f"{w.value()} / {w.maximum()} {w.text()}"
    if isinstance(w, QSlider):
        return f"{w.value()}（{w.minimum()}〜{w.maximum()}）"
    return ""


def lines(root) -> list:
    """The widgets shown in `root`, one a line, in the order they are laid on each other (not the windows it opened); [] when it is not shown."""
    out: list = []

    def under(widget, depth) -> None:
        for child in widget.children():
            if not isinstance(child, QWidget) or child.isWindow() or not child.isVisible():
                continue
            words, name = _words(child).replace("\n", "⏎"), child.objectName()
            tip = child.toolTip().replace("\n", "⏎")
            if words or tip or (name and not name.startswith("qt_")):
                out.append("  " * depth + qt_class(child) + (f"#{name}" if name and not name.startswith("qt_") else "")
                           + (f" {words}" if words else "") + ("" if child.isEnabled() else "（使えない）") + (f" 〔{tip}〕" if tip else ""))
            if isinstance(child, QAbstractItemView):
                out.extend("  " * (depth + 1) + line for line in _rows(child))
            elif not isinstance(child, (QComboBox, QAbstractSpinBox)):
                under(child, depth + 1)

    if root.isVisible():
        out.append(f"{qt_class(root)} 題「{root.windowTitle()}」")
        under(root, 1)
    return out


def picture(widget, folder: str) -> str:
    """The widget as drawn, kept in `folder` under the name of what it shows; that name."""
    image = widget.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    name = hashlib.sha1(b"%d %d " % (image.width(), image.height()) + bytes(bits)).hexdigest()[:16]
    path = os.path.join(folder, name + ".png")
    if not os.path.exists(path):
        image.save(path, "PNG", 80)
    return name
