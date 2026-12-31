"""
「実例としてナレッジに追加」 (docs/features/knowledge.md 「QGIS の画面」): a record's picture cut from its image as QGIS shows it now
(qgis_io/record_picture.py), put under 「実例」 of an article as a version of its own (KnowledgeDesk.example).
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from qgis.core import QgsProject, QgsRasterLayer
from qgis.PyQt.QtCore import QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QImage, QPixmap
from qgis.PyQt.QtWidgets import QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget

from . import theme
from ..core import time_display
from ..core.dashboard_text import new_id
from ..core.knowledge.api import of_record, place_of, sensor_of, span_of
from ..qgis_io.record_picture import RecordPicture
from ..qgis_io.tasks import run_task
from ..qgis_io.tickets_io import image_bytes
from .docks import plain_label
from .emphasis import STRONG, emphasize
from .fit import fit_text
from .knowledge_article import level_of, tr

#: The picture as shown (px a side), and how much one press of 「＋」「−」 changes what it shows (m a side, between these).
SHOWN, STEP, SPANS = 320, 1.4, (20, 6000)


class ExampleDialog(QDialog):
    #: The article and its new version's answer (KnowledgeDesk.example).
    added = pyqtSignal(str, object)

    def __init__(self, o: Any, context: Any, desk: Callable[[], Any], image: Callable[[], Any],
                 open_image: Callable[[Callable[[], Any]], Any], parent: Optional[QWidget] = None):
        """`image()`: the record's image as open (core/obs ObservedImage), None not open; `open_image(then)` opens it."""
        super().__init__(parent)
        self.o, self.context, self.desk, self.image, self.open_image = o, context, desk, image, open_image
        self.span: float = span_of(o.length)
        self.picture: Optional[QImage] = None
        self.sensor = self.place = ""
        #: (Made once: sent again after a lost answer, the picture is the same one.)
        self.figure = new_id("KF-")
        self._drawer = RecordPicture(self)
        self._sending = False
        self.setWindowTitle(tr("実例としてナレッジに追加"))
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self._make()
        fit_text(self)
        self._draw()
        self._ask()

    def _make(self) -> None:
        box = QVBoxLayout(self)
        self.shown = plain_label(QLabel())
        self.shown.setFixedSize(QSize(SHOWN, SHOWN))
        self.shown.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shown.setWordWrap(True)
        theme.tint(self.shown, "background: #1f2937; color: #e5e7eb;")
        box.addWidget(self.shown, 0, Qt.AlignmentFlag.AlignHCenter)
        line = QHBoxLayout()
        hint = QLabel(tr("記録の位置から切り抜き。補正は現在の表示のまま"))
        theme.tint(hint, "color: #64748b;")
        line.addWidget(hint, 1)
        self.wider, self.closer = QToolButton(), QToolButton()
        for button, text, tip, by in ((self.wider, "−", tr("縮小（範囲を広げる）"), STEP), (self.closer, "＋", tr("拡大（範囲を狭める）"), 1 / STEP)):
            button.setText(text)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.clicked.connect(lambda _on=False, by=by: self.zoom(by))
            line.addWidget(button)
        box.addLayout(line)
        self.open_button = QPushButton(tr("画像を表示"))
        self.open_button.setToolTip(tr("この記録の画像を QGIS に表示して切り抜く"))
        self.open_button.setAutoDefault(False)
        self.open_button.clicked.connect(lambda _on=False: self.open_image(self._draw))
        self.open_button.hide()
        box.addWidget(self.open_button)
        form = QFormLayout()
        self.article = QComboBox()
        self.article.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.article.setMinimumContentsLength(24)
        self.article.setEnabled(False)
        form.addRow(tr("記事"), self.article)
        self._leaf = self.o.kind.split(" > ")[-1]
        self.caption = QLineEdit(self._leaf)
        self.caption.setMaxLength(400)
        self.caption.setPlaceholderText(tr("写真の下に表示する文。見分けた箇所を入力"))
        form.addRow(tr("説明"), self.caption)
        self.about = plain_label(QLabel())
        self.about.setWordWrap(True)
        form.addRow(tr("画像"), self.about)
        self.level_name, self.level = QLabel(tr("機密区分")), plain_label(QLabel())
        form.addRow(self.level_name, self.level)
        box.addLayout(form)
        self.status = plain_label(QLabel(tr("記事の一覧を読み込み中…")))
        self.status.setWordWrap(True)
        theme.tint(self.status, "color: #b45309;")
        box.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        self.add_button = emphasize(QPushButton(tr("追加")), STRONG)
        self.add_button.setDefault(True)
        self.add_button.clicked.connect(lambda _on=False: self.add())
        row.addWidget(self.add_button)
        cancel = QPushButton(tr("取消"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        box.addLayout(row)
        self._render()

    def offer(self, articles: Sequence[dict], article: str = "", error: str = "") -> None:
        """The articles it can go into, the nearest first (`article`: chosen first when among them); `error`: they could not be read."""
        if self._sending:
            return
        chosen = self.article.currentData() or article
        self.article.clear()
        for a in articles:
            self.article.addItem(a["title"], a["id"])
        self.article.setCurrentIndex(max(self.article.findData(chosen), 0))
        self.article.setEnabled(bool(articles))
        self.status.setText(error or tr("この分類の記事なし。先に、統合データ分析の「ナレッジ」で記事を作成"))
        self.status.setVisible(not articles)
        self._render()

    # ---- the picture ---------------------------------------------------------------------------------

    def layers(self) -> list:
        """The record's image's layers open now."""
        image = self.image()
        project = QgsProject.instance()
        found = (project.mapLayer(i) for i in image.layer_ids) if image is not None else ()
        return [layer for layer in found if isinstance(layer, QgsRasterLayer)]

    def zoom(self, by: float) -> None:
        self.span = min(max(self.span * by, SPANS[0]), SPANS[1])
        self._draw()

    def _draw(self) -> None:
        layers = self.layers()
        self.open_button.setVisible(self.image() is None)
        if not layers:
            self.picture = None
            self.shown.setText(tr("この記録の画像は未表示") if self.image() is None else tr("ファイルのない画像のため、切り抜き不可"))
        else:
            if self.picture is None:
                self.shown.setText(tr("描画中…"))
            self._drawer.draw(layers, self.o.lon, self.o.lat, self.span, self._drawn)
        self._render()

    def _drawn(self, picture: Optional[QImage]) -> None:
        self.picture = picture
        if picture is None:
            self.shown.setText(tr("記録の位置に画像なし"))
        else:
            ratio = self.devicePixelRatioF()
            shown = QPixmap.fromImage(picture.scaledToWidth(round(SHOWN * ratio), Qt.TransformationMode.SmoothTransformation))
            shown.setDevicePixelRatio(ratio)
            self.shown.setPixmap(shown)
        self._render()

    # ---- what is known of it ---------------------------------------------------------------------------

    def _said(self) -> dict[str, Any]:
        """The record's picture as the article keeps it (of_record)."""
        image = self.image()
        return of_record(self.o, {"imageTime": image.time if image is not None else None, "satellite": image.satellite if image is not None else "",
                                  "level": image.level if image is not None else "", "sensorType": self.sensor, "place": self.place})

    def _ask(self) -> None:
        """光学・SAR… and the place (the server asked; without them the picture goes as well)."""
        client, config, o = self.context.esri(), self.context.config, self.o
        satellite = self._said()["satellite"]

        def done(found: tuple) -> None:
            untouched = self.caption.text() == self._leaf
            self.sensor, self.place = found
            if untouched and self.sensor:
                self.caption.setText(f"{self._leaf}・{self.sensor}")
            self._render()

        run_task(tr("実例の画像の情報の取得"), lambda _task: (sensor_of(client, config, satellite), place_of(client, config, o.lon, o.lat)),
                 self._if_open(done), hidden=True)

    def _render(self) -> None:
        said = self._said()
        parts = (time_display.text(said["imageTime"]), said["sensorType"] or said["satellite"], said["place"])
        self.about.setText("・".join(t for t in parts if t) or "―")
        level_of(self.level, said["level"], "TBL_KNOWLEDGE_FIGURE")
        self.level_name.setVisible(not self.level.isHidden())
        for button in (self.wider, self.closer):
            button.setEnabled(self.picture is not None and not self._sending)
        self.add_button.setEnabled(self.picture is not None and self.article.count() > 0 and not self._sending)
        self.add_button.setText(tr("追加中…") if self._sending else tr("追加"))

    # ---- added ------------------------------------------------------------------------------------------

    def add(self) -> None:
        if self.picture is None or self._sending or not self.article.count():
            return
        article, desk, picture = self.article.currentData(), self.desk(), self.picture
        body = {**self._said(), "article": article, "id": self.figure, "caption": self.caption.text().strip()}
        self._sending = True
        self.status.hide()
        self._render()

        def done(answer: dict) -> None:
            self.added.emit(article, answer)
            self.accept()

        def failed(message: str) -> None:
            self._sending = False
            self.status.setText(message)
            self.status.show()
            self._render()

        run_task(tr("実例をナレッジに追加"), lambda _task: desk.example({**body, "bytes": image_bytes(picture)}), self._if_open(done, always=True),
                 self._if_open(failed))

    def _if_open(self, then: Callable[[Any], None], always: bool = False) -> Callable[[Any], None]:
        """An answer for the window, dropped when it was closed meanwhile (`always`: still told, as the article has changed)."""
        def told(value: Any) -> None:
            try:
                if always or self.isVisible():
                    then(value)
            except RuntimeError:  # (deleted)
                pass

        return told

    def done(self, code: int) -> None:
        self._drawer.stop()
        super().done(code)


__all__ = ["ExampleDialog"]
