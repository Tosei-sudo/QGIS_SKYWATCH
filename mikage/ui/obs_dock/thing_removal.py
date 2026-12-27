"""
観測記録ドックの「対象物ごと削除…」 (core/obs/thing_removal.py; tsudo 2026-12-16: 「最新の画像を開いて、過去のを
消したい…誤ってつけてたやつを、消失じゃなくて、そのまま消したい 過去の含めて」): a thing recorded by mistake
taken out with every record of it, on every image and by everyone, from where it is seen: the form of a white mark
(a thing of the images before) or of a record, the list's 「その他 ▾」 and right-click with rows chosen (Delete on
the white rows), the flow's 「この対象物の詳細」. Its records read whole first, then asked (how many, whose,
確認済み・通報済み, whether they come back; 取消 by default). The result in the message bar with 「元に戻す」;
復元 of one of them later offers the rest deleted with it. A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from qgis.core import Qgis
from qgis.PyQt.QtWidgets import QMessageBox, QPushButton

from ...core import time_display
from ...core.obs.api import Observation, thing_removal_question, thing_removal_summary
from ..docks import CANCEL, ask_no, push_message
from .part import Part

TITLE = "対象物ごと削除"
#: The tip of every 「対象物ごと削除…」.
TIP = "誤って記録した対象物を、ほかの画像の記録も含めてすべて削除（いなかったことにする。いたものがいなくなったときは「消失」）"


class ThingRemovalPart(Part):
    """観測記録ドックの「対象物ごと削除…」."""

    #: The last deletion's message (its 「元に戻す」), one at a time.
    _thing_removal_widget = None

    # ---- where it starts ----------------------------------------------------------------

    def chosen_things(self) -> list[str]:
        """The things of the rows chosen in the list (a white row's, a record's), each once, in the list's order."""
        table_part = self.dock.table_part
        rows = sorted({i.row() for i in table_part.table.selectionModel().selectedRows()})
        out: dict[str, None] = {}
        for r in rows:
            key = table_part.row_keys[r] if 0 <= r < len(table_part.row_keys) else ""
            if key.startswith("c:") and key[2:]:
                out[key[2:]] = None
            for o in table_part.row_records[r] if 0 <= r < len(table_part.row_records) else []:
                if o.deleted_at is None and o.object_id:
                    out[o.object_id] = None
        return list(out)

    def remove_chosen_things(self) -> Any:
        return self.remove_things(self.chosen_things())

    def delete_key(self) -> Any:
        """Delete in the list: the records chosen (選んだ記録を削除); with only white rows chosen, their things (対象物ごと削除)."""
        dock = self.dock
        if dock.look_only_part.refused():
            return None
        if dock.table_part.selected_records():
            return dock.remove_selected()
        if self.chosen_things():
            return self.remove_chosen_things()
        return None

    def form_thing(self) -> str:
        """The thing of the form open (a record changed, a thing carried over); '' for a new one."""
        form_part = self.dock.form_part
        if form_part.pending is None:
            return ""
        known = form_part.pending[2] or form_part.pending[3]
        return known.object_id if known is not None else ""

    def remove_form_thing(self) -> Any:
        return self.remove_things([self.form_thing()])

    # ---- reading, asking, deleting ------------------------------------------------------------

    def remove_things(self, object_ids: Iterable[str], ask: bool = True) -> Any:
        """
        対象物ごと削除: the things' records read whole (a shared store holds more than those read here), asked,
        then deleted (core ObservationBook.remove_things). Not behind one's 担当: records of several images, as
        統合 and 同定.
        """
        dock = self.dock
        book = dock.book
        ids = list(dict.fromkeys(i for i in object_ids if i))
        if book is None or not ids:
            return None

        def asked(records: Optional[list[Observation]]) -> Any:
            if records is None or dock.book is not book:
                return None  # not read (said)
            if not records:
                dock.say(self.tr("削除する記録なし（削除済み）"))
                return None
            if ask and not self.ask_remove_things(records, ids):
                return None
            if self.form_thing() in ids:
                dock.form_part.close_form()
            return dock.do(self.tr(TITLE), lambda b: b.remove_things(ids), after=self._things_removed)

        return dock.do(self.tr("対象物の記録の取得"), lambda b: b.whole_things(ids), after=asked, read=True)

    def ask_remove_things(self, records: list[Observation], order: Iterable[str] = ()) -> bool:
        """Asks before deleting some things' records (取消 by default): how many, on how many images, whose, which are
        確認済み・通報済み, whether they come back."""
        dock = self.dock
        book = dock.book
        summary = thing_removal_summary(records, dock.view_part.my_names(), reviewed=book.reviews is not None, reported=dock.alerts_part.reported,
                                        for_good=book.removes_for_good(), order=list(order))
        return ask_no(dock, self.tr(TITLE), thing_removal_question(summary, time_display.day_text), yes=self.tr("削除"))

    def _things_removed(self, outcome) -> None:
        """The result in the message bar, with 「元に戻す」 where the records were kept (marked deleted)."""
        dock = self.dock
        if outcome is None or not outcome.removed:
            return
        book = dock.book
        bar = dock.iface.messageBar()
        if self._thing_removal_widget is not None and any(w is self._thing_removal_widget for w in bar.items()):
            bar.popWidget(self._thing_removal_widget)
        widget = bar.createMessage(self.tr(TITLE), outcome.text())
        ids = {o.id for o in outcome.removed}
        kept = [o for o in book.records if o.id in ids and o.deleted_at is not None] if book is not None else []
        if kept:
            button = QPushButton(self.tr("元に戻す"))
            button.setToolTip(self.tr("削除した記録をすべて復元"))

            def undo() -> None:
                bar.popWidget(widget)
                if dock.book is book:
                    dock.records_part.restore(kept)
                else:
                    dock.say(self.tr("保存先を変えたか設定を読み直したため、元に戻すのは不可。「削除済みも表示」の行の「復元」で復元可能"))

            button.clicked.connect(undo)
            widget.layout().addWidget(button)
        push_message(bar, widget, Qgis.MessageLevel.Info, 0 if kept else 8)
        self._thing_removal_widget = widget

    # ---- 復元 of one of them --------------------------------------------------------------------

    def restore_row(self, record: Observation) -> Any:
        """
        A deleted row's 復元: when it was deleted with other records of its thing (対象物ごと削除), asked whether
        those come back too (a shared store's records of the thing read first).
        """
        dock = self.dock
        book = dock.book
        if book is None:
            return None
        if record.deleted_at is None or not record.object_id:
            return dock.records_part.restore([record])

        def asked(group: list[Observation]) -> None:
            if dock.book is not book:
                return
            group = [o for o in group or [record] if o.deleted_at is not None] or [record]
            if len(group) > 1:
                chosen = self.ask_restore_together(record, group)
                if chosen is None:
                    return
                group = group if chosen else [record]
            dock.records_part.restore(group)

        return dock.do(self.tr("対象物の記録の取得"), lambda b: b.deleted_with(record), after=asked, read=True)

    def ask_restore_together(self, record: Observation, group: list[Observation]) -> Optional[bool]:
        """True: every record deleted with it back; False: only this one; None: nothing (取消)."""
        images = len({o.image_id for o in group if o.image_id})
        text = self.tr("「{name}」の記録は、ほかの {n} 件といっしょに削除（対象物ごと削除。全 {all} 件・画像 {m} 枚）").format(
            name=record.object_name, n=len(group) - 1, all=len(group), m=images)
        box = QMessageBox(QMessageBox.Icon.Question, self.tr("記録の復元"), text, parent=self.dock)
        together = box.addButton(self.tr("まとめて復元"), QMessageBox.ButtonRole.AcceptRole)
        one = box.addButton(self.tr("この記録だけ"), QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton(CANCEL, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(together)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        return True if clicked is together else False if clicked is one else None
