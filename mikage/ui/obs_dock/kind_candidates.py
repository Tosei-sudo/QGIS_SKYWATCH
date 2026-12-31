"""
記録フォームの「候補の種別」 (tsudo 2026-12-10, 「A か B か分からない」; core/obs/candidates.py): a record read as one of
a few classes or known individuals. Ctrl held (a pen's button too) or 「候補」 pressed, a click on a class's or an
individual's button adds it to the candidates or takes it off; the rows stay on what was clicked, so a person goes
on to its neighbours or down the levels (a candidate under or above another takes its place: 護衛艦 then あさぎり型).
The kind is the candidates' common class (written in 「種別」); the row 「候補の種別:」 lists them (× takes one off).
A plain click chooses one kind as before, and the candidates go (as a kind typed, or one that comes with a name).

A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QApplication, QFormLayout, QHBoxLayout, QLabel, QToolButton, QWidget

from .. import theme
from ...core.obs.api import (
    CANDIDATE_OUTSIDE, CANDIDATES_MAX, KindCandidate, Observation, candidate_names, candidate_state, candidates_json, candidates_of,
    common_kind, find, kind_of, open_candidates, path_of, same_candidate_root, toggled_candidates,
)
from ..flow_layout import FlowLayout
from ..form_section import FormSection
from ..kind_levels import KindLevels, chip_button
from ..docks import plain_tip
from .part import Part


class KindCandidatesPart(Part):
    """観測記録ドックの記録フォームの「候補の種別」."""

    #: The candidates in the form (a list being made may have one), and whether the form says them (opened with them, or
    #: changed since: sent as they are, "[]" for none; else '' and a record changed keeps its own while its kind stays).
    form_cands: tuple = ()
    _cands_said = False
    #: The kind the levels show while there are candidates (the class clicked last), and the kind they make.
    cands_view = ""
    cands_kind = ""
    #: What the row says once (a candidate refused: another 大分類, too many).
    _cands_note = ""
    #: A record's candidates not shown (settled or found out to be another: kept as they are while its kind stays).
    _cands_past: tuple = ()

    def init_kind_candidates(self, section: FormSection) -> None:
        """The kind's field with 「候補」 after it, then the row of the candidates (in the form's 「分類」)."""
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.dock.form_part.kind_input, 1)
        self.cands_button = QToolButton()
        self.cands_button.setObjectName("obsKindCandidatesMode")
        self.cands_button.setText(self.tr("候補"))
        self.cands_button.setCheckable(True)
        self.cands_button.setToolTip(self.tr(
            "A か B か不明なとき: 押している間は、種別・個体のボタンを押すと候補に追加（再度押すと解除）\n"
            "Ctrl を押しながら（ペンのボタン 1 を Ctrl に割り当てている場合はそのボタンでも）押しても同じ。候補は同じ大分類の中で {n} つまで。\n"
            "種別は候補に共通の上の分類になる").format(n=CANDIDATES_MAX))
        line.addWidget(self.cands_button)
        section.set_field(row)
        self.cands_box = QWidget()
        self.cands_box.setObjectName("obsKindCandidates")
        self.cands_layout = FlowLayout(self.cands_box)
        section.add(self.cands_box)
        self.cands_box.hide()

    def wire_kind_candidates(self) -> None:
        """The levels' clicks while picking candidates (once the levels are made)."""
        self.dock.form_part.kind_levels.picking = self.picking_candidates
        self.dock.form_part.kind_levels.candidate.connect(lambda path: self.toggle_kind_candidate(kind_of(path)))

    def picking_candidates(self) -> bool:
        """Whether a click on a class's or an individual's button says a candidate: 「候補」 pressed or Ctrl held."""
        if self.dock.book is None or not self.dock.book.keeps_candidates():
            return False
        held = QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier
        return self.cands_button.isChecked() or bool(held)

    # The form opened, saved, restored.

    def open_kind_candidates(self, editing: Optional[Observation], source: Optional[Observation]) -> None:
        """A record's (or the thing carried over's) candidates while not settled; those settled or found out to be another
        are not offered again (the record keeps them as they are, a line says what they were)."""
        known = editing or source
        self.cands_button.setChecked(False)
        self._cands_note = ""
        keeps = self.dock.book is not None and self.dock.book.keeps_candidates()
        self.cands_button.setVisible(keeps)
        self.form_cands = tuple(open_candidates(known)) if keeps and known is not None else ()
        self._cands_said = bool(self.form_cands)
        self._cands_past = tuple(known.candidates) if keeps and editing is not None and not self.form_cands else ()
        self.cands_kind = known.kind if self.form_cands else ""
        self.cands_view = self.cands_kind

    def restore_kind_candidates(self, said: str) -> None:
        """The candidates as typed (a form restored: a save that did not go through, a draft)."""
        if said.strip():
            self.form_cands = tuple(candidates_of(said))
            self._cands_said = True
            self.cands_kind = self.dock.form_part.kind_input.text()
            self.cands_view = self.cands_view or self.cands_kind

    def candidates_said(self) -> str:
        """FormValues.candidates: the candidates as JSON ("[]" none) once the form says them, else ''."""
        if self.dock.book is None or not self.dock.book.keeps_candidates() or not self._cands_said:
            return ""
        return candidates_json(self.form_cands) or "[]"

    # Changed.

    def toggle_kind_candidate(self, kind: str, member: str = "") -> None:
        """A class (or a known individual of it) added to the candidates, or taken off when it is one of them. The first one
        starts with the kind chosen (and the individual in 「対象物」) as the other."""
        dock = self.dock
        if dock.book is None:
            return
        c = KindCandidate(kind_of(path_of(kind)), member=member)
        cands = list(self.form_cands)
        if not cands:
            now = dock.form_part.kind_input.text().strip()
            if path_of(now):
                typed = dock.form_part.typed_member(path_of(now))
                cands = [KindCandidate(kind_of(path_of(now)), member=typed or "")]
                if cands[0].key() == c.key():
                    # The one chosen Ctrl+clicked: a list of it alone, to go on with.
                    self._set_kind_candidates(tuple(cands), view=kind)
                    return
        if not same_candidate_root(cands, c):
            self._cands_note = self.tr("候補は同じ大分類の中のみ")
            self.render_kind_candidates()
            return
        out = toggled_candidates(cands, c)
        if len(out) > CANDIDATES_MAX:
            self._cands_note = self.tr("候補は {n} つまで").format(n=CANDIDATES_MAX)
            self.render_kind_candidates()
            return
        added = any(o.key() == c.key() for o in out)
        self._set_kind_candidates(out, view=kind if added else self.cands_view or kind_of(path_of(kind)[:-1]))

    def set_kind_candidates(self, cands) -> None:
        """The candidates said at once (「すべて候補に」, scripts): those of one 大分類, at most CANDIDATES_MAX."""
        out: list[KindCandidate] = []
        for c in candidates_of(list(cands)):
            if same_candidate_root(out, c):
                out = list(toggled_candidates(out, c)) if not any(o.key() == c.key() for o in out) else out
        self._set_kind_candidates(tuple(out[:CANDIDATES_MAX]), view=common_kind(out) if len(out) > 1 else "")

    def clear_kind_candidates(self) -> None:
        """「候補をやめる」: no candidates (the kind stays as it is)."""
        self._set_kind_candidates((), view="")

    def _set_kind_candidates(self, cands: tuple, view: str) -> None:
        form_part = self.dock.form_part
        self.form_cands = tuple(cands)
        self._cands_said = True
        self._cands_note = ""
        self._cands_past = ()
        if self.form_cands:
            kind = common_kind(self.form_cands) if len(self.form_cands) > 1 else self.form_cands[0].kind
            self.cands_kind = kind
            self.cands_view = view or kind
            # A new record's 「対象物」 naming one of the individuals: it is not known to be that one.
            p = form_part.pending
            name = form_part.object_input.text().strip()
            if p is not None and p[2] is None and len(self.form_cands) > 1 and any(c.member and c.member == name for c in self.form_cands):
                form_part.object_input.setText("")
                form_part.object_said = ""
                form_part.render_member_hint("", None)
            form_part.kind_input.setText(kind)
        else:
            self.cands_kind = ""
            self.cands_view = ""
        form_part.kind_changed()
        form_part.settle_held()

    def _drop_kind_candidates(self) -> bool:
        """The kind no longer the candidates' (typed, chosen with a plain click, brought by a name): they go. Whether they did."""
        if not self.form_cands or self.dock.form_part.kind_input.text().strip() == self.cands_kind:
            return False
        self.form_cands = ()
        self._cands_said = True
        self.cands_kind = ""
        self.cands_view = ""
        return True

    def kind_view(self) -> str:
        """The kind the levels show: the class clicked last while there are candidates, else the kind."""
        self._drop_kind_candidates()
        return self.cands_view if self.form_cands and self.cands_view else self.dock.form_part.kind_input.text()

    # Drawn.

    def render_kind_candidates(self) -> None:
        """「候補の種別:」 and the candidates (× takes one off, 「やめる」 all), marked 「？」 on their buttons; a record's own
        settled ones as a line; nothing without them."""
        dock = self.dock
        self.cands_layout.clear()
        cands = self.form_cands
        if not cands and not self._cands_past and not self._cands_note:
            self.cands_box.hide()
            return
        self.cands_layout.addWidget(QLabel(self.tr("候補の種別:")))
        for c in cands:
            tip = self.tr("{c}\n押すと候補から除外").format(c=c.text())
            b = chip_button(f"{dock.book.class_names.candidate(c)} ×", tip, lambda c=c: self.toggle_kind_candidate(c.kind, c.member))
            b.setCheckable(False)
            self.cands_layout.addWidget(b)
        if cands:
            if len(cands) < 2:
                more = QLabel(self.tr("（Ctrl を押しながらもう 1 つ）"))
                theme.tint(more, "color: #6b7280;")
                self.cands_layout.addWidget(more)
            stop = QToolButton()
            stop.setText(self.tr("すべて解除"))
            stop.setToolTip(self.tr("候補をすべて解除（種別は現在のまま）"))
            stop.clicked.connect(lambda _on=False: self.clear_kind_candidates())
            self.cands_layout.addWidget(stop)
        elif self._cands_past:
            o = dock.form_part.pending[2] if dock.form_part.pending is not None else None
            state = candidate_state(o) if o is not None else ""
            past = QLabel(self.tr("{names}（{state}）").format(
                names=candidate_names(self._cands_past, names=dock.book.class_names), state=state or "決着"))
            past.setToolTip(self.tr("判読時の候補。同定で種別が確定（{s}）。種別を変更すると候補は消去").format(
                s=self.tr("候補にない種別") if state == CANDIDATE_OUTSIDE else self.tr("候補のどれか")))
            theme.tint(past, "color: #6b7280;")
            self.cands_layout.addWidget(past)
        if self._cands_note:
            note = QLabel(self._cands_note)
            theme.tint(note, "color: #b45309;")
            self.cands_layout.addWidget(note)
            self._cands_note = ""
        self.cands_box.show()

    def mark_kind_candidates(self, member_chips: list) -> None:
        """The candidates' buttons in the levels and the individuals' row marked 「？」."""
        kinds = {c.kind for c in self.form_cands if not c.member}
        if kinds:
            self.dock.form_part.kind_levels.mark(kinds, self.tr("候補（押すと除外）"))
        members = {c.member for c in self.form_cands if c.member}
        for m, b in member_chips:
            try:
                if m in members and not b.text().startswith(KindLevels.CANDIDATE_MARK):
                    b.setText(KindLevels.CANDIDATE_MARK + b.text())
                    b.setChecked(False)
            except RuntimeError:
                pass

    def member_candidate(self, name: str, at: Optional[list]) -> bool:
        """An individual's button while picking candidates: it added or taken off (True), else False (chosen as before)."""
        dock = self.dock
        if not self.picking_candidates() or dock.book is None:
            return False
        if at is None:
            hit = dock.book.find_member(name)
            at = list(hit.path) if hit is not None else path_of(dock.form_part.kind_input.text())
        if find(dock.book.taxonomy(), at) is None:
            return False
        self.toggle_kind_candidate(kind_of(at), name)
        return True

    def all_size_candidates(self) -> None:
        """「すべて候補に」: the 長さからの候補 offered as the candidates."""
        offered = list(getattr(self.dock.form_part, "size_offered", []) or [])
        self.set_kind_candidates([KindCandidate(c.kind, member=c.member or "") for c in offered])

    # 「この対象物の詳細」: the candidates its records were read with, one click each to 同定.

    def init_flow_candidates(self, more: QFormLayout) -> None:
        """The row 「候補の種別」 of 「この対象物の詳細」 (under 種別; shown while the thing's records have candidates)."""
        self.flow_cands = QWidget()
        self.flow_cands.setObjectName("obsFlowCandidates")
        self.flow_cands_layout = FlowLayout(self.flow_cands)
        self.flow_cands_note = QLabel()
        self.flow_cands_note.setWordWrap(True)
        theme.tint(self.flow_cands_note, "color: #6b7280;")
        more.addRow(self.tr("候補の種別"), self.flow_cands)
        more.addRow(self.flow_cands_note)
        for w in (self.flow_cands, more.labelForField(self.flow_cands), self.flow_cands_note):
            if w is not None:
                w.hide()

    def render_flow_candidates(self, rows: list) -> None:
        """The thing's records' candidates (each once), with how many records were read so and what became of them; a
        click on one puts it in 「種別」 (an individual's name in 「名前」), saved with 「名前・種別の変更」 (同定)."""
        self.flow_cands_layout.clear()
        self.flow_cands_note.hide()
        label = self.flow_cands.parentWidget().layout().labelForField(self.flow_cands) if self.flow_cands.parentWidget() else None
        cands: dict = {}
        counts: dict = {}
        states = []
        for o in rows:
            if o.deleted_at is not None or not o.candidates:
                continue
            states.append(candidate_state(o))
            for c in o.candidates:
                cands.setdefault(c.key(), c)
                counts[c.key()] = counts.get(c.key(), 0) + 1
        for w in (self.flow_cands, label):
            if w is not None:
                w.setVisible(bool(cands))
        if not cands:
            return
        for key, c in cands.items():
            b = QToolButton()
            b.setText(self.tr("{c} に同定").format(c=self.dock.book.class_names.candidate(c)))
            b.setToolTip(plain_tip(self.tr("{c}（記録 {n} 件の候補）\n押すと種別{name}に入力。保存は「名前・種別の変更」").format(
                c=c.text(), n=counts[key], name=self.tr("と名前") if c.member else "")))
            b.clicked.connect(lambda _on=False, c=c: self.identify_as(c))
            self.flow_cands_layout.addWidget(b)
        state = "・".join(f"{s} {states.count(s)} 件" for s in dict.fromkeys(states))
        status = QLabel(self.tr("（{s}）").format(s=state))
        theme.tint(status, "color: #6b7280;")
        self.flow_cands_layout.addWidget(status)

    def identify_as(self, c: KindCandidate) -> None:
        """A candidate chosen in 「この対象物の詳細」: its class in 「種別」 (an individual: its name in 「名前」; when that
        individual's records are another thing's, that thing chosen to 統合 into)."""
        dock = self.dock
        records_part = dock.records_part
        records_part.rekind_input.setText(c.kind)
        self.flow_cands_note.hide()
        if not c.member or dock.book is None:
            return
        records_part.rename_input.setText(c.member)
        flow = records_part.chosen_flow() if hasattr(records_part, "chosen_flow") else None
        other = dock.book.flow_by_name(c.member, c.kind)
        if other is None or flow is None or other.object_id == flow.object_id:
            return
        at = records_part.merge_select.findData(other.object_id)
        if at >= 0:
            records_part.merge_select.setCurrentIndex(at)
        self.flow_cands_note.setText(self.tr("「{m}」の記録が別の対象物として登録済み。同じ対象物なら「統合」（統合先に選択済み）").format(m=c.member))
        self.flow_cands_note.show()
