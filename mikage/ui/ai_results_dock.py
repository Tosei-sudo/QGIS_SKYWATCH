"""
The dock 「AI 結果」: the AI results of the image (ui/ai_results_feed.py: read,
drawn, matched and recorded there), listed for a look at them one by one:
the review first (要確認, least sure first), 「正（記録して次へ）」 and 「誤検出（次へ）」
that move to the next one to look at, and what each may continue chosen in
the 継続 column. 観測記録 shows the same results in its own list (ui/obs_dock/ai.py).
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import QCoreApplication, QSize
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QWidget,
)

from ..core.ai.api import ACCEPTED, REJECTED_STATE, TO_REVIEW
from ..core.obs.api import AUTO, CANDIDATE, Continuation, score_text
from .ai_results_feed import ORDERS, AiResultsFeed
from .docks import PluginDock, ask_no, plain_label, plain_tip
from .emphasis import LIGHT, emphasize
from .flow_layout import FlowLayout
from .list_views import column_menus

TITLE = "AI 結果"
#: 「未取り込みをすべて取り込み」 asks first above this many.
ASK_OVER = 20
#: The list's column of the class each is recorded as.
KIND_COLUMN = 4
#: The list's column of what each continues.
CONTINUE_COLUMN = 6
#: The list's column of the review state.
REVIEW_COLUMN = 7
#: The list's column of the building each result is in (建物台帳, 段階 3).
BUILDING_COLUMN = 8


def _tr(text: str) -> str:
    return QCoreApplication.translate("AiResultsDock", text)


def _continue_tip(c: Continuation) -> str:
    """The 継続 column's tip: why it continues without asking (the rule that holds), or that it may."""
    if c.tier != AUTO:
        rules = sorted({o.rule.text for o in c.options if o.rule is not None and not o.rule.default})
        if rules:
            return _tr("継続の候補あり（ルール「{r}」に当てはまるが、紛らわしいものがある）: 選ぶと継続として記録").format(r="」「".join(rules))
        return _tr("継続の候補あり（近いが不確か）: 選ぶと継続として記録")
    rule = c.pick.rule if c.pick is not None else None
    if rule is None or rule.default:
        return _tr("自動で継続（近く、分類と長さが合い、紛らわしいものなし）")
    return _tr("自動で継続（ルール「{r}」に当てはまる）").format(r=rule.text)


class AiResultsDock(PluginDock):
    """The image's AI results listed, reviewed and recorded as observations."""

    def __init__(self, feed: AiResultsFeed, context, open_settings: Callable[[], None], parent: Optional[QWidget] = None):
        super().__init__("SatObsAiResults", _tr(TITLE), context, open_settings, parent)
        self.feed = feed
        self._syncing = False

        head = QHBoxLayout()
        self.image_label = plain_label(QLabel())
        self.image_label.setWordWrap(True)
        self.reload_button = QPushButton(_tr("最新を取得"))
        self.reload_button.setToolTip(_tr("この画像の最新の結果を取得"))
        self.reload_button.clicked.connect(lambda: feed.load(feed.image_id, again=True))
        head.addWidget(self.image_label, 1)
        head.addWidget(self.reload_button)
        self.body.addLayout(head)

        filters = QHBoxLayout()
        filters.addWidget(QLabel(_tr("確信度の下限")))
        self.min_score = QDoubleSpinBox()
        self.min_score.setRange(0, 1)
        self.min_score.setSingleStep(0.05)
        self.min_score.setDecimals(2)
        self.min_score.setToolTip(_tr("これより低い結果は一覧と地図から除外（確信度のない結果は常に表示）"))
        self.min_score.setValue(feed.least)
        self.min_score.valueChanged.connect(feed.set_least)
        filters.addWidget(self.min_score)
        filters.addStretch(1)
        self.body.addLayout(filters)

        review = QHBoxLayout()
        review.addWidget(QLabel(_tr("並び")))
        self.order = QComboBox()
        for text in ORDERS:
            self.order.addItem(_tr(text), text)
        self.order.setToolTip(_tr("確認優先: 要確認（未取り込み・誤検出でもなく確信度が「確認不要」未満）を確信度の低い順に先頭へ"))
        review.addWidget(self.order)
        review.addWidget(QLabel(_tr("確認不要の確信度")))
        self.sure = QDoubleSpinBox()
        self.sure.setRange(0, 1.01)
        self.sure.setSingleStep(0.05)
        self.sure.setDecimals(2)
        self.sure.setValue(feed.sure)
        self.sure.setToolTip(_tr("これ以上の結果は AI を信頼して要確認に含めない（1.01 ですべて要確認）"))
        review.addWidget(self.sure)
        review.addStretch(1)
        self.body.addLayout(review)
        self.order.setCurrentIndex(0 if feed.review_first else 1)
        self.order.currentIndexChanged.connect(lambda i: feed.set_review_first(i == 0))
        self.sure.valueChanged.connect(feed.set_sure)

        self.list = QTreeWidget()
        self.list.setHeaderLabels([_tr("取り込み"), _tr("出どころ"), _tr("クラス"), _tr("確信度"), _tr("種別"), _tr("名前"), _tr("継続"), _tr("確認"), _tr("建物")])
        self.list.setRootIsDecorated(False)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.itemSelectionChanged.connect(self._list_selected)
        self.list.itemDoubleClicked.connect(lambda item, _c: feed.zoom_to([self.list.indexOfTopLevelItem(item)]))
        self.body.addWidget(self.list, 1)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.list_columns = column_menus("ai-results", self.list, self)

        buttons = QHBoxLayout()
        self.import_button = QPushButton(_tr("選択を観測記録へ取り込み"))
        self.import_button.setToolTip(_tr("一覧か地図で選んだ結果を、この画像の観測記録（ポイント）として記録。ポリゴンは内側の点と長辺・短辺（長さ・幅）で記録"))
        self.import_button.clicked.connect(lambda: feed.import_rows(feed.selected_rows()))
        self.import_all_button = QPushButton(_tr("未取り込みをすべて取り込み"))
        self.import_all_button.setToolTip(_tr("取り込み済み・誤検出を除く結果をすべて観測記録に（多いときは確認）"))
        self.import_all_button.clicked.connect(lambda: self.import_all())
        for b in (self.import_button, self.import_all_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.body.addLayout(buttons)

        # Wraps at a narrow dock (in a row, the dock at its usual width scrolled sideways).
        judge = FlowLayout()
        self.next_button = emphasize(QPushButton(_tr("次の要確認へ")), LIGHT)
        self.next_button.setToolTip(_tr("要確認のうち確信度の最も低い結果を選んで表示"))
        self.next_button.clicked.connect(lambda: feed.next_to_review())
        self.accept_button = emphasize(QPushButton(_tr("正（記録して次へ）")))
        self.accept_button.setToolTip(_tr("選んだ結果を観測記録として記録（学習の教師データになる）し、次の要確認へ"))
        self.accept_button.clicked.connect(lambda: feed.accept_rows(feed.selected_rows()))
        self.reject_button = emphasize(QPushButton(_tr("誤検出（次へ）")))
        self.reject_button.setToolTip(_tr("選んだ結果を誤検出として、その周り（何もない所）を記録し、次の要確認へ。"
                                          "学習ではその周りを背景として学習。観測記録の一覧で誤検出を削除すると取り消し"))
        self.reject_button.clicked.connect(lambda: feed.reject_rows(feed.selected_rows(), then=feed.next_to_review))
        self.train_button = QPushButton(_tr("確認結果で追加学習…"))
        self.train_button.setToolTip(_tr("この画像と、検出に使った学習済みモデル（あれば追加学習の元に）で「AI 学習（物体検出）」を開く"))
        self.train_button.clicked.connect(lambda: feed.open_training())
        for b in (self.next_button, self.accept_button, self.reject_button, self.train_button):
            judge.addWidget(b)
        self.body.addLayout(judge)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)

        for signal, slot in ((feed.listed, self._listed), (feed.judged, self._judged), (feed.placed, self._show_buildings), (feed.said, self.status.setText),
                             (feed.chosenChanged, self._show_chosen), (feed.imageChanged, self._render_head), (feed.arrived, self._arrived)):
            signal.connect(slot)
        self._listed()
        self.status.setText(feed.status)

    def _render_head(self) -> None:
        if self.feed.image_id:
            self.image_label.setText(_tr("画像: {id}").format(id=self.feed.image_id))
        elif self.feed.sources():
            self.image_label.setText(_tr("画像を開くか「物体検出（AI）」を実行すると、その画像の結果を表示（カタログ外の画像はファイル名で検索）"))
        else:
            self.image_label.setText(_tr("「物体検出（AI）」を実行すると、その画像の結果を表示"))
        self.reload_button.setEnabled(bool(self.feed.image_id))

    def _listed(self) -> None:
        """The results listed anew."""
        self._render_head()
        self._syncing = True
        try:
            self.list.clear()
            for source, r in self.feed.rows:
                item = QTreeWidgetItem(["", source.label, r.cls, score_text(r.score), "", r.name, "", "", ""])
                if r.geometry is None:
                    item.setToolTip(1, _tr("位置なし（取り込み不可）"))
                self.list.addTopLevelItem(item)
            self._judged()
            self._show_buildings()
            for i in range(self.list.columnCount()):
                self.list.resizeColumnToContents(i)
        finally:
            self._syncing = False

    def _judged(self) -> None:
        """What is recorded or rejected of them, and what the rest continue (the 継続 column)."""
        feed = self.feed
        for row in range(self.list.topLevelItemCount()):
            self._render_state(row)
            item = self.list.topLevelItem(row)
            if self.list.itemWidget(item, CONTINUE_COLUMN) is not None:
                self.list.removeItemWidget(item, CONTINUE_COLUMN)
                item.setSizeHint(CONTINUE_COLUMN, QSize())
            item.setText(KIND_COLUMN, feed.kind_text(row))
            name = feed.saved_as.get(row)
            item.setText(CONTINUE_COLUMN, _tr("継続: {n}").format(n=name) if name else "")
        for row, c in feed.continued.items():
            item = self.list.topLevelItem(row)
            if item is None:
                continue
            box = QComboBox()
            box.addItem(_tr("新規（候補あり）") if c.tier == CANDIDATE else _tr("新規"), "")
            for o in c.options:
                box.addItem(_tr("継続: {t}").format(t=o.text), o.object_id)
            tag = feed.rows[row][1].tag
            chosen = feed.picks.get(tag, c.pick.object_id if c.pick else "")
            box.setCurrentIndex(max(0, box.findData(chosen)))
            box.setToolTip(_continue_tip(c))
            box.currentIndexChanged.connect(lambda _i, b=box, t=tag: feed.pick(t, b.currentData() or ""))
            self.list.setItemWidget(item, CONTINUE_COLUMN, box)
            # The row as high and the column as wide as the box (Qt sizes them by the cell's text, here none).
            item.setSizeHint(CONTINUE_COLUMN, box.sizeHint())
        if feed.continued:
            self.list.resizeColumnToContents(CONTINUE_COLUMN)

    def _render_state(self, row: int) -> None:
        item = self.list.topLevelItem(row)
        if item is None or not (0 <= row < len(self.feed.rows)):
            return
        state = self.feed.state(row)
        item.setText(0, _tr("済") if state == ACCEPTED else _tr("誤") if state == REJECTED_STATE else "")
        if state == REJECTED_STATE:
            item.setToolTip(0, _tr("誤検出として記録済み（観測記録の一覧で誤検出を削除すると取り消し）"))
        item.setText(REVIEW_COLUMN, _tr("要確認") if state == TO_REVIEW else "")
        item.setBackground(REVIEW_COLUMN, QBrush(QColor(255, 210, 90, 110)) if state == TO_REVIEW else QBrush())

    def _show_buildings(self) -> None:
        """The column 「建物」: the building of 建物台帳 each result is in (empty without the ledger)."""
        for row, (_source, r) in enumerate(self.feed.rows):
            item = self.list.topLevelItem(row)
            b = self.feed.building_at.get(r.tag)
            if item is None:
                continue
            item.setText(BUILDING_COLUMN, b.label if b is not None else "")
            item.setToolTip(BUILDING_COLUMN, plain_tip(_tr("{n}（{id}）の中。取り込むと観測記録の建物になる").format(n=b.label, id=b.id)) if b is not None else "")

    def _list_selected(self) -> None:
        if not self._syncing:
            self.feed.choose(sorted(self.list.indexOfTopLevelItem(item) for item in self.list.selectedItems()))

    def _show_chosen(self) -> None:
        """The rows chosen (on the map, by 「次の要確認へ」) chosen in the list."""
        rows = set(self.feed.selected_rows())
        self._syncing = True
        try:
            for i in range(self.list.topLevelItemCount()):
                self.list.topLevelItem(i).setSelected(i in rows)
            if len(rows) == 1:
                self.list.scrollToItem(self.list.topLevelItem(next(iter(rows))))
        finally:
            self._syncing = False

    def _arrived(self) -> None:
        """Results came for an image opened: shown, as a tab behind when another dock of the same tabs is in front."""
        if not self.isVisible():
            self.show()
            if not self._behind_another():
                self.raise_()

    def _behind_another(self) -> bool:
        """
        Whether a dock of the same tabs is in front (観測記録 being worked in):
        results come in as a tab then, not over it (2026-11-23: they came over
        観測記録 just opened, once its records were read after them).
        """
        main = self.parentWidget()
        try:
            siblings = main.tabifiedDockWidgets(self) if main is not None else []
        except (AttributeError, RuntimeError):
            return False
        return any(d.isVisible() for d in siblings)

    def roles_changed(self) -> None:
        """Recording the results (取り込み・正・誤検出) for observers, 追加学習 for those who train (core/roles.py)."""
        recording = self.allows("ai_results.import")
        for b in (self.import_button, self.import_all_button, self.accept_button, self.reject_button):
            b.setVisible(recording)
        self.train_button.setVisible(self.allows("ai_results.train"))

    def import_all(self, confirm: bool = True) -> list:
        """「未取り込みをすべて取り込み」: every result not recorded nor rejected; more than ASK_OVER asked first."""
        todo = self.feed.unrecorded()
        if confirm and len(todo) > ASK_OVER:
            if not ask_no(self, _tr("未取り込みをすべて取り込み"), _tr("未取り込み {n} 件を観測記録に取り込み（誤検出は除外）").format(n=len(todo)),
                          yes=_tr("取り込み")):
                return []
        return self.feed.import_rows(todo)
