"""
観測記録ドックの「自動位置補正」 (core/obs/lineup.py, qgis_io/lineup_io.py; tsudo 2026-12-05): the image moved
(位置ずらし, its AI results with it) under the things carried from the images before, by the offset the AI results'
arrangement, else the image before's texture, else the basemap says; only when the button is pressed. The records
carried stay where they stood; those put on this image by hand move with it if the person says. The result as a
label (補正基準: …), 「元に戻す」 in the message bar. A part of the dock (part.py).
"""
from __future__ import annotations

import math

from qgis.core import Qgis
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QApplication, QCheckBox, QMessageBox, QPushButton

from ...core.obs.api import class_relation, is_mine, lineup as core
from ...qgis_io import lineup_io
from ...qgis_io.ai_shift_io import rasters_of
from ..docks import push_message
from .part import Part

TITLE = "自動位置補正"


class LineupPart(Part):
    """観測記録ドックの「自動位置補正」."""

    #: The last 自動位置補正's message (its 「元に戻す」), one at a time.
    _lineup_widget = None

    def can_line_up(self, image, carried: int, here: int) -> bool:
        """Whether 「自動位置補正」 is offered: an image open as a file with things of the images before (to carry or carried)."""
        return bool(image is not None and (carried or here) and rasters_of(image.id))

    def auto_lineup(self) -> None:
        dock = self.dock
        book = dock.book
        image = book.current if book is not None else None
        if image is None:
            return
        rasters = rasters_of(image.id)
        if not rasters:
            dock.say(self.tr("補正なし: 画像が未表示"))
            return
        things, placed = book.lineup_things()
        if not things:
            dock.say(self.tr("補正なし: 前後の画像の対象物なし"))
            return
        spots = [core.Spot(o.lon, o.lat, o.kind, o.length) for o, _source in things]
        taxa = book.kept_taxonomy()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = lineup_io.ai_spots(image.id, taxa)
            grid = lineup_io.grid_for(spots, rasters)
            clues = []
            if grid is not None:
                before = rasters_of(lineup_io.previous_image(things, image.id))
                if before:
                    clues.append(("texture", lineup_io.texture_clue(rasters, before, grid)))
                basemap = lineup_io.basemap()
                if basemap is not None:
                    clues.append(("basemap", lineup_io.basemap_clue(rasters, basemap, grid)))
            lineup, why = core.decide(spots, found, lambda a, b: class_relation(a, b, taxa), clues)
        finally:
            QApplication.restoreOverrideCursor()
        if lineup is None:
            dock.say(why)
            return
        text = self.tr("自動位置補正: {t}").format(t=lineup.text())
        if lineup.distance < core.NO_OFFSET:
            dock.say(text)
            return
        at = (sum(s.lon for s in spots) / len(spots), sum(s.lat for s in spots) / len(spots))
        moved, failed = lineup_io.move_image(image.id, -lineup.east, -lineup.north, at)
        if failed:
            text += self.tr("・移動不可の画像 {n} 枚（{names}）").format(n=len(failed), names="、".join(failed))
        if not moved:
            dock.say(text)
            return
        dock.say(text)
        records = self._offer_placed(placed, -lineup.east, -lineup.north)
        self._lineup_message(text, moved, records)

    def _offer_placed(self, placed: list, east: float, north: float) -> dict:
        """
        Asks whether the records put on this image by hand (not carried) move
        with it (as クイック幾何補正 asks; one's own by default), and moves
        them: {record id: (lon, lat) before} of those moved.
        """
        dock = self.dock
        sending = dock.book.sending_ids() if dock.book is not None else set()
        placed = [o for o in placed if o.id not in sending]
        if not placed:
            return {}
        names = dock.view_part.my_names()
        own = [o for o in placed if is_mine(o.recorded_by, names)]
        box = QMessageBox(dock)
        box.setWindowTitle(self.tr(TITLE))
        box.setText(self.tr("この画像に手動で置いた記録 {n} 件（自分 {own} 件、他の人 {others} 件）。画像と一緒に移動しますか？").format(
            n=len(placed), own=len(own), others=len(placed) - len(own)))
        include = QCheckBox(self.tr("他の人の記録も移動"))
        include.setEnabled(len(placed) > len(own))
        box.setCheckBox(include)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return {}
        chosen = placed if include.isChecked() else own
        if not chosen:
            return {}
        moves = {o.id: moved_by(o.lon, o.lat, east, north) for o in chosen}
        dock.do(self.tr("記録を画像と一緒に移動"), lambda b: b.move_many(moves))
        return {o.id: (o.lon, o.lat) for o in chosen}

    def _lineup_message(self, text: str, moved: dict, records: dict) -> None:
        """The result in the message bar with 「元に戻す」 (the image's shift before, the records moved back)."""
        dock = self.dock
        bar = dock.iface.messageBar()
        if self._lineup_widget is not None and any(w is self._lineup_widget for w in bar.items()):
            bar.popWidget(self._lineup_widget)
        widget = bar.createMessage(self.tr(TITLE), text + (self.tr("・記録 {n} 件も移動").format(n=len(records)) if records else ""))
        button = QPushButton(self.tr("元に戻す"))
        book = dock.book

        def undo() -> None:
            n = lineup_io.put_back(moved)
            said = ""
            if records and book is not None and dock.book is book:
                dock.do(self.tr("記録を元の位置へ"), lambda b: b.move_many(records))
                said = self.tr("・記録 {k} 件").format(k=len(records))
            elif records:
                said = self.tr("。保存先の変更か設定の再読み込みがあったため、記録 {k} 件は移動後の位置のまま").format(k=len(records))
            dock.say(self.tr("自動位置補正を取り消し（画像 {n} 枚{r}）").format(n=n, r=said))
            bar.popWidget(widget)

        button.clicked.connect(undo)
        widget.layout().addWidget(button)
        push_message(bar, widget, Qgis.MessageLevel.Info, 0)
        self._lineup_widget = widget


def moved_by(lon: float, lat: float, east: float, north: float) -> tuple[float, float]:
    """A place moved `east`, `north` metres."""
    return lon + east / (core.METRES_PER_DEGREE * math.cos(math.radians(lat))), lat + north / core.METRES_PER_DEGREE
