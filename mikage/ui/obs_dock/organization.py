"""
観測記録ドックの「組織」 (ui/obs_dock; 組織台帳, tsudo 2026-11-30): the
organisation of a record and of a thing (core/organizations.py).

tsudo: 「個体には紐付けて、モノも紐付けられて」「例外だけ記録に付けられる」.
A thing's 「このモノの詳細 ▸ 組織」 links the thing (a thing of 所属不明 linked
later), and shows its known individual's when it has none. A record's form shows
the organisation at its image's time — its own link, else its thing's, else its
individual's (core/organizations.resolve) — and 「この記録だけ…」 links the
record itself (a saved one) when it is an exception.

The port's open_member / open_thing / open_record_id open what 「組織」's dock
lists. A part of ObservationDock (ui/observation_dock.py), on the dock's widgets
and state.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from ...core.obs.api import find
from ...core.organizations import MEMBER, OBSERVATION, THING


class OrganizationPart:
    """観測記録ドックの「組織」."""

    #: 組織台帳's port (ui/ports.Ports.organizations; set by features/observations.py), None without it.
    organizations: Optional[Callable[[], Any]] = None

    def _org_ledger(self):
        return self.organizations() if self.organizations is not None else None

    def _member_level(self, name: str) -> list:
        """The known individual a thing's name stands for, as a level of `resolve` (none when it is not one or has no id)."""
        hit = self.book.find_member(name) if self.book is not None and name else None
        if hit is None:
            return []
        t = find(self.book.taxonomy(), hit.path)
        m = t.member(hit.name) if t is not None else None
        if m is None or not m.id:
            return []
        return [(MEMBER, m.id, self.tr("個体「{n}」").format(n=hit.name))]

    # ---- the record's form ---------------------------------------------------------------------

    def _render_record_org(self) -> None:
        """The form's 「組織」: shown with the ledger's links; the record's own (a saved one), else its thing's or individual's."""
        field = self.record_org
        shown = field.usable() and self.pending is not None
        for w in (self.record_org_label, field):
            w.setVisible(shown)
        if not shown:
            return
        _lon, _lat, editing, source = self.pending
        known = editing or source
        object_id = known.object_id if known is not None else ""
        name = self.object_input.text().strip() or (known.object_name if known is not None else "")
        image = getattr(self, "_form_image", None)
        at = editing.image_time if editing is not None else (getattr(image, "time", None) if image is not None else None)
        levels = ([(THING, object_id, self.tr("モノ"))] if object_id else []) + self._member_level(name)
        field.set_item(OBSERVATION, editing.id if editing is not None else "", self._record_label(editing, name), levels, at)
        field.add_button.setEnabled(field.add_button.isEnabled() and editing is not None)
        field.add_button.setToolTip(self.tr("この記録だけ別の組織にする（他の記録はモノ・個体の組織のまま）")
                                    if editing is not None else self.tr("保存した記録で使用できる（新しい記録はモノ・個体の組織になる）"))

    def _record_label(self, editing, name: str) -> str:
        image = editing.image_name if editing is not None else ""
        return f"{name}（{image}）" if name and image else name or image

    # ---- the thing's details -------------------------------------------------------------------

    def _render_flow_org(self) -> None:
        """「このモノの詳細 ▸ 組織」: the thing's links, and its individual's when it has none."""
        field = self.flow_org
        flow = self._chosen_flow() if self.book is not None else None
        shown = field.usable() and flow is not None
        label = self.flow_org.parentWidget().layout().labelForField(field) if field.parentWidget() else None
        for w in (field, label):
            if w is not None:
                w.setVisible(shown)
        if shown:
            field.set_item(THING, flow.object_id, flow.name or flow.object_id, self._member_level(flow.name))

    # ---- the port: what 「組織」 opens ----------------------------------------------------------

    def open_member(self, member_id: str) -> bool:
        """A known individual (MEMBER_ID) opened in 「分類体系の編集」; False when it is not in the classification."""
        if self.book is None or self.edit_taxonomy is None:
            return False
        for t in self.book.taxonomy():
            for name in t.members or []:
                if t.member(name).id == member_id:
                    self.edit_taxonomy(list(t.path), name)
                    return True
        self.status.setText(self.tr("個体（{i}）が分類体系にない").format(i=member_id))
        return False

    def open_thing(self, object_id: str) -> None:
        """A thing's flow shown under the list, the dock in front."""
        self.show()
        self.raise_()
        self.choose(object_id)

    def open_record_id(self, record_id: str) -> None:
        """The record of an id shown in the form (read first when not here), the dock in front."""
        self.show()
        self.raise_()

        def go() -> None:
            o = self.book.record(record_id) if self.book is not None else None
            if o is None:
                self.status.setText(self.tr("記録（{i}）が見つからない（別の保存先か削除済み）").format(i=record_id))
                return
            self.open_record(o)

        if self.with_records([record_id], go):
            go()
