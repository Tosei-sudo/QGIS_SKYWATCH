"""
「管理番号リスト」 (tsudo 2026-12-04: 「管理番号のリストはそれ用の画面を作ったほうがいいかも」; core/area_lists.py): the
lists of named areas' 管理番号 the user sees, made and changed here, then searched over in the image catalog
(範囲「管理番号リスト」).

Left, the lists (名前・件数・公開・作成者・更新); right, the 管理番号 of the one chosen with the named area's name, kind
and category (from 共有の関心地域's book, qgis_io/org_areas_io.OrgAreaBook), ⚠ for one there is no area of.

Areas are added by a name, よみがな, 別名 or 管理番号 typed (candidates as you type), by 管理番号 pasted (a column
of Excel, or by commas: 「まとめて貼り付け…」) and by the named areas chosen on the map (the plugin's
「共有の関心地域」 layer, or any layer with the 管理番号 attribute). 「共有」's 「管理番号リストに追加…」 adds the areas
chosen there. Every change is saved at once.

公開範囲: 全員, a チーム (one of the user's 依頼グループ only) or 個人; whoever sees a list may change its name, note
and areas, only its maker who sees it and delete it.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QStringListModel, Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QCompleter, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..qgis_io.closing import delete_later
from . import theme
from ..core import time_display
from ..core.area_lists import (
    EVERYONE, MOST_ITEMS, NOTE_MAX, PERSONAL, SHARES, TEAM, AreaIdList, copy_name, new_list, parse_ids,
)
from ..core.named_areas import category_names
from .docks import ask_no, name_cancel, plain_label, plain_tip
from .empty_note import EmptyNote, why_empty
from .fit import fit_text

TITLE = "管理番号リスト"
LIST_COLUMNS = ("名前", "件数", "公開", "作成者", "更新")
ITEM_COLUMNS = ("管理番号", "名前", "種類", "カテゴリー", "状態")
def local_time_text(ms: Optional[int]) -> str:
    return time_display.text(ms) if ms else ""


#: The 状態 of a 管理番号 there is no named area of, or whose area is stopped.
MISSING, STOPPED = "⚠ 見つからない", "停止中"
WARN = "#c62828"


class ListForm(QDialog):
    """A list's name, 公開範囲 (チーム: one of the user's 依頼グループ) and note."""

    def __init__(self, lst: AreaIdList, teams: Sequence[str], has_teams: bool, owner: bool, problems: Callable[[AreaIdList], list],
                 title: str, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(title)
        self.lst = lst
        self._problems = problems
        form = QFormLayout(self)
        self.name = QLineEdit(lst.name)
        self.name.setMaxLength(255)
        form.addRow(self.tr("名前"), self.name)
        self.share = QComboBox()
        tips = {EVERYONE: self.tr("MIKAGE の利用者すべてが見て使用可能（変更も可能）"),
                TEAM: self.tr("選んだチームのメンバーが見て使用可能（自分が入っているチームだけ選択可能）"),
                PERSONAL: self.tr("自分だけが見て使用可能")}
        for s in SHARES:
            self.share.addItem(s, s)
            self.share.setItemData(self.share.count() - 1, tips[s], Qt.ItemDataRole.ToolTipRole)
        self.share.setCurrentIndex(max(0, self.share.findData(lst.share)))
        self.team = QComboBox()
        for t in teams:
            self.team.addItem(t, t)
        if lst.team and self.team.findData(lst.team) < 0:
            self.team.addItem(lst.team, lst.team)  # a team of the maker's the user is not in (only its maker changes it)
        # A list not shared with a team yet: the 主たるチーム first when チーム is chosen (2026-12-09).
        from ..qgis_io import users_io

        primary = users_io.stored()
        start = lst.team or next((t for t in teams if t.casefold() == primary.casefold()), "")
        self.team.setCurrentIndex(max(0, self.team.findData(start)))
        share_row = QHBoxLayout()
        share_row.addWidget(self.share)
        share_row.addWidget(self.team, 1)
        form.addRow(self.tr("公開範囲"), share_row)
        self.hint = plain_label(QLabel())
        self.hint.setWordWrap(True)
        form.addRow("", self.hint)
        self.note = QPlainTextEdit(lst.note)
        self.note.setFixedHeight(64)
        form.addRow(self.tr("メモ"), self.note)
        self.problem = plain_label(QLabel())
        theme.tint(self.problem, f"color: {WARN}")
        self.problem.setWordWrap(True)
        form.addRow(self.problem)
        buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("保存"))
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.share.currentIndexChanged.connect(lambda _i: self._shown())
        self.share.setEnabled(owner)
        if not teams and not lst.team:
            # No 依頼グループ of the user's (or no table): チーム cannot be chosen.
            item = self.share.model().item(self.share.findData(TEAM))
            if item is not None:
                item.setEnabled(False)
        self._has_teams, self._owner = has_teams, owner
        self.resize(460, self.sizeHint().height())
        self._shown()

    def _shown(self) -> None:
        share = self.share.currentData()
        self.team.setVisible(share == TEAM)
        self.team.setEnabled(self._owner)
        if not self._owner:
            text = self.tr("公開範囲は作成者だけが変更可能")
        elif share == TEAM and not self.team.count():
            text = self.tr("自分が入っているチームなし（撮像依頼 ▸ チーム… でメンバーに追加）") if self._has_teams else \
                self.tr("チームの表が未設定のため、チームは選択不可")
        else:
            text = {EVERYONE: self.tr("利用者すべてが見て使え、名前・中身も変更可能"),
                    TEAM: self.tr("チームのメンバーが見て使え、名前・中身も変更可能"),
                    PERSONAL: self.tr("自分だけが見て使用可能")}[share]
        self.hint.setText(text)

    def value(self) -> AreaIdList:
        from dataclasses import replace

        share = self.share.currentData()
        return replace(self.lst, name=self.name.text().strip(), share=share,
                       team=(self.team.currentData() or "") if share == TEAM else "", note=self.note.toPlainText().strip()[:NOTE_MAX])

    def _accept(self) -> None:
        problems = self._problems(self.value())
        if problems:
            self.problem.setText("\n".join(problems))
            return
        self.accept()


class AreaListDialog(QDialog):
    """The window 「管理番号リスト」."""

    def __init__(self, book, org_book=None, iface=None, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.book, self.org_book, self.iface = book, org_book, iface
        #: 「画像カタログで検索」: the catalog searched over a list (set by the images feature).
        self.search_catalog: Optional[Callable[[str], None]] = None
        self.setWindowTitle(self.tr(TITLE))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self._busy = False

        layout = QVBoxLayout(self)
        intro = plain_label(QLabel(self.tr("地名・共有の関心地域の管理番号を並べたリスト。画像カタログの範囲「管理番号リスト」で、"
                                           "リストの地域すべてに掛かる画像をまとめて検索し、画像ごとに掛かる地域とその評価を表示する")))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        split = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(split, 1)

        # ---- the lists
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.lists = QTableWidget(0, len(LIST_COLUMNS))
        self.lists.setHorizontalHeaderLabels([self.tr(c) for c in LIST_COLUMNS])
        self._table(self.lists)
        self.lists.itemSelectionChanged.connect(self.show_chosen)
        self.lists.doubleClicked.connect(lambda _i: self.edit_list())
        lv.addWidget(self.lists, 1)
        self.empty_lists = EmptyNote(self.lists)
        row = QHBoxLayout()
        self.buttons: dict[str, QPushButton] = {}
        for key, text, tip, slot in (
                ("new", self.tr("新規…"), self.tr("新しいリスト（名前と公開範囲）"), self.new_list),
                ("copy", self.tr("複製"), self.tr("選んだリストを自分のリスト（個人）として複製"), self.copy_list),
                ("edit", self.tr("名前・公開範囲…"), self.tr("名前・公開範囲（作成者のみ）・メモの変更（一覧のダブルクリックでも）"), self.edit_list),
                ("delete", self.tr("削除…"), self.tr("選んだリストを削除（作成者のみ。地名・共有の関心地域はそのまま）"), self.delete_list),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            row.addWidget(b)
            self.buttons[key] = b
        row.addStretch(1)
        lv.addLayout(row)
        split.addWidget(left)

        # ---- the areas of the list chosen
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.heading = QLabel()
        font = QFont(self.heading.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.15)
        self.heading.setFont(font)
        rv.addWidget(self.heading)
        self.about = plain_label(QLabel())
        self.about.setWordWrap(True)
        rv.addWidget(self.about)
        add_row = QHBoxLayout()
        self.add_box = QLineEdit()
        self.add_box.setClearButtonEnabled(True)
        self.add_box.setPlaceholderText(self.tr("名前・よみがな・別名・管理番号で探して Enter"))
        self.add_box.setToolTip(self.tr("地名・共有の関心地域を探して追加（候補から選ぶ。管理番号を書けばその番号。"
                                        "カンマ・空白で区切って複数も可）"))
        self._candidates = QStringListModel()
        completer = QCompleter(self._candidates, self.add_box)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setMaxVisibleItems(15)
        completer.activated.connect(lambda text: self.add_typed(text))
        self.add_box.setCompleter(completer)
        self.add_box.returnPressed.connect(lambda: self.add_typed(self.add_box.text()))
        add_row.addWidget(self.add_box, 1)
        for key, text, tip, slot in (
                ("add", self.tr("追加"), self.tr("入力した地域・管理番号を追加"), lambda: self.add_typed(self.add_box.text())),
                ("paste", self.tr("まとめて貼り付け…"), self.tr("管理番号をまとめて追加（Excel の列の貼り付け、改行・カンマ・空白区切り）"),
                 self.paste_ids),
                ("map", self.tr("地図の選択から"), self.tr("地図で選んだ地名・共有の関心地域（「共有の関心地域」レイヤーか、管理番号の列があるレイヤー）"
                                                       "の地物を追加"), self.add_from_map),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            add_row.addWidget(b)
            self.buttons[key] = b
        rv.addLayout(add_row)
        self.items = QTableWidget(0, len(ITEM_COLUMNS))
        self.items.setHorizontalHeaderLabels([self.tr(c) for c in ITEM_COLUMNS])
        self._table(self.items)
        rv.addWidget(self.items, 1)
        self.empty_items = EmptyNote(self.items)
        item_row = QHBoxLayout()
        for key, text, tip, slot in (
                ("remove", self.tr("外す"), self.tr("選んだ管理番号をリストから外す（Delete キーでも）"), self.remove_chosen),
                ("up", self.tr("上へ"), self.tr("選んだ管理番号を上へ（画像カタログで画像の下に並ぶ地域の順）"), lambda: self.move_chosen(-1)),
                ("down", self.tr("下へ"), self.tr("選んだ管理番号を下へ"), lambda: self.move_chosen(1)),
                ("zoom", self.tr("地図で表示"), self.tr("リストの地域へ地図を移動"), self.zoom_to_list),
                ("search", self.tr("画像カタログで検索"), self.tr("このリストを範囲にして画像カタログで検索"), self.search_in_catalog),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            item_row.addWidget(b)
            self.buttons[key] = b
            if key == "down":
                item_row.addStretch(1)
        rv.addLayout(item_row)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([520, 560])

        bottom = QHBoxLayout()
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        reload = QPushButton(self.tr("最新を取得"))
        reload.setToolTip(self.tr("ほかの人・ほかの PC の変更を読み直す"))
        reload.clicked.connect(lambda: self.book.load())
        bottom.addWidget(reload)
        close = QPushButton(self.tr("閉じる"))
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        layout.addLayout(bottom)

        book.changed.connect(self._book_changed)
        if org_book is not None:
            org_book.changed.connect(self._areas_changed)
        self.resize(1100, 600)
        self._book_changed()

    @staticmethod
    def _table(table: QTableWidget) -> None:
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        table.setWordWrap(False)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if event.key() == Qt.Key.Key_Delete and self.items.hasFocus():
            self.remove_chosen()
            return
        super().keyPressEvent(event)

    # ---- what is shown ---------------------------------------------------------------------------------

    def chosen(self) -> Optional[AreaIdList]:
        rows = sorted({i.row() for i in self.lists.selectedIndexes()})
        if not rows:
            return None
        item = self.lists.item(rows[0], 0)
        return self.book.find(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def choose(self, list_id: Optional[str]) -> None:
        """A list chosen by its id (the first when it is not listed)."""
        for r in range(self.lists.rowCount()):
            item = self.lists.item(r, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == list_id:
                self.lists.selectRow(r)
                return
        if self.lists.rowCount():
            self.lists.selectRow(0)

    def _book_changed(self) -> None:
        book = self.book
        if book.lists is None:
            if book.failure:
                self.status.setText(self.tr("管理番号リストの取得に失敗: {m}").format(m=book.failure))
            elif book.sources is None:
                self.status.setText(self.tr("管理番号リストの表が未設定（管理者に連絡: namedAreas.lists・listItems）［E703］"))
            else:
                self.status.setText(self.tr("管理番号リストを取得中…"))
                book.want()
        self._fill_lists()

    def _areas_changed(self) -> None:
        self._fill_candidates()
        self._fill_items()

    def _fill_lists(self) -> None:
        chosen = self.chosen()
        keep = chosen.id if chosen is not None else None
        lists = list(self.book.lists or [])
        user = self.book.user
        self.lists.blockSignals(True)
        self.lists.setRowCount(len(lists))
        for r, lst in enumerate(lists):
            when = local_time_text(lst.updated_at) if lst.updated_at else ""
            cells = (lst.name, str(len(lst.ids)), lst.share_text(), lst.owner, when)
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 0:
                    item.setData(Qt.ItemDataRole.UserRole, lst.id)
                    item.setToolTip(plain_tip(lst.note or lst.name))
                    if lst.owned_by(user):
                        f = item.font()
                        f.setBold(True)
                        item.setFont(f)
                if c == 1:
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.lists.setItem(r, c, item)
        self.lists.blockSignals(False)
        book = self.book
        self.empty_lists.say(why_empty(self.tr("管理番号リスト"), missing=self.tr("管理番号リストの表が未設定（管理者に連絡）") if book.sources is None else "",
                                       read=book.lists is not None, loading=not book.failure, failure=book.failure,
                                       none=self.tr("管理番号リストの登録なし（「新規…」で作成）")))
        self.lists.resizeColumnsToContents()
        self.lists.setColumnWidth(0, max(160, min(self.lists.columnWidth(0), 260)))
        self.choose(keep)
        self.show_chosen()

    def _area_rows(self) -> dict:
        """The named areas as read (共有の関心地域's book), by 管理番号 casefolded (the first of an id given twice)."""
        out: dict = {}
        for a in (self.org_book.areas or []) if self.org_book is not None else []:
            if a.id and a.id.casefold() not in out:
                out[a.id.casefold()] = a
        return out

    def _fill_candidates(self) -> None:
        if self.org_book is None:
            return
        if self.org_book.areas is None:
            self.org_book.want()
        texts = []
        for a in self.org_book.areas or []:
            if a.id and a.active:
                extra = "・".join(x for x in (a.kana, *a.aliases) if x)
                texts.append(f"{a.name}（{a.id}）" + (f" {extra}" if extra else ""))
        self._candidates.setStringList(sorted(texts))

    def show_chosen(self) -> None:
        lst = self.chosen()
        has = lst is not None
        user = self.book.user
        owner = has and lst.owned_by(user)
        for key in ("copy", "edit", "add", "paste", "map", "zoom", "search"):
            self.buttons[key].setEnabled(has and not self._busy)
        self.add_box.setEnabled(has and not self._busy)
        self.buttons["delete"].setEnabled(owner and not self._busy)
        self.buttons["new"].setEnabled(self.book.sources is not None and not self._busy)
        self.buttons["search"].setVisible(self.search_catalog is not None)
        if not has:
            self.heading.setText(self.tr("（リストを選択）") if self.book.lists else self.tr("（リストなし。「新規…」で作成）"))
            self.about.setText("")
        else:
            self.heading.setText(lst.name)
            when = local_time_text(lst.updated_at) if lst.updated_at else "-"
            about = self.tr("公開: {share}・作成: {owner}・更新: {when}（{by}）").format(
                share=lst.share_text(), owner=lst.owner or "-", when=when, by=lst.updated_by or "-")
            if lst.note:
                about += "\n" + lst.note
            self.about.setText(about)
        if not self._candidates.stringList():
            self._fill_candidates()
        self._fill_items()

    def _fill_items(self) -> None:
        lst = self.chosen()
        ids = list(lst.ids) if lst is not None else []
        known = self._area_rows()
        read = self.org_book is not None and self.org_book.areas is not None
        names = category_names(self.org_book.categories) if self.org_book is not None else {}
        self.items.setRowCount(len(ids))
        self.empty_items.say(self.tr("管理番号の登録なし（上の欄で追加）") if lst is not None else
                             self.tr("リストを選択すると管理番号を表示") if self.book.lists else "")
        warned = 0
        for r, area_id in enumerate(ids):
            a = known.get(area_id.casefold())
            state = "" if not read else MISSING if a is None else STOPPED if not a.active else ""
            warned += bool(state)
            cells = (area_id, a.name if a else "", a.kind if a else "", names.get(a.category.casefold(), a.category) if a else "", state)
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if state and c in (0, 4):
                    item.setForeground(QColor(WARN))
                self.items.setItem(r, c, item)
        self.items.resizeColumnsToContents()
        header = self.items.horizontalHeader()
        header.setStretchLastSection(False)  # (the last column across the rest again: resizing to the contents takes it away)
        header.setStretchLastSection(True)
        for key in ("remove", "up", "down"):
            self.buttons[key].setEnabled(bool(ids) and not self._busy)
        if lst is not None and not self._busy:
            text = self.tr("{n} 件").format(n=len(ids))
            if warned:
                text += self.tr("（⚠ {w} 件は検索の対象外: 地名・共有の関心地域にない・停止中）").format(w=warned)
            self.status.setText(text)

    # ---- the lists -------------------------------------------------------------------------------------

    def _form(self, lst: AreaIdList, title: str) -> Optional[AreaIdList]:
        book = self.book
        form = ListForm(lst, book.teams, book.has_teams, lst.owned_by(book.user), book.problems, title, self)
        return form.value() if form.exec() == QDialog.DialogCode.Accepted else None

    def _saving(self, on: bool, text: str = "") -> None:
        self._busy = on
        if text:
            self.status.setText(text)
        self.show_chosen()

    def _failed(self, message: str) -> None:
        self._saving(False)
        self.status.setText(self.tr("保存に失敗: {m}").format(m=message))
        self.book.load()

    def new_list(self) -> None:
        book = self.book
        lst = self._form(new_list("", book.user, PERSONAL), self.tr("新しい管理番号リスト"))
        if lst is None:
            return
        self._saving(True, self.tr("保存中…"))
        book.save(lst, lambda saved: (self._saving(False, self.tr("リスト「{name}」を作成").format(name=saved.name)),
                                      self.choose(saved.id), self.add_box.setFocus()), self._failed)

    def copy_list(self) -> None:
        lst, book = self.chosen(), self.book
        if lst is None:
            return
        copy = new_list(copy_name(lst.name, book.lists or []), book.user, PERSONAL, note=lst.note, ids=lst.ids)
        self._saving(True, self.tr("複製中…"))
        book.save(copy, lambda saved: (self._saving(False, self.tr("「{name}」として複製（個人）").format(name=saved.name)),
                                       self.choose(saved.id)), self._failed)

    def edit_list(self) -> None:
        lst = self.chosen()
        if lst is None:
            return
        changed = self._form(lst, self.tr("リストの名前・公開範囲"))
        if changed is None or changed == lst:
            return
        self._saving(True, self.tr("保存中…"))
        self.book.save(changed, lambda saved: (self._saving(False, self.tr("保存")), self.choose(saved.id)), self._failed, original=lst)

    def delete_list(self) -> None:
        lst = self.chosen()
        if lst is None or not lst.owned_by(self.book.user):
            return
        if not ask_no(self, self.tr("リストの削除"), self.tr("リスト「{name}」（{n} 件）を削除（地名・共有の関心地域はそのまま）").format(
                name=lst.name, n=len(lst.ids)), yes=self.tr("削除")):
            return
        self._saving(True, self.tr("削除中…"))
        self.book.delete(lst, lambda: self._saving(False, self.tr("リスト「{name}」を削除").format(name=lst.name)), self._failed)

    # ---- the areas of a list ---------------------------------------------------------------------------

    def _save_ids(self, lst: AreaIdList, ids: list, done_text: str, choose_rows: Sequence[int] = ()) -> None:
        if len(ids) > MOST_ITEMS:
            self.status.setText(self.tr("管理番号は 1 つのリストに {n} 件まで").format(n=MOST_ITEMS))
            return
        self._saving(True, self.tr("保存中…"))

        def done(saved) -> None:
            self._saving(False, done_text)
            self.choose(saved.id)
            # (By 管理番号: another PC's may have come between.)
            for area_id in [ids[r] for r in choose_rows]:
                if area_id in saved.ids:
                    self.items.selectRow(saved.ids.index(area_id))

        self.book.save_ids(lst, ids, done, self._failed)

    def _with(self, lst: AreaIdList, more: Sequence[str]) -> tuple[list, int]:
        ids = list(lst.ids)
        added = 0
        for i in more:
            if not any(x.casefold() == i.casefold() for x in ids):
                ids.append(i)
                added += 1
        return ids, added

    def ids_of_text(self, text: str) -> list[str]:
        """What was typed as 管理番号: a candidate 「名前（管理番号）…」, a name of one area, else the 管理番号 written."""
        text = text.strip()
        if not text:
            return []
        if "（" in text and "）" in text:
            inside = text[text.index("（") + 1:text.index("）")]
            if inside:
                return [inside]
        areas = self.org_book.areas or [] if self.org_book is not None else []
        named = [a for a in areas if a.id and a.active and any(n.casefold() == text.casefold() for n in a.names())]
        if len(named) == 1:
            return [named[0].id]
        return parse_ids(text)

    def add_typed(self, text: str) -> None:
        lst = self.chosen()
        ids = self.ids_of_text(text)
        if lst is None or not ids:
            return
        new, added = self._with(lst, ids)
        self.add_box.clear()
        if not added:
            self.status.setText(self.tr("すでにリストにある"))
            return
        self._save_ids(lst, new, self.tr("{n} 件を追加").format(n=added), [len(new) - 1])

    def add_ids(self, ids: Sequence[str]) -> None:
        """管理番号 handed over (「共有」's 「管理番号リストに追加…」) added to the list chosen."""
        lst = self.chosen()
        if lst is None or not ids:
            return
        new, added = self._with(lst, ids)
        if not added:
            self.status.setText(self.tr("すべてリストにある"))
            return
        self._save_ids(lst, new, self.tr("{n} 件を追加（{same} 件はすでにある）").format(n=added, same=len(ids) - added))

    def paste_ids(self) -> None:
        lst = self.chosen()
        if lst is None:
            return
        text, ok = QInputDialog.getMultiLineText(self, self.tr("まとめて貼り付け"), self.tr(
            "管理番号（Excel の列をそのまま貼り付け。改行・カンマ・空白区切りも可）"))
        if not ok:
            return
        ids = parse_ids(text)
        if not ids:
            return
        self.add_ids(ids)

    def add_from_map(self) -> None:
        """The features chosen in the active layer (the 管理番号 attribute: 「共有の関心地域」 layer's 管理番号, else NAMED_AREA_ID)."""
        lst = self.chosen()
        layer = self.iface.activeLayer() if self.iface is not None else None
        if lst is None:
            return
        field = None
        if layer is not None and hasattr(layer, "selectedFeatures"):
            names = [f.name() for f in layer.fields()]
            named = self.org_book.settings if self.org_book is not None else None
            wanted = ["id"] if layer.customProperty("mikage/orgAreas") else []
            wanted += [named.areas.fields.get("id")] if named is not None else []
            wanted += ["NAMED_AREA_ID"]
            field = next((n for w in wanted if w for n in names if n.casefold() == w.casefold()), None)
        if field is None:
            self.status.setText(self.tr("「共有の関心地域」レイヤーか、管理番号の列があるレイヤーを作業中にして地物を選択"))
            return
        ids = [str(f[field]).strip() for f in layer.selectedFeatures() if f[field] not in (None, "") and str(f[field]).strip() != "NULL"]
        if not ids:
            self.status.setText(self.tr("「{name}」に管理番号のある選択地物なし").format(name=layer.name()))
            return
        self.add_ids(list(dict.fromkeys(ids)))

    def _chosen_rows(self) -> list[int]:
        return sorted({i.row() for i in self.items.selectedIndexes()})

    def remove_chosen(self) -> None:
        lst = self.chosen()
        rows = self._chosen_rows()
        if lst is None or not rows:
            return
        ids = [i for r, i in enumerate(lst.ids) if r not in rows]
        self._save_ids(lst, ids, self.tr("{n} 件を外した").format(n=len(rows)))

    def move_chosen(self, step: int) -> None:
        lst = self.chosen()
        rows = self._chosen_rows()
        if lst is None or not rows:
            return
        ids = list(lst.ids)
        if (step < 0 and rows[0] == 0) or (step > 0 and rows[-1] == len(ids) - 1):
            return
        for r in (rows if step < 0 else reversed(rows)):
            ids[r], ids[r + step] = ids[r + step], ids[r]
        self._save_ids(lst, ids, self.tr("並べ替え"), [r + step for r in rows])

    def zoom_to_list(self) -> None:
        lst = self.chosen()
        if lst is None or self.iface is None or not lst.ids:
            return
        from qgis.core import QgsRectangle

        from ..qgis_io.geometry import map_box, rings_geometry

        canvas = self.iface.mapCanvas()

        def done(got) -> None:
            if not got.rings:
                self.status.setText(self.tr("地図に出せる地域なし（{why}）").format(why=got.problems()))
                return
            box = map_box(canvas.mapSettings().destinationCrs(), QgsRectangle(rings_geometry(got.rings).boundingBox()))
            if box is None:
                return
            box.scale(1.2)
            canvas.setExtent(box)
            canvas.refresh()
            why = got.problems()
            self.status.setText(self.tr("地図をリストの地域へ移動") + (self.tr("（対象外 {why}）").format(why=why) if why else ""))

        self.book.areas(lst, done, lambda m: self.status.setText(self.tr("地域の取得に失敗: {m}").format(m=m)))

    def search_in_catalog(self) -> None:
        lst = self.chosen()
        if lst is not None and self.search_catalog is not None:
            self.search_catalog(lst.id)


_open: Optional[AreaListDialog] = None


def open_area_lists(book, org_book, iface, parent, list_id: Optional[str] = None,
                    search_catalog: Optional[Callable[[str], None]] = None) -> AreaListDialog:
    """The window (one for the plugin) in front, `list_id` chosen (else the one chosen before)."""
    global _open
    if _open is None or _open.book is not book:
        _open = AreaListDialog(book, org_book, iface, parent)
    _open.search_catalog = search_catalog
    _open.show()
    _open.raise_()
    _open.activateWindow()
    if list_id:
        _open.choose(list_id)
    _open.show_chosen()
    return _open


#: The choice of 「管理番号リストに追加…」 that makes a new list.
NEW_LIST = "（新しいリスト…）"


def add_to_list(book, ids: Sequence[str], parent, then: Callable[[str], None], failed: Callable[[str], None]) -> None:
    """
    「共有」's 「管理番号リストに追加…」: the 管理番号 of the areas chosen added to a list asked for (or a new one, its
    name and 公開範囲 asked), then `then(the list's id)` (the window opened on it).
    """
    ids = [i for i in dict.fromkeys(i.strip() for i in ids) if i]
    if not ids:
        failed("管理番号のある地域を選択（管理番号のない地域は「付番…」で番号を付ける）")
        return
    if book.lists is None:
        if book.sources is None:
            failed("管理番号リストの表が未設定（管理者に連絡: namedAreas.lists・listItems）［E703］")
            return
        book.load(lambda: add_to_list(book, ids, parent, then, failed))
        return
    lists = list(book.lists)
    names = [f"{x.name}（{len(x.ids)} 件・{x.share_text()}）" for x in lists] + [NEW_LIST]
    item, ok = QInputDialog.getItem(parent, "管理番号リストに追加", f"{len(ids)} 件の地域を追加するリスト", names, 0, False)
    if not ok:
        return
    if item == NEW_LIST:
        form = ListForm(new_list("", book.user, PERSONAL, ids=ids), book.teams, book.has_teams, True, book.problems,
                        "新しい管理番号リスト", parent)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        book.save(form.value(), lambda saved: then(saved.id), failed)
        return
    lst = lists[names.index(item)]
    more = [i for i in ids if not lst.holds(i)]
    if not more:
        then(lst.id)
        return
    book.save_ids(lst, list(lst.ids) + more, lambda saved: then(saved.id), failed)


def forget() -> None:
    """The window closed for good (the plugin unloaded)."""
    global _open
    if _open is not None:
        _open.close()
        delete_later(_open)
        _open = None


__all__ = ["AreaListDialog", "ListForm", "add_to_list", "forget", "open_area_lists"]
