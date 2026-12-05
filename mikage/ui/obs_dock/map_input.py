"""
観測記録ドックの地図での操作 (ui/obs_dock, docs/architecture.md 段階7): the clicks, the hover and the drags on the map,
and the area being drawn. A part of ObservationDock (ui/observation_dock.py): its methods as they were,
on the dock's widgets and state.
"""
from __future__ import annotations

from typing import Any, Optional

from ...core.obs.api import box_ring, side_points, get_distance, heading_text, km_text, UNSEEN
from ..obs_overlay import Mark


class MapInputPart:
    """観測記録ドックの地図での操作."""

    def map_clicked(self, lon: float, lat: float, mark: Optional[Mark]) -> None:
        """A click on the map while recording (or making an area)."""
        if self.book is None:
            return
        if (self.area_mode or self.active) and self.dragging is None and not self.owns(self.book.current, lambda: None):
            # One's 担当 on another image not closed (tsudo 2026-12-05): asked before anything is clicked here.
            return
        if self.area_mode:
            if self.area_corner is None or self.area_ring is not None:
                self.area_corner = (lon, lat)
                self.area_ring = None
                self.say(self.tr("対角をクリック（Esc で取消）"))
            else:
                (x1, y1), (x2, y2) = self.area_corner, (lon, lat)
                self._set_area_ring(box_ring([min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]))
            self.draw()
            return
        if not self.active:
            return
        if self.measuring and (self.rear is not None or mark is None or not mark.key or self._form_mark(mark)):
            # 「地図で測る」 (tsudo 2026-12-02): the open form's thing measured; another mark before the rear opens that one.
            m = self._point_clicked(lon, lat, self.measuring)
            if m is not None:
                self._measured(m)
            return
        if self.many.mode and self.many.clicked(lon, lat, mark):
            return
        if self.rear is None and mark is not None and mark.key:
            # A record's mark (or a thing carried over): its form, its row chosen in the list too (操作性点検 4,
            # tsudo 2026-11-23); something typed in another form asked about first (再検証 R3), the same one kept.
            if mark.role == "obs":
                record = self.book.record(mark.key)
                if record is not None:
                    if self._form_holds(editing=record) or self._let_form_go(self.tr("「{n}」を開く").format(n=self._named(record))):
                        if not self._form_holds(editing=record):
                            self.open_form(record.lon, record.lat, editing=record)
                        self.show_row(f"o:{record.id}")
                    return None
            if mark.role == "ghost":
                c = next((x for x in self.book.carried() if x.source.id == mark.key), None)
                if c is not None:
                    if self._form_holds(source=c.source) or self._let_form_go(self.tr("「{n}」を開く").format(n=self._named(c.source))):
                        if not self._form_holds(source=c.source):
                            self.open_form(c.source.lon, c.source.lat, source=c.source)
                            if self.points > 1:
                                # 2–4 点 (tsudo 2026-12-02): measured from its rear on, or carried over as it was with Enter.
                                self.measure_form(self.points, carried=True)
                        self.show_row(f"c:{c.source.object_id}")
                    return None
        # Elsewhere: a new record there; something typed asked about first (再検証 R2).
        if self.rear is None and not self._let_form_go(self.tr("別の場所に記録する")):
            return None
        if self.points < 2:
            return self.open_form(lon, lat)
        if self.rear is None:
            self.close_form()
        m = self._point_clicked(lon, lat, self.points)
        if m is not None:
            self._clear_points()
            self.open_form(m.lon, m.lat, measured=(m.length, m.heading, m.width))

    def _point_clicked(self, lon: float, lat: float, points: int) -> Optional[Any]:
        """
        A point of a thing measured by `points` clicks: the rear, then the front
        (tsudo, 2026-11-02), then a side or both (tsudo, 2026-11-03). The
        measure once the last is clicked (the points are left to the caller).
        """
        if self.rear is None:
            self.rear = (lon, lat)
            self.cursor = None
            self.say(self.tr("前端をクリック（Esc で取消）"))
            self.draw()
            return None
        clicked = [*self.placed, (lon, lat)]
        if len(clicked) < points - 1:
            self.placed = clicked
            self.cursor = None
            if len(clicked) == 1:
                self.say(self.tr("側面（舷側）をクリック（Esc で取消）") if points == 3 else self.tr("片側の側面をクリック（Esc で取消）"))
            else:
                self.say(self.tr("反対側の側面をクリック（Esc で取消）"))
            self.draw()
            return None
        return side_points(clicked[0], self.rear, clicked[1:])

    def _form_mark(self, mark: Mark) -> bool:
        """Whether a mark is the open form's own: the record changed, or the thing carried over."""
        p = self.pending
        if p is None:
            return False
        own = p[2] if mark.role == "obs" else p[3] if mark.role == "ghost" else None
        return own is not None and mark.key == own.id

    def measure_form(self, points: Optional[int] = None, carried: bool = False) -> None:
        """
        「地図で測る」 (M, tsudo 2026-12-02): the thing in the open form (a
        thing carried over, a record changed, a new one) measured by clicks on
        the map, the form staying open: its length, width and heading put in
        it, the record moved to the centre measured. `points`: 2–4 (else the
        dock's, 3 when it is 1 点). `carried`: started by a click on a thing
        carried over (2–4 点), which Enter carries over unmeasured.
        """
        if self.book is None or self.pending is None or not self.form.isVisible():
            return
        points = points if points in (2, 3, 4) else self.points if self.points > 1 else 3
        if self.area_mode:
            return
        if self.many.mode:
            self.set_many_mode("")
        if not self.active:
            self.set_active(True, quiet=True)
            if not self.active:
                return
        self._clear_points()
        self.measuring = points
        steps = {2: self.tr("後端 → 前端"), 3: self.tr("後端 → 前端 → 側面"), 4: self.tr("後端 → 前端 → 両側面")}[points]
        if carried:
            self.say(self.tr("{s}をクリックで測って継続（測らずに継続は Enter、Esc で取消）").format(s=steps))
        else:
            self.say(self.tr("{s}をクリックで測る（Esc で取消）").format(s=steps))
        self.draw()

    def _measured(self, m) -> None:
        """The open form's thing measured: its length, heading (and width) in the form, the record at the centre measured."""
        self._clear_points()
        if self.pending is None:
            return
        _lon, _lat, editing, source = self.pending
        self.pending = (m.lon, m.lat, editing, source)
        self.form_measure = m
        self.length_input.setText(f"{m.length:.1f}")
        self.heading_input.setText(f"{m.heading:.1f}")
        if m.width is not None:
            self.width_input.setText(f"{m.width:.1f}")
        self.measure_note.hide()
        self._render_measure()
        self._render_candidates()
        self._render_form_tabs()
        size = f"{km_text(m.length)} × {km_text(m.width)}" if m.width else km_text(m.length)
        what = self.tr("更新") if editing is not None else self.tr("継続") if source is not None else self.tr("記録")
        self.say(self.tr("測った長さ・幅・向き（{s}・{h}）をフォームに入力。Enter で{w}").format(s=size, h=heading_text(m.heading), w=what))
        self.draw()

    def map_hovered(self, lon: float, lat: float) -> None:
        if self.rear is not None or (self.area_mode and self.area_corner is not None and self.area_ring is None) or (
                self.many.mode and self.active and not self.area_mode):
            self.cursor = (lon, lat)
            self.draw_live()

    def map_dragged(self, mark: Mark, lon: float, lat: float, done: bool) -> None:
        """A record's mark dragged: its place corrected when let go."""
        if self.book is None or not mark.key:
            return
        if not done:
            started = self.dragging is None or self.dragging[0] != mark.key
            self.dragging = (mark.key, lon, lat)
            # Once taken off the records' picture, it follows the pointer alone.
            self.draw() if started else self.draw_live()
            return
        key = mark.key
        moved = self.book.record(key)
        if moved is not None and not self.owns(self.image_named(moved.image_id), lambda: self.map_dragged(mark, lon, lat, True),
                                               records=[moved]):
            # Not one's 担当 yet (another one to close first, or being taken): left where it was meanwhile.
            self.dragging = None
            self.draw()
            return
        # Shown where it was let go until saved (a shared store saves in a task), then as the book has it.
        self.dragging = (key, lon, lat)

        def saved(_result=None) -> None:
            if self.dragging is not None and self.dragging[0] == key:
                self.dragging = None

        def failed(_message: str) -> None:
            saved()
            self.draw()

        self.do(self.tr("位置の修正"), lambda b: b.move(key, lon, lat), saved, watch=True, failed=failed)

    def _extent_changed(self) -> None:
        if self.overlay.isVisible():
            self.overlay.updatePosition()
            self.overlay.update()

    def _set_area_ring(self, ring: list) -> None:
        self.area_ring = ring
        self.area_corner = None
        self._render_area_range()
        (self.area_reason if self.area_unseen else self.area_kind).setFocus()

    def _area_view(self) -> None:
        self._set_area_ring(box_ring(self._view_box()))
        self.draw()

    def _area_image(self) -> None:
        image = self.book.current if self.book else None
        if image is not None and image.box:
            self._set_area_ring(box_ring(image.box))
            self.draw()

    def _render_area_range(self) -> None:
        ring = self.area_ring
        if not ring:
            self.area_range.setText(self.tr("範囲: 未指定（地図で 2 点クリック）"))
            return
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        w, e, s, n = min(lons), max(lons), min(lats), max(lats)
        mid = (s + n) / 2
        self.area_range.setText(self.tr("範囲: {w} × {h}").format(w=km_text(get_distance([w, mid], [e, mid])), h=km_text(get_distance([w, s], [w, n]))))

    def _submit_area(self) -> None:
        if not self.area_ring:
            self.say(self.tr("範囲を指定（地図で 2 点クリック、または「表示範囲」「画像の範囲」）"))
            return
        if not self.owns(self.book.current, self._submit_area):
            return
        ring, kind, note = self.area_ring, self.area_kind.text(), self.area_note.text()

        def after(area) -> None:
            if area is not None:
                message = self.status.text()
                self.set_area_mode(False)
                self.say(message)

        reason = (self.area_reason.currentText().strip() or UNSEEN) if self.area_unseen else ""
        what = self.tr("不可範囲の記録") if reason else self.tr("確認範囲の記録")
        if self.holds():
            # A shared store (a slow server, tsudo 2026-11-28): shown now as 送信中, saved behind; back in the form when not.
            area = self.book.hold_area(ring, "" if reason else kind, note, unseen=reason)
            if area is None:
                return
            if reason:
                # The things inside 不可 now too (送信中), not once the area is saved (tsudo 2026-12-05: 結果を待たず).
                said = self.status.text()
                self.hold(lambda b: b.hold_unseen(area=area))
                self.say(said)
            message = self.status.text()
            self.set_area_mode(False)
            self.say(message)
            back = (ring, kind, note, reason)
            book = self.book

            def not_sent(_message: str) -> None:
                # The task failed or never ran (send_area takes it off the list when it runs and fails): not left 送信中.
                book.drop_held_area(area.id)
                self._area_not_saved(back)

            self.do(what, lambda b: b.send_area(area), lambda saved: saved is None and self._area_not_saved(back),
                    failed=not_sent)
            return
        self.do(what, lambda b: b.add_area(ring, "" if reason else kind, note, unseen=reason), after)

    def _area_not_saved(self, back: tuple) -> None:
        """A checked area held and not saved: drawn again in its form as it was (unless something else is being recorded)."""
        ring, kind, note, reason = back
        message = self.status.text()
        self.iface.messageBar().pushWarning(self.tr("観測記録"), message)
        if self.book is None or self.area_mode or self.form.isVisible() or self.many.mode:
            self.render()
            return
        self.set_area_mode(True, unseen=bool(reason))
        if not self.area_mode:
            return
        self.area_kind.setText(kind)
        self.area_note.setText(note)
        if reason:
            at = self.area_reason.findText(reason)
            if at < 0:
                self.area_reason.addItem(reason)
                at = self.area_reason.count() - 1
            self.area_reason.setCurrentIndex(at)
        self._set_area_ring(ring)
        self.say(message)
        self.draw()
