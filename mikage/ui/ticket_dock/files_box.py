"""
The files of a report or an answer: picked, dropped or pasted (`FilesBox`; a picture copied with the system's screen
cutter is pasted into the text's box), each taken off again with its ×, and a file looked at or saved (`show_file`).
"""
from __future__ import annotations

import mimetypes
import os
from dataclasses import dataclass
from typing import Callable, Optional

from qgis.PyQt.QtCore import QMimeData, Qt, pyqtSignal
from qgis.PyQt.QtGui import QGuiApplication, QImage, QPixmap
from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from ...core import classification, errors
from ...qgis_io.tickets_io import image_bytes, write_file
from ..docks import plain_label, plain_tip
from ..fit import fit_text
from ..flow_layout import FlowLayout
from .look import tr

MB = 1024 * 1024


@dataclass(frozen=True)
class Attached:
    """A file to send with a report or an answer."""
    name: str
    type: str
    data: bytes
    #: The 機密区分 of what it shows (QGIS's window), beside the mark its name may have.
    level: str = ""

    def marked(self) -> str:
        """Its 機密区分: what is known of it, else what the mark before its name says ("": neither)."""
        mark = classification.current().of_mark(self.name)
        return self.level or (mark.value if mark is not None else "")


def size_text(n: int) -> str:
    return f"{n / MB:.1f} MB" if n >= MB else f"{max(1, round(n / 1024))} KB"


class PasteText(QPlainTextEdit):
    """A text's box that hands on the pictures and files pasted or dropped in it (`files`), and takes texts as they are."""

    files = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setTabChangesFocus(True)

    def canInsertFromMimeData(self, source: QMimeData) -> bool:  # noqa: N802 (Qt's name)
        return source.hasImage() or bool(_paths(source)) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: QMimeData) -> None:  # noqa: N802 (Qt's name)
        # (A table copied from Excel brings a picture of it beside its text: the text is meant.)
        if _paths(source) or (source.hasImage() and not source.hasText()):
            self.files.emit(source)
        else:
            super().insertFromMimeData(source)


def _paths(source: QMimeData) -> list[str]:
    return [u.toLocalFile() for u in source.urls() if u.isLocalFile() and os.path.isfile(u.toLocalFile())] if source.hasUrls() else []


class FilesBox(QWidget):
    """「ファイルを追加…」 and the files so far."""

    #: A file could not be added (why).
    refused = pyqtSignal(str)
    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.items: list[Attached] = []
        #: The largest file taken (Home.fileMax), bytes.
        self.most = 10 * MB
        #: Why a file may not go with it ("": it may): its 機密区分 above the project's.
        self.over: Callable[[Attached], str] = lambda _item: ""
        self.row = FlowLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self._pasted = 0
        self._draw()

    def _draw(self) -> None:
        self.row.clear()
        self.add_button = QPushButton(tr("ファイルを追加…"))
        self.add_button.setToolTip(tr("画像・記録などのファイルを添付（1 つ {m} まで）。切り取った画面は、文章の欄への貼り付けでも添付可能").format(m=size_text(self.most)))
        self.add_button.clicked.connect(lambda _on=False: self.pick())
        self.row.addWidget(self.add_button)
        for i, item in enumerate(self.items):
            self.row.addWidget(self._chip(i, item))
        self.updateGeometry()

    def _chip(self, i: int, item: Attached) -> QWidget:
        chip = QWidget()
        h = QHBoxLayout(chip)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        name = QToolButton()
        name.setText(shorten(item.name).replace("&", "&&"))
        name.setToolTip(plain_tip(f"{item.name}（{size_text(len(item.data))}）"))
        name.clicked.connect(lambda _on=False, a=item: show_file(self, a.name, a.type, a.data))
        off = QToolButton()
        off.setText("×")
        off.setToolTip(tr("このファイルを添付から除外"))
        off.clicked.connect(lambda _on=False, a=item: self.remove(a))
        h.addWidget(name)
        h.addWidget(off)
        return chip

    def set_most(self, most: int) -> None:
        if most and most != self.most:
            self.most = int(most)
            self._draw()

    def pick(self) -> None:
        paths, _kind = QFileDialog.getOpenFileNames(self, tr("添付するファイル"))
        self.add_paths(paths)

    def add_paths(self, paths) -> None:
        for path in paths:
            try:
                size = os.path.getsize(path)
                if size > self.most:
                    self.refused.emit(tr("{n} は {s}。1 つ {m} まで").format(n=os.path.basename(path), s=size_text(size), m=size_text(self.most)))
                    continue
                with open(path, "rb") as f:
                    data = f.read()
            except OSError as error:
                self.refused.emit(tr("{n} の読み込みに失敗: {e}").format(n=os.path.basename(path), e=errors.describe(error)[0]))
                continue
            self.add(Attached(os.path.basename(path), mimetypes.guess_type(path)[0] or "application/octet-stream", data))

    def add(self, item: Attached) -> bool:
        if len(item.data) > self.most:
            self.refused.emit(tr("{n} は {s}。1 つ {m} まで").format(n=item.name, s=size_text(len(item.data)), m=size_text(self.most)))
            return False
        if not item.data:
            self.refused.emit(tr("{n} の内容が空").format(n=item.name))
            return False
        why = self.over(item)
        if why:
            self.refused.emit(why)
            return False
        self.items.append(item)
        self._draw()
        self.changed.emit()
        return True

    def take(self, source: QMimeData) -> None:
        """What was pasted or dropped in the text's box: files, or a picture."""
        paths = _paths(source)
        if paths:
            self.add_paths(paths)
            return
        image = source.imageData()
        if isinstance(image, QPixmap):
            image = image.toImage()
        if isinstance(image, QImage) and not image.isNull():
            self._pasted += 1
            self.add(Attached(tr("貼り付けた画像_{n}.png").format(n=self._pasted), "image/png", image_bytes(image)))

    def remove(self, item: Attached) -> None:
        self.items = [i for i in self.items if i is not item]
        self._draw()
        self.changed.emit()

    def clear(self) -> None:
        self._pasted = 0
        if self.items:
            self.items = []
            self._draw()
            self.changed.emit()


def shorten(name: str, chars: int = 24) -> str:
    """A long file name with its middle left out (its end says what it is)."""
    return name if len(name) <= chars else f"{name[:chars - 11]}…{name[-10:]}"


def is_picture(kind: str, name: str = "") -> bool:
    return kind.startswith("image/") or os.path.splitext(name)[1].lower() in (".png", ".jpg", ".jpeg", ".gif", ".bmp")


def show_file(parent: QWidget, name: str, kind: str, data: bytes, level: str = "") -> Optional[QDialog]:
    """A picture shown in a window of its own (saved from there); any other file: where to save it is asked. `level`: its ticket's 機密区分."""
    picture = QPixmap()
    if not is_picture(kind, name) or not picture.loadFromData(data):
        save_as(parent, name, data, level)
        return None
    dialog = PictureDialog(name, picture, data, parent.window(), level)
    dialog.open()
    return dialog


def save_as(parent: QWidget, name: str, data: bytes, level: str = "") -> str:
    """The file saved where the person chooses ("" given up), marked with its ticket's 機密区分; why it could not is told in a box."""
    named = os.path.basename(name)
    if classification.current().of_mark(named) is None:
        named = classification.file_name(named, classification.of_items("ticket-file", [level]))
    path, _kind = QFileDialog.getSaveFileName(parent, tr("ファイルを保存"), os.path.join(os.path.expanduser("~"), named))
    if not path:
        return ""
    try:
        write_file(path, data, level)
    except OSError as error:
        from qgis.PyQt.QtWidgets import QMessageBox

        QMessageBox.warning(parent, tr("ファイルを保存"), plain_tip(tr("保存に失敗: {e}").format(e=errors.describe(error)[0])))
        return ""
    return path


class PictureDialog(QDialog):
    """A picture as large as the screen lets it (never enlarged), scrolled to its other parts at 原寸."""

    def __init__(self, name: str, picture: QPixmap, data: bytes, parent: Optional[QWidget] = None, level: str = ""):
        super().__init__(parent)
        fit_text(self)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(name)
        self.name, self.picture, self.data = name, picture, data
        v = QVBoxLayout(self)
        self.view = QLabel()
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.view)
        self.scroll.setWidgetResizable(True)
        v.addWidget(self.scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr("閉じる"))
        buttons.rejected.connect(self.reject)
        self.whole = buttons.addButton(tr("原寸"), QDialogButtonBox.ButtonRole.ActionRole)
        self.whole.setCheckable(True)
        self.whole.toggled.connect(lambda _on: self._draw())
        save = buttons.addButton(tr("保存…"), QDialogButtonBox.ButtonRole.ActionRole)
        save.clicked.connect(lambda _on=False: save_as(self, self.name, self.data, level))
        v.addWidget(buttons)
        screen = QGuiApplication.primaryScreen()
        room = screen.availableGeometry().size() if screen is not None else picture.size()
        self.resize(min(picture.width() + 40, int(room.width() * 0.8)), min(picture.height() + 90, int(room.height() * 0.85)))
        self._draw()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        if not self.whole.isChecked():
            self._draw()

    def _draw(self) -> None:
        room = self.scroll.viewport().size()
        smaller = self.picture.width() > room.width() or self.picture.height() > room.height()
        self.view.setPixmap(self.picture if self.whole.isChecked() or not smaller else self.picture.scaled(
            room, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


class TextDialog(QDialog):
    """「内容を表示」 of what is written with a report (versions, the last operations, the error's traceback)."""

    def __init__(self, title: str, text: str, parent: Optional[QWidget] = None, sent: bool = False):
        super().__init__(parent)
        fit_text(self)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.resize(640, 420)
        v = QVBoxLayout(self)
        if not sent:
            v.addWidget(plain_label(QLabel(tr("この内容をそのまま添付"))))
        self.text = QPlainTextEdit(text)
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        v.addWidget(self.text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr("閉じる"))
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
