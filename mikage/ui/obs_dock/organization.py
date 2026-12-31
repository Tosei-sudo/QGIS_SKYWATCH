"""
観測記録ドックの「組織」 (ui/obs_dock; 組織台帳, tsudo 2026-11-30): the
organisation of a record and of a thing (core/organizations.py).

tsudo: 「個体には紐付けて、モノも紐付けられて」「例外だけ記録に付けられる」.
A thing's 「この対象物の詳細 ▸ 組織」 links the thing (a thing of 所属不明 linked
later), and shows its known individual's when it has none, else its class's. A
record's form shows the organisation at its image's time — its own link, else
its thing's, else its individual's, else its class's or the nearest class's
above (2026-12-03, tsudo chose 「分類を 4 段目に足す」 for the records of
classes whose individuals are not known: core/organizations.resolve) — and
「この記録のみ…」 links the record itself (a saved one) when it is an exception.

「組織で絞る」 (tsudo 2026-12-02: 「分類が増えると大変になってくるので、所属
組織でフィルターする方法があってもいいかも」「場所は、大分類の上に」): a row
「組織」 above the form's 大分類 narrows its 種別 buttons and its 個体 row to what
an organisation (and those under it) has at the image's time
(core/obs/org_scope.py), kept across records and images and in this QGIS
profile; 長さからの候補 asks `org_keeps` (tsudo: 「候補もそれを考慮するように」).
Typing is never narrowed.

The port's open_member / open_class / open_thing / open_record_id open what
「組織」's dock lists. A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QToolButton, QWidget

from .. import theme
from ...core.obs.api import OrgScope, classes_up, find, org_scope, orgs_with_classes, path_of
from ...core.organizations import CLASS, MEMBER, OBSERVATION, THING
from .. import last_inputs
from ..elided_combo import ElidedCombo, shortened
from ..org_widgets import OrgField, OrgPickDialog
from .part import Part

#: Where the organisation narrowed to is kept (ui/last_inputs.py: QgsSettings last_inputs/<form>, never the settings file).
ORG_FILTER_FORM = "observation_org"
#: The drop-down's last item: an organisation chosen from the whole ledger.
PICK = "\u0000pick"


class OrgFilterCombo(ElidedCombo):
    """「組織」's drop-down: its list indented as the tree of organisations, the box without the indent."""

    def shown_text(self) -> str:
        return shortened(self.fontMetrics(), self.currentText().lstrip("\u3000"), self.field_width())


class OrganizationPart(Part):
    """観測記録ドックの「組織」."""

    # ---- building

    def build_record_organization(self, fd: QFormLayout) -> None:
        """組織 (組織台帳, 2026-11-30): the record's organisation at its image's time."""
        tr = self.tr
        self.record_org_label = QLabel(tr("組織"))
        self.record_org = OrgField(lambda: self.org_ledger(), add_text=tr("この記録のみ…"))
        fd.addRow(self.record_org_label, self.record_org)
        self.record_org_label.hide()

    def build_flow_organization(self, more: QFormLayout) -> None:
        """組織 (2026-11-30): the thing's own (所属不明 linked later), else its individual's."""
        tr = self.tr
        self.flow_org = OrgField(lambda: self.org_ledger(), add_tip=tr("この対象物を組織に紐付ける（個体の組織と異なるとき・所属不明だった対象物）"))
        more.addRow(tr("組織"), self.flow_org)


    def org_ledger(self):
        return self.dock.organizations() if self.dock.organizations is not None else None

    def _member_level(self, name: str, kind: str) -> list:
        """The known individual a thing's name stands for (of its 大分類), as a level of `resolve` (none when it is not one or has no id)."""
        dock = self.dock
        hit = dock.book.find_member(name, kind) if dock.book is not None and name else None
        if hit is None:
            return []
        t = find(dock.book.taxonomy(), hit.path)
        m = t.member(hit.name) if t is not None else None
        if m is None or not m.id:
            return []
        return [(MEMBER, m.id, self.tr("個体「{n}」").format(n=hit.name))]

    def _class_levels(self, kind: str) -> list:
        """A kind's class, then the classes above it (those with an id), as the last levels of `resolve`: 「分類「哨戒機」」."""
        if self.dock.book is None or not (kind or "").strip():
            return []
        return [(CLASS, t.id, self.tr("分類「{c}」").format(c=t.path[-1])) for t in classes_up(self.dock.book.taxonomy(), path_of(kind))]

    # ---- the record's form ---------------------------------------------------------------------

    def render_record_org(self) -> None:
        """The form's 「組織」: shown with the ledger's links; the record's own (a saved one), else its thing's or individual's."""
        form_part = self.dock.form_part
        field = self.record_org
        shown = field.usable() and form_part.pending is not None
        for w in (self.record_org_label, field):
            w.setVisible(shown)
        if not shown:
            return
        _lon, _lat, editing, source = form_part.pending
        known = editing or source
        object_id = known.object_id if known is not None else ""
        name = form_part.object_input.text().strip() or (known.object_name if known is not None else "")
        image = getattr(form_part, "form_image", None)
        at = editing.image_time if editing is not None else (getattr(image, "time", None) if image is not None else None)
        kind = form_part.kind_input.text().strip() or (known.kind if known is not None else "")
        levels = ([(THING, object_id, self.tr("対象物"))] if object_id else []) + self._member_level(name, kind) + self._class_levels(kind)
        field.set_item(OBSERVATION, editing.id if editing is not None else "", self._record_label(editing, name), levels, at)
        field.add_button.setEnabled(field.add_button.isEnabled() and editing is not None)
        field.add_button.setToolTip(self.tr("この記録のみ別の組織に設定（他の記録は対象物・個体の組織のまま）")
                                    if editing is not None else self.tr("保存した記録で使用可能（新しい記録は対象物・個体の組織になる）"))

    def _record_label(self, editing, name: str) -> str:
        image = editing.image_name if editing is not None else ""
        return f"{name}（{image}）" if name and image else name or image

    # ---- the thing's details -------------------------------------------------------------------

    def render_flow_org(self) -> None:
        """「この対象物の詳細 ▸ 組織」: the thing's links, and its individual's (else its class's) when it has none."""
        field = self.flow_org
        flow = self.dock.records_part.chosen_flow() if self.dock.book is not None else None
        shown = field.usable() and flow is not None
        label = self.flow_org.parentWidget().layout().labelForField(field) if field.parentWidget() else None
        for w in (field, label):
            if w is not None:
                w.setVisible(shown)
        if shown:
            field.set_item(THING, flow.object_id, flow.name or flow.object_id, self._member_level(flow.name, flow.kind) + self._class_levels(flow.kind))

    # ---- 組織で絞る: the form's 種別 and 個体 (and 長さからの候補) -------------------------------------

    def init_org_filter(self) -> None:
        """The row 「組織 [すべて ▾] ×」 above 大分類 (shown with the ledger's links)."""
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        self.org_filter_select = OrgFilterCombo(chars=12)
        self.org_filter_select.setObjectName("obsOrgFilter")
        self.org_filter_select.setToolTip(self.tr("種別のボタンと個体を、この組織（とその下の組織）のものに絞り込み\n"
                                                  "個体・対象物・分類の組織の紐付け（画像の撮像時点）に基づく。手入力は対象外"))
        self.org_filter_select.activated.connect(self._org_filter_activated)
        self.org_filter_clear = QToolButton()
        self.org_filter_clear.setText("×")
        self.org_filter_clear.setAutoRaise(True)
        self.org_filter_clear.setToolTip(self.tr("組織での絞り込みを解除"))
        self.org_filter_clear.clicked.connect(lambda: self.set_org_filter(""))
        self.org_filter_note = QLabel()
        theme.tint(self.org_filter_note, "color: #6b7280;")
        line.addWidget(self.org_filter_select, 1)
        line.addWidget(self.org_filter_clear)
        line.addWidget(self.org_filter_note)
        self.org_filter_row = row
        #: The organisation narrowed to ("" none), as kept.
        self.org_filter = str(last_inputs.read(ORG_FILTER_FORM).get("org") or "")
        self._org_filter_items: Optional[list] = None
        self._org_filter_ledger = None
        #: The scope last worked out and what it was made of (org_scope).
        self._org_scope_memo = None
        self.dock.form_part.kind_levels.set_head(self.tr("組織"), row)

    def _org_time(self) -> Optional[float]:
        """The time the organisations are looked at: the form's record's image's, else the form's image's, else the image's."""
        dock = self.dock
        form_part = dock.form_part
        editing = form_part.pending[2] if form_part.pending is not None else None
        if editing is not None and editing.image_time is not None:
            return editing.image_time
        image = getattr(form_part, "form_image", None) or (dock.book.current if dock.book is not None else None)
        return getattr(image, "time", None) if image is not None else None

    def org_scope(self, fresh: bool = True) -> Optional[OrgScope]:
        """
        What the organisation narrowed to has of the classification now (None:
        not narrowed, or its ledger not read). Worked out again unless `fresh`
        is False and nothing it is made of looks changed (`org_keeps`, asked
        for each class and individual 長さからの候補 looks at).
        """
        dock = self.dock
        led = self.org_ledger()
        book = led.book if led is not None and led.has_links else None
        if not self.org_filter or book is None or dock.book is None or book.find(self.org_filter) is None:
            self._org_scope_memo = None
            return None
        at = self._org_time()
        records = dock.book.records
        key = (self.org_filter, at, id(book), len(book.links or []), id(dock.book), len(records))
        memo = getattr(self, "_org_scope_memo", None)
        if not fresh and memo is not None and memo[0] == key:
            return memo[1]
        scope = org_scope(book, self.org_filter, dock.book.taxonomy(), ((o.object_id, o.kind) for o in records if o.deleted_at is None),
                          at=at)
        self._org_scope_memo = (key, scope)
        return scope

    def org_keeps(self, path: list, member: str = "") -> bool:
        """Whether a class (`member` "") or a known individual of the class at `path` is offered: always when not narrowed."""
        scope = self.org_scope(fresh=False)
        return scope is None or scope.keeps(path, member)

    def set_org_filter(self, org_id: str) -> None:
        """The organisation narrowed to ("" none): kept, and the form drawn again."""
        self.org_filter = org_id or ""
        last_inputs.write(ORG_FILTER_FORM, {"org": self.org_filter})
        self._org_filter_changed()

    def _org_filter_changed(self) -> None:
        """The form's 種別 and 個体 drawn again (and 長さからの候補, made in its own part)."""
        form_part = self.dock.form_part
        if self.dock.book is None:
            return
        form_part.render_kind_path()
        if form_part.pending is not None:
            form_part.render_size_candidates()

    def _org_filter_activated(self, index: int) -> Optional[OrgPickDialog]:
        value = self.org_filter_select.itemData(index)
        if value != PICK:
            self.set_org_filter(value or "")
            return None
        led = self.org_ledger()
        self._select_org_filter()  # back to what is narrowed to until one is chosen
        if led is None:
            return None
        dialog = OrgPickDialog(led, self.dock, self.tr("絞り込む組織"), allow_new=False)
        dialog.accepted.connect(lambda: dialog.chosen() is not None and self.set_org_filter(dialog.chosen().id))
        dialog.setModal(True)
        dialog.open()
        return dialog

    def _org_ledger_changed(self) -> None:
        self._org_scope_memo = None
        if self.dock.form_part.pending is not None and self.dock.form_part.form.isVisible():
            self._org_filter_changed()

    def render_org_filter(self, taxa: list) -> Optional[OrgScope]:
        """The row 「組織」 (shown with the ledger's links): its choices, what is narrowed to; the scope it narrows to."""
        led = self.org_ledger()
        usable = led is not None and led.has_links
        self.dock.form_part.kind_levels.show_head(usable)
        if not usable:
            return None
        if self._org_filter_ledger is not led:
            if self._org_filter_ledger is not None:
                try:
                    self._org_filter_ledger.changed.disconnect(self._org_ledger_changed)
                except (TypeError, RuntimeError):
                    pass
            self._org_filter_ledger = led
            led.changed.connect(self._org_ledger_changed)
        led.want()
        book = led.book
        items = [(self.tr("すべて"), "", "")]
        if book is not None:
            wanted = orgs_with_classes(book, taxa)
            for depth, o in book.tree(lambda o: o.id.casefold() in wanted):
                items.append(("\u3000" * depth + o.name + ("" if o.active else self.tr("（廃止）")), o.id, book.label(o.id)))
            if self.org_filter and not any(i[1].casefold() == self.org_filter.casefold() for i in items[1:]):
                o = book.find(self.org_filter)
                if o is not None:
                    items.append((o.name, o.id, book.label(o.id)))
            items.append((self.tr("選ぶ…"), PICK, self.tr("組織台帳から選択（名前・よみがな・別名で検索）")))
        elif self.org_filter:
            items.append((self.org_filter, self.org_filter, led.status_text()))
        if items != self._org_filter_items:
            combo = self.org_filter_select
            combo.blockSignals(True)
            combo.clear()
            for text, data, tip in items:
                combo.addItem(text, data)
                if tip:
                    combo.setItemData(combo.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
            combo.blockSignals(False)
            self._org_filter_items = items
        self._select_org_filter()
        scope = self.org_scope()
        self.org_filter_clear.setVisible(bool(self.org_filter))
        if scope is not None and scope.is_empty():
            self.org_filter_note.setText(self.tr("紐付けなし"))
            self.org_filter_note.setToolTip(self.tr("この組織（とその下）に、画像の撮像時点で紐付いた個体・対象物・分類なし"))
        else:
            self.org_filter_note.setText("")
            self.org_filter_note.setToolTip("")
        self.org_filter_note.setVisible(bool(self.org_filter_note.text()))
        return scope

    def _select_org_filter(self) -> None:
        combo = self.org_filter_select
        at = next((i for i in range(combo.count()) if (combo.itemData(i) or "").casefold() == self.org_filter.casefold()), 0)
        combo.blockSignals(True)
        combo.setCurrentIndex(at)
        combo.blockSignals(False)

    # ---- the port: what 「組織」 opens ----------------------------------------------------------

    def open_member(self, member_id: str) -> bool:
        """A known individual (MEMBER_ID) opened in 「分類体系の編集」; False when it is not in the classification."""
        dock = self.dock
        if dock.book is None or dock.edit_taxonomy is None:
            return False
        for t in dock.book.taxonomy():
            for name in t.members or []:
                if t.member(name).id == member_id:
                    dock.edit_taxonomy(list(t.path), name)
                    return True
        dock.status.setText(self.tr("個体（{i}）が分類体系になし").format(i=member_id))
        return False

    def open_class(self, class_id: str) -> bool:
        """A class (CLASS_ID) opened in 「分類体系の編集」; False when it is not in the classification."""
        dock = self.dock
        if dock.book is None or dock.edit_taxonomy is None:
            return False
        for t in dock.book.taxonomy():
            if t.id == class_id:
                dock.edit_taxonomy(list(t.path))
                return True
        dock.status.setText(self.tr("分類（{i}）が分類体系になし").format(i=class_id))
        return False

    def open_thing(self, object_id: str) -> None:
        """A thing's flow shown under the list, the dock in front."""
        dock = self.dock
        dock.show()
        dock.raise_()
        dock.records_part.choose(object_id)

    def open_record_id(self, record_id: str) -> None:
        """The record of an id shown in the form (read first when not here), the dock in front."""
        dock = self.dock
        dock.show()
        dock.raise_()

        def go() -> None:
            o = dock.book.record(record_id) if dock.book is not None else None
            if o is None:
                dock.status.setText(self.tr("記録（{i}）が見つからない（別の保存先か削除済み）").format(i=record_id))
                return
            dock.records_part.open_record(o)

        if dock.with_records([record_id], go):
            go()
