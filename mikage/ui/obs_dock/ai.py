"""
観測記録ドックの AI の結果 (tsudo 2026-12-24: 「AI結果ドックから観測記録ドックに移す感じになってるけど、これを観測記録
ドックで完結したい」): the AI results of the image recorded on (ui/ai_results_feed.py), in the list and on the map of
the records themselves. A thing of the images before and after an AI result is matched to (aiContinuation) says
「AI 一致 0.96・8 m」 in 出どころ and is drawn where the AI found it, in green when the match is sure and the score is
high; one no result is near says 「AI 該当なし」; the results left are rows and marks of their own (「AI 新規」, violet).
「継続」 of a matched thing records it where the AI found it, with its AI columns; 「記録」 a new one, 「誤検出」 not a
thing. A click on one opens the form with what the AI says filled in. The rest (読み直し, the lowest score, 追加学習) is
in 「AI ▾」. Where the settings file says so (`aiContinuation.checkScore`), the surest matches are 継続 in 「点検して完了」,
after its window listed them (check_matches, carry_checked). A part of ObservationDock (ui/observation_dock.py).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QCursor
from qgis.PyQt.QtWidgets import QInputDialog, QMenu

try:
    from qgis.PyQt.QtGui import QAction, QActionGroup
except ImportError:  # Qt 5
    from qgis.PyQt.QtWidgets import QAction, QActionGroup

from ...core import time_display
from ...core.obs.api import CONTINUED_AT_CHECK, AiMatch, CarryOver, Observation, km_text, origin_label, origin_text, path_of, score_text
from ..ai_results_feed import BY_HAND, AiResultsFeed
from ..docks import ask_no, plain_tip
from ..obs_overlay import AI_COLOR, AI_SURE_COLOR, Mark
from .overlay import mark_shape

#: More new results than this are asked about before they are recorded at once.
ASK_OVER = 20
#: New results listed at most (the surest; the rest are counted on a line), and labelled on the map.
ROWS_MAX = 300
#: The choices of 「確信度の下限」 and 「確認不要の確信度」 (another: 数値で指定).
LEAST_CHOICES = (0.0, 0.3, 0.5, 0.7, 0.8, 0.9)
SURE_CHOICES = (0.6, 0.7, 0.8, 0.9, 0.95)


@dataclass
class AiLook:
    """The image's AI results as the dock shows them now (rows: the feed's)."""
    #: Whether the results are the image's recorded on.
    on: bool = False
    #: Whether they can be recorded here (the roles in use, the layer's AI columns).
    records: bool = False
    #: The things of the images before and after a result is matched to (surely, or chosen by hand): object id → row.
    matched: dict[str, int] = field(default_factory=dict)
    #: Those of them to stand out: matched without asking, by a result as sure as 「確認不要の確信度」 (where the settings
    #: file has them 継続 in 「点検して完了」: those, `settled`).
    sure: set[str] = field(default_factory=set)
    #: Those 「点検して完了」 has 継続 by itself (`aiContinuation.checkScore`).
    settled: set[str] = field(default_factory=set)
    #: The things a result may be, not surely: object id → row.
    maybe: dict[str, int] = field(default_factory=dict)
    #: The results that are none of the things known, the surest first.
    new: list[int] = field(default_factory=list)
    #: The records of the image a result (not recorded) is where: record id → row.
    seen: dict[str, int] = field(default_factory=dict)
    #: The things no result is near (「AI 該当なし」): only those of a 大分類 there are results of.
    none: set[str] = field(default_factory=set)


class AiPart:
    """観測記録ドックの AI の結果."""

    #: The image's AI results (features/observations.py connects them; None: a dock without them).
    feed: Optional[AiResultsFeed] = None
    #: The AI result the form is open with (core/ai_results.ImportEntry), None for none.
    form_found: Optional[Any] = None
    #: The image last drawn; the results to ask for it, with those the feed had then (None: asked for, or nothing to ask).
    _ai_image = ""
    _ai_wanted: Optional[tuple] = None
    #: What the list was last drawn for (the feed's version).
    _ai_drawn = -1
    #: The feed's signals come from the dock itself (it draws them now).
    _ai_quiet = False
    #: The result 「次の要確認へ」 went to: its tag, and its place among those to look at.
    _ai_looking: Optional[tuple[str, int]] = None
    #: The results last chosen in their layer for the rows chosen in the list.
    _ai_chose: Optional[list[int]] = None
    #: The results as last drawn (and what for), used until something changes.
    _ai_kept: Optional[tuple] = None

    # ---- following the results ------------------------------------------------------------

    def follow_ai(self, feed: Optional[AiResultsFeed]) -> None:
        """The AI results shown with the records (None: none, those shown before let go)."""
        if self.feed is not None:
            for signal, slot in self._ai_signals(self.feed):
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
        self.feed = feed
        self._ai_image = ""
        if feed is not None:
            for signal, slot in self._ai_signals(feed):
                signal.connect(slot)
        self._ai_changed()

    def _ai_signals(self, feed: AiResultsFeed) -> list[tuple]:
        return [(feed.listed, self._ai_changed), (feed.judged, self._ai_changed), (feed.imageChanged, self._ai_changed),
                (feed.said, self._ai_changed), (feed.placed, self._ai_changed), (feed.chosenChanged, self._ai_picked),
                (feed.arrived, self._ai_arrived)]

    def _ai_changed(self, *_said) -> None:
        """Something of the results changed: shown a moment later, once (a list read says so several times)."""
        if not self._ai_quiet:
            self._ai_timer.start(0)

    def _ai_arrived(self) -> None:
        """
        Results came for an image opened (or a detection run ended): the dock comes with them, as a tab behind when
        another dock of the same tabs is in front (being worked in).
        """
        if self.isVisible():
            return
        main = self.parentWidget()
        try:
            behind = any(d.isVisible() for d in main.tabifiedDockWidgets(self)) if main is not None else False
        except (AttributeError, RuntimeError):
            behind = False
        self.show()
        if not behind:
            self.raise_()

    def _ai_picked(self) -> None:
        """Results chosen in their layer on the map (QGIS's own selection): their rows chosen in the list."""
        if self._ai_quiet or not self._ai_now().on:
            return
        keys = self._ai_keys(self.feed.selected_rows())
        if keys:
            self.show_row(keys[0])
            self._choose_rows(set(keys))

    def _ai_keys(self, rows: Iterable[int]) -> list[str]:
        """The keys of these results in the list as it is: a matched one's its thing's, those not listed left out."""
        look, feed = self._ai_now(), self.feed
        things = {row: thing for thing, row in look.matched.items()}
        keys = [f"c:{things[r]}" if r in things else f"r:{feed.rows[r][1].tag}" for r in rows if r < len(feed.rows)]
        return [k for k in keys if k in self._row_keys]

    def _ai_choose(self) -> None:
        """
        The results of the rows chosen in the list, chosen in their layer too (its class put right there, or deleted).
        What the person chose in the layer is let go of only for another result chosen here.
        """
        look = self._ai_now()
        if self._ai_quiet or not look.on:
            return
        feed, keys = self.feed, self._chosen_rows()[0]
        rows = sorted({row for row in (look.matched.get(k[2:]) if k.startswith("c:") else self._ai_row(k[2:]) if k.startswith("r:") else None
                                       for k in keys) if row is not None})
        before = feed.selected_rows()
        if set(self._ai_keys(rows)) == set(self._ai_keys(before)) or not rows and before != self._ai_chose:
            return
        self._ai_quiet = True
        try:
            feed.choose(rows)
        finally:
            self._ai_quiet = False
        self._ai_chose = rows

    def _ai_due(self) -> None:
        """What is to be done about the results now: read for the image come to, or shown as they are."""
        feed, book = self.feed, self.book
        image = book.current if book is not None else None
        if feed is None or image is None:
            return
        wanted, self._ai_wanted = self._ai_wanted, None
        if wanted == (image.id, feed.image_id) and not feed.withheld and (feed.sources() or feed.watched):
            # (Not when the results moved on to another image by themselves meanwhile.)
            feed.load(image.id)
            return
        if feed.version != self._ai_drawn:
            self.render()
        else:
            self._render_ai_bar()

    def _follow_ai(self, book, image) -> None:
        """As the dock is drawn: the matches as the records are now; the results of an image just come to asked for."""
        feed = self.feed
        if feed is None:
            return
        if image.id != self._ai_image:
            self._ai_image = image.id
            if feed.image_id != image.id:
                self._ai_wanted = (image.id, feed.image_id)
                self._ai_timer.start(0)
        if feed.image_id == image.id:
            self._ai_quiet = True
            try:
                feed.follow_book(self._carried_now(book))
            finally:
                self._ai_quiet = False
        self._ai_drawn = feed.version

    def _ai_now(self) -> AiLook:
        """The results as shown, worked out once when the dock is drawn (asked again after: as drawn)."""
        image = self.book.current if self.book is not None else None
        key = (self.feed.version, self.feed.image_id, image.id if image is not None else "") if self.feed is not None else None
        if getattr(self, "_memo", None) is None and self._ai_kept is not None and self._ai_kept[0] == key:
            return self._ai_kept[1]
        look = self._once("ai", self._ai_look)
        self._ai_kept = (key, look)
        return look

    def _ai_look(self) -> AiLook:
        look = AiLook()
        feed, book = self.feed, self.book
        image = book.current if book is not None else None
        if feed is None or image is None or feed.withheld or feed.image_id != image.id:
            return look
        look.on = True
        look.records = self.allows("ai_results.import") and not book.ai_missing()
        taxa = self._once("taxonomy", book.taxonomy)
        carried = [c.source for c in self._carried_now(book)]
        there = {o.object_id for o in carried}
        roots: dict[str, str] = {}

        def root_of(kind: str) -> str:
            if kind not in roots:
                roots[kind] = (self.kind_path(kind, taxa) or [""])[0]
            return roots[kind]

        found: set[str] = set()
        for row, (_source, r) in enumerate(feed.rows):
            e = feed.seen(row)
            if e is None:
                continue
            found.add(root_of(e.kind))
            if r.tag in feed.imported or r.tag in feed.rejected:
                continue
            here = feed.recorded.get(row)
            if here is not None:
                look.seen.setdefault(here.id, row)
                continue
            source = feed.chosen_carry(row)
            if source is None or source.object_id not in there or source.object_id in look.matched:
                look.new.append(row)
                continue
            look.matched[source.object_id] = row
            auto = feed.continued[row].pick
            if auto is None or auto.object_id != source.object_id or r.score is None:
                continue
            if look.records and feed.check_score(row) is not None:
                if feed.settles(row, source):
                    look.settled.add(source.object_id)
                    look.sure.add(source.object_id)
            elif r.score >= feed.sure:
                look.sure.add(source.object_id)
        look.new.sort(key=lambda row: -(feed.rows[row][1].score if feed.rows[row][1].score is not None else -1.0))
        near: dict[str, float] = {}
        for row in look.new:
            c = feed.continued.get(row)
            if c is None or feed.picks.get(feed.rows[row][1].tag) == "":
                continue  # said to be none of them
            for o in c.options:
                if o.object_id in there and o.object_id not in look.matched and o.distance < near.get(o.object_id, float("inf")):
                    near[o.object_id] = o.distance
                    look.maybe[o.object_id] = row
        look.none = {o.object_id for o in carried
                     if o.object_id not in look.matched and o.object_id not in look.maybe and root_of(o.kind) in found - {""}}
        return look

    def _ai_lists(self) -> bool:
        """Whether the image has AI results (or something they are read from): shown with the records."""
        return self._ai_now().on and bool(self.feed.total or self.feed.reading or self.feed.sources())

    def _ai_row(self, tag: str) -> Optional[int]:
        """The feed's row of a result (its tag), None when it is no longer listed."""
        feed = self.feed
        return next((i for i, (_s, r) in enumerate(feed.rows) if r.tag == tag), None) if feed is not None else None

    def _ai_new_shown(self, view: bool = True) -> list[int]:
        """The new results the list shows (大分類; 「自分の記録のみ」: none; `view`: those the map shows)."""
        look, feed = self._ai_now(), self.feed
        if not look.new or self.mine_only.isChecked():
            return []
        rows = look.new
        if self.class_filter:
            taxa = self._once("taxonomy", self.book.taxonomy)
            rows = [r for r in rows if self._shown_kind(feed.seen(r).kind, taxa)]
        test = self._in_view_now if view else None
        return rows if test is None else [r for r in rows if test.found(f"r:{feed.rows[r][1].tag}", feed.seen(r))]

    # ---- the list ------------------------------------------------------------------------

    def _ai_origin(self, source: Observation) -> tuple[str, str]:
        """「出どころ」 of a thing of the images before and after: what the AI says of it here, and the cell's tip."""
        look, feed = self._ai_now(), self.feed
        if not look.on:
            return "", ""
        tr, thing = self.tr, source.object_id
        row = look.matched.get(thing)
        word, tip = tr("AI 一致"), ""
        if row is None:
            row, word = look.maybe.get(thing), tr("AI 候補")
        if row is None:
            if thing not in look.none:
                return "", ""
            return tr("AI 該当なし"), tr("この対象物の近くに AI の結果なし（消失か、AI の見落とし）") + (
                tr("\n確信度 {s} 未満の結果は除外中（AI ▾ の「確信度の下限」）").format(s=score_text(feed.least)) if feed.least > 0 else "")
        option, e = feed.option(row, thing), feed.seen(row)
        text = "・".join(x for x in (score_text(feed.rows[row][1].score), km_text(option.distance) if option is not None else "") if x)
        how = tr("この対象物と一致。「継続」で AI の位置・大きさで記録。そのままでも「点検して完了」の一覧に出て、継続になる（活動・備考は付かない）") \
            if thing in look.settled else tr("この対象物と一致。「継続」で AI の位置・大きさで記録") if word == tr("AI 一致") else \
            tr("この対象物かもしれない結果（別の行に「AI 新規」としても表示）")
        if word == tr("AI 一致") and not look.records:
            how = tr("この対象物と一致")
        rule = option.rule if option is not None else None
        why = ""
        if rule is not None and not rule.default:
            why = tr("継続の判定のルール「{r}」に当てはまる").format(r=rule.text) if thing in look.matched else \
                tr("継続の判定のルール「{r}」に当てはまるが、紛らわしいものがある").format(r=rule.text)
        tip = "\n".join(x for x in (origin_text(e.ai), "・".join(option.reasons) if option is not None else "", why, how) if x)
        return f"{word} {text}".strip(), tip

    def _ai_origin_here(self, o: Observation) -> str:
        """「出どころ」 of a record of this image made by a person: 「AI 一致 0.93」 when a result is there too."""
        look = self._ai_now()
        row = look.seen.get(o.id)
        return self.tr("AI 一致 {s}").format(s=score_text(self.feed.rows[row][1].score)).strip() if row is not None else ""

    def _ai_rows(self, rows: list[int], extra: list, measure: Callable) -> None:
        """The new results in the list, the surest first."""
        tr, feed, look = self.tr, self.feed, self._ai_now()
        for row in rows[:ROWS_MAX]:
            e, r = feed.seen(row), feed.rows[row][1]
            actions = []
            if look.records:
                actions.append((tr("記録"), tr("AI の結果のとおりに、新しい対象物として記録（行を押すと、直してから記録）"),
                                lambda t=r.tag: self.record_found([t])))
                if self._ai_options(row):
                    actions.append((tr("継続…"), tr("前後の画像の対象物の継続として記録（選ぶ）"), lambda t=r.tag: self._ask_continue(t)))
                actions.append((tr("誤検出"), tr("誤検出として記録（追加学習では背景として学習。記録した誤検出の行を削除すると取り消し）"),
                                lambda t=r.tag: self.reject_found([t])))
            self._row(self._laid([e.object or tr("AI 新規"), feed.kind_text(row), e.activity, *extra, measure(e), e.note, origin_label(e.ai), "",
                       time_display.text(r.detected_at) if r.detected_at is not None else "", ""]),
                      lambda t=r.tag: self.open_found(t), style="ai", buttons=self._small(*actions) if actions else None, key=f"r:{r.tag}")
            building = feed.building_at.get(r.tag)
            self._origin_tip("\n".join(x for x in (origin_text(e.ai), tr("{n}（{id}）の中。記録すると、その建物の記録になる").format(
                n=building.label, id=building.id) if building is not None else "") if x))
        if len(rows) > ROWS_MAX:
            self._row([tr("ほか {n} 件（AI ▾ の「確信度の下限」で絞り込み可能）").format(n=len(rows) - ROWS_MAX)], style="ai")

    def _ai_options(self, row: int) -> list:
        """The things of the images before and after a new result may be (not those matched to another), nearest first."""
        c, look = self.feed.continued.get(row), self._ai_now()
        there = {x.source.object_id for x in self._carried_now(self.book)}
        return [o for o in c.options if o.object_id in there and o.object_id not in look.matched] if c is not None else []

    def _ai_chosen(self) -> list[str]:
        """The new results chosen in the list (their tags)."""
        keys = self._row_keys
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [keys[r][2:] for r in rows if 0 <= r < len(keys) and keys[r].startswith("r:")]

    # ---- 「AI」 under 「すべて継続」 -----------------------------------------------------------

    def _build_ai_menu(self) -> None:
        """「AI ▾」: what is done with the results less often than recording them."""
        tr, menu = self.tr, self.ai_menu
        menu.setToolTipsVisible(True)

        def action(text: str, tip: str, slot: Callable[[], Any]) -> QAction:
            a = menu.addAction(text)
            a.setToolTip(tip)
            a.triggered.connect(lambda _on=False: slot())
            return a

        self.ai_again_action = action(tr("最新を取得"), tr("この画像の AI の結果を取得し直す"), self.reload_ai)
        self.ai_least_menu = menu.addMenu("")
        self.ai_least_menu.menuAction().setToolTip(tr("これより低い結果は一覧と地図から除外（確信度のない結果は常に表示）"))
        self.ai_least_menu.aboutToShow.connect(lambda: self._fill_scores(self.ai_least_menu, LEAST_CHOICES, self.feed.least, self.feed.set_least))
        self.ai_sure_menu = menu.addMenu("")
        self.ai_sure_menu.menuAction().setToolTip(tr("これ以上の一致は緑で表示し、要確認に含めない"))
        self.ai_sure_menu.aboutToShow.connect(lambda: self._fill_scores(self.ai_sure_menu, SURE_CHOICES, self.feed.sure, self.feed.set_sure))
        menu.addSeparator()
        self.ai_carry_action = action("", tr("AI と一致した前後の画像の対象物だけを、AI の位置・大きさで継続として一括記録（一覧に表示中のもの。不可範囲内を除く）"),
                                      self.carry_matched)
        self.ai_next_action = action("", tr("要確認（未処理で、確信度が「確認不要」未満）のうち、確信度の最も低い結果を選んで地図で表示"), self.next_found)
        menu.addSeparator()
        self.ai_train_action = action(tr("確認結果で追加学習…"), tr("この画像と、検出に使った学習済みモデル（あれば追加学習の元に）で「AI 学習（物体検出）」を開く"),
                                      lambda: self.feed.open_training())
        menu.aboutToShow.connect(self._render_ai_menu)

    def _render_ai_menu(self) -> None:
        feed, tr = self.feed, self.tr
        if feed is None:
            return
        self.ai_least_menu.setTitle(tr("確信度の下限（{s}）").format(s=score_text(feed.least) if feed.least > 0 else tr("なし")))
        self.ai_sure_menu.setTitle(tr("確認不要の確信度（{s}）").format(s=score_text(feed.sure)))
        records = self._ai_now().records
        matched, left = len(self._ai_matched_rows()), len(self._ai_to_look())
        self.ai_carry_action.setText(tr("AI の一致を継続（{n} 件）").format(n=matched))
        self.ai_carry_action.setEnabled(matched > 0)
        self.ai_carry_action.setVisible(records)
        self.ai_next_action.setText(tr("次の要確認へ（残り {n} 件）").format(n=left))
        self.ai_next_action.setEnabled(left > 0)
        self.ai_train_action.setVisible(self.allows("ai_results.train"))

    def _fill_scores(self, menu: QMenu, choices: Iterable[float], now: float, choose: Callable[[float], None]) -> None:
        """A score's choices: the usual ones, the one set now, and any other typed."""
        menu.clear()
        group = QActionGroup(menu)
        for value in sorted({*choices, round(now, 2)}):
            a = menu.addAction(score_text(value) if value > 0 else self.tr("なし"))
            a.setCheckable(True)
            a.setChecked(abs(value - now) < 0.005)
            a.triggered.connect(lambda _on=False, v=value: choose(v))
            group.addAction(a)
        menu.addSeparator()
        menu.addAction(self.tr("数値で指定…"), lambda: self._ask_score(menu.title(), now, choose))

    def _ask_score(self, title: str, now: float, choose: Callable[[float], None]) -> None:
        value, ok = QInputDialog.getDouble(self, title, self.tr("確信度（0〜1）"), now, 0.0, 1.0, 2)
        if ok:
            choose(value)

    def _render_ai_bar(self) -> None:
        """「AI 一致 12・新規 3」 with 「新規を記録」 and 「AI ▾」, while the image has results (or something they are read from)."""
        tr, feed, look = self.tr, self.feed, self._ai_now()
        on = self._ai_lists()
        self.ai_box.setVisible(on)
        if not on:
            return
        shown, hidden, _text = getattr(self, "_carry_now", ([], [], ""))
        carried = [c.source for c in shown]
        matched = sum(1 for o in carried if o.object_id in look.matched)
        settled = len({o.object_id for o in carried if o.object_id in look.settled} - {c.source.object_id for c in hidden})
        none = sum(1 for o in carried if o.object_id in look.none)
        new, everywhere = self._ai_new_shown(), self._ai_new_shown(view=False)
        failed = tr("（一部は取得に失敗）") if feed.problems and feed.total else ""
        if feed.reading:
            text = tr("AI の結果を取得中")
        elif not feed.total:
            text = tr("AI の結果の取得に失敗") if feed.problems else tr("AI の結果なし")
        elif not (look.matched or look.new):
            text = tr("AI の結果はすべて記録済み") + failed
        else:
            out = len(everywhere) - len(new)
            # Those of the image there are none of are left out (everything carried over: 「AI 新規 2」).
            said = [tr("一致 {m}").format(m=matched) + (tr("（点検で継続 {k}）").format(k=settled) if settled else "")] if look.matched else []
            said += [tr("新規 {n}").format(n=len(new))] if look.new or not said else []
            said += [tr("該当なし {k}").format(k=none)] if none else []
            text = "AI " + "・".join(said) + (tr("（範囲外の新規 {k}）").format(k=out) if out else "") + failed
        self.ai_label.setText(text)
        green = tr("緑は、このまま「点検して完了」を押すと一覧に出て継続になるもの") if feed.checks() else \
            tr("緑は確信度 {s} 以上").format(s=score_text(feed.sure))
        self.ai_label.setToolTip(plain_tip(tr("AI 一致: 前後の画像の対象物と一致した結果（{green}）\n新規: どの対象物とも一致しない結果\n"
                                              "該当なし: 近くに AI の結果のない対象物（消失か、AI の見落とし）").format(green=green)
                                           + (f"\n\n{feed.status}" if feed.status else "")))
        chosen = self._ai_chosen()
        several = len(chosen) > 1
        self.ai_record_button.setVisible(look.records and bool(new))
        self.ai_record_button.setText(tr("選択を記録") if several else tr("範囲内の新規を記録") if len(everywhere) > len(new) else tr("新規を記録"))
        self.ai_record_button.setToolTip(tr("一覧で選んだ「AI 新規」だけを、新しい対象物として一括記録") if several else
                                         tr("一覧に表示中の「AI 新規」を、新しい対象物として一括記録（{n} 件）").format(n=len(new)))

    def reload_ai(self) -> None:
        """「最新を取得」."""
        if self.feed is not None and self.feed.image_id:
            self.feed.load(self.feed.image_id, again=True)

    # ---- recording ------------------------------------------------------------------------

    def _ai_matched_rows(self) -> list[int]:
        """The results matched to the things the list shows (not those in a 不可範囲)."""
        carried, hidden, _text = getattr(self, "_carry_now", ([], [], ""))
        look, out = self._ai_now(), {id(c) for c in hidden}
        return [look.matched[c.source.object_id] for c in carried if id(c) not in out and c.source.object_id in look.matched]

    def carry_matched(self) -> list:
        """「AI の一致を継続」: the things the AI found again, recorded where it found them."""
        return self.feed.import_rows(self._ai_matched_rows(), watch=True) if self.feed is not None else []

    def _carry_found(self, object_id: str) -> bool:
        """「継続」 of a thing matched to a result: recorded where the AI found it. False: none, carried over as it was."""
        look = self._ai_now()
        row = look.matched.get(object_id)
        if row is None or not look.records:
            return False
        self.feed.import_rows([row], then=self._judged([self.feed.rows[row][1].tag]), watch=True)
        return True

    def _found_carried(self, only: Optional[Callable[[CarryOver], bool]]) -> dict[str, Any]:
        """For 「すべて継続」 (book.carry_all): what the AI says of the things it keeps, by object id."""
        look = self._ai_now()
        if not look.matched or not look.records:
            return {}
        rows = [look.matched[c.source.object_id] for c in self._carried_now(self.book)
                if c.source.object_id in look.matched and (only is None or only(c))]
        return {e.carry.object_id: e for _row, e in self.feed.entries(rows)[0] if e.carry is not None}

    # ---- 「点検して完了」 (tsudo 2026-12-24: 「一覧を見てから継続」) -----------------------------------

    def check_matches(self, image_id: str, carried: Sequence[CarryOver]) -> tuple[list[AiMatch], str]:
        """
        What of the things of the images before and after (`carried`) the AI's results settle in the 点検 of an image
        (`feed.settles`, not in its 不可範囲), and what the 点検 could not look at ("" for nothing).
        """
        feed, book = self.feed, self.book
        if feed is None or feed.withheld or feed.image_id != image_id or not feed.checks() or \
                not self.allows("ai_results.import") or book.ai_missing():
            return [], ""
        if feed.reading:
            return [], self.tr("AI の一致による継続（AI の結果を取得中）")
        self._ai_quiet = True
        try:
            feed.follow_book(list(carried))
        finally:
            self._ai_quiet = False
        left = {c.source.object_id for c in carried} - {c.source.object_id for c in book.unseen_carried(list(carried), image_id)}
        out: dict[str, AiMatch] = {}
        for row in feed.continued:
            source, e = feed.chosen_carry(row), feed.seen(row)
            if source is None or e is None or source.object_id not in left or source.object_id in out or not feed.settles(row, source):
                continue
            r, option = feed.rows[row][1], feed.option(row, source.object_id)
            out[source.object_id] = AiMatch(source.object_id, source.id, r.tag, source.object_name, source.kind, r.score, option.distance, e.lon, e.lat)
        return list(out.values()), ""

    def carry_checked(self, image_id: str, matches: Sequence[AiMatch], then: Callable[[], None], failed: Callable[[str], None],
                      again: Callable[[], None]) -> None:
        """
        What the person let through in the 点検's list recorded as 継続 (点検で自動継続: nobody looked at each), then `then`;
        `failed` with why it was not saved. `again`: the results or the records changed while the list was looked at (what
        it said does not hold): the 点検 once more.
        """
        feed, book = self.feed, self.book
        carried = book.carried_for(image_id)
        now, _unread = self.check_matches(image_id, carried)
        open_things = {c.source.object_id for c in carried}
        same = {(m.object_id, m.result) for m in now}
        # (Recorded meanwhile, by oneself or someone else: nothing left to do for it.)
        wanted = {m.object_id: m for m in matches if m.object_id in open_things}
        if any((m.object_id, m.result) not in same for m in wanted.values()):
            self.say(self.tr("AI の結果か記録が変わったため、点検をやり直し"))
            again()
            return
        if not wanted:
            then()
            return
        tags = {m.result for m in wanted.values()}
        made, _skipped, _wrong = feed.entries([i for i, (_s, r) in enumerate(feed.rows) if r.tag in tags])
        made = [(row, e) for row, e in made if e.carry is not None and e.carry.object_id in wanted]
        for _row, e in made:
            e.ai = replace(e.ai, continuation=CONTINUED_AT_CHECK)
        entries = [e for _row, e in made]

        def after(saved) -> None:
            if not saved:
                failed(book.status)
                return
            feed.mark_recorded(made, saved)
            then()

        self.do(self.tr("AI の一致を継続"), lambda b: b.add_many(entries, image=image_id, done=self.tr("AI の一致で {n} の対象物を継続").format(n=len(entries))),
                after, failed=failed)

    def show_match(self, m: AiMatch) -> None:
        """One chosen in the 点検's list: the map on where the AI found it, its row chosen."""
        self._center_on(m.lon, m.lat)
        self.show_row(f"c:{m.object_id}")

    def record_new(self, ask: bool = True) -> list:
        """「新規を記録」 (those the list shows), 「選択を記録」 with several chosen: many asked about first."""
        if self.feed is None:
            return []
        chosen = self._ai_chosen()
        tags = chosen if len(chosen) > 1 else [self.feed.rows[r][1].tag for r in self._ai_new_shown()]
        if ask and len(tags) > ASK_OVER and not ask_no(
                self, self.ai_record_button.text(), self.tr("AI 新規 {n} 件を、新しい対象物として記録").format(n=len(tags)), yes=self.tr("記録")):
            return []
        return self.record_found(tags)

    def record_found(self, tags: Iterable[str]) -> list:
        """「記録」 of new results: each a new thing, as the AI says."""
        tags = list(tags)
        rows = [r for r in map(self._ai_row, tags) if r is not None]
        return self.feed.import_rows(rows, then=self._judged(tags), watch=True) if rows else []

    def reject_found(self, tags: Iterable[str]) -> list:
        """「誤検出」 of results: the area around each recorded as wrong."""
        tags = list(tags)
        rows = [r for r in map(self._ai_row, tags) if r is not None]
        return self.feed.reject_rows(rows, then=self._judged(tags)) if rows else []

    def continue_found(self, tag: str, object_id: str) -> list:
        """A result recorded as the 継続 of a thing chosen by hand."""
        self.feed.pick(tag, object_id)
        return self.record_found([tag])

    def _fill_continue(self, menu: QMenu, tag: str) -> None:
        row = self._ai_row(tag)
        for o in self._ai_options(row) if row is not None else []:
            a = menu.addAction(o.text, lambda o=o: self.continue_found(tag, o.object_id))
            a.setToolTip("・".join(o.reasons))

    def _ask_continue(self, tag: str) -> None:
        """「継続…」 of a new result: the things it may be, in a menu under the pointer."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        self._fill_continue(menu, tag)
        self._continue_menu = menu
        menu.popup(QCursor.pos())

    def unmatch(self, object_ids: Iterable[str]) -> None:
        """「AI の一致を外す」: the results matched to these things are new ones (the things as they were)."""
        look = self._ai_now()
        for thing in object_ids:
            row = look.matched.get(thing)
            if row is not None:
                self.feed.pick(self.feed.rows[row][1].tag, "")
        self.render()

    def _ai_actions(self, menu: QMenu) -> bool:
        """What the list's right-click offers of the AI for the rows chosen; whether there is any."""
        look, feed, tr = self._ai_now(), self.feed, self.tr
        if not look.on or not look.records:
            return False
        tags = self._ai_chosen()
        things = [k[2:] for k in self._chosen_rows()[0] if k.startswith("c:")]
        matched = [t for t in things if t in look.matched]
        maybe = [t for t in things if t in look.maybe]
        if tags:
            menu.addAction(tr("AI の結果を記録（{n} 件）").format(n=len(tags)), lambda: self.record_found(tags))
            row = self._ai_row(tags[0])
            if len(tags) == 1 and row is not None and self._ai_options(row):
                more = menu.addMenu(tr("前後の画像の対象物の継続として記録"))
                more.setToolTipsVisible(True)
                self._fill_continue(more, tags[0])
        if len(maybe) == 1:
            tag = feed.rows[look.maybe[maybe[0]]][1].tag
            menu.addAction(tr("AI の候補の位置で継続（{t}）").format(t=self._ai_origin(self._ai_source(maybe[0]))[0]),
                           lambda: self.continue_found(tag, maybe[0]))
        if matched:
            menu.addAction(tr("AI の一致を外す（AI 新規として扱う）"), lambda: self.unmatch(matched))
        wrong = [*tags, *(feed.rows[look.matched[t]][1].tag for t in matched)]
        if wrong:
            menu.addAction(tr("AI の結果を誤検出に（{n} 件）").format(n=len(wrong)), lambda: self.reject_found(wrong))
        return bool(tags or matched or maybe)

    def _ai_source(self, object_id: str) -> Observation:
        return next(c.source for c in self._carried_now(self.book) if c.source.object_id == object_id)

    # ---- looking them over ------------------------------------------------------------------

    def _ai_to_look(self) -> list[tuple[int, str]]:
        """The results to look at (要確認) the list can show, least sure first: (row, its key in the list)."""
        look, feed = self._ai_now(), self.feed
        if not look.on:
            return []
        shown = self._carry_shown(view=False)
        keys = {look.matched[c.source.object_id]: f"c:{c.source.object_id}" for c in self._carried_now(self.book)
                if c.source.object_id in look.matched and (shown is None or shown(c))}
        keys.update({r: f"r:{feed.rows[r][1].tag}" for r in self._ai_new_shown(view=False)[:ROWS_MAX]})
        return [(row, keys[row]) for row in feed.review_queue() if row in keys]

    def next_found(self, judged: bool = False) -> Optional[int]:
        """
        「次の要確認へ」 (N): the least sure result left (the one after the row chosen) chosen in the list and shown on the
        map. Judged there (記録・継続・誤検出), the one after it comes by itself (`judged`), until another row is worked on.
        """
        todo = self._ai_to_look()
        if not todo:
            self._ai_looking = None
            self.say(self.tr("要確認の AI の結果なし"))
            return None
        if judged and self._ai_looking is not None:
            at = self._ai_looking[1] % len(todo)  # (the one judged is gone from them: the next is where it was)
        else:
            chosen = self._chosen_rows()[0]
            at = (next((i for i, (_r, key) in enumerate(todo) if key in chosen), -1) + 1) % len(todo)
        row, key = todo[at]
        self._ai_looking = (self.feed.rows[row][1].tag, at)
        self.feed.zoom_to([row])
        if key not in self._row_keys:
            self.render()
        self.show_row(key)
        return row

    def _judged(self, tags: Iterable[str]) -> Optional[Callable[[], None]]:
        """What comes after these results are recorded or rejected: the next one to look at, when one of them was gone to by 「次の要確認へ」."""
        if self._ai_looking is None or self._ai_looking[0] not in tags:
            return None
        return lambda: QTimer.singleShot(0, self._next_judged)

    def _next_judged(self) -> None:
        self.next_found(judged=True)

    # ---- the form --------------------------------------------------------------------------

    def _entry_of(self, row: Optional[int]) -> Optional[Any]:
        """A result as it would be recorded (core/ai_results.ImportEntry); None when it cannot be."""
        made = self.feed.entries([row])[0] if row is not None and self._ai_now().records else []
        return made[0][1] if made else None

    def open_found(self, tag: str, center: bool = True) -> bool:
        """The form of a new result (its row, or its mark on the map): what the AI says filled in, to look at and record."""
        row = self._ai_row(tag)
        e = self._entry_of(row)
        if e is None:
            if row is not None and center:
                self._center(self.feed.seen(row))
            return False
        if not self._holds_found(tag):
            if not self._let_form_go(self.tr("「{n}」を開く").format(n=e.object or self.tr("AI 新規"))):
                return False
            self._ensure_active()
            self.open_form(e.lon, e.lat, found=replace(e, carry=None))
            if self._holds_found(tag) and self.book.kind_problem(e.kind):
                # What the AI calls it is no class (「car」): said, and one asked for (分類の必須化, 2026-12-24).
                self._ask_class(self.book.kind_problem(e.kind))
        if center:
            self._center(e)
        return True

    def _holds_found(self, tag: str) -> bool:
        """Whether the form is open with this new result already."""
        e = self.form_found
        return e is not None and self.pending is not None and self.pending[3] is None and e.tag == tag

    def open_carried(self, source: Observation) -> None:
        """The form of a thing of the images before and after: where the AI found it, when a result is matched to it."""
        e = self._entry_of(self._ai_now().matched.get(source.object_id))
        if e is None:
            self.open_form(source.lon, source.lat, source=source)
        else:
            self.open_form(e.lon, e.lat, source=source, found=e)

    def _found_now(self, lon: float, lat: float, source: Optional[Observation]) -> Optional[Any]:
        """
        The result a record of the open form is made from (its AI columns kept): the new one it was opened with, moved or
        measured again too; that of the thing carried over only where the AI found it (elsewhere: found by the person).
        """
        e = self.form_found
        if e is None or not self._ai_now().records:
            return None
        if e.carry is not None:
            return e if source is not None and source.object_id == e.carry.object_id and (lon, lat) == (e.lon, e.lat) else None
        if source is not None:
            # A 同一候補 chosen in the form.
            return replace(e, carry=source, ai=replace(e.ai, continuation=BY_HAND))
        return e

    # ---- the map ---------------------------------------------------------------------------

    def _ai_ghost(self, o: Observation) -> tuple[Observation, str, str, Optional[list]]:
        """
        A thing of the images before and after as drawn: where and as large as the AI found it, the colour (a sure one),
        what its label adds, and the AI's own outline.
        """
        look = self._ai_now()
        row = look.matched.get(o.object_id)
        if row is None:
            return o, "", "", None
        e, sure = self.feed.seen(row), o.object_id in look.sure
        # A sure one is told by its colour (ships side by side: the names are close enough), the others by their score.
        note, color = "" if sure else f"・AI {score_text(self.feed.rows[row][1].score)}".rstrip(), AI_SURE_COLOR if sure else ""
        if not look.records:
            return o, color, note, None
        shown = replace(o, lon=e.lon, lat=e.lat, length=e.length if e.length is not None else o.length,
                       heading=e.heading if e.heading is not None else o.heading, width=e.width if e.width is not None else o.width)
        return shown, color, note, self.feed.ring(row)

    def _ai_marks(self, chosen: set) -> list[Mark]:
        """The new results on the map (their names while they are not too many)."""
        look, feed = self._ai_now(), self.feed
        out = []
        for row in look.new:
            e, r = feed.seen(row), feed.rows[row][1]
            ends, outline = mark_shape(e.lon, e.lat, e.length, e.width, e.heading)
            name = e.object or (path_of(e.kind) or [self.tr("AI 新規")])[-1]
            out.append(Mark("ai", e.lon, e.lat, AI_COLOR, f"{name}・AI {score_text(r.score)}".rstrip() if len(look.new) <= ROWS_MAX else "",
                            ends=ends, heading=e.heading, key=r.tag, outline=feed.ring(row) or outline, chosen=f"r:{r.tag}" in chosen))
        return out

    def _tell_feed_drawn(self, on: bool) -> None:
        """The results' own layers keep their labels while the dock does not draw them."""
        if self.feed is not None:
            self.feed.set_drawn_elsewhere(on and self._ai_now().on)
