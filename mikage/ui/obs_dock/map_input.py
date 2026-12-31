"""
観測記録ドックの地図での操作 (ui/obs_dock, docs/architecture.md 段階7): the clicks, the hover and the drags on the map
(a record moved, a chosen thing carried over dragged or turned: carried over so), and the area being drawn.
A part of the dock (part.py).
"""
from __future__ import annotations

import math
from typing import Any, Optional

from ...core.obs.api import bearing, box_ring, is_box, ring_km2, side_points, get_distance, heading_text, km_text, UNSEEN
from ...core.shapes import crosses_itself
from qgis.PyQt.QtWidgets import QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout
from ...qgis_io.geometry import crs_name
from ...qgis_io.prefs import observations as obs_prefs
from ..obs_overlay import Mark
from ..note_assist import NoteAssist
from ..text_assist_ui import NoteTidy
from .common import button
from .part import Part

#: How near (px) a click on the first corner of a polygon being drawn closes it.
CLOSE_REACH = 10.0
#: How near (px) a click on the last corner is that corner again (a pen's double tap: closes it).
SAME_REACH = 3.0


def area_size_text(m2: float) -> str:
    """`約 2.4 km²`, `約 72 km²`, `約 3,500 m²`."""
    km2 = m2 / 1e6
    if km2 >= 10:
        return f"約 {km2:,.0f} km²"
    if km2 >= 1:
        return f"約 {km2:.1f} km²"
    return f"約 {m2:,.0f} m²"


class MapInputPart(Part):
    """観測記録ドックの地図での操作."""

    def __init__(self, dock):
        super().__init__(dock)
        self.points = obs_prefs.point_count_setting()
        self.area_mode = False
        self.rear: Optional[tuple] = None
        #: The points clicked after the rear: the front, then the sides.
        self.placed: list[tuple] = []
        #: 「地図で測る」 (tsudo 2026-12-02): the clicks the open form's thing is being measured by (0: none).
        self.measuring = 0
        self.cursor: Optional[tuple] = None
        #: The corners of the 不可範囲 clicked so far, drawn as a polygon (tsudo 2026-12-15; the box by two corners went).
        self.area_points: list[tuple] = []
        #: The 不可範囲 made: its outline (closed), once drawn, or taken from the view or the image.
        self.area_ring: Optional[list] = None
        self.dragging: Optional[tuple] = None
        #: A record (or a thing carried over) turned with the right button (tsudo 2026-12-17): (its key, the heading now).
        self.rotating: Optional[tuple] = None

    # ---- building

    def build_area_form(self, b: QVBoxLayout) -> None:
        """A 不可範囲."""
        dock = self.dock
        tr = self.tr
        self.area_form = QGroupBox(tr("不可範囲（雲など）"))
        f = QFormLayout(self.area_form)
        self.area_range = QLabel()
        self.area_range.setWordWrap(True)
        f.addRow(self.area_range)
        actions = QHBoxLayout()
        actions.addWidget(button(tr("表示範囲"), tr("地図の表示範囲を範囲に"), self._area_view))
        self.area_image_button = button(tr("画像の範囲"), tr("画像の範囲全体を範囲に（画像全体が雲のときなど）"), self._area_image)
        actions.addWidget(self.area_image_button)
        f.addRow(actions)
        self.area_note = QLineEdit()
        # Why (雲・霞…, `observationVocabulary.unseenReasons`; another may be typed).
        self.area_reason = QComboBox()
        self.area_reason.setEditable(True)
        self.area_reason.setToolTip(tr("不可の理由（一覧にないものは入力）"))
        f.addRow(tr("理由"), self.area_reason)
        # 文章の手伝い (`textAssist`): 「整える」 beside the field, the proposal under it (tsudo 2026-11-19).
        self.area_note_tidy = NoteTidy(self.area_note, dock.context.text_assist, dock.context.glossary, lambda: "", lambda: "", dock)
        f.addRow(tr("備考"), self.area_note_tidy.row())
        # 備考の単語集 (`glossary`): suggestions while typing, and the other spellings found (tsudo 2026-11-17).
        self.area_note_assist = NoteAssist(self.area_note, dock.context.glossary, lambda: "", dock, dock.note_words)
        f.addRow(self.area_note_assist.notice)
        f.addRow(self.area_note_tidy.panel)
        actions = QHBoxLayout()
        self.area_submit_button = button(tr("不可範囲を記録（Enter）"), "", self.submit_area)
        actions.addWidget(self.area_submit_button)
        actions.addWidget(button(tr("取消（Esc）"), "", lambda: dock.modes_part.set_area_mode(False)))
        f.addRow(actions)
        self.area_note.returnPressed.connect(self.submit_area)
        self.area_reason.lineEdit().returnPressed.connect(self.submit_area)
        self.area_form.hide()
        b.addWidget(self.area_form)

    def map_nowhere(self) -> None:
        """A click off the earth the map shows (a UTM map zoomed far out, a map with no layer yet): nothing is recorded, and why."""
        if self.dock.canvas.extent().isNull():
            self.dock.say(self.tr("地図に表示中のものなし（画像かレイヤーを開くと記録可能）"))
            return
        crs = self.dock.canvas.mapSettings().destinationCrs()
        self.dock.say(self.tr("地図の投影法（{crs}）では位置の読み込み不可の場所").format(crs=crs_name(crs)))

    def map_clicked(self, lon: float, lat: float, mark: Optional[Mark]) -> None:
        """A click on the map while recording (or making an area)."""
        dock = self.dock
        ai_part, form_part, images_part, table_part = dock.ai_part, dock.form_part, dock.images_part, dock.table_part
        if dock.book is None:
            return
        if (self.area_mode or dock.active) and self.dragging is None and not dock.ownership_part.owns(dock.book.current, lambda: None):
            # One's 担当 on another image not closed (tsudo 2026-12-05): asked before anything is clicked here.
            return
        if self.area_mode:
            self._area_corner_clicked(lon, lat)
            dock.overlay_part.draw()
            return
        if not dock.active:
            return
        if self.measuring and (self.rear is not None or mark is None or not mark.key or self._form_mark(mark)):
            # 「地図で測る」 (tsudo 2026-12-02): the open form's thing measured; another mark before the rear opens that one.
            m = self._point_clicked(lon, lat, self.measuring)
            if m is not None:
                self.measured(m)
            return
        if dock.many.mode and dock.many.clicked(lon, lat, mark):
            return
        if self.rear is None and mark is not None and mark.key:
            # A record's mark (or a thing carried over): its form, its row chosen in the list too (操作性点検 4,
            # tsudo 2026-11-23); something typed in another form asked about first (再検証 R3), the same one kept.
            if mark.role == "obs":
                record = dock.book.record(mark.key)
                if record is not None:
                    if images_part.form_holds(editing=record) or images_part.let_form_go(self.tr("「{n}」を開く").format(n=images_part.named(record))):
                        if not images_part.form_holds(editing=record):
                            form_part.open_form(record.lon, record.lat, editing=record)
                        table_part.show_row(f"o:{record.id}")
                    return None
            if mark.role == "ghost":
                c = next((x for x in dock.book.carried() if x.source.id == mark.key), None)
                if c is not None:
                    if images_part.form_holds(source=c.source) or images_part.let_form_go(self.tr("「{n}」を開く").format(n=images_part.named(c.source))):
                        if not images_part.form_holds(source=c.source):
                            ai_part.open_carried(c.source)
                            if self.points > 1 and (ai_part.form_found is None or ai_part.form_found.length is None):
                                # 2–4 点 (tsudo 2026-12-02): measured from its rear on, or carried over as it was with Enter
                                # (not one the AI measured).
                                self.measure_form(self.points, carried=True)
                        table_part.show_row(f"c:{c.source.object_id}")
                    return None
            if mark.role == "ai":
                # An AI result that is none of the things known: its form, filled in (ui/obs_dock/ai.py).
                if ai_part.open_found(mark.key, center=False):
                    table_part.show_row(f"r:{mark.key}")
                return None
        # Elsewhere: a new record there; something typed asked about first (再検証 R2).
        if self.rear is None and not images_part.let_form_go(self.tr("別の場所に記録する")):
            return None
        if self.points < 2:
            return form_part.open_form(lon, lat)
        if self.rear is None:
            form_part.close_form()
        m = self._point_clicked(lon, lat, self.points)
        if m is not None:
            dock.modes_part.clear_points()
            form_part.open_form(m.lon, m.lat, measured=(m.length, m.heading, m.width))

    def _point_clicked(self, lon: float, lat: float, points: int) -> Optional[Any]:
        """
        A point of a thing measured by `points` clicks: the rear, then the front
        (tsudo, 2026-11-02), then a side or both (tsudo, 2026-11-03). The
        measure once the last is clicked (the points are left to the caller).
        """
        dock = self.dock
        if self.rear is None:
            self.rear = (lon, lat)
            self.cursor = None
            dock.say(self.tr("前端をクリック（Esc で取消）"))
            dock.overlay_part.draw()
            return None
        clicked = [*self.placed, (lon, lat)]
        if len(clicked) < points - 1:
            self.placed = clicked
            self.cursor = None
            if len(clicked) == 1:
                dock.say(self.tr("側面（舷側）をクリック（Esc で取消）") if points == 3 else self.tr("片側の側面をクリック（Esc で取消）"))
            else:
                dock.say(self.tr("反対側の側面をクリック（Esc で取消）"))
            dock.overlay_part.draw()
            return None
        return side_points(clicked[0], self.rear, clicked[1:])

    def _form_mark(self, mark: Mark) -> bool:
        """Whether a mark is the open form's own: the record changed, or the thing carried over."""
        p = self.dock.form_part.pending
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
        dock = self.dock
        modes_part = dock.modes_part
        if dock.book is None or dock.form_part.pending is None or not dock.form_part.form.isVisible():
            return
        points = points if points in (2, 3, 4) else self.points if self.points > 1 else 3
        if self.area_mode:
            return
        if dock.many.mode:
            modes_part.set_many_mode("")
        if not dock.active:
            modes_part.set_active(True, quiet=True)
            if not dock.active:
                return
        modes_part.clear_points()
        self.measuring = points
        steps = {2: self.tr("後端 → 前端"), 3: self.tr("後端 → 前端 → 側面"), 4: self.tr("後端 → 前端 → 両側面")}[points]
        if carried:
            dock.say(self.tr("{s}をクリックで測って継続（測らずに継続は Enter、Esc で取消）").format(s=steps))
        else:
            dock.say(self.tr("{s}をクリックで測る（Esc で取消）").format(s=steps))
        dock.overlay_part.draw()

    def measured(self, m) -> None:
        """The open form's thing measured: its length, heading (and width) in the form, the record at the centre measured."""
        dock = self.dock
        form_part = dock.form_part
        dock.modes_part.clear_points()
        if form_part.pending is None:
            return
        _lon, _lat, editing, source = form_part.pending
        form_part.pending = (m.lon, m.lat, editing, source)
        form_part.form_measure = m
        form_part.length_input.setText(f"{m.length:.1f}")
        form_part.heading_input.setText(f"{m.heading:.1f}")
        if m.width is not None:
            form_part.width_input.setText(f"{m.width:.1f}")
        form_part.measure_note.hide()
        form_part.render_measure()
        form_part.render_candidates()
        form_part.render_form_tabs()
        size = f"{km_text(m.length)} × {km_text(m.width)}" if m.width else km_text(m.length)
        what = self.tr("更新") if editing is not None else self.tr("継続") if source is not None else self.tr("記録")
        dock.say(self.tr("測った長さ・幅・向き（{s}・{h}）をフォームに入力。Enter で{w}").format(s=size, h=heading_text(m.heading), w=what))
        dock.overlay_part.draw()

    def map_hovered(self, lon: float, lat: float) -> None:
        dock = self.dock
        if self.rear is not None or (self.area_mode and self.area_points and self.area_ring is None) or (
                dock.many.mode and dock.active and not self.area_mode):
            self.cursor = (lon, lat)
            dock.overlay_part.draw_live()

    def can_drag(self, mark: Mark) -> bool:
        """
        Whether a press on `mark` may drag it now: this image's records (not while measuring), a thing carried over
        only while chosen (its row chosen, or its form open; tsudo 2026-12-17 「選択状態の未継続のやつも」), with
        「測って継続」 started on it too until its rear is clicked.
        """
        if not self.dock.active or self.area_mode or self.rear is not None:
            return False
        if mark.role == "obs":
            return not self.measuring
        return mark.role == "ghost" and mark.chosen and (not self.measuring or self._form_mark(mark))

    def can_rotate(self, mark: Mark) -> bool:
        """
        Whether the right button held on `mark` may turn it (tsudo 2026-12-17 「選択状態で、右クリックホールドでその場で
        回転」): a chosen record of this image seen there, or a chosen thing carried over, with a length (a point shows
        no heading); 「測って継続」 started on it as dragging.
        """
        if not self.dock.active or self.area_mode or self.rear is not None or not mark.chosen:
            return False
        if self.measuring and not self._form_mark(mark):
            return False
        o = self._marked(mark)
        if o is None or not (o.length or 0) > 0:
            return False
        return mark.role == "ghost" or (o.present and not o.unseen)

    def _marked(self, mark: Mark):
        """The record a mark stands for: this image's (`obs`), or the earlier one of a thing carried over (`ghost`)."""
        dock = self.dock
        if dock.book is None or not mark.key:
            return None
        if mark.role == "obs":
            o = dock.book.record(mark.key)
            return o if o is not None and o.deleted_at is None else None
        if mark.role == "ghost":
            c = next((x for x in dock.book.carried() if x.source.id == mark.key), None)
            return c.source if c is not None else None
        return None

    def map_dragged(self, mark: Mark, lon: float, lat: float, done: bool) -> None:
        """A record's mark dragged: its place corrected when let go (a thing carried over: carried over there)."""
        dock = self.dock
        overlay_part = dock.overlay_part
        if dock.book is None or not mark.key:
            return
        if not done:
            started = self.dragging is None or self.dragging[0] != mark.key
            self.dragging = (mark.key, lon, lat)
            if started and mark.role == "ghost":
                dock.say(self.tr("離した位置で継続（Esc で取消）"))
            # Once taken off the records' picture, it follows the pointer alone.
            overlay_part.draw() if started else overlay_part.draw_live()
            return
        if mark.role == "ghost":
            self._carry_changed(mark, place=(lon, lat))
            return
        key = mark.key
        moved = dock.book.record(key)
        if moved is not None and dock.images_part.form_holds(editing=moved):
            # Its form open: the place goes in the form, saved with it as Enter (else Enter put it back where it was).
            self.dragging = None
            self._save_form_as(place=(lon, lat))
            return
        ownership = dock.ownership_part
        if moved is not None and not ownership.owns(ownership.image_named(moved.image_id), lambda: self.map_dragged(mark, lon, lat, True),
                                                    records=[moved]):
            # Not one's 担当 yet (another one to close first, or being taken): left where it was meanwhile.
            self.dragging = None
            overlay_part.draw()
            return
        # Shown where it was let go until saved (a shared store saves in a task), then as the book has it.
        self.dragging = (key, lon, lat)

        def saved(_result=None) -> None:
            if self.dragging is not None and self.dragging[0] == key:
                self.dragging = None

        def failed(_message: str) -> None:
            saved()
            overlay_part.draw()

        dock.do(self.tr("位置の修正"), lambda b: b.move(key, lon, lat), saved, watch=True, failed=failed)

    def map_rotated(self, mark: Mark, lon: float, lat: float, done: bool) -> None:
        """
        A chosen record turned with the right button held (tsudo 2026-12-17): its front towards the pointer, round its
        centre, as 「連続」 turns what it puts down. Let go: a record of this image keeps the heading, a thing carried
        over is carried over facing it.
        """
        dock = self.dock
        overlay_part = dock.overlay_part
        if dock.book is None or not mark.key:
            return
        heading = round(bearing((mark.lon, mark.lat), (lon, lat)), 1) % 360
        if not done:
            started = self.rotating is None or self.rotating[0] != mark.key
            self.rotating = (mark.key, heading)
            what = self.tr("継続") if mark.role == "ghost" else self.tr("確定")
            dock.say(self.tr("向き {h}（離して{w}、Esc で取消）").format(h=heading_text(heading), w=what))
            overlay_part.draw() if started else overlay_part.draw_live()
            return
        if mark.role == "ghost":
            self._carry_changed(mark, heading=heading)
            return
        key = mark.key
        record = dock.book.record(key)
        if record is None:
            self.rotating = None
            overlay_part.draw()
            return
        if dock.images_part.form_holds(editing=record):
            self.rotating = None
            self._save_form_as(heading=heading)
            return
        ownership = dock.ownership_part
        if not ownership.owns(ownership.image_named(record.image_id), lambda: self.map_rotated(mark, lon, lat, True), records=[record]):
            self.rotating = None
            overlay_part.draw()
            return
        # Shown turned until saved, then as the book has it.
        self.rotating = (key, heading)

        def saved(_result=None) -> None:
            if self.rotating is not None and self.rotating[0] == key:
                self.rotating = None

        def failed(_message: str) -> None:
            saved()
            overlay_part.draw()

        dock.do(self.tr("向きの修正"), lambda b: b.turn(key, heading), saved, watch=True, failed=failed)

    def _carry_changed(self, mark: Mark, place: Optional[tuple] = None, heading: Optional[float] = None) -> None:
        """
        A chosen thing carried over dragged (`place`: where let go) or turned (`heading`): carried over so (tsudo
        2026-12-17), as Enter on its form would (with what its form has, when open; something typed in another form
        asked about first).
        """
        dock = self.dock
        images_part = dock.images_part
        self.dragging = self.rotating = None
        c = next((x for x in dock.book.carried() if x.source.id == mark.key), None) if dock.book is not None else None
        if c is None:
            dock.overlay_part.draw()
            return
        if not images_part.form_holds(source=c.source):
            if not images_part.let_form_go(self.tr("「{n}」を継続").format(n=images_part.named(c.source))):
                dock.overlay_part.draw()
                return
            dock.ai_part.open_carried(c.source)
        self._save_form_as(place=place, heading=heading)

    def _save_form_as(self, place: Optional[tuple] = None, heading: Optional[float] = None) -> None:
        """The open form saved as Enter would, at `place` and facing `heading` when given (「測って継続」 dropped)."""
        form_part = self.dock.form_part
        if form_part.pending is None:
            return
        if self.measuring:
            self.dock.modes_part.clear_points()
        lon, lat, editing, source = form_part.pending
        if place is not None:
            lon, lat = place
        form_part.pending = (lon, lat, editing, source)
        if heading is not None:
            form_part.heading_input.setText(f"{heading:.1f}")
        form_part.submit()

    def extent_changed(self) -> None:
        dock = self.dock
        if dock.overlay.isVisible():
            dock.overlay.updatePosition()
            dock.overlay.update()
        # 「一覧は地図の表示範囲の記録のみ」 (in_view.py): the list follows once the map is still.
        dock.in_view_part.view_moved()

    def _set_area_ring(self, ring: list) -> None:
        self.area_ring = ring
        self.render_area_range()
        self.area_reason.setFocus()

    def _area_view(self) -> None:
        box = self.dock.images_part.map_box()
        if box is None:
            self.dock.say(self.tr("地図に表示中のものなし（画像かレイヤーを開くと指定可能）"))
            return
        self.area_points = []
        self._set_area_ring(box_ring(box))
        self.dock.overlay_part.draw()

    def _area_image(self) -> None:
        dock = self.dock
        image = dock.book.current if dock.book else None
        if image is not None and image.box:
            self.area_points = []
            self._set_area_ring(box_ring(image.box))
            dock.overlay_part.draw()

    # ---- 不可範囲 drawn as a polygon (tsudo 2026-12-15: 「矩形だけど、あれポリゴンで入れたい」, 「多角形だけ」) ----

    def _area_corner_clicked(self, lon: float, lat: float) -> None:
        """A click while drawing a polygon: a corner, or the polygon closed (on its first corner, or the last one again)."""
        if self.area_ring is not None:
            # A shape made (drawn, the view, the image): a click starts another.
            self.area_ring = None
            self.area_points = []
        points = self.area_points
        if len(points) >= 3 and self._near_on_screen(points[0], lon, lat, CLOSE_REACH):
            self.area_close()
            return
        if points and self._near_on_screen(points[-1], lon, lat, SAME_REACH):
            # The last corner again (a pen's double tap): it closes the polygon once it has three.
            if len(points) >= 3:
                self.area_close()
            return
        points.append((lon, lat))
        self.cursor = (lon, lat)
        self.render_area_range()
        if len(points) >= 3:
            self.dock.say(self.tr("次の頂点をクリック。ダブルクリック・右クリック・最初の頂点で閉じる（Enter で閉じて記録、Backspace で 1 点戻す）"))
        else:
            self.dock.say(self.tr("次の頂点をクリック（Backspace で 1 点戻す、Esc で取消）"))

    def _near_on_screen(self, place: tuple, lon: float, lat: float, reach: float) -> bool:
        """Whether two places are within `reach` pixels of each other on the map."""
        a, b = self.dock.overlay.to_pixel(place[0], place[1]), self.dock.overlay.to_pixel(lon, lat)
        return math.hypot(a.x() - b.x(), a.y() - b.y()) <= reach

    def area_close(self) -> bool:
        """
        The polygon being drawn closed (a double or right click, a click on its first corner, Enter): its outline is
        the 不可範囲's once it has three corners and does not cross itself. Whether there was one being drawn.
        """
        dock = self.dock
        if not self.area_mode or self.area_ring is not None or not self.area_points:
            return False
        points = self.area_points
        if len(points) < 3:
            dock.say(self.tr("閉じるには頂点 3 つ以上"))
            return True
        ring = [[x, y] for x, y in points] + [[points[0][0], points[0][1]]]
        if crosses_itself(ring):
            dock.say(self.tr("線が交差（Backspace で頂点を戻して描き直し）"))
            dock.overlay_part.draw()
            return True
        self._set_area_ring(ring)
        dock.say(self.tr("範囲を確定（頂点 {n}）。Enter で記録").format(n=len(points)))
        dock.overlay_part.draw()
        return True

    def area_undo(self) -> bool:
        """Backspace while making a 不可範囲: the last corner taken back (a polygon closed opens again); whether there was one."""
        dock = self.dock
        if not self.area_mode:
            return False
        if self.area_points:
            self.area_ring = None
            self.area_points.pop()
            self.render_area_range()
            if self.area_points:
                dock.say(self.tr("頂点を 1 つ取り消し（残り {n}）").format(n=len(self.area_points)))
            else:
                dock.say(dock.modes_part.area_hint())
            dock.overlay_part.draw()
            return True
        return False

    def render_area_range(self) -> None:
        ring = self.area_ring
        if not ring:
            if self.area_points:
                text = self.tr("範囲: 描画中（頂点 {n}）").format(n=len(self.area_points))
            else:
                text = self.tr("範囲: 未指定（地図のクリックで頂点）")
            self.area_range.setText(text)
            return
        if not is_box(ring):
            corners = len(ring) - (1 if list(ring[0]) == list(ring[-1]) else 0)
            self.area_range.setText(self.tr("範囲: 多角形・頂点 {n}・{a}").format(n=corners, a=area_size_text(ring_km2(ring) * 1e6)))
            return
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        w, e, s, n = min(lons), max(lons), min(lats), max(lats)
        mid = (s + n) / 2
        self.area_range.setText(self.tr("範囲: {w} × {h}").format(w=km_text(get_distance([w, mid], [e, mid])), h=km_text(get_distance([w, s], [w, n]))))

    def submit_area(self) -> None:
        dock = self.dock
        if not self.area_ring and self.area_points:
            # A polygon being drawn: Enter closes it and records it.
            self.area_close()
            if not self.area_ring:
                return
        if not self.area_ring:
            dock.say(self.tr("範囲を指定（地図のクリックで頂点、または「表示範囲」「画像の範囲」）"))
            return
        if not dock.ownership_part.owns(dock.book.current, self.submit_area):
            return
        ring, note = self.area_ring, self.area_note.text()

        def after(area) -> None:
            if area is not None:
                message = dock.status.text()
                dock.modes_part.set_area_mode(False)
                dock.say(message)

        reason = self.area_reason.currentText().strip() or UNSEEN
        what = self.tr("不可範囲の記録")
        if dock.holds():
            # A shared store (a slow server, tsudo 2026-11-28): shown now as 送信中, saved behind; back in the form when not.
            area = dock.book.hold_area(ring, reason, note)
            if area is None:
                return
            # The things inside 不可 now too (送信中), not once the area is saved (tsudo 2026-12-05: 結果を待たず).
            said = dock.status.text()
            dock.hold(lambda b: b.hold_unseen(area=area))
            dock.say(said)
            message = dock.status.text()
            dock.modes_part.set_area_mode(False)
            dock.say(message)
            back = (ring, note, reason)
            book = dock.book

            def not_sent(_message: str) -> None:
                # The task failed or never ran (send_area takes it off the list when it runs and fails): not left 送信中.
                book.drop_held_area(area.id)
                self._area_not_saved(back)

            dock.do(what, lambda b: b.send_area(area), lambda saved: saved is None and self._area_not_saved(back),
                    failed=not_sent)
            return
        dock.do(what, lambda b: b.add_area(ring, reason, note), after)

    def _area_not_saved(self, back: tuple) -> None:
        """A 不可範囲 held and not saved: drawn again in its form as it was (unless something else is being recorded)."""
        dock = self.dock
        ring, note, reason = back
        message = dock.status.text()
        dock.iface.messageBar().pushWarning(self.tr("観測記録"), message)
        if dock.book is None or self.area_mode or dock.form_part.form.isVisible() or dock.many.mode:
            dock.view_part.render()
            return
        dock.modes_part.set_area_mode(True)
        if not self.area_mode:
            return
        self.area_note.setText(note)
        at = self.area_reason.findText(reason)
        if at < 0:
            self.area_reason.addItem(reason)
            at = self.area_reason.count() - 1
        self.area_reason.setCurrentIndex(at)
        self._set_area_ring(ring)
        dock.say(message)
        dock.overlay_part.draw()
