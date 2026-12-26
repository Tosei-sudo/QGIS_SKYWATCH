"""
観測記録ドックの地図の印 (ui/obs_dock, docs/architecture.md 段階7): the marks of the records on the map. A part of
ObservationDock (ui/observation_dock.py): its methods as they were, on the dock's widgets and state.
"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from typing import Optional

from ...core import time_display
from ...core.obs.api import (
    absent_word, area_label, ends_of, flow_of, heading_text, outline_of, side_points, two_point, km_text,
    unseen_label, path_of, quantity_mark,
)
from ...qgis_io.prefs import observations as obs_prefs
from ..obs_overlay import Mark, Scene, color_of


@lru_cache(maxsize=20000)
def _shape(lon: float, lat: float, length: Optional[float], width: Optional[float], heading: Optional[float]) -> tuple:
    """A record's front and rear and its corners on the map, worked out once for its place and size (each drawing asks again)."""
    return ends_of(lon, lat, length, heading), outline_of(lon, lat, length, width, heading)


def mark_shape(lon: float, lat: float, length: Optional[float], width: Optional[float], heading: Optional[float]) -> tuple:
    """(the front and the rear, the corners) of a thing drawn at a place, of this size and heading."""
    return _shape(lon, lat, length, width, heading)


class OverlayPart:
    """観測記録ドックの地図の印."""

    def scene(self) -> Scene:
        """What is drawn: this image's records, the things carried over, the chosen flow, the areas and the clicked place."""
        s = self._base_scene()
        live = self._live_scene()
        s.marks.extend(live.marks)
        for name in ("pending", "area_pending", "area_corners", "area_closes", "first", "placed", "cursor", "rubber_outline", "rubber_label"):
            setattr(s, name, getattr(live, name))
        return s

    def _mark_color(self, kind: str) -> str:
        """A record's colour on the map: its top class's (in the order of the kinds the last drawing knew)."""
        return color_of((path_of(kind) or [""])[0], getattr(self, "_mark_kinds", []))

    def _base_scene(self) -> Scene:
        """
        What stays put while the pointer moves (painted once as a picture,
        ObservationOverlay): this image's records, the things carried over,
        the chosen flow, the areas, what 「見本で記録」 has waiting.
        """
        s = Scene()
        book = self.book
        if book is None or book.current is None:
            return s
        image = book.current
        taxa = self._once("taxonomy", book.taxonomy)
        objects = self._once("flows", book.flows)
        self._mark_kinds = list(dict.fromkeys([*book.vocabulary.kinds, *(t.path[0] for t in taxa), *((path_of(f.kind) or [""])[0] for f in objects)]))
        levels = book.confidences()
        ring_of = {c.label: c.color for c in levels if c.color}
        surest = levels[0].label if levels else None
        color = self._mark_color
        living = self._once("living", book.living)
        if self.chosen:
            rows = [o for o in living if o.object_id == self.chosen]
            if rows:
                flow = flow_of(rows)
                seen = [o for o in flow.observations if o.present]
                if len(seen) > 1:
                    s.track = [(o.lon, o.lat) for o in seen]
                last = None
                early = {x.id for step in flow.steps if step.away for x in step.observations}
                for o in flow.observations:
                    # 「消失」 the first time it was not there after a sighting, 「不在」 otherwise (not come yet, still away; 2026-12-18).
                    what = "" if o.present else "（不可）" if o.unseen else f"（{absent_word(o.id in early)}）"
                    label = f"{time_display.text(o.image_time)[5:]}{what}"
                    if last is not None and (last.lon, last.lat) == (o.lon, o.lat):
                        # The same place (a 不可, 消失 or 不在 record stays where it was seen): one mark, its labels joined.
                        last.label += f"・{label}"
                        continue
                    last = Mark("step", o.lon, o.lat, label=label, present=o.present, unseen=bool(o.unseen))
                    s.marks.append(last)
        areas = book.image_areas()
        held = book.areas_sending()
        late = self.tr("（送信中）")
        s.areas = [(a.ring, area_label(a) + (late if a.id in held else "")) for a in areas if not a.unseen]
        s.unseen_areas = [(a.ring, area_label(a) + (late if a.id in held else "")) for a in areas if a.unseen]
        chosen = self._chosen_keys()
        self._chosen_drawn = chosen
        moving = self._moving_key()
        for c in self._carried_now(book):
            o = c.source
            if o.id == moving:
                continue  # the one dragged or turned follows the pointer (_live_scene)
            # Where the AI found it, when a result is matched to it (ui/obs_dock/ai.py).
            shown, sure, note, ring = self._ai_ghost(o)
            mark = self._ghost_mark(shown, shown.lon, shown.lat, shown.heading, f"c:{o.object_id}" in chosen, sure, note)
            mark.outline = ring or mark.outline
            s.marks.append(mark)
        s.marks.extend(self._ai_marks(chosen))
        editing = self.pending[2].id if self.pending and self.pending[2] else None
        waiting = self.waiting_ids()
        sending = self.sending_ids()
        for o in living:
            if o.image_id != image.id or o.id == moving:
                continue  # the one dragged or turned follows the pointer (_live_scene)
            s.marks.append(self._record_mark(o, o.lon, o.lat, color, ring_of, surest, editing, waiting, sending, chosen))
        self.many.paint_waiting(s, color)
        return s

    def _chosen_keys(self) -> set[str]:
        """
        What is chosen in the dock, as the list's row keys ("o:" a record, "c:" a thing carried over): the rows chosen
        (several too) and what the form is open on (tsudo 2026-12-02: which one is chosen did not show on the map).
        """
        keys = set(self._chosen_rows()[0]) if hasattr(self, "table") and getattr(self, "_row_keys", None) else set()
        if self.pending is not None:
            _lon, _lat, editing, source = self.pending
            if editing is not None:
                keys.add(f"o:{editing.id}")
            elif source is not None:
                keys.add(f"c:{source.object_id}")
            elif self.form_found is not None:
                keys.add(f"r:{self.form_found.tag}")
        return keys

    def _moving_key(self) -> Optional[str]:
        """The record (or thing carried over) dragged or turned now: drawn as it goes (_live_scene), not where it was."""
        return self.dragging[0] if self.dragging else self.rotating[0] if self.rotating else None

    def _map_name(self, o) -> str:
        """A record's thing as its label says it: 「いずも型(かが)」, or its name alone (「地図のラベルに分類名を表示」 off)."""
        return self.book.class_names.thing(o) if self.class_label_check.isChecked() else o.object_name

    def _ghost_mark(self, o, lon: float, lat: float, heading: Optional[float], chosen: bool, sure: str = "", note: str = "") -> Mark:
        """
        A thing carried over (白抜きの印), the earlier record `o` shown at `lon`, `lat` facing `heading`; `sure`: the
        colour of one an AI result is surely matched to, `note`: what the AI adds to its label.
        """
        ends, outline = _shape(lon, lat, o.length, o.width, heading)
        return Mark("ghost", lon, lat, self._mark_color(o.kind), self._map_name(o) + quantity_mark(o) + note, ends=ends, heading=heading, key=o.id,
                    outline=outline, chosen=chosen, halo=sure or None)

    def _record_mark(self, o, lon: float, lat: float, color, ring_of: dict, surest: Optional[str], editing: Optional[str],
                     waiting: set, sending: frozenset = frozenset(), chosen: frozenset = frozenset()) -> Mark:
        """A record of this image on the map (at `lon`, `lat`: where it is, or where it is being dragged)."""
        what = ((f"・{o.activity}" if o.activity else "") if o.present else f"（{unseen_label(o.unseen)}）" if o.unseen
                else f"（{absent_word(o.id in self._once('away', self.book.away_ids))}）")
        sure = f"（{o.confidence}）" if o.confidence and o.confidence != surest else ""
        late = self.tr("（送信中）") if o.id in sending else self.tr("（送信待ち）") if o.id in waiting else ""
        ends, outline = _shape(lon, lat, o.length, o.width, o.heading)
        return Mark("obs", lon, lat, color(o.kind), f"{self._map_name(o)}{quantity_mark(o)}{what}{sure}{late}", o.present, ring_of.get(o.confidence or ""),
                    ends=None if o.unseen else ends, heading=o.heading, editing=o.id == editing,
                    key=o.id, outline=outline if o.present else None, reported=o.id in self.reported, unseen=bool(o.unseen),
                    chosen=f"o:{o.id}" in chosen)

    def _live_scene(self) -> Scene:
        """What follows the pointer (painted over the picture each time): the place clicked, the line or area being made, a record dragged."""
        s = Scene()
        book = self.book
        image = book.current if book is not None else None
        if image is None:
            return s
        moving = self._moving_key()
        if moving:
            # Dragged (where the pointer is) or turned (its front towards the pointer): a record, or a thing carried over.
            o = book.record(moving)
            heading = self.rotating[1] if self.rotating else None
            if o is not None and o.deleted_at is None and o.image_id == image.id:
                lon, lat = (self.dragging[1], self.dragging[2]) if self.dragging else (o.lon, o.lat)
                levels = book.confidences()
                editing = self.pending[2].id if self.pending and self.pending[2] else None
                s.marks.append(self._record_mark(o if heading is None else replace(o, heading=heading), lon, lat, self._mark_color,
                                                 {c.label: c.color for c in levels if c.color}, levels[0].label if levels else None, editing,
                                                 self.waiting_ids(), self.sending_ids(), self._chosen_keys()))
            else:
                c = next((x for x in self._carried_now(book) if x.source.id == moving), None)
                if c is not None:
                    o = self._ai_ghost(c.source)[0]
                    lon, lat = (self.dragging[1], self.dragging[2]) if self.dragging else (o.lon, o.lat)
                    s.marks.append(self._ghost_mark(o, lon, lat, o.heading if heading is None else heading, True))
        p = self.pending
        if p and not p[2]:
            s.pending = (p[0], p[1])
        if self.area_mode:
            if self.area_ring:
                s.area_pending = self.area_ring
                s.area_corners = list(self.area_points)
            elif self.area_points:
                # A polygon being drawn: its corners and the shape up to the pointer (closed back to the first).
                shape = [*self.area_points, *([self.cursor] if self.cursor else [])]
                s.area_pending = shape if len(shape) >= 2 else None
                s.area_corners = list(self.area_points)
                s.area_closes = len(self.area_points) >= 3
        if self.rear:
            s.first = self.rear
            s.placed = list(self.placed)
            if self.placed:
                sides = [*self.placed[1:], *([self.cursor] if self.cursor else [])]
                m = side_points(self.placed[0], self.rear, sides)
                s.rubber_outline = outline_of(m.lon, m.lat, m.length, m.width, m.heading)
                size = f"{km_text(m.length)} × {km_text(m.width)}" if m.width else km_text(m.length)
                s.rubber_label = f"{size}・{heading_text(m.heading)}"
            elif self.cursor:
                s.cursor = self.cursor
                m = two_point(self.cursor, self.rear)
                s.rubber_label = f"{km_text(m.length)}・{heading_text(m.heading)}"
        elif p is not None and self.form_measure is not None:
            # 「地図で測る」 done: what was measured stays drawn until the form is saved or closed.
            m = self.form_measure
            ends = ends_of(m.lon, m.lat, m.length, m.heading)
            if ends:
                s.first, s.placed = ends[1], [ends[0]]
                s.rubber_outline = outline_of(m.lon, m.lat, m.length, m.width, m.heading)
                size = f"{km_text(m.length)} × {km_text(m.width)}" if m.width else km_text(m.length)
                s.rubber_label = f"{size}・{heading_text(m.heading)}"
        self.many.paint_live(s, self._mark_color, self.cursor if self.many.mode and self.active and not self.area_mode else None)
        return s

    def _once(self, name: str, make):
        """
        What one showing of the dock (render) reads of the book more than
        once (its things' flows, the classification, what carries over):
        worked out once while it shows (outside one: each time asked).
        """
        memo = getattr(self, "_memo", None)
        if memo is None:
            return make()
        if name not in memo:
            memo[name] = make()
        return memo[name]

    def _carried_now(self, book, gaps: bool = False):
        """
        What may still be in the image recorded on (book.carried), worked out
        once while the dock shows; `gaps`: those left out as they lie in its
        gap instead (画像の欠け, core/obs/gaps.py).
        """
        return self._once("carried_split", book.carried_split)[1 if gaps else 0]

    def set_mark_style(self, style: str) -> None:
        """「印」: 'normal', 'outline' or 'hidden', kept for next time (per user)."""
        obs_prefs.set_mark_style(style)
        style = obs_prefs.mark_style()
        if style != "hidden":
            self._shown_style = style
        if self.mark_style_select.currentData() != style:
            self.mark_style_select.setCurrentIndex(max(0, self.mark_style_select.findData(style)))
        if hasattr(self, "overlay"):
            self.overlay.set_style(style)

    def set_class_in_labels(self, on: bool) -> None:
        """「地図のラベルに分類名を表示」 turned on or off (kept for next time, per PC): the marks drawn with it."""
        obs_prefs.set_class_in_labels(on)
        self.draw()

    def toggle_marks(self) -> None:
        """「H」 (and Ctrl+Alt+D anywhere): the marks hidden, or back as they were shown."""
        self.set_mark_style(self._shown_style if self.mark_style_select.currentData() == "hidden" else "hidden")

    def draw(self) -> None:
        if not hasattr(self, "overlay"):
            return
        self.overlay.set_scene(self._base_scene(), self._live_scene())
        self.overlay.setVisible(self.isVisible())
        self._tell_feed_drawn(self.isVisible())

    def draw_live(self) -> None:
        """
        Only what follows the pointer drawn again (as it moves: measuring,
        making an area, dragging, 「見本で記録」): the records' marks stay
        as they were painted, nothing of the book worked out again.
        """
        if not hasattr(self, "overlay"):
            return
        self.overlay.set_live(self._live_scene())
        self.overlay.setVisible(self.isVisible())

    def _visibility(self, visible: bool) -> None:
        if visible:
            self.refresh_images()
            return
        if not self.isHidden():
            # Only behind another tab of the right side (画像補正…): the form, 「クリック記録」 and the marks stay
            # (操作性点検の再検証 R1, tsudo 2026-11-23); they end when the dock is closed.
            return
        self._dock_closed()

    def _dock_closed(self) -> None:
        """The dock closed (or the plugin unloading): what was being done on the map ends."""
        self._hold_level()
        if self.area_mode:
            self.set_area_mode(False)
        self.set_active(False)
        self.close_form()
        if self.only.isChecked():
            self.only.setChecked(False)
        self._apply_only()
        self.overlay.hide()
        self._tell_feed_drawn(False)
