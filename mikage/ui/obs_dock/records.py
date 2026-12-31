"""
観測記録ドックの記録の操作 (ui/obs_dock, docs/architecture.md 段階7): what the book does from the dock: carry over,
absent, remove and restore, filters, going to a record. A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from qgis.core import QgsRectangle
from qgis.PyQt.QtWidgets import (
    QComboBox, QCompleter, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QToolButton, QVBoxLayout, QWidget,
)

from ...core.obs.api import (
    ObsArea, ObservationBook, CarryOver, ObjectFlow, is_mine, Observation, class_by_name, conflicts_with, find, kind_of, member_names,
    path_of, read_kind_of, within,
)
from ...qgis_io.geometry import from_wgs84
from .. import theme
from ..docks import plain_label
from ..fold import Fold
from ..kind_levels import KindLevels
from .common import button
from .thing_removal import TIP as THING_REMOVAL_TIP
from .part import Part


class RecordsPart(Part):
    """観測記録ドックの記録の操作."""

    def __init__(self, dock):
        super().__init__(dock)
        #: The thing whose flow is shown under the list (「流れ」 of a row), None for none.
        self.chosen: Optional[str] = None
        self.class_filter: Optional[list[str]] = None
        #: 「自分の記録」 (ui/my_records_dialog.py), made when first opened.
        self.my_records = None
        #: 「分類なしの記録」 (ui/unclassed_dialog.py), once opened.
        self.unclassed = None
        self.reviews_dialog = None
        #: 「この対象物の詳細 ▸ 名前」 as put there with the class chosen again.
        self._followed = ""

    # ---- building

    def build_root_filter(self) -> QWidget:
        """大分類 (a root of the classification) the list shows."""
        tr = self.tr
        roots = QWidget()
        line = QHBoxLayout(roots)
        line.setContentsMargins(0, 0, 0, 0)
        self.root_filter_label = QLabel(tr("大分類"))
        line.addWidget(self.root_filter_label)
        self.root_filter = QComboBox()
        self.root_filter.setToolTip(tr("一覧に表示する大分類"))
        self.root_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.root_filter.activated.connect(lambda _i: self.filter_root(self.root_filter.currentData() or None))
        line.addWidget(self.root_filter)
        self.class_filter_label = plain_label(QLabel())
        line.addWidget(self.class_filter_label)
        unfilter = QToolButton()
        unfilter.setText("×")
        unfilter.setToolTip(tr("分類の絞り込みを解除"))
        unfilter.clicked.connect(lambda: self.filter_root(None))
        line.addWidget(unfilter)
        self.unfilter_button = unfilter
        return roots

    def build_flow_more(self, fl: QVBoxLayout) -> None:
        """「この対象物の詳細」 (ui/fold.py): closed again when another thing is chosen (`choose`)."""
        dock = self.dock
        tr = self.tr
        self.flow_more = Fold(tr("この対象物の詳細"))
        more = QFormLayout(self.flow_more.body)
        more.setContentsMargins(0, 0, 0, 0)
        self.rename_input = QLineEdit()
        self.rekind_input = QLineEdit()
        self.rekind_input.setPlaceholderText("船舶 > 支援船 > 〇〇級")
        self.rekind_input.setCompleter(QCompleter(dock.form_part.kinds_model, self.rekind_input))
        self.rekind_input.textChanged.connect(lambda _t: self.render_rekind())
        # The kind's levels as in the form: a click puts the kind in the field (saved with 「名前・種別の変更」).
        self.rekind_levels = KindLevels()
        self.rekind_levels.chosen.connect(self._rekind_chosen)
        self.merge_select = QComboBox()
        more.addRow(tr("名前"), self.rename_input)
        # A known individual's name: what the classification says of it (別名・諸元), and a way there.
        self.flow_member = QWidget()
        fm = QHBoxLayout(self.flow_member)
        fm.setContentsMargins(0, 0, 0, 0)
        self.flow_member_label = plain_label(QLabel())
        self.flow_member_label.setWordWrap(True)
        fm.addWidget(self.flow_member_label, 1)
        self.flow_member_button = button(tr("分類体系で開く"), tr("この個体を「分類体系の編集」で開く（別名・諸元の編集）"), self._open_flow_member)
        fm.addWidget(self.flow_member_button)
        more.addRow(tr("既知の個体"), self.flow_member)
        dock.organization_part.build_flow_organization(more)
        more.addRow(tr("種別"), self.rekind_input)
        more.addRow(self.rekind_levels)
        # 候補の種別 (2026-12-10): what its records were read as (A か B), one click each to 同定 (ui/obs_dock/kind_candidates.py).
        dock.kind_candidates_part.init_flow_candidates(more)
        # 同定 (tsudo 2026-12-05, 判読と同定): a kind changed here is what the thing was found out to be, written back on its
        # records (each keeps its 判読の種別); why (根拠) and how sure (確度) go to the audit log with it (not reviewed).
        self.identify_basis = QLineEdit()
        self.identify_basis.setPlaceholderText(tr("例: 光学画像で艦番号を確認"))
        self.identify_basis.setToolTip(tr("種別を変更したとき、その判断の根拠（監査ログに記録）"))
        self.identify_confidence = QComboBox()
        self.identify_confidence.setToolTip(tr("同定の確度（記録ごとの判読の確度とは別）"))
        more.addRow(tr("同定の根拠"), self.identify_basis)
        more.addRow(tr("同定の確度"), self.identify_confidence)
        # 判読と矛盾: records of the thing read as another branch than the kind typed.
        self.identify_warning = plain_label(QLabel())
        self.identify_warning.setWordWrap(True)
        theme.tint(self.identify_warning, "color: #b45309;")
        self.identify_warning.hide()
        more.addRow(self.identify_warning)
        more.addRow(tr("同一の対象物として統合"), self.merge_select)
        actions = QHBoxLayout()
        actions.addWidget(button(tr("名前・種別の変更"), tr("この対象物のすべての記録の名前・種別（同定）を上の値に変更。記録ごとの判読の種別はそのまま"),
                                 self._rename_chosen))
        actions.addWidget(button(tr("統合"), tr("この対象物の記録を、選択した統合先の対象物の記録に変更（同じ対象物を別々に記録していたとき）"),
                                 dock.one_thing_part.merge_chosen))
        actions.addWidget(button(tr("範囲へ移動"), tr("この対象物の記録すべての範囲へ地図を移動"), lambda: self._fit_flow(self.chosen_flow())))
        self.remove_all_button = button(tr("対象物ごと削除…"), tr(THING_REMOVAL_TIP), self.remove_chosen)
        actions.addWidget(self.remove_all_button)
        more.addRow(actions)
        self.flow_more.opened.connect(lambda on: on and self.render_rekind())
        fl.addWidget(self.flow_more)

    def ask_clear(self, book: ObservationBook) -> Optional[bool]:
        """Asks what to clear: True only the deleted, False everything, None nothing."""
        living_records = len(book.living())
        gone = len(book.records) - living_records
        areas = len(book.areas)
        text = self.tr("{store} の記録を完全に消去（復元不可）\n\n記録 {n} 件（うち削除済み {d} 件）、不可範囲・誤検出 {a} 件"
                       "\n分類体系と参考写真は残る").format(store=book.label, n=len(book.records), d=gone, a=areas)
        box = QMessageBox(QMessageBox.Icon.Warning, self.tr("この PC の記録の消去"), text, parent=self.dock)
        everything = box.addButton(self.tr("すべて消去"), QMessageBox.ButtonRole.DestructiveRole)
        deleted = box.addButton(self.tr("削除済みのみ消去"), QMessageBox.ButtonRole.AcceptRole)
        deleted.setEnabled(gone > 0 or any(a.deleted_at is not None for a in book.areas))
        cancel = box.addButton(self.tr("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        return False if clicked is everything else True if clicked is deleted else None

    def clear_local(self, deleted_only: Optional[bool] = None) -> Optional[tuple[int, int]]:
        """Removes the local records for good, after asking (`deleted_only` given: without asking)."""
        dock = self.dock
        if dock.denied("observations.clear"):
            return None
        book = dock.book
        if book is None or dock.store_set is None or dock.store_set.remote or not book.can_clear():
            return None
        if deleted_only is None:
            deleted_only = self.ask_clear(book)
            if deleted_only is None:
                return None
        dock.form_part.close_form()
        self.chosen = None
        result = dock.do(self.tr("この PC の記録の消去"), lambda b: b.clear(deleted_only))
        dock.images_part.refresh_images()
        return result

    def carry(self, object_id: str, present: bool = True) -> None:
        dock = self.dock
        if not dock.ownership_part.owns(dock.book.current if dock.book else None, lambda: self.carry(object_id, present)):
            return
        if self._typed_thing() == object_id:
            # Its form open with something typed (the class chosen again…): recorded so (tsudo 2026-12-28).
            dock.form_part.submit(present)
            return
        if present and dock.ai_part.carry_found(object_id):
            return  # where the AI found it (ui/obs_dock/ai.py)
        if self.class_first(object_id):
            return
        if dock.holds():
            # Listed now (送信中), sent behind the screen (a slow server, tsudo 2026-11-28).
            dock.hold(lambda b: b.hold_carry(object_id, present))
            return
        dock.do(self.tr("継続の記録"), lambda b: b.carry(object_id, present), watch=True)

    def _typed_thing(self) -> str:
        """The thing carried over whose form is open with something typed in it ('' none)."""
        p = self.dock.form_part.pending
        return p[3].object_id if p is not None and p[2] is None and p[3] is not None and self.dock.images_part.typed() else ""

    def class_first(self, object_id: str) -> bool:
        """A thing without a class (分類なし, an older record's) is not carried over at once: its form opens, asking for one."""
        dock = self.dock
        c = next((x for x in dock.book.carried() if x.source.object_id == object_id), None) if dock.book is not None else None
        if c is None or not dock.book.unclassed(c.source):
            return False
        dock.view_part.open_row(c.source, source=c.source)
        if dock.images_part.form_holds(source=c.source):
            dock.form_part.ask_class(dock.book.kind_problem(dock.form_part.kind_input.text()))
        return True

    def carry_shown(self, view: bool = True) -> Optional[Callable[[CarryOver], bool]]:
        """
        Which carried-over things the list shows (None: all), so 「すべて継続」「すべて消失」 leave the hidden ones alone:
        大分類, 「自分の記録のみ」 and, with `view`, the map's view the list was shown for (in_view.py).
        """
        dock = self.dock
        mine = dock.view_part.my_names() if dock.view_part.mine_only.isChecked() else None
        seen = dock.in_view_part.in_view_now if view else None
        if (not self.class_filter and not mine and seen is None) or dock.book is None:
            return None
        taxa = dock.overlay_part.once("taxonomy", dock.book.taxonomy) if self.class_filter else []
        return lambda c: (not self.class_filter or self.shown_kind(c.source.kind, taxa)) and \
            (not mine or is_mine(c.source.recorded_by, mine)) and (seen is None or seen.carried(c))

    def carry_chosen(self) -> Optional[set[str]]:
        """
        「選択を継続」「選択を消失」 (tsudo 2026-12-11: 「複数行選択してる場合は、選択を継続と、選択を消失に…1行の場合は
        すべてのままで良い」): with two rows or more chosen in the list, the things of the images before and after
        among them (their object ids). None (「すべて継続」「すべて消失」) with one row or none chosen, or none of
        those chosen such a thing (records of this image: their own buttons).
        """
        rows = {i.row() for i in self.dock.table_part.table.selectionModel().selectedRows()}
        if len(rows) < 2:
            return None
        keys = self.dock.table_part.row_keys
        chosen = {keys[r][2:] for r in rows if 0 <= r < len(keys) and keys[r].startswith("c:")}
        return chosen or None

    def _carry_only(self) -> tuple[Optional[Callable[[CarryOver], bool]], bool]:
        """
        What 「すべて継続」「すべて消失」 record: those the list shows (None: all); with several rows chosen, only
        those of them chosen. And whether it is the chosen (「選択を…」).
        """
        shown = self.carry_shown()
        chosen = self.carry_chosen()
        if chosen is None:
            return shown, False
        return (lambda c: c.source.object_id in chosen and (shown is None or shown(c))), True

    def carry_all(self) -> None:
        dock = self.dock
        if not dock.ownership_part.owns(dock.book.current if dock.book else None, self.carry_all):
            return
        only, chosen = self._carry_only()
        typed = self._typed_thing()
        if typed and any(c.source.object_id == typed for c in dock.book.carried() if only is None or only(c)):
            # One of them with its form open and something typed: that one as typed first, then the others.
            dock.form_part.submit()
            if dock.form_part.pending is not None:
                return
            shown = only
            only = lambda c: c.source.object_id != typed and (shown is None or shown(c))  # noqa: E731
            if not any(only(c) for c in dock.book.carried()):
                return
        found = dock.ai_part.found_carried(only)
        dock.do(self.tr("選択を継続") if chosen else self.tr("範囲内を継続") if dock.in_view_part.out_of_view_carried else self.tr("すべて継続"),
                lambda b: b.carry_all(only, found), watch=True)

    def absent_all(self) -> None:
        dock = self.dock
        if not dock.ownership_part.owns(dock.book.current if dock.book else None, self.absent_all):
            return
        only, chosen = self._carry_only()
        # As the button says it: 「…を消失」, 「…を不在」 (things of images after only) or 「…を消失・不在」 (tsudo 2026-12-18).
        dock.do(dock.view_part.absent_all_button.text(), lambda b: b.absent_all(only))

    def mark_unseen(self) -> None:
        """「不可範囲内 n 件を不可に」: the things carried over into a 不可範囲, recorded 不可 (those the list shows)."""
        dock = self.dock
        if not dock.ownership_part.owns(dock.book.current if dock.book else None, self.mark_unseen):
            return
        only = self.carry_shown()
        if dock.holds():
            # Listed 不可 now (送信中), sent behind the screen (tsudo 2026-12-05: 結果を待たず).
            dock.hold(lambda b: b.hold_unseen(only))
            return
        dock.do(self.tr("不可範囲内の不可"), lambda b: b.mark_unseen(only))

    def remove(self, rows: list[Observation]) -> None:
        dock = self.dock
        # On one image: one's 担当 of it (records of several images at once: as a correction, without).
        if not dock.ownership_part.owns(dock.ownership_part.image_of_records(rows), lambda: self.remove(rows), records=rows):
            return
        dock.do(self.tr("記録の削除"), lambda b: b.remove(rows))

    def restore(self, rows: list[Observation]) -> None:
        dock = self.dock
        if not dock.ownership_part.owns(dock.ownership_part.image_of_records(rows), lambda: self.restore(rows)):
            return
        dock.do(self.tr("記録の復元"), lambda b: b.restore(rows), watch=True)

    def remove_areas(self, rows: list[ObsArea]) -> None:
        dock = self.dock
        if not dock.ownership_part.owns(dock.ownership_part.image_of_records(rows), lambda: self.remove_areas(rows)):
            return
        dock.do(self.tr("不可範囲の削除") if all(a.unseen for a in rows) else self.tr("誤検出の削除"), lambda b: b.remove_areas(rows))

    def restore_areas(self, rows: list[ObsArea]) -> None:
        dock = self.dock
        if not dock.ownership_part.owns(dock.ownership_part.image_of_records(rows), lambda: self.restore_areas(rows)):
            return
        dock.do(self.tr("不可範囲の復元") if all(a.unseen for a in rows) else self.tr("誤検出の復元"), lambda b: b.restore_areas(rows))

    def choose(self, object_id: Optional[str]) -> None:
        """
        Shows a thing's flow under the list, and its track on the map (None:
        closes it). A shared store's thing: its whole flow is read first (only
        the records around the images were).
        """
        dock = self.dock
        one_thing_part = dock.one_thing_part
        if object_id != self.chosen:
            self.flow_more.set_open(False)
        self.chosen = object_id or None
        book = dock.book
        if book is not None and book.scoped and self.chosen and (id(book), self.chosen) not in one_thing_part.whole_flows:
            one_thing_part.whole_flows.add((id(book), self.chosen))
            chosen = self.chosen
            dock.do(self.tr("対象物の記録の取得"), lambda b: b.fetch_things([chosen]),
                    failed=lambda _m: one_thing_part.whole_flows.discard((id(book), chosen)), read=True)
        dock.view_part.render()

    def toggle_flow(self, object_id: str) -> None:
        """A row's 「流れ」: its thing's flow shown, or closed when it was shown already."""
        self.choose(None if self.chosen == object_id else object_id)

    def filter_class(self, path: Optional[list[str]]) -> None:
        """Limits the list to a class and below (None: all): 「分類体系の編集」's 「この画像で絞り込み」."""
        self.class_filter = list(path) if path else None
        self.dock.view_part.render()

    def set_class_filter(self, path) -> None:
        self.class_filter = [str(p) for p in path] if isinstance(path, list) and path else None
        self.dock.view_part.render()

    def filter_root(self, root: Optional[str]) -> None:
        """Limits the list to a 大分類 (None: all)."""
        self.class_filter = [root] if root else None
        self.dock.view_part.render()

    def kind_path(self, kind: str, taxa) -> list[str]:
        """A record's kind as a path of the classification (a class's other name → its path)."""
        path = path_of(kind)
        if len(path) == 1 and taxa and not find(taxa, path):
            return list(class_by_name(taxa, path[0]) or path)
        return path

    def shown_kind(self, kind: str, taxa) -> bool:
        """Whether a kind is in the class the lists are limited to."""
        return not self.class_filter or within(kind_of(self.kind_path(kind, taxa)), self.class_filter)

    def render_root_filter(self, taxa) -> None:
        # The classification shown has the kinds records use added, so its roots cover every record.
        roots = [t.path[0] for t in taxa if len(t.path) == 1]
        chosen = self.class_filter[0] if self.class_filter else ""
        if chosen and chosen not in roots:
            roots.append(chosen)
        combo = self.root_filter
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(self.tr("すべて"), "")
        for r in roots:
            combo.addItem(r, r)
        combo.setCurrentIndex(max(0, combo.findData(chosen)))
        combo.blockSignals(False)

    def chosen_flow(self) -> Optional[ObjectFlow]:
        return self.dock.book.flow(self.chosen) if self.dock.book and self.chosen else None

    def _rename_chosen(self) -> None:
        dock = self.dock
        flow = self.chosen_flow()
        if flow is None:
            return
        name = self.rename_input.text().strip() or flow.name
        kind = self.rekind_input.text().strip()
        problem = dock.book.kind_problem(kind) if kind else ""
        if problem:
            dock.say(problem)
            self.rekind_input.setFocus()
            return
        basis, confidence = self.identify_basis.text().strip(), self.identify_confidence.currentData() or ""
        self.identify_basis.clear()
        dock.one_thing_part.rename_thing(flow, name, kind or None, basis, confidence)

    def render_rekind(self) -> None:
        """「この対象物の詳細 ▸ 種別」's levels, for the kind in its field (drawn while the box is open)."""
        dock = self.dock
        if dock.book is None or not self.flow_more.is_open():
            self.rekind_levels.clear()
            return
        self.rekind_levels.render(dock.book.offered_taxonomy(), self.rekind_input.text(), keep=True)
        self._render_flow_member()
        dock.organization_part.render_flow_org()
        self._render_identify()

    def _render_identify(self) -> None:
        """
        「この対象物の詳細」's 同定: its 確度 offered (the store's words), and
        the records whose 判読の種別 is another branch than the kind typed
        (判読と矛盾) said; saving is not stopped (what was read may be wrong).
        """
        dock = self.dock
        flow = self.chosen_flow()
        combo = self.identify_confidence
        words = ["", *(c.label for c in dock.book.vocabulary.confidences)]
        if [combo.itemData(i) for i in range(combo.count())] != words:
            combo.blockSignals(True)
            combo.clear()
            for w in words:
                combo.addItem(w or self.tr("（なし）"), w)
            combo.blockSignals(False)
        typed = kind_of(path_of(self.rekind_input.text().strip()))
        if flow is None or not typed:
            self.identify_warning.hide()
            return
        taxa = dock.overlay_part.once("taxonomy", dock.book.taxonomy)
        reads = [o for o in dock.book.living() if o.object_id == flow.object_id and conflicts_with(read_kind_of(o), typed, taxa)]
        if not reads:
            self.identify_warning.hide()
            return
        kinds = "・".join(dict.fromkeys(read_kind_of(o) for o in reads))
        self.identify_warning.setText(self.tr("判読と矛盾: 記録 {n} 件の判読の種別（{k}）と系統が異なる。変更すると確認での見直しの対象")
                                      .format(n=len(reads), k=kinds))
        self.identify_warning.show()

    def _render_flow_member(self) -> None:
        """「この対象物の詳細 ▸ 既知の個体」: when the thing's name is a known individual's (or one of its other names), its
        class, other names and own specifications on a line."""
        dock = self.dock
        flow = self.chosen_flow()
        hit = dock.book.find_member(flow.name, flow.kind) if dock.book is not None and flow is not None and flow.name else None
        labels = self.flow_member.parentWidget().layout().labelForField(self.flow_member) if self.flow_member.parentWidget() else None
        for w in (self.flow_member, labels):
            if w is not None:
                w.setVisible(hit is not None)
        self._flow_member = hit
        if hit is None:
            return
        taxa = dock.overlay_part.once("taxonomy", dock.book.taxonomy)
        t = find(taxa, hit.path)
        said = t.member(hit.name) if t is not None else None
        others = member_names(t, hit.name, dock.book.known_fields()) if t is not None else []
        parts = [f"{hit.name}（{kind_of(hit.path)}）"]
        if others:
            parts.append(self.tr("別名 {a}").format(a="、".join(others)))
        parts.extend(f"{k} {v}" for k, v in ((said.specs if said else None) or {}).items() if k != "別名" and v)
        if said is not None and said.note:
            parts.append(said.note)
        self.flow_member_label.setText("・".join(parts))
        self.flow_member_button.setVisible(dock.edit_taxonomy is not None and dock.allows("分類体系の編集"))

    def _open_flow_member(self) -> None:
        hit = getattr(self, "_flow_member", None)
        if hit is not None and self.dock.edit_taxonomy is not None:
            self.dock.edit_taxonomy(list(hit.path), hit.name)

    def _rekind_chosen(self, path: list) -> None:
        """A level's button pressed: the kind in the field (nothing saved until 「名前・種別の変更」)."""
        kind, flow = kind_of(path), self.chosen_flow()
        self.rekind_input.setText(kind)
        if flow is not None and self.rename_input.text().strip() in (flow.name, self._followed):
            # The name given after the class is after the new one, as in the form (form.follow_class).
            self._followed = self.dock.book.thing_name(flow.name, flow.kind, kind)
            self.rename_input.setText(self._followed)

    def remove_chosen(self) -> None:
        """「この対象物の詳細」's 「対象物ごと削除…」 (asked first, as everywhere; ui/obs_dock/thing_removal.py)."""
        flow = self.chosen_flow()
        if flow is not None:
            self.dock.thing_removal_part.remove_things([flow.object_id])

    def _fit(self, points: list, buffer_m: float = 200) -> None:
        dock = self.dock
        if not points:
            return
        transform = from_wgs84(dock.canvas.mapSettings().destinationCrs())
        lons = [p[0] for p in points]
        lats = [p[1] for p in points]
        pad = buffer_m / 111_320
        rect = QgsRectangle(min(lons) - pad, min(lats) - pad, max(lons) + pad, max(lats) + pad)
        try:
            dock.canvas.setExtent(transform.transformBoundingBox(rect))
        except Exception:  # noqa: BLE001
            return
        dock.canvas.refresh()

    def _fit_flow(self, flow: Optional[ObjectFlow]) -> None:
        if flow:
            self._fit([(o.lon, o.lat) for o in flow.observations])

    def fit_area(self, area: ObsArea) -> None:
        self._fit(area.ring, 0)

    def center(self, o: Observation) -> None:
        dock = self.dock
        transform = from_wgs84(dock.canvas.mapSettings().destinationCrs())
        try:
            at = transform.transform(o.lon, o.lat)
        except Exception:  # noqa: BLE001
            return
        extent = dock.canvas.extent()
        inner = extent.buffered(-min(extent.width(), extent.height()) * 0.1)
        if not inner.contains(at):
            dock.canvas.setCenter(at)
            dock.canvas.refresh()

    def go_to_record(self, o: Observation, quiet: bool = False) -> bool:
        """Goes to a record's image and centres the map on it (False: its image is not open)."""
        dock = self.dock
        if dock.book is None:
            return False
        entry = next((e for e in dock.book.images if e.id == o.image_id), None)
        if entry is not None and entry is not dock.book.current:
            dock.book.current = entry
            if not dock.images_part.went():
                return False  # (went back to the form's image)
        self.center(o)
        if entry is None:
            if not quiet:
                dock.say(self.tr("画像 {n} は未表示。ダブルクリックで開いて記録を編集").format(n=o.image_name or o.image_id))
            return False
        return True

    def open_record(self, o: Observation) -> None:
        """
        Goes to a record's image and opens it in the form; an image not open
        is opened first (open_image: 開いた画像の履歴, the catalog, else listed
        without its file), tsudo 2026-11-18.
        """
        dock = self.dock
        images_part = dock.images_part
        def form() -> None:
            if dock.book is None or dock.book.current is None or dock.book.current.id != o.image_id:
                return
            self.center(o)
            if not dock.active:
                dock.modes_part.set_active(True)
            # The record as the book has it now (one read elsewhere, 「自分の記録」, may be older).
            now = next((r for r in dock.book.records if r.id == o.id), o)
            if not images_part.form_holds(editing=now) and images_part.let_form_go(self.tr("「{n}」を開く").format(n=images_part.named(now))):
                dock.form_part.open_form(now.lon, now.lat, editing=now)

        if self.go_to_record(o, quiet=True):
            form()
            return
        self.open_image(o.image_id, o.image_name, o.image_time, then=form)

    def open_image(self, image_id: str, name: str = "", image_time: Optional[int] = None,
                   then: Optional[Callable[[], Any]] = None) -> bool:
        """
        A record's image recorded on: gone to when open; else opened (tsudo
        2026-11-18, ダブルクリックで開く): with the files of last time when
        this computer opened it before (after a look), else from the image
        catalog by its id, else (no catalog has it) listed without its file
        with its name and time. `then` runs once the image is the current
        one. True when it was open already.
        """
        images_part = self.dock.images_part
        if self.dock.book is None:
            return False
        if images_part.go_to(image_id):
            if then is not None:
                then()
            return True
        dock = self.dock.catalog() if self.dock.catalog is not None else None

        def opened(_layers: list) -> None:
            # The layers added listed the image (_layers_changed); listed again when that has not run yet.
            if not images_part.go_to(image_id):
                images_part.refresh_images()
                if not images_part.go_to(image_id):
                    return
            # (「…を表示中…」 said while it opened: done now.)
            self.dock.say(self.tr("{n} を表示").format(n=name or image_id))
            if then is not None:
                then()

        def listed() -> None:
            if self.dock.book is None:
                return
            entry = self.dock.book.list_image(image_id, name, image_time)
            if entry is None or not images_part.went():
                return
            if then is not None:
                then()
            self.dock.say(self.tr("{n} は画像カタログにないため、ファイルのない画像として一覧に追加").format(n=name or image_id))

        if dock is None or not hasattr(dock, "open_image_id"):
            listed()
            return False
        self.dock.say(self.tr("{n} を表示中…").format(n=name or image_id))
        dock.open_image_id(image_id, then=opened, missing=listed)
        return False

    def open_reviews(self):
        """「記録の確認」: the review queue of the store recorded on (a window of its own, one per session)."""
        from ..obs_review_dialog import ReviewDialog

        if getattr(self, "reviews_dialog", None) is None:
            self.reviews_dialog = ReviewDialog(self.dock, self.dock)
        self.reviews_dialog.show_again()
        return self.reviews_dialog

    def open_unclassed(self):
        """「分類なしの記録」: those kept without a class, over every image, to give each its class (one window per session)."""
        dock = self.dock
        from ..unclassed_dialog import UnclassedDialog

        if dock.look_only_part.refused():
            return None
        if self.unclassed is None:
            self.unclassed = UnclassedDialog(dock, dock)
        self.unclassed.show_again()
        return self.unclassed

    def open_my_records(self):
        """「自分の記録」: the records one made, across the images (a window of its own, one per session)."""
        from ..my_records_dialog import MyRecordsDialog

        if self.my_records is None:
            self.my_records = MyRecordsDialog(self.dock, self.dock)
        self.my_records.show_again()
        return self.my_records
