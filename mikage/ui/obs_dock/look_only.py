"""
観測記録ドックの見るだけ (ui/obs_dock; tsudo 2026-12-24, 「観測記録ドックで完結したい」): the AI results are looked at here
only, so those who train the AI (担当「AI 学習の担当」) have the dock too, without recording: the images, the records, the things
of the images before and after, the AI results and 「AI ▾」 (追加学習); nothing that records, changes or deletes. The roles
that record have `observations.record` (core/roles.py). A part of the dock (part.py).
"""
from __future__ import annotations
from .part import Part

#: The feature of recording, changing and deleting (core/roles.FEATURES).
RECORD = "observations.record"


class LookOnlyPart(Part):
    """観測記録ドックの見るだけ."""

    @property
    def looks_only(self) -> bool:
        """Whether the person's roles only look at the records."""
        return not self.dock.allows(RECORD)

    def refused(self) -> bool:
        """True (and why is said) for someone who only looks: what would record, change or delete is not done."""
        return self.dock.denied(RECORD)

    def render_look_only(self) -> None:
        """What is there only for those who record (what comes and goes with the image or the choice asks `looks_only` itself)."""
        dock = self.dock
        modes_part, records_part = dock.modes_part, dock.records_part
        records = not self.looks_only
        if not records:
            # The roles changed while recording: what was being made ends (asked about when something is typed: never here).
            if dock.map_input_part.area_mode:
                modes_part.set_area_mode(False)
            if dock.active:
                modes_part.set_active(False)
            if dock.form_part.pending is not None:
                dock.form_part.close_form()
            if records_part.unclassed is not None:
                records_part.unclassed.close()
        for w in (modes_part.record_button, modes_part.points_select, modes_part.many_button, dock.view_part.mine_only,
                  records_part.flow_more, dock.manage_part.my_records_button, dock.manage_part.unclassed_button, dock.manage_part.output_box, dock.manage_part.stop_after_check, dock.manage_part.stop_after_done_check, dock.manage_part.carry_check, dock.manage_part.observer_label, dock.manage_part.observer_input,
                  dock.manage_part.kind_way_label, dock.manage_part.kind_way):
            w.setVisible(records)
        dock.images_part.list_button.setVisible(records)
