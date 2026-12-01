"""
観測記録ドックの可動部 (ui/obs_dock; core/obs/parts.py, tsudo 2026-12-01): the form's 「可動部」 (ui/part_editor.py)
filled for the record's class, the thing's last values said (継続 from the form: 「フォームのときだけ引き継ぐ」), and a
part measured on the map, its root then its tip. A part of ObservationDock (ui/observation_dock.py).
"""
from __future__ import annotations

from typing import Optional

from ...core.obs.api import (
    Observation, angle_text, front_of, get_distance, km_text, local_time, measured_part, parts_values_json, parts_values_of, path_of,
    relative_text,
)
from ..part_editor import SAME_ROOT_M


class PartsPart:
    """観測記録ドックの可動部."""

    #: The part being measured on the map: [its id, its root once clicked]; None when none is.
    part_measuring: Optional[list] = None
    #: The thing's last record's parts and when (said in the form), for the form open.
    _parts_previous: tuple = ((), "")

    def _previous_record(self, record: Observation) -> Optional[Observation]:
        """The thing's record seen last before `record`'s image (another image's), None when none is."""
        if self.book is None or record.image_time is None:
            return None
        rows = [o for o in self.book.living() if o.object_id == record.object_id and o.id != record.id and o.present
                and o.image_time is not None and o.image_time < record.image_time]
        return max(rows, key=lambda o: o.image_time) if rows else None

    def _open_parts(self, editing: Optional[Observation], source: Optional[Observation]) -> None:
        """The form's parts as it opens: a record's own; a thing carried over from the form, its last values (said too)."""
        previous = source if source is not None else self._previous_record(editing) if editing is not None else None
        when = local_time(previous.image_time)[5:] if previous is not None and previous.image_time is not None else ""
        self._parts_previous = (previous.parts if previous is not None else (), when)
        values = editing.parts if editing is not None else source.parts if source is not None else ()
        self._render_parts(values, force=True)

    def _render_parts(self, values=None, force: bool = False) -> None:
        """The parts of the form's kind (`values`: those shown; else what is typed, kept across a change of kind)."""
        editor = self.parts_editor
        if self.book is None or not self.book.keeps_parts():
            editor.show_for([])
            return
        kind = self.kind_input.text()
        defs = self.book.parts_for(kind)
        if not force and [(d.id, d) for d in defs] == [(d.id, d) for d in editor.defs]:
            return
        if values is None:
            values = editor.values()
        path = path_of(kind)
        previous, when = self._parts_previous
        editor.show_for(defs, values, path[-1] if path else "", previous=previous, previous_when=when,
                        heading=self._number(self.heading_input), front=front_of(path))

    def parts_text(self) -> str:
        """What the form says of the parts (FormValues.parts): '' when it shows none."""
        return parts_values_json(self.parts_editor.values()) if self.parts_editor.said() else ""

    def _restore_parts(self, said: str) -> None:
        if said:
            self._render_parts(list(parts_values_of(said)), force=True)

    def _parts_readable(self) -> bool:
        bad = self.parts_editor.unreadable()
        if bad is None:
            return True
        edit, message = bad
        self.measure_note.setText(message)
        self.measure_note.setVisible(True)
        edit.setFocus()
        edit.selectAll()
        return False

    # ---- 「地図で測る」 ---------------------------------------------------------------------------------

    def measure_part(self, part_id: str) -> None:
        """A part's 「地図で測る」: its root, then its tip clicked on the map (Esc steps back)."""
        if self.pending is None:
            return
        row = self.parts_editor.rows.get(part_id)
        if row is None:
            return
        self._clear_points()
        self.part_measuring = [part_id, None]
        self._use_tool(True)
        self.say(self.tr("{p}の向きを測る: ① 根元をクリック（Esc で取消）").format(p=row.d.name))
        self.canvas.setFocus()

    def _part_clicked(self, lon: float, lat: float) -> bool:
        """A click while a part is measured: its root, then its tip (the form gets its direction and length)."""
        m = self.part_measuring
        if m is None:
            return False
        if self.pending is None:
            self._end_part_measure()
            return True
        if m[1] is None:
            m[1] = (lon, lat)
            self.cursor = None
            self.say(self.tr("② 先端をクリック（Esc で根元からやり直し）"))
            self.draw_live()
            return True
        root, tip = m[1], (lon, lat)
        direction, length = measured_part(root, tip)
        at = (self.pending[0], self.pending[1])
        base = root if get_distance(list(root), list(at)) > SAME_ROOT_M else None
        self.parts_editor.set_measured(m[0], direction, length, base)
        name = self.parts_editor.rows[m[0]].d.name if m[0] in self.parts_editor.rows else ""
        self._end_part_measure()
        self.say(self.tr("{p}: 向き {d}・長さ {l}").format(p=name, d=angle_text(direction), l=km_text(length)))
        self.draw()
        return True

    def _part_label(self) -> str:
        """The line being measured: its direction (and from the thing's front) and its length."""
        m = self.part_measuring
        if m is None or m[1] is None or self.cursor is None:
            return ""
        direction, length = measured_part(m[1], self.cursor)
        heading = self._number(self.heading_input)
        side = relative_text(direction, heading, front_of(path_of(self.kind_input.text()))) if heading is not None else ""
        return f"{angle_text(direction)}" + (f"（{side}）" if side else "") + f"・{km_text(length)}"

    def _end_part_measure(self) -> None:
        self.part_measuring = None
        self.cursor = None
        self._use_tool(self.active or self.area_mode)
        self.draw_live()

    def _escape_part(self) -> bool:
        """Esc while a part is measured: its root clicked goes first, then the measuring."""
        m = self.part_measuring
        if m is None:
            return False
        if m[1] is not None:
            m[1] = None
            self.cursor = None
            self.say(self.tr("① 根元をクリック（Esc で取消）"))
            self.draw_live()
        else:
            self._end_part_measure()
            self.say(self.tr("可動部の測定を取消"))
        return True
