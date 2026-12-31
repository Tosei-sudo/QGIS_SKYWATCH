"""
記録フォームの「見分け方」 (tsudo 2026-12-30, docs/features/knowledge.md 「QGIS の画面」): under the class's field, how many articles of
ナレッジ there are for the class chosen (or the 候補の種別: whether one compares them), and the window beside the dock with them
(ui/knowledge_window.py), which follows the form. The row is there while the settings file has ナレッジ, with none to read too, so
that the buttons of the levels under it never move. And 「実例としてナレッジに追加…」 of a record (ui/knowledge_example.py).

A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Any, Optional

from qgis.PyQt.QtCore import QPoint, QRect
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from .. import theme
from ...core.obs.api import Observation, ObservedImage, path_of
from ..docks import plain_tip
from ..form_section import FormSection
from ..knowledge_article import colours, why_text
from .part import Part

#: 「見分け方」 while an article compares the candidates: (in a light QGIS, in a dark one) of the text, the ground.
MARKED = (("#9a3412", "#fff7e8"), ("#fbbf24", "#3a2c12"))
#: The articles named in the tooltip.
TIP_MOST = 8
#: Of the thing recorded, this much on every side is left uncovered by the window (px).
AROUND = 90


class KnowledgePart(Part):
    """観測記録ドックの記録フォームの「見分け方」."""

    #: An 試験 of 判読の練習 runs (ui/exercise_run.py): nothing to read with it.
    withheld = False
    #: 「〜に決める」 pressed: the form is being filled.
    _deciding = False

    def init_knowledge(self, section: FormSection) -> None:
        self.knowledge_row = QWidget()
        self.knowledge_row.setObjectName("obsKnowledge")
        line = QHBoxLayout(self.knowledge_row)
        line.setContentsMargins(0, 0, 0, 0)
        self.knowledge_button = QToolButton()
        self.knowledge_button.setObjectName("obsKnowledgeOpen")
        self.knowledge_button.setText(self.tr("見分け方"))
        # (Its height as it is without a frame of its own: the levels under it stay where they are.)
        self.knowledge_button.setFixedHeight(self.knowledge_button.sizeHint().height())
        self.knowledge_button.clicked.connect(lambda _on=False: self.open_knowledge())
        line.addWidget(self.knowledge_button)
        self.knowledge_note = QLabel()
        line.addWidget(self.knowledge_note)
        line.addStretch(1)
        section.add(self.knowledge_row)
        self.knowledge_row.hide()

    def port(self) -> Any:
        """ナレッジ (ui/ports.KnowledgePort), None without its tables in the settings file."""
        port = self.dock.knowledge() if self.dock.knowledge is not None else None
        return port if port is not None and port.usable else None

    # ---- in the form -----------------------------------------------------------------------------------

    def form_opened(self) -> None:
        """The form opened: the index read again when it is old (ナレッジ's `changed` draws the row again)."""
        port = self.port()
        if port is not None:
            port.shelf.want()

    def form_closed(self) -> None:
        port = self.port()
        if port is not None:
            port.form_closed()

    def withhold_knowledge(self, on: bool) -> None:
        """An 試験 begins (the window closed, 「見分け方」 not to be pressed) or is over."""
        self.withheld = on
        port = self.port()
        if on and port is not None:
            port.close_window()
        self.render_knowledge()

    def _asked(self) -> tuple[tuple, str, tuple]:
        """What the form says now: (the 種別 to look for, the individual's name, the candidates [(種別, 個体名)])."""
        form_part = self.dock.form_part
        kind = form_part.kind_input.text().strip()
        cands = tuple((c.kind, c.member) for c in self.dock.kind_candidates_part.form_cands)
        if len(cands) > 1:
            return tuple(dict.fromkeys(k for k, _member in cands)), "", cands
        return ((kind,) if kind else ()), form_part.typed_member(path_of(kind)) or "" if kind else "", ()

    def render_knowledge(self) -> None:
        """「見分け方 n」 as the form is now, and the window following it."""
        port = self.port()
        self.knowledge_row.setVisible(port is not None)
        if port is None or self.dock.form_part.pending is None or self._deciding:
            return
        kinds, member, _cands = self._asked()
        hits = [] if self.withheld else port.shelf.fitting(kinds, member)
        # (「ナレッジ n」 when all there is are 要領 and ルール.)
        articles = [port.shelf.article(h["article"]) or {} for h in hits]
        word = self.tr("見分け方") if not hits or any(a.get("kind") == "IDENTIFY" for a in articles) else self.tr("ナレッジ")
        self.knowledge_button.setText(f"{word} {len(hits)}" if hits else word)
        self.knowledge_button.setEnabled(bool(hits))
        both = bool(hits) and hits[0]["why"] == "BOTH"
        ink, ground = MARKED[theme.is_dark()]
        theme.tint(self.knowledge_button, f"QToolButton {{ color: {ink}; background: {ground}; border: 2px solid #d97706; border-radius: 4px;"
                                          " padding: 1px 6px; font-weight: bold; }" if both else "")
        self.knowledge_note.setText(self.tr("この {n} つを比べる記事あり").format(n=len(kinds)) if both else "")
        theme.tint(self.knowledge_note, f"color: {colours()['orange']};")
        self.knowledge_button.setToolTip(self._knowledge_tip(port, kinds, hits, articles))
        port.follow(self._title(), kinds, member, self._both(kinds), self._choice())

    def _knowledge_tip(self, port: Any, kinds: tuple, hits: list, articles: list) -> str:
        if self.withheld:
            return self.tr("試験中は使用不可")
        if not kinds:
            return self.tr("分類を選択すると、その分類の見分け方・要領・ルールの記事の数を表示")
        if not hits:
            shelf = port.shelf
            return self.tr("この分類の記事なし") if shelf.read else plain_tip(shelf.error or self.tr("読み込み中…"))
        lines = [f"{a.get('title') or ''}（{why_text(h, '', self._both(kinds))}）" for h, a in zip(hits, articles)]
        more = [self.tr("ほか {n} 件").format(n=len(lines) - TIP_MOST)] if len(lines) > TIP_MOST else []
        return plain_tip("\n".join([self.tr("押すと横の画面で開く"), *lines[:TIP_MOST], *more]))

    def _title(self) -> str:
        path = path_of(self.dock.form_part.kind_input.text())
        return self.tr("見分け方: {c}").format(c=path[-1]) if path else self.tr("見分け方")

    def _both(self, kinds: tuple) -> str:
        return self.tr("候補の {n} つを比較").format(n=len(kinds))

    def _choice(self) -> tuple:
        """The form for the window: (the class, the individual, the candidates, how one is chosen)."""
        kinds, member, cands = self._asked()
        return (self.dock.form_part.kind_input.text().strip(), member, cands, self.decide_kind)

    def open_knowledge(self) -> None:
        """「見分け方 n」: the window beside the dock."""
        port = self.port()
        if port is not None and not self.withheld:
            kinds, member, _cands = self._asked()
            port.open_class(self._title(), kinds, member, self._both(kinds), self._choice(), beside=self.dock, clear=self._thing_on_screen())

    def _thing_on_screen(self) -> Optional[QRect]:
        """Where on the screen the thing being recorded is (the article is read while looking at it), None off the map shown."""
        dock, pending = self.dock, self.dock.form_part.pending
        if pending is None or pending[0] is None or not dock.canvas.isVisible():
            return None
        at = dock.overlay.to_pixel(pending[0], pending[1]).toPoint()
        around = QRect(at.x() - AROUND, at.y() - AROUND, 2 * AROUND, 2 * AROUND).intersected(dock.canvas.rect())
        return around.translated(dock.canvas.mapToGlobal(QPoint(0, 0))) if dock.canvas.rect().contains(at) else None

    def decide_kind(self, kind: str, member: str = "") -> None:
        """「〜に決める」: that class (or individual) in the form, as its button there; no candidates any more."""
        form_part, cands = self.dock.form_part, self.dock.kind_candidates_part
        if form_part.pending is None:
            return
        cands.cands_button.setChecked(False)
        # (The window follows once it is all done: between the two the class is the candidates' common one.)
        self._deciding = True
        try:
            if cands.form_cands:
                cands.clear_kind_candidates()
            if member:
                form_part.put_member(member)
                form_part.settle_held()
            else:
                form_part.choose_kind(path_of(kind))
        finally:
            self._deciding = False
        self.render_knowledge()

    # ---- 実例に追加 --------------------------------------------------------------------------------------

    def can_add_example(self, o: Optional[Observation]) -> bool:
        """Whether a record can be put into an article: seen on an image, not deleted."""
        port = self.port()
        return port is not None and not self.withheld and o is not None and o.present and not o.unseen and o.deleted_at is None and bool(o.image_id)

    def add_example(self, o: Observation) -> Any:
        """「実例としてナレッジに追加…」 of a record: its window."""
        if not self.can_add_example(o):
            return None
        dock = self.dock

        def image() -> Optional[ObservedImage]:
            return next((i for i in dock.book.images if i.id == o.image_id), None) if dock.book is not None else None

        return self.port().add_example(o, image, lambda then: dock.records_part.open_image(o.image_id, o.image_name, o.image_time, then), dock.say)
