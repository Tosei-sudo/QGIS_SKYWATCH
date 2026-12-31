"""
観測記録ドックの「対象物を 1 つに保つ」確認 (core/obs/same_thing.py; tsudo 2026-12-24 「想定外のデータで一貫性が壊れる
可能性があるインプット」, 優先度 高): what the form, 一括編集, 「名前の変更」 and 統合 ask before a thing would become two,
or two things one. Asked only when it would: a name another thing has (written another way too: said under 「対象物」,
taken as that thing unless said otherwise), a 種別 of another 大分類 than the thing's other records, a thing recorded on
the image already. Every question can be left with nothing changed. A part of the dock (part.py).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Optional, Sequence

from qgis.PyQt.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QWidget

from ...core import time_display
from ...core.obs.api import (
    SAID, SPLIT, WHOLE, FormValues, Identified, ObjectFlow, Observation, ThingAcross, get_distance, kind_of, km_text, large_class, same_writing,
    unseen_label,
)
from ..docks import ask_no, ask_which, plain_label
from .common import button
from .part import Part

#: The answers of the question about a second record of a thing on an image.
OVER, SECOND = "over", "second"
#: The answers of the question about a name another thing has (名前の変更).
MERGE, APART = "merge", "apart"
#: From how far (m) on 「既存の記録を更新」 says that the record moves (nearer: the same thing clicked at another spot of it).
MOVED = 50.0


class OneThingPart(Part):
    """観測記録ドックの「対象物を 1 つに保つ」確認."""

    #: The name typed that is said to be another thing than the one written alike ('' none): 「別の対象物にする」.
    apart_name = ""
    #: What the hint under 「対象物」 does when pressed.
    _thing_hint_does: Optional[Callable[[], Any]] = None
    #: The kind the form put in by itself (opened with, or a name's): a name typed after may bring another; one chosen
    #: by the person stays, and the name means a thing of its 大分類.
    kind_brought = ""

    def __init__(self, dock):
        super().__init__(dock)
        self.whole_flows: set[tuple[int, str]] = set()

    # ---- building

    def build_thing_hint(self, f: QFormLayout) -> None:
        """The name typed written another way than a thing's recorded, or one's of another 大分類."""
        self.thing_hint = QWidget()
        hint = QHBoxLayout(self.thing_hint)
        hint.setContentsMargins(0, 0, 0, 0)
        self.thing_hint_label = plain_label(QLabel())
        self.thing_hint_label.setWordWrap(True)
        hint.addWidget(self.thing_hint_label, 1)
        self.thing_hint_button = button("", "", self._thing_hint_pressed)
        hint.addWidget(self.thing_hint_button)
        self.thing_hint.hide()
        f.addRow(self.thing_hint)

    # ---- the name typed in the form ---------------------------------------------------------

    def apart_said(self) -> str:
        """FormValues.apart as the form says it: only for the name it was said of."""
        return SAID if self.apart_name and self.dock.form_part.object_input.text().strip() == self.apart_name else ""

    def flow_typed(self, name: str) -> Optional[ObjectFlow]:
        """The thing recorded that a name typed in the form means, with the kind chosen there (None: none, or said to be another)."""
        dock = self.dock
        if dock.book is None or not name or name == self.apart_name:
            return None
        kind = dock.form_part.kind_input.text().strip()
        flow = dock.book.flow_by_name(name, kind)
        if flow is None and kind and kind == self.kind_brought:
            flow = dock.book.flow_by_name(name)
        return flow

    def member_typed(self, name: str) -> Optional[Any]:
        """The known individual a name typed in the form stands for: one of the 大分類 chosen there first, else any other."""
        dock = self.dock
        if dock.book is None or not name:
            return None
        return dock.book.find_member(name, dock.form_part.kind_input.text().strip()) or dock.book.find_member(name)

    def may_bring(self, path: Sequence[str]) -> bool:
        """Whether a known individual's name typed brings its class (`path`): not over another 大分類 chosen by the person."""
        kind = self.dock.form_part.kind_input.text().strip()
        return not kind or kind == self.kind_brought or large_class(kind) == path[0]

    def render_thing_hint(self) -> None:
        """Under 「対象物」: the thing the name typed is taken for when it is written another way, or one of that name of another 大分類."""
        dock = self.dock
        form_part = dock.form_part
        name = form_part.object_input.text().strip()
        p, text, button, does = form_part.pending, "", "", None
        if dock.book is not None and p is not None and name:
            known = p[2] or p[3] or form_part.picked_source()
            flow = self.flow_typed(name)
            if name == self.apart_name:
                flow = dock.book.flow_by_name(name, form_part.kind_input.text().strip())
                if flow is not None:
                    text, button = self.tr("「{t}」は「{n}」とは別の対象物として記録").format(t=name, n=flow.name), self.tr("同じ対象物にする")
                    does = lambda: self._say_apart("")  # noqa: E731
            elif flow is not None and flow.name != name and same_writing(flow.name, name) and (known is None or known.object_id != flow.object_id):
                text = self.tr("「{t}」は記録済みの対象物「{n}」（{k}・記録 {c} 件）として記録").format(
                    t=name, n=flow.name, k=flow.kind, c=len(flow.observations))
                button, does = self.tr("別の対象物にする"), lambda: self._say_apart(name)
            elif flow is None and form_part.kind_input.text().strip():
                other = dock.book.flow_by_name(name)
                if other is not None and large_class(other.kind) != large_class(form_part.kind_input.text()) \
                        and (known is None or known.object_id != other.object_id):
                    text = self.tr("「{n}」は{r}の対象物にもある（大分類が異なるため、別の対象物として記録）").format(n=other.name, r=large_class(other.kind))
                    button, does = self._use_button(other.name, other.kind)
                hit = self.member_typed(name)
                if not text and hit is not None and not self.may_bring(hit.path):
                    # A known individual of another 大分類, not recorded yet: its class is not put over the one chosen.
                    text = self.tr("「{n}」は{r}の既知の個体にもある（大分類が異なるため、別の対象物として記録）").format(n=hit.name, r=hit.path[0])
                    button, does = self._use_button(hit.name, kind_of(hit.path))
        self._thing_hint_does = does
        self.thing_hint_label.setText(text)
        self.thing_hint_button.setText(button)
        self.thing_hint.setVisible(bool(text))

    def _thing_hint_pressed(self) -> None:
        if self._thing_hint_does is not None:
            self._thing_hint_does()

    def _say_apart(self, name: str) -> None:
        """The name typed said to be another thing than the one written alike ('': the same one again)."""
        self.apart_name = name
        self.dock.form_part.object_typed(chosen=True)

    def _use_button(self, name: str, kind: str) -> tuple[str, Callable[[], None]]:
        """The hint's button (text, what it does) for the one of that name of another 大分類."""
        return self.tr("{r}の「{n}」にする").format(r=large_class(kind), n=name), lambda: self._use_thing(name, kind)

    def _use_thing(self, name: str, kind: str) -> None:
        """The one of that name of another 大分類 meant after all: its class with it."""
        form_part = self.dock.form_part
        form_part.object_input.setText(name)
        form_part.kind_input.setText(kind)
        form_part.object_typed(chosen=True)

    # ---- before the form is saved -----------------------------------------------------------

    def whole_thing_first(self, values: FormValues, editing: Optional[Observation], source: Optional[Observation],
                          then: Callable[[], Any]) -> bool:
        """
        Whether the records of the form's thing are here to be asked about: a shared store's (only those around the image
        are) read first when its 大分類 changes, or a thing carried over is given an individual's name (that one's records
        too), and `then` run after (the form still open).
        """
        dock = self.dock
        form_part = dock.form_part
        book, known = dock.book, editing or source
        if book is None or not book.scoped or known is None:
            return True
        kind, name = book.said_kind(values, editing), book.form_identifies(values, editing, source)
        if not name and large_class(kind) == large_class(known.kind):
            return True
        key = (id(book), f"{known.object_id} {name}".strip())
        if key in self.whole_flows:
            return True
        self.whole_flows.add(key)
        opened = form_part.pending

        def after(_read=None) -> None:
            if form_part.pending is not None and form_part.pending == opened:
                then()

        def failed(_message: str) -> None:
            # Asked with the records there are; read again next time.
            after()
            self.whole_flows.discard(key)

        def read(b) -> Any:
            if name:
                b.flow_by_name(name, kind, ask=True)
            return b.fetch_things([known.object_id])

        dock.do(self.tr("対象物の記録の取得"), read, after, failed=failed, read=True)
        return False

    def one_thing(self, image, values: FormValues, editing: Optional[Observation],
                  source: Optional[Observation]) -> Optional[tuple[FormValues, Optional[Observation], Optional[Observation]]]:
        """
        What the form says, with the answers to what it would do to its thing: (values, the record changed, the thing
        carried over) to save; None: 入力に戻る.
        """
        book = self.dock.book
        across = book.form_across(values, editing, source)
        if across is not None:
            said = self.ask_across([across], book.said_kind(values, editing))
            if not said:
                return None
            values = replace(values, across=said)
        named = book.form_identified(image.id, values, editing, source) if image is not None else None
        if named is not None:
            said = self.ask_identified(named)
            if not said:
                return None
            if said == WHOLE:
                values = replace(values, across=WHOLE)
        twin = book.form_twice(image.id, values, editing, source) if image is not None else None
        if twin is not None:
            said = self.ask_twice(twin, editing is None)
            if not said:
                return None
            if said == OVER:
                return book.typed_over(twin, values), twin, None
            values = replace(values, twice=SAID)
        return values, editing, source

    def ask_across(self, things: Sequence[ThingAcross], kind: str, chosen: str = "") -> str:
        """
        Records (`chosen`: the words for them, else the form's) given another 大分類 than the other ones of their things: WHOLE (theirs too), SPLIT (things of
        their own) or '' (nothing changed).
        """
        first, root = things[0], large_class(kind)
        rest = sum(a.rest for a in things)
        lines = [self.tr("「{n}」の他の記録 {c} 件は「{w}」").format(n=first.name, c=first.rest, w=first.was)]
        if len(things) > 1:
            lines.append(self.tr("（ほか {n} の対象物も、未選択の記録が別の大分類）").format(n=len(things) - 1))
        lines += ["", self.tr("すべての記録を変更: 他の記録 {c} 件の種別も「{k}」に").format(c=rest, k=kind),
                  self.tr("別の対象物に分ける: {t}のみを新しい対象物（{r}）にし、他の記録はそのまま").format(t=chosen or self.tr("この記録"), r=root)]
        return ask_which(self.dock, self.tr("対象物の大分類"), "\n".join(lines),
                         [(WHOLE, self.tr("すべての記録を変更")), (SPLIT, self.tr("別の対象物に分ける"))], self._back_text())

    def ask_identified(self, named: Identified) -> str:
        """
        A thing carried over given an individual's name (book.form_identified): WHOLE (it is that one: 継続, its other
        records too), APART (that one is there now, it is not) or '' (nothing recorded).
        """
        lines = [self.tr("前後の画像の「{w}」を「{n}」として記録").format(w=named.was, n=named.name), ""]
        if named.others:
            lines.append(self.tr("同じ対象物として継続: 「{w}」の記録 {c} 件も「{n}」（記録 {m} 件）にまとめる（元に戻すには 1 件ずつ修正が必要）").format(
                w=named.was, c=named.records, n=named.name, m=named.others))
        else:
            lines.append(self.tr("同じ対象物として継続: 「{w}」の記録 {c} 件の名前も「{n}」に変更").format(w=named.was, c=named.records, n=named.name))
        lines.append(self.tr("別の対象物として記録: 「{w}」の記録はそのまま（白抜きの印も残る）").format(w=named.was))
        return ask_which(self.dock, self.tr("対象物の継続"), "\n".join(lines),
                         [(WHOLE, self.tr("同じ対象物として継続")), (APART, self.tr("別の対象物として記録"))], self._back_text())

    def ask_twice(self, twin: Observation, new: bool) -> str:
        """A thing recorded on the image already: OVER (`new`: that record changed instead), SECOND, or '' (nothing recorded)."""
        state = unseen_label(twin.unseen) if twin.unseen else twin.activity if twin.present else self.tr("いない")
        what = "・".join(x for x in (state, twin.recorded_by, time_display.text(twin.updated_at)) if x)
        lines = [self.tr("「{n}」はこの画像に記録済み（{w}）").format(n=twin.object_name, w=what), ""]
        choices = []
        if new:
            lines.append(self.tr("既存の記録を更新: 新しい記録は作成せず、記録済みの 1 件をこの入力で更新") + self._moved(twin))
            choices.append((OVER, self.tr("既存の記録を更新")))
        lines.append(self.tr("2 件目として記録: 同じ対象物の記録が 1 画像に 2 件になる（点検の注意に表示）"))
        choices.append((SECOND, self.tr("2 件目として記録")))
        return ask_which(self.dock, self.tr("記録済みの対象物"), "\n".join(lines), choices, self._back_text())

    def _moved(self, twin: Observation) -> str:
        """How far the record there goes to where the form is ('' about the same place): said before it is taken elsewhere."""
        at = self.dock.form_part.pending
        away = get_distance((twin.lon, twin.lat), at[:2]) if at is not None else 0
        return self.tr("（場所も約 {d} 離れたこの位置へ移動）").format(d=km_text(away)) if away >= MOVED else ""

    def _back_text(self) -> str:
        """The button that changes nothing: back to the form, when it is open."""
        return self.tr("入力に戻る") if self.dock.form_part.pending is not None else ""

    # ---- 一括編集 -------------------------------------------------------------------------------

    def bulk_across(self, ids: Sequence[str], values: dict, outcome: Any) -> Any:
        """A 一括編集 held back (some of the things would be of two 大分類): asked which, and made again so."""
        said = self.ask_across(outcome.across, values["kind"], self.tr("選択した記録"))
        return self.dock.table_part.apply_bulk(list(ids), values, said) if said else None

    # ---- 「名前・種別の変更」 -------------------------------------------------------------------

    def rename_thing(self, flow: ObjectFlow, name: str, kind: Optional[str], basis: str = "", confidence: str = "") -> None:
        """A thing renamed (and its kind changed) in all its records; a name another thing has asked about first."""
        def rename(apart: bool = False) -> None:
            self.dock.do(self.tr("名前の変更"), lambda b: b.rename(flow.object_id, name, kind, basis, confidence, apart))

        def asked(other: Optional[ObjectFlow]) -> None:
            said = self.ask_taken(other, name) if other is not None else APART
            if said == MERGE:
                self.merge_things(flow, other)
            elif said == APART:
                rename(apart=other is not None)

        if name == flow.name and (kind is None or large_class(kind) == large_class(flow.kind)):
            rename()
            return
        # (A shared store is asked: the thing of that name may not be among the records read.)
        self.dock.fetch(self.tr("名前の確認"), lambda b: b.who_has(flow.object_id, name, kind), asked)

    def ask_taken(self, other: ObjectFlow, name: str) -> str:
        """A name another thing has: MERGE (the two are one), APART (two things of that name) or '' (取消)."""
        text = "\n".join([
            self.tr("「{n}」は他の対象物（{k}・記録 {c} 件）の名前").format(n=other.name, k=other.kind, c=len(other.observations)), "",
            self.tr("統合: 同じ対象物として 1 つにまとめる（元に戻すには 1 件ずつ修正が必要）"),
            self.tr("別の対象物のまま変更: 「{n}」という対象物が 2 つになる").format(n=name)])
        return ask_which(self.dock, self.tr("名前の変更"), text, [(MERGE, self.tr("統合")), (APART, self.tr("別の対象物のまま変更"))])

    # ---- 統合 -----------------------------------------------------------------------------------

    def merge_chosen(self) -> None:
        """The thing shown made one with the one chosen in 「統合」 (asked)."""
        dock = self.dock
        flow, into = dock.records_part.chosen_flow(), dock.records_part.merge_select.currentData()
        if flow is None or not into:
            return
        other = dock.book.flow(into)
        if other is None:
            return
        text = self.tr("「{a}」の記録 {n} 件を「{b}」に統合。元に戻すには 1 件ずつ修正が必要").format(
            a=flow.name, n=len(flow.observations), b=dock.records_part.merge_select.currentText())
        both = self.both_on(flow, other)
        if both:
            text += "\n" + self.tr("両方の記録がある画像が {n} 枚（統合すると、同じ対象物の記録が 1 画像に 2 件。どちらかの削除が必要）").format(n=both)
        if ask_no(dock, self.tr("統合"), text, yes=self.tr("統合")):
            self.merge_things(flow, other)

    def merge_things(self, flow: ObjectFlow, into: ObjectFlow) -> None:
        """`flow`'s records made `into`'s (already asked)."""
        self.dock.records_part.chosen = into.object_id
        self.dock.do(self.tr("統合"), lambda b: b.merge(flow.object_id, into.object_id))

    def may_merge(self, flow: ObjectFlow, other: ObjectFlow) -> bool:
        """Whether two things may be one: of the same 大分類 (or one without a class)."""
        a, b = large_class(flow.kind), large_class(other.kind)
        return flow.object_id != other.object_id and (not a or not b or a == b)

    def both_on(self, flow: ObjectFlow, other: ObjectFlow) -> int:
        """How many images both things are recorded on (one thing twice there, once merged)."""
        return len({o.image_id for o in flow.observations if o.image_id} & {o.image_id for o in other.observations})
