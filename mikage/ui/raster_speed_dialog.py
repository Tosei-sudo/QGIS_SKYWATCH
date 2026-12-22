"""
「地図の描画の速さ」 (設定ダイアログの「地図の描画」の「詳しく…」, and the
message bar's after QGIS's options were changed): what MIKAGE sets for
drawing images faster (qgis_io/raster_speed.py), turning it off and on,
MIKAGE の速い描画 (qgis_io/fast_draw.py) on and off, 縮小・拡大をなめらかに
(qgis_io/smooth_read.py) on and off, 拡大時の補間 (最近傍／Lagrange 4 点／
6 点, qgis_io/lagrange.py), 縮小時のピラミッド (qgis_io/coarser_level.py, on
and off with the speed settings), 周囲の先描き (qgis_io/surround.py) on and
off, and what only a person can do (core/raster_speed.MANUAL).
"""
from __future__ import annotations

import html
from typing import Callable, Iterable, Optional

from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)

from ..core.raster_speed import MANUAL, RasterSpeedOptions
from ..qgis_io import coarser_level, fast_draw, image_draw, lagrange, raster_speed, smooth_read, surround
from .fit import VerticalScroll, fit_text
from .wheel_guard import guard_wheel


def tr(text: str) -> str:
    return QCoreApplication.translate("SatelliteObservation", text)


def manual_html() -> str:
    """MANUAL as the dialog shows it: each title in bold, its text below."""
    return "".join(f"<p><b>{html.escape(title)}</b><br>{html.escape(text)}</p>" for title, text in MANUAL)


class RasterSpeedDialog(QDialog):
    def __init__(self, options: Callable[[], RasterSpeedOptions], canvases: Callable[[], Iterable] = lambda: (),
                 parent=None, fast: Optional[fast_draw.FastDraw] = None,
                 follow: Optional[Callable[[RasterSpeedOptions], bool]] = None,
                 around: Optional[surround.SurroundDraw] = None):
        """
        `options`: the settings file's `rasterSpeed` now; `canvases`: QGIS's map canvases (changed right away);
        `fast`: the plugin's 速い描画 (its switch is shown with it); `follow`: what draws by the speed settings in use
        (縮小時のピラミッド, 置き直し) made to follow them, whether it changed (features/rendering.follow_speed);
        `around`: the plugin's 周囲の先描き (its switch is shown with it).
        """
        super().__init__(parent)
        fit_text(self)
        self._options = options
        self._canvases = canvases
        self._fast = fast
        self._follow = follow
        self._around = around
        self.setWindowTitle(tr("地図の描画速度"))
        self.resize(960, 780)
        # The rows scroll above 閉じる: together they are taller than a 1080 px screen, and were drawn over one another there.
        outer = QVBoxLayout(self)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 6, 0)
        scroll = VerticalScroll()
        scroll.setFrameShape(VerticalScroll.Shape.NoFrame)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        intro = QLabel(tr(
            "大きな画像を速く描くための設定を使用。GDAL の 2 つはこの QGIS の中だけで、プラグインを止めると元に戻る。"
            "QGIS のオプションは、既定より遅い値のものだけをこのプロファイルで 1 回だけ変更（設定 > オプション > レンダリング でも変更可能）"))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.use = QCheckBox(tr("高速描画の設定を使用"))
        self.use.setToolTip(tr("外すと、GDAL の 2 つと MIKAGE が変えた QGIS のオプションを元に戻し、縮小・拡大・回転した画像と大きな画像は"
                               "これまでの描き方に、座標系の違う画像は QGIS の再投影に戻す。周囲の先描きもしない。次の起動からも使わない"))
        layout.addWidget(self.use)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("項目"), tr("今の値"), tr("状態")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionsMovable(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.sectionResized.connect(self._fit_table)  # (its texts wrap by the width)
        layout.addWidget(self.table)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.fast = QCheckBox(tr("画像の色付けを MIKAGE で高速描画"))
        self.fast.setToolTip(tr(
            "QGIS の「マルチバンドカラー」「単バンドグレー」で描く 8・16 ビットの画像を、その設定のまま MIKAGE が同じ色で描く。"
            "外すと QGIS の描画に戻す"))
        self.fast_note = QLabel()
        self.fast_note.setWordWrap(True)
        layout.addWidget(self.fast)
        layout.addWidget(self.fast_note)
        self.fast.setVisible(fast is not None)
        self.fast_note.setVisible(fast is not None)
        # 縮小・拡大をなめらかに (qgis_io/smooth_read.py): a map pixel is made of every image pixel it covers.
        self.smooth = QCheckBox(tr("縮小・拡大・回転した画像をなめらかに描画"))
        self.smooth.setToolTip(tr(
            "縮小して見るとき、画面の 1 画素を、そこに入る画像の画素すべてから計算する。地図を回して見るとき（「向き」）も、画素を混ぜて回す。"
            "外すと、画素を 1 つ選んで描く（これまでの描き方）"))
        self.smooth_note = QLabel(tr(
            "縮小したときの線の途切れ・ギザギザ・ざらつきがなくなる。等倍と、ピラミッドの段と同じ倍率（1/2・1/4…）は"
            "同じ見た目のまま速くなる。no data や画像の外の画素は混ぜない。上の「画像の色付けを MIKAGE で高速描画」で描く画像と、"
            "「画像補正」の画像が対象（クラス分けの色、疑似カラーなどはこれまでどおり）。地図を回したときになめらかになるのは、"
            "画像カタログ・新着画像などから開いた画像。標準でオン。このプロファイルだけの設定"))
        self.smooth_note.setWordWrap(True)
        layout.addWidget(self.smooth)
        layout.addWidget(self.smooth_note)
        # 周囲の先描き (qgis_io/surround.py): a drag uncovers no blank.
        self.surround = QCheckBox(tr("地図の周囲を先に描き、パン中も画像と背景地図を表示"))
        self.surround.setToolTip(tr(
            "地図を描き終えるたびに、周囲（縦横 3 画面分）を裏で少し粗く描いておく。外すと、パン中の範囲外は離すまで空白"))
        self.surround_note = QLabel(tr(
            "パン中とホイールでの縮小中は少し粗く見え、離すとこれまでどおり細かく描画。ピラミッドのない大きな画像、"
            "サーバーのレイヤー、ラベルは先に描かない。背景地図が画像のタイルのときは、読むタイルが約 2〜3 倍に増える。"
            "標準でオン。このプロファイルだけの設定"))
        self.surround_note.setWordWrap(True)
        layout.addWidget(self.surround)
        layout.addWidget(self.surround_note)
        self.surround.setVisible(around is not None)
        self.surround_note.setVisible(around is not None)
        # 拡大時の補間 (qgis_io/lagrange.py): how the image's pixels look zoomed in.
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("拡大時の補間")))
        self.zoom = QComboBox()
        for m in lagrange.METHODS:
            self.zoom.addItem(tr(lagrange.LABELS[m]), m)
        self.zoom.setToolTip(tr("画像を拡大して見るときの画素の描き方"))
        row.addWidget(self.zoom)
        row.addStretch(1)
        layout.addLayout(row)
        self.zoom_note = QLabel(self._zoom_text())
        self.zoom_note.setWordWrap(True)
        layout.addWidget(self.zoom_note)
        layout.addWidget(QLabel(tr("手動で見直す設定（プラグインから変更不可のもの）")))
        self.manual = QTextBrowser()
        self.manual.setOpenExternalLinks(False)
        self.manual.setHtml(manual_html())
        self.manual.setMinimumHeight(160)
        layout.addWidget(self.manual, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        guard_wheel(body)
        self.refresh()
        self.use.toggled.connect(self._toggled)
        self.fast.toggled.connect(self._fast_toggled)
        self.smooth.toggled.connect(self._smooth_toggled)
        self.surround.toggled.connect(self._surround_toggled)
        self.zoom.currentIndexChanged.connect(self._zoom_chosen)

    def refresh(self) -> None:
        options = self._options()
        self.use.blockSignals(True)
        self.use.setChecked(options.enabled and not raster_speed.personal_off())
        self.use.blockSignals(False)
        self.use.setEnabled(options.enabled)
        if not options.enabled:
            self.use.setToolTip(tr("組織の設定で停止中"))
        rows = raster_speed.rows(options)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, text in enumerate((row.what, row.now, row.state)):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(i, j, item)
        self._fit_table()
        self.fast.blockSignals(True)
        self.fast.setChecked(fast_draw.on())
        self.fast.blockSignals(False)
        self.fast_note.setText(self._fast_text())
        self.smooth.blockSignals(True)
        self.smooth.setChecked(smooth_read.on() or image_draw.turns())
        self.smooth.blockSignals(False)
        self.smooth.setEnabled(smooth_read.ON or image_draw.SMOOTH_TURN)  # (off with the speed settings, or in the settings file)
        self.surround.blockSignals(True)
        self.surround.setChecked(surround.on())
        self.surround.blockSignals(False)
        self.surround.setEnabled(surround.ON)  # (off with the speed settings, or in the settings file)
        self.zoom_note.setText(self._zoom_text())
        self.zoom.blockSignals(True)
        self.zoom.setCurrentIndex(max(0, self.zoom.findData(lagrange.method())))
        self.zoom.blockSignals(False)

    def _fit_table(self, *_args) -> None:
        """The table as tall as its rows (a handful): the room left goes to the list below."""
        self.table.resizeRowsToContents()
        height = self.table.horizontalHeader().height() + 2 * self.table.frameWidth()
        height += sum(self.table.rowHeight(r) for r in range(self.table.rowCount()))
        self.table.setFixedHeight(height + 2)

    @staticmethod
    def _zoom_text() -> str:
        return tr(
            "画像を {t} 倍以上に拡大したとき（画像の 1 画素が画面の {t} 画素以上）、画素の四角を Lagrange 補間でなめらかに描画。"
            "画素の中心は元の値のままで、位置はずれない。{t} 倍未満は上の「なめらかに描画」の描き方（外していれば最近傍）で、倍率は設定ファイルの rasterSpeed.zoomInFrom。"
            "4 点が標準、6 点は輪郭がよりくっきり（明暗の境に細い縁が少し出る）。"
            "最近傍は、どの倍率の拡大でも画素の四角のまま。このプロファイルだけの設定").format(t=f"{lagrange.THRESHOLD:g}")

    def _fast_text(self) -> str:
        text = tr(
            "QGIS の色付け（引き伸ばし・no data・不透明度）を MIKAGE が代わりに描画。"
            "色は QGIS と画素単位で同じで、大きな 16 ビット画像の 1 画面が約 0.12 秒から約 0.05 秒に短縮。"
            "QGIS のシンボロジの設定はそのまま使用でき、プロジェクトには QGIS の設定として保存（MIKAGE のない QGIS でも開ける）。"
            "標準でオン。外すとこのプロファイルだけ QGIS の描画に戻す")
        if self._fast is not None and fast_draw.on():
            text += "。" + tr("今 MIKAGE が描いている画像: {n} 件").format(n=self._fast.count())
        return text

    def _toggled(self, on: bool) -> None:
        canvases = list(self._canvases())
        if on:
            changed = raster_speed.turn_on(self._options(), canvases)
            self.status.setText(tr("使用を開始。QGIS のオプション {n} 件を変更").format(n=len(changed)) if changed
                                else tr("使用を開始（QGIS のオプションの変更は不要）"))
        else:
            back = raster_speed.turn_off(canvases)
            self.status.setText(tr("使用を停止。GDAL の設定と QGIS のオプション {n} 件を復元").format(n=len(back)))
        # 縮小時のピラミッド and 置き直し: on and off with the rest (drawn again at once).
        if self._follow is None:
            changed = coarser_level.set_limit(raster_speed.in_use(self._options()).coarser())
            if changed and self._fast is not None:
                self._fast.refresh()
        else:
            changed = self._follow(self._options())
        if changed:
            for canvas in canvases:
                try:
                    canvas.refreshAllLayers()
                except (AttributeError, RuntimeError):
                    pass
        self.refresh()

    def _fast_toggled(self, on: bool) -> None:
        fast_draw.set_on(on)
        if self._fast is None:
            return
        n = self._fast.refresh()
        if on:
            self.status.setText(tr("画像の色付けを MIKAGE で描画（今の画像 {n} 件と、これから開く画像）").format(n=n))
        else:
            self.status.setText(tr("画像の色付けを QGIS の描画に変更"))
        self.fast_note.setText(self._fast_text())

    def _smooth_toggled(self, on: bool) -> None:
        smooth_read.set_personal(on)
        if self._fast is not None:
            self._fast.refresh()  # (floating-point images: MIKAGE's colours with it, QGIS's without)
        for canvas in self._canvases():
            try:
                canvas.refreshAllLayers()
            except (AttributeError, RuntimeError):
                pass
        self.refresh()
        self.status.setText(tr("縮小・拡大・回転した画像をなめらかに描画") if on
                            else tr("縮小・拡大・回転した画像を、画素を選んで描画（これまでの描き方）"))

    def _surround_toggled(self, on: bool) -> None:
        surround.set_personal(on)
        if self._around is not None:
            self._around.refresh()
        self.refresh()
        self.status.setText(tr("パン中も周囲を表示") if on else tr("周囲は離してから描画"))

    def _zoom_chosen(self, _index: int = 0) -> None:
        chosen = self.zoom.currentData()
        if chosen not in lagrange.METHODS or chosen == lagrange.method():
            return
        lagrange.set_method(chosen)
        if self._fast is not None:
            self._fast.refresh()
        for canvas in self._canvases():
            try:
                canvas.refreshAllLayers()
            except (AttributeError, RuntimeError):
                pass
        self.status.setText(tr("拡大時の補間を「{m}」に変更").format(m=tr(lagrange.LABELS[chosen])))

    def set_zoom(self, chosen: str) -> str:
        """拡大時の補間 as chosen in the list (for scripts and tests); the status line after."""
        self.zoom.setCurrentIndex(self.zoom.findData(chosen))
        return self.status.text()

    def set_surround(self, on: bool) -> str:
        """The 周囲の先描き checkbox as clicked (for scripts and tests); the status line after."""
        self.surround.setChecked(on)
        return self.status.text()

    def set_smooth(self, on: bool) -> str:
        """The 縮小・拡大をなめらかに checkbox as clicked (for scripts and tests); the status line after."""
        self.smooth.setChecked(on)
        return self.status.text()

    def set_fast(self, on: bool) -> str:
        """The 速い描画 checkbox as clicked (for scripts and tests); the status line after."""
        self.fast.setChecked(on)
        return self.status.text()

    def set_use(self, on: bool) -> Optional[str]:
        """The checkbox as clicked (for scripts and tests); the status line after."""
        self.use.setChecked(on)
        return self.status.text()
