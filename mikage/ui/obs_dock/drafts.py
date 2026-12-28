"""
観測記録ドックの送信待ち (ui/obs_dock, docs/architecture.md 段階7): the records saved while their server could not be
reached. A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtWidgets import QPushButton, QVBoxLayout

from .. import theme
from .part import Part


class DraftsPart(Part):
    """観測記録ドックの送信待ち."""

    # ---- building

    def build_drafts_button(self, b: QVBoxLayout) -> None:
        """
        送信待ち of this store (kept on this computer, core/offline.py): the records not saved and the work kept
        offline, in the one list of the status bar: sent, opened in the form, or thrown away.
        """
        tr = self.tr
        self.drafts_button = QPushButton()
        theme.tint(self.drafts_button, "QPushButton { color: #b45309; font-weight: bold; }")
        self.drafts_button.setToolTip(tr("まだ送っていない記録を一覧で表示（送信・修正・破棄）"))
        self.drafts_button.clicked.connect(lambda _on=False: self.open_drafts())
        self.drafts_button.hide()
        b.addWidget(self.drafts_button)

    def waiting_count(self) -> tuple[int, int]:
        """This store's items in 送信待ち: (all of them, the records not saved among them)."""
        book, work = self.dock.book, self.dock.context.offline
        if book is None:
            return 0, 0
        drafts = len(book.drafts())
        labels = [("observation", book.store.label)]
        area_label_ = getattr(book.area_store, "label", None)
        if area_label_:
            labels.append(("area", area_label_))
        others = sum(len(work.pending(kind, label)) for kind, label in labels)
        return drafts + others, drafts

    def render_drafts(self) -> None:
        """The 送信待ち count on the dock (the status bar's list changed)."""
        try:
            n, drafts = self.waiting_count()
        except RuntimeError:  # closed
            return
        self.drafts_button.setText(self.tr("送信待ち {n} 件…").format(n=n))
        # Orange while records not saved wait (to be sent or looked at); blue for the work kept offline only.
        theme.tint(self.drafts_button, "QPushButton { color: %s; font-weight: bold; }" % ("#b45309" if drafts else "#1d4ed8"))
        self.drafts_button.setVisible(n > 0)

    def open_drafts(self):
        """「送信待ち」: the one list of what is not on the server yet (the status bar's)."""
        return self.dock.open_outbox() if self.dock.open_outbox is not None else None

    def open_draft(self, draft_id: str, store: Optional[str] = None) -> bool:
        """
        A kept record opened in the form again, on its image (which must be
        open): a change on the record as it is now, with what was typed.
        `store`: its store, chosen in the dock first when another one is.
        Something typed in the form is asked about first (操作性点検の再検証 R2).
        """
        dock = self.dock
        form_part = dock.form_part
        if not dock.images_part.let_form_go(self.tr("保管した記録を開く")):
            return False
        if store and (dock.book is None or dock.book.store.label != store):
            i = dock.store_select.findText(store)
            if i < 0:
                dock.say(self.tr("保存先「{s}」が見つからない（設定を確認）").format(s=store))
                return False
            dock.store_select.setCurrentIndex(i)
        book = dock.book
        d = book.draft(draft_id) if book else None
        if d is None:
            return False
        entry = next((e for e in book.images if e.id == d.record.image_id), None)
        if entry is None:
            dock.say(self.tr("先に画像 {n} を開いてから、フォームで表示").format(n=d.record.image_name or d.record.image_id))
            return False
        if entry is not book.current:
            book.current = entry
            if not dock.images_part.went():
                return False
        editing = book.record(d.editing_id) if d.editing else None
        if d.editing and editing is None:
            dock.say(self.tr("{n}: 元の記録が見つからない（削除済みか、未取得）").format(n=d.record.object_name))
            return False
        source = book.record(d.source_id) if d.source_id else None
        r = d.record
        dock.show()
        dock.raise_()
        form_part.open_form(r.lon, r.lat, editing=editing, source=source)
        v = d.values
        form_part.object_input.setText(v.get("object", ""))
        form_part.object_said = v.get("object", "").strip()
        form_part.kind_input.setText(v.get("kind", ""))
        form_part.note_name(v.get("kind", ""))
        form_part.activity_input.setText(v.get("activity", ""))
        form_part.note_input.setText(v.get("note", ""))
        form_part.fill_confidence(v.get("confidence", ""))
        form_part.level_fields.choose(v.get("level", ""))
        for edit, key in ((form_part.length_input, "length"), (form_part.heading_input, "heading"), (form_part.width_input, "width")):
            edit.setText(v.get(key, ""))
            if v.get(key):
                edit.setVisible(True)
        form_part.quantity_input.setText(v.get("quantity", ""))
        form_part.draft_id = d.id
        # As kept: closed unchanged, nothing asked (it stays in the list; tsudo 2026-11-28). Never filled again by
        # a refresh (what was typed, not what the record says: _editing_changed).
        form_part.filled = form_part.form_values()
        dock.records_part.center(r)
        return True
