"""
観測記録ドックの可動部 (ui/obs_dock; core/obs/parts.py, 作り直し 2026-12-01): the form's 「可動部」 (ui/part_editor.py):
the plan of the record's class (or of its known individual, when that has its own) with its values, the thing's last values said (継続 from the form; the list's 継続 copies
them as they are, 2026-12-17). Nothing of them is drawn on the map. A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtWidgets import QVBoxLayout

from ...core import time_display
from ...core.obs.api import Observation, PlanOf, front_of, parts_values_json, parts_values_of, path_of
from ..part_editor import PartsEditor
from .part import Part


class PartsPart(Part):
    """観測記録ドックの可動部."""

    #: The thing's last record's parts and when (said in the form), for the form open.
    _parts_previous: tuple = ((), "")
    #: The plan the form shows and whose it is (its class's, or its known individual's own).
    _parts_whose: PlanOf = PlanOf()

    # ---- building

    def build_parts_editor(self, fp: QVBoxLayout) -> None:
        """可動部 (2026-12-01, 作り直し): the plan of the class, its parts' states and angles."""
        self.parts_editor = PartsEditor()
        fp.addWidget(self.parts_editor)
        fp.addStretch(1)
        # Its tab is there while the class has parts (the editor hides itself when it has none), its name counts them.
        self.parts_editor.on_change = self.dock.form_part.render_form_tabs
        self.parts_editor.installEventFilter(self.dock.form_part)

    def _previous_record(self, record: Observation) -> Optional[Observation]:
        """The thing's record seen last before `record`'s image (another image's), None when none is."""
        if self.dock.book is None or record.image_time is None:
            return None
        rows = [o for o in self.dock.book.living() if o.object_id == record.object_id and o.id != record.id and o.present
                and o.image_time is not None and o.image_time < record.image_time]
        return max(rows, key=lambda o: o.image_time) if rows else None

    def open_parts(self, editing: Optional[Observation], source: Optional[Observation]) -> None:
        """The form's parts as it opens: a record's own; a thing carried over from the form, its last values (said too)."""
        previous = source if source is not None else self._previous_record(editing) if editing is not None else None
        when = time_display.text(previous.image_time)[5:10] if previous is not None and previous.image_time is not None else ""
        self._parts_previous = (previous.parts if previous is not None else (), when)
        values = editing.parts if editing is not None else source.parts if source is not None else ()
        self.render_parts(values, force=True)

    def render_parts(self, values=None, force: bool = False) -> None:
        """The plan of the form's kind (`values`: those shown; else what is typed, kept across a change of kind)."""
        dock = self.dock
        form_part = dock.form_part
        editor = self.parts_editor
        if dock.book is None or not dock.book.keeps_parts():
            editor.show_for(None)
            return
        kind, name = form_part.kind_input.text(), form_part.object_input.text().strip()
        known = (form_part.pending[2] or form_part.pending[3]) if form_part.pending is not None else None
        # A known individual with a plan of its own (2026-12-23): that one as soon as 「対象物」 names it.
        whose = dock.book.plan_of(kind, name, known.member_id if known is not None and known.object_name == name else "")
        if not force and whose == self._parts_whose and whose.plan == editor.plan:
            return
        self._parts_whose = whose
        if values is None:
            values = editor.values()
        path = path_of(kind)
        previous, when = self._parts_previous
        title = self.tr("{n}の平面図").format(n=whose.member) if whose.member else dock.book.class_names.of(path)
        editor.show_for(whose.plan, values, title,
                        previous=previous, previous_when=when, front=front_of(path))

    def parts_text(self) -> str:
        """What the form says of the parts (FormValues.parts): '' when it shows none."""
        return parts_values_json(self.parts_editor.values()) if self.parts_editor.said() else ""

    def restore_parts(self, said: str) -> None:
        if said:
            self.render_parts(list(parts_values_of(said)), force=True)

    def parts_readable(self) -> bool:
        bad = self.parts_editor.unreadable()
        if bad is None:
            return True
        edit, message = bad
        self.dock.form_part.measure_note.setText(message)
        self.dock.form_part.measure_note.setVisible(True)
        edit.setFocus()
        edit.selectAll()
        return False
