"""
観測記録ドックの記録のしかた (ui/obs_dock, docs/architecture.md 段階7): recording on or off, the points a record takes,
many at once, the 不可範囲. A part of the dock (part.py).
"""
from __future__ import annotations

from qgis.PyQt.QtWidgets import QMenu, QToolButton, QVBoxLayout
from ...qgis_io import map_tools
from ...qgis_io.prefs import observations as obs_prefs
from ..docks import plain_tip
from .common import HINT, HINT_POINTS, HINT_UNSEEN, NO_IMAGE, POINT_CHOICES, button
from ..elided_combo import ShortCombo
from ..emphasis import emphasize
from ..flow_layout import FlowLayout
from ..list_views import MenuToolButton
from .part import Part


class ModesPart(Part):
    """観測記録ドックの記録のしかた."""

    # ---- building

    def build_record_row(self, b: QVBoxLayout) -> None:
        """Recording: one row (it wraps in a narrow dock), 連続・並べる under 「連続記録 ▾」."""
        tr = self.tr
        self.record_button = emphasize(button(tr("クリック記録"), tr("クリック地点にこの画像の観測を記録（R）"), self._record_pressed,
                                              checkable=True))
        # 「1 点」 in the box, what each takes in its list (as narrow as that: the recording row stays one line).
        self.points_select = ShortCombo()
        for n, label in POINT_CHOICES:
            self.points_select.addItem(tr(label), n)
        self.points_select.setToolTip(tr("記録のクリック数（L で切り替え）\n"
                                         "1 点: 位置\n"
                                         "2 点: 後端 → 前端（船首・機首）で中心・長さ・向き\n"
                                         "3 点: さらに片側の側面（舷側）で幅。左右は同じ幅\n"
                                         "4 点: さらに両側の側面で幅"))
        self.points_select.setCurrentIndex(max(0, self.dock.map_input_part.points - 1))
        self.points_select.currentIndexChanged.connect(lambda _i: self.set_points(self.points_select.currentData()))
        # 不可範囲 (tsudo 2026-11-19): a part of the image under cloud, haze…; the things there are 「不可」, not 消失.
        # (確認範囲 went on 2026-12-05: an image whose 担当 is 完了 was looked over as a whole.)
        self.unseen_area_button = button(tr("不可範囲"), tr("雲などで判読不可の範囲を記録（K）\n地図のクリックで頂点、ダブルクリック・右クリック・最初の頂点で閉じる\n"
                                                                 "中の前後の画像の対象物は「不可」として記録。消失にはしない"),
                                         self.set_area_mode, checkable=True)
        # Many alike things (ui/obs_many.py): put down as the 見本, under 「連続記録 ▾」 (its menu takes the mode off, as Esc does).
        self.many_button = MenuToolButton()
        self.many_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.many_menu = QMenu(self.many_button)
        self.many_menu.setToolTipsVisible(True)
        self.many_button.setMenu(self.many_menu)
        self.stamp_button = self.many_menu.addAction(tr("連続: 見本と同じものを続けて記録（S）"))
        self.stamp_button.setToolTip(tr("見本と同じものを続けて記録（S）\n"
                                        "ダブルクリック: 見本と同じ向きで記録\n"
                                        "押してドラッグ: ドラッグした方向に向けて記録\n"
                                        "Backspace: 1 つ取り消し"))
        self.row_button = self.many_menu.addAction(tr("並べる: 列・格子に並べて記録（G）"))
        self.row_button.setToolTip(tr("見本と同じものを列・格子に並べて記録（G）\n"
                                      "列の両端（格子はさらに最後の列の先頭）をクリックし、数を合わせて Enter"))
        for action, mode in ((self.stamp_button, "stamp"), (self.row_button, "row")):
            action.setCheckable(True)
            action.toggled.connect(lambda on, m=mode: self.set_many_mode(m if on else ""))
        self._render_many_button()
        row = FlowLayout()
        row.setContentsMargins(0, 0, 0, 0)
        for w in (self.record_button, self.points_select, self.unseen_area_button, self.many_button):
            row.addWidget(w)
        b.addLayout(row)

    def use_tool(self, on: bool) -> None:
        dock = self.dock
        if on:
            map_tools.take(dock.canvas, dock.tool)
        else:
            map_tools.give_back(dock.canvas, dock.tool)

    def tool_gone(self) -> None:
        dock = self.dock
        # Another map tool chosen (the pan…): recording stops; a form with something typed stays, to be saved
        # with Enter or let go with Esc (操作性点検の再検証 R4, tsudo 2026-11-23: it closed without a word).
        if dock.map_input_part.area_mode:
            self.set_area_mode(False)
        if dock.active:
            self.set_active(False, keep_form=dock.images_part.typed())

    def _record_pressed(self, on: bool) -> None:
        """
        「クリック記録」 pressed (R): turned off with something typed in the form, 保存・破棄・入力に戻る is
        asked first (再検証 R4); 入力に戻る: recording goes on, the form as it was.
        """
        if not on and self.dock.active and not self.dock.images_part.let_form_go(self.tr("クリック記録を停止する")):
            self.record_button.blockSignals(True)
            self.record_button.setChecked(True)
            self.record_button.blockSignals(False)
            return
        self.set_active(on)

    def set_active(self, on: bool, quiet: bool = False, claimed: bool = False, keep_form: bool = False) -> None:
        """
        Turns 「クリック記録」 on or off. With `assignments`, turning it on takes
        the image: in 協業 (the default) behind the recording, which starts at
        once (others holding it do not matter, and a table that cannot be
        reached only warns; tsudo 2026-11-28, a slow server); with `mode:
        "exclusive"` first (in a task; recording starts once it is one's own),
        refused when someone else holds it or the table cannot be reached.
        `claimed`: the taking was tried already (no second try). `keep_form`:
        turned off, the form stays open (another map tool chosen).
        """
        dock = self.dock
        if on and dock.look_only_part.refused():
            on = False
        if on and (dock.book is None or dock.book.current is None):
            dock.say(NO_IMAGE)
            on = False
        if on and not claimed and not dock.active and dock.assignment_bar.needs_claim(dock.book.current):
            # One's own 担当 (ui/obs_dock/ownership.py): 協業 taken behind the recording, which starts now (nothing waits
            # for a slow server); 排他 taken first; one's 担当 on another image closed first (tsudo 2026-12-05).
            image = dock.book.current
            if not dock.ownership_part.owns(image, lambda: self._record_on(image, quiet), take=lambda i, _again: self._claim_then_record(i, quiet)):
                on = False
        if self.record_button.isChecked() != on:
            self.record_button.blockSignals(True)
            self.record_button.setChecked(on)
            self.record_button.blockSignals(False)
        if on == dock.active:
            return
        dock.active = on
        self.record_button.setText(self.tr("クリック記録中") if on else self.tr("クリック記録"))
        self.use_tool(on or dock.map_input_part.area_mode)
        if not on:
            self.clear_points()
            if not keep_form:
                dock.form_part.close_form()
            if dock.many.mode:
                self.set_many_mode("")
        elif not quiet:
            dock.say(HINT_POINTS.get(dock.map_input_part.points, HINT))
        dock.overlay_part.draw()

    def claim_behind(self, image) -> None:
        """
        協業: takes the image (分担) while 「クリック記録」 goes on (tsudo
        2026-11-28: a slow server made the recording wait for it, though
        nobody is kept out); a failure only warns, as before.
        """
        dock = self.dock
        def done(_x) -> None:
            current = dock.book.current if dock.book is not None else None
            if current is not None and current.id == image.id:
                dock.say(self.tr("{name} の担当を開始").format(name=image.name or image.id))

        def failed(message: str) -> None:
            text = self.tr("分担の記録に失敗（クリック記録は続行）: {m}").format(m=message)
            dock.say(text)
            dock.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(text))

        dock.assignment_bar.claim_behind(image, done, failed)

    def _record_on(self, image, quiet: bool) -> None:
        """「クリック記録」 asked again once one's 担当 elsewhere are closed (still the image shown, the dock still open)."""
        dock = self.dock
        current = dock.book.current if dock.book is not None else None
        if current is not None and current.id == image.id and dock.isVisible():
            self.set_active(True, quiet=quiet)

    def _claim_then_record(self, image, quiet: bool) -> None:
        """Takes the image (分担), then starts 「クリック記録」 on it; refused: an error, and no recording."""
        dock = self.dock
        bar = dock.assignment_bar
        if bar.claiming is not None:
            dock.say(self.tr("{name} の担当を取得中…").format(name=bar.claiming.name or bar.claiming.id))
            return
        self.record_button.setEnabled(False)
        self.record_button.setText(self.tr("担当を取得中…"))
        dock.say(self.tr("{name} の担当を取得中…").format(name=image.name or image.id))

        def end() -> None:
            self.record_button.setEnabled(True)
            self.record_button.setText(self.tr("クリック記録中") if dock.active else self.tr("クリック記録"))

        def done(_x) -> None:
            end()
            # Still the image shown, and the dock still open: recording starts.
            current = dock.book.current if dock.book is not None else None
            if current is not None and current.id == image.id and dock.isVisible():
                self.set_active(True, quiet=True)
                if not quiet:
                    dock.say(self.tr("{name} の担当を開始。").format(name=image.name or image.id) + HINT_POINTS.get(dock.map_input_part.points, HINT))

        def failed(message: str) -> None:
            end()
            current = dock.book.current if dock.book is not None else None
            if bar.shared and current is not None and current.id == image.id and dock.isVisible():
                # 協業: nobody is kept out, so the work goes on; only the 分担 row is missing.
                self.set_active(True, quiet=True, claimed=True)
                text = self.tr("分担の記録に失敗（クリック記録は続行）: {m}").format(m=message)
                dock.say(text)
                dock.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(text))
                return
            text = self.tr("クリック記録の開始に失敗: {m}").format(m=message)
            dock.say(text)
            dock.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(text))

        bar.claim(image, done, failed)

    def set_points(self, n: int) -> None:
        """
        How many clicks a record takes: 1 a point; 2 the rear then the front
        (centre, length, heading); 3 a side too (as wide on the other side);
        4 both sides (the centre halfway between them).
        """
        dock = self.dock
        map_input_part = dock.map_input_part
        n = n if n in (1, 2, 3, 4) else 1
        if self.points_select.currentData() != n:
            self.points_select.blockSignals(True)
            self.points_select.setCurrentIndex(n - 1)
            self.points_select.blockSignals(False)
        map_input_part.points = n
        measuring = map_input_part.measuring
        self.clear_points()
        obs_prefs.set_point_count(n)
        if dock.many.mode:
            # Measuring is by the form: 連続・並べる end.
            self.set_many_mode("")
        if n > 1 and not dock.active:
            self.set_active(True, quiet=True)
        if measuring and n > 1:
            # 「地図で測る」 under way (L): measured again by as many points.
            map_input_part.measure_form(n)
            return
        dock.say(HINT_POINTS.get(n, HINT))
        dock.overlay_part.draw()

    def use_points(self, n: int) -> None:
        """The clicks a record takes, chosen elsewhere (「担当と個人設定」): only the choice, recording stays as it is."""
        dock = self.dock
        n = n if n in (1, 2, 3, 4) else 1
        self.points_select.blockSignals(True)
        self.points_select.setCurrentIndex(n - 1)
        self.points_select.blockSignals(False)
        if n != dock.map_input_part.points:
            dock.map_input_part.points = n
            self.clear_points()
            dock.overlay_part.draw()
        obs_prefs.set_point_count(n)

    def _render_many_button(self) -> None:
        """
        「連続記録 ▾」 (tsudo 2026-12-01): 「連続」 and 「並べる」 in its menu; while one is on, it says which and is
        pressed (taken off in its menu, or Esc, it ends).
        """
        on = "stamp" if self.stamp_button.isChecked() else "row" if self.row_button.isChecked() else ""
        button = self.many_button
        button.setText({"stamp": self.tr("連続中"), "row": self.tr("並べる中")}.get(on, self.tr("連続記録")))
        button.setToolTip(self.tr("同じものが並ぶとき、見本と同じものを続けて記録（連続 S）・列や格子に並べて記録（並べる G）")
                          if not on else self.tr("「{m}」で記録中。メニューで解除するか Esc で終了").format(m=self.tr("連続") if on == "stamp" else self.tr("並べる")))
        button.setCheckable(bool(on))
        button.setChecked(bool(on))

    def set_many_mode(self, mode: str) -> None:
        """
        「連続」 ('stamp'), 「並べる」 ('row') or neither (''): many alike things
        put down as the 見本 (ui/obs_many.py); either starts 「クリック記録」.
        """
        dock = self.dock
        form_part = dock.form_part
        mode = mode if mode in ("stamp", "row") and not dock.look_only_part.refused() else ""
        if mode and (dock.book is None or dock.book.current is None):
            dock.say(NO_IMAGE)
            mode = ""
        pending = form_part.pending
        stays = bool(mode) and mode != dock.many.mode and pending is not None and pending[2] is None and pending[3] is None \
            and not dock.images_part.let_form_go(self.tr("「{m}」に切り替える").format(m=self.tr("連続") if mode == "stamp" else self.tr("並べる")))
        if stays:
            # A new record with something typed (再検証 R7): asked first; 入力に戻る: the mode stays as it was.
            mode = dock.many.mode
        for action, m in ((self.stamp_button, "stamp"), (self.row_button, "row")):
            if action.isChecked() != (mode == m):
                action.blockSignals(True)
                action.setChecked(mode == m)
                action.blockSignals(False)
        self._render_many_button()
        if stays:
            return
        if mode:
            if dock.map_input_part.area_mode:
                self.set_area_mode(False)
            self.clear_points()
            dock.map_input_part.cursor = None
            # A new record being made is let go, so what the clicks do now is plain (tsudo 2026-11-11); a record
            # (or a thing carried over) open in the form stays, for 「開いている記録を見本に」.
            if form_part.pending is not None and form_part.pending[2] is None and form_part.pending[3] is None:
                form_part.close_form()
        dock.many.set_mode(mode)
        if mode and not dock.active:
            self.set_active(True, quiet=True)
            if dock.active:
                dock.many.set_mode(mode)
        if mode:
            dock.reveal(dock.many)
        dock.overlay_part.draw()

    def set_two_point(self, on: bool) -> None:
        """「2 点」 on (rear then front) or off (a point), as before the 3 and 4 points."""
        self.set_points(2 if on else 1)

    @property
    def two_point(self) -> bool:
        return self.dock.map_input_part.points > 1

    def clear_points(self) -> None:
        """The points clicked let go, and 「地図で測る」 ended."""
        map_input_part = self.dock.map_input_part
        map_input_part.rear = None
        map_input_part.placed = []
        map_input_part.measuring = 0

    def set_area_mode(self, on: bool) -> None:
        """Turns 「不可範囲」 on (a polygon drawn on the map, the view or the image, then why: 雲・霞…) or off."""
        dock = self.dock
        map_input_part = dock.map_input_part
        if on and dock.look_only_part.refused():
            on = False
        if on and (dock.book is None or dock.book.current is None):
            dock.say(NO_IMAGE)
            on = False
        if on and not dock.book.keeps_unseen_areas():
            dock.say(self.tr("この保存先では不可範囲は記録不可（管理者に連絡: UNSEEN_REASON）［E704］"))
            on = False
        if on and not map_input_part.area_mode and not dock.images_part.let_form_go(self.tr("不可範囲の記録に切り替える")):
            # Something typed in the form (再検証 R5): asked first; 入力に戻る: no area, the form as it was.
            on = False
        if self.unseen_area_button.isChecked() != on:
            self.unseen_area_button.blockSignals(True)
            self.unseen_area_button.setChecked(on)
            self.unseen_area_button.blockSignals(False)
        map_input_part.area_mode = on
        map_input_part.area_ring = None
        map_input_part.area_points = []
        map_input_part.area_form.setVisible(on)
        self.use_tool(on or dock.active)
        if on:
            if dock.many.mode:
                self.set_many_mode("")
            dock.form_part.close_form()
            self.clear_points()
            map_input_part.area_note.clear()
            map_input_part.area_reason.clear()
            map_input_part.area_reason.addItems(dock.book.vocabulary.unseen_reasons)
            map_input_part.area_reason.setCurrentIndex(0)
            map_input_part.area_image_button.setEnabled(bool(dock.book.current.box))
            dock.say(self.area_hint())
        map_input_part.render_area_range()
        dock.overlay_part.draw()

    def area_hint(self) -> str:
        return HINT_UNSEEN

    def escape(self) -> None:
        dock = self.dock
        map_input_part, overlay_part = dock.map_input_part, dock.overlay_part
        if map_input_part.dragging is not None or map_input_part.rotating is not None:
            # A record (or a thing carried over) being dragged or turned (Esc on the map): left as it was.
            dock.say(self.tr("ドラッグを取り消し") if map_input_part.dragging is not None else self.tr("回転を取り消し"))
            map_input_part.dragging = map_input_part.rotating = None
            overlay_part.draw()
        elif map_input_part.area_mode:
            # The polygon being drawn (all its corners) goes first; then the mode.
            if map_input_part.area_points and map_input_part.area_ring is None:
                map_input_part.area_points = []
                map_input_part.render_area_range()
                dock.say(self.area_hint())
                overlay_part.draw()
            else:
                self.set_area_mode(False)
        elif map_input_part.rear is not None:
            if map_input_part.placed:
                map_input_part.placed.pop()
                dock.say(self.tr("側面を取り消し") if map_input_part.placed else self.tr("前端を取り消し"))
            else:
                # (「地図で測る」 goes on: the rear clicked again, or Esc closes the form.)
                map_input_part.rear = None
                dock.say(self.tr("後端を取り消し"))
            overlay_part.draw()
        elif dock.form_part.form.isVisible():
            dock.form_part.close_form()
        elif dock.many.escape():
            pass
        elif dock.images_part.list_form.isVisible():
            dock.images_part.list_button.setChecked(False)
