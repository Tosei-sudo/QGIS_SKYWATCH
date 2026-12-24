"""
観測記録ドックの見るだけ (ui/obs_dock; tsudo 2026-12-24, 「観測記録ドックで完結したい」): the AI results are looked at here
only, so those who train the AI (担当「AI 学習の担当」) have the dock too, without recording: the images, the records, the things
of the images before and after, the AI results and 「AI ▾」 (追加学習); nothing that records, changes or deletes. The roles
that record have `observations.record` (core/roles.py). A part of ObservationDock (ui/observation_dock.py).
"""
from __future__ import annotations

#: The feature of recording, changing and deleting (core/roles.FEATURES).
RECORD = "observations.record"


class LookOnlyPart:
    """観測記録ドックの見るだけ."""

    @property
    def looks_only(self) -> bool:
        """Whether the person's roles only look at the records."""
        return not self.allows(RECORD)

    def refused(self) -> bool:
        """True (and why is said) for someone who only looks: what would record, change or delete is not done."""
        return self.denied(RECORD)

    def _render_look_only(self) -> None:
        """What is there only for those who record (what comes and goes with the image or the choice asks `looks_only` itself)."""
        records = not self.looks_only
        if not records:
            # The roles changed while recording: what was being made ends (asked about when something is typed: never here).
            if self.area_mode:
                self.set_area_mode(False)
            if self.active:
                self.set_active(False)
            if self.pending is not None:
                self.close_form()
            if self._unclassed is not None:
                self._unclassed.close()
        for w in (self.record_button, self.points_select, self.many_button, self.mine_only, self.flow_more, self.my_records_button, self.unclassed_button,
                  self.output_box, self.stop_after_check, self.stop_after_done_check, self.carry_check, self.observer_label, self.observer_input,
                  self.kind_way_label, self.kind_way):
            w.setVisible(records)
        self.list_button.setVisible(records)
